"""나간 서버의 데이터 정리를 실제 Postgres에서 — 신호부터 지워진 행까지 (#149)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa

from maple_mate.guilds import cleanup, service
from maple_mate.news import service as news

from ..guild_helpers import BOT, NOT_GONE, OTHER_BOT, Bot, make_bot
from .helpers import bot as with_db
from .helpers import fetch, insert, on_db
from .test_accounts import add_achieved

pytestmark = pytest.mark.db

G, STAY = 900000000000000011, 900000000000000012
USER = 900000000000000101
FORGOTTEN = {
    "channel_settings",
    "news_member",
    "guild_welcome",
    "news_state",
    "news_pair_state",
    "news_pending",
    "news_card_day",
    "plan",
}
# 지우지 않고 닫는다. 저장소의 파일을 지운 뒤에 행을 지운다 (#367)
CLOSED = "share_link"
# 서버 ID 가 없어 일정을 따라 지워진다. 여기에서는 일정의 번호가 서버 ID 다 (#413)
PEOPLE = "plan_member"
# `notice_state` 의 이름에 서버가 든 행
MARKS = ("first-pair", "exp-graph", "news-off", "counted", "share-told")


def seed(url: str) -> None:
    """두 서버에 서버별 표를 모두 채우고, 유저 단위 표도 한 행씩 넣는다."""
    here = [{"guild_id": guild, "discord_user_id": USER} for guild in (G, STAY)]
    places = [{"guild_id": guild} for guild in (G, STAY)]
    realm = {"realm": "본서버"}
    mine = {"ocid": "a", **realm}
    soon = datetime.now(UTC)
    exp = {"ocid": "a", "snapshot_date": date(2026, 12, 1), "character_level": 280}
    rows = {
        "channel_settings": [
            {**p, "channel_id": 5, "news_alert": True} for p in places
        ],
        "news_member": here,
        "guild_welcome": here,
        "news_state": [{**p, **mine, "level": 280, "progress": 280.1} for p in places],
        "news_pair_state": [
            {**p, **realm, "ocid_a": "a", "ocid_b": "b", "leader": "a"} for p in places
        ],
        "news_card_day": [
            {**p, **realm, "day": date(2026, 12, 1), "cards": 1} for p in places
        ],
        "plan": [
            {**p, "id": p["guild_id"], "kind": "other", "title": "가", "start_at": soon}
            for p in places
        ],
        PEOPLE: [{"plan_id": g, "discord_user_id": USER} for g in (G, STAY)],
        CLOSED: [
            {**h, "code": f"code{i}", "friend_ids": [], "expires_at": datetime.now(UTC)}
            for i, h in enumerate(here)
        ],
        "error_log": [{**h, "error_type": "internal"} for h in here],
        "registration": here,
        "character": [{**h, "ocid": "a", "maple_nickname": "닉"} for h in here],
        "scheduler_subscription": [{**h, "hour": 21} for h in here],
        "notification_subscription": [{**h, "kind": "notice"} for h in here],
        "exp_snapshot": [{**h, **realm, **exp} for h in here],
        "user_profile": [{"discord_user_id": USER, "api_key_encrypted": "암호문"}],
        "user_character": [
            {"discord_user_id": USER, "ocid": "a", "maple_nickname": "닉"}
        ],
        "user_notification": [{"discord_user_id": USER, "kind": "notice"}],
        "user_dm_block": [{"discord_user_id": USER}],
        "user_scheduler_subscription": [{"discord_user_id": USER, "hour": 21}],
        "user_exp_snapshot": [{"discord_user_id": USER, **realm, **exp}],
        "news_best": [{"ocid": "a", "kind": "level", "value": 280}],
        "news_enhance_mark": [
            {
                "discord_user_id": USER,
                "kind": "starforce",
                "seen_at": datetime(2026, 12, 1, tzinfo=UTC),
            }
        ],
        "notice_state": [
            {"category": name}
            for name in (
                *("job:news", "sunday"),
                *(f"{key}:{g}" for key in MARKS for g in (G, STAY)),
            )
        ],
    }
    for table, values in rows.items():
        insert(url, table, values)
    pending = sa.text(
        "INSERT INTO news_pending (guild_id, realm, ocid, kind, detail)"
        " VALUES (:guild_id, '본서버', 'a', 'level', '{}')"
    )
    on_db(url, lambda conn: conn.execute(pending, places))
    add_achieved(url, USER)


def tables(url: str) -> dict[str, set[str]]:
    """표 → 열. 모델이 아니라 DB 에서 읽어 빠진 모델도 드러난다."""
    found: dict[str, set[str]] = {}
    for table, column in fetch(
        url,
        "SELECT table_name, column_name FROM information_schema.columns"
        " WHERE table_schema = 'public'",
    ):
        found.setdefault(table, set()).add(column)
    return found


def dump(url: str) -> dict[str, list[str]]:
    """DB 전체. 표 → 행의 글. 퇴장한 횟수를 세는 사용 지표(#133)는 뺀다 — 서버를 알 수 있는 값이 없다."""
    return {
        table: sorted(r for (r,) in fetch(url, f'SELECT t::text FROM "{table}" t'))
        for table in tables(url)
        if table != "usage_metric"
    }


def without(rows: dict[str, list[str]], guild_id: int) -> dict[str, list[str]]:
    """그 서버의 설정, 참여 기록, 소식 기억만 뺀 것."""
    return {
        table: [
            r
            for r in values
            if (table not in (*FORGOTTEN, CLOSED, PEOPLE) or str(guild_id) not in r)
            and not r.startswith(tuple(f"({key}:{guild_id}," for key in MARKS))
        ]
        for table, values in rows.items()
    }


def unmarked(rows: dict[str, list[str]]) -> dict[str, list[str]]:
    """서버 표시와 닫은 공유 링크만 뺀 것. 표시는 `marks`로 따로 본다."""
    kept = [r for r in rows["notice_state"] if not r.startswith("(guild:")]
    opened = [r for r in rows[CLOSED] if str(USER) in r]
    return {**rows, "notice_state": kept, CLOSED: opened}


def marks(url: str) -> dict[int, str]:
    rows = fetch(
        url,
        "SELECT category, last_identifier FROM notice_state"
        " WHERE category LIKE 'guild:%'",
    )
    return {int(category.removeprefix("guild:")): bots for category, bots in rows}


def next_day(url: str) -> None:
    """서버 표시를 하루 전에 적은 것으로 바꾼다."""
    sql = (
        "UPDATE notice_state SET updated_at = updated_at - interval '1 day'"
        " WHERE category LIKE 'guild:%'"
    )
    on_db(url, lambda conn: conn.exec_driver_sql(sql))


async def restart(bot: Bot) -> None:
    """꺼져 있던 동안 `G`에서 나간 봇이 켜진다."""
    await bot.start_in(STAY)
    await bot.on_ready()


def run(url: str, work: Callable[[Bot], Awaitable[None]], bot_id: int = BOT) -> Bot:
    """봇을 켜고 `work`를 실행한 뒤 끈다."""

    async def go(sf) -> Bot:
        bot = make_bot(sf, bot_id)
        await work(bot)
        return bot

    return with_db(url, go)


@pytest.fixture
def db(user_db):
    """두 서버에 있다고 적힌 봇의 DB."""
    seed(user_db)

    async def ready(bot):
        await bot.start_in(G, STAY)
        await bot.on_ready()

    run(user_db, ready)
    assert marks(user_db) == {G: str(BOT), STAY: str(BOT)}
    return user_db


# ── 지워지는 범위 ───────────────────────────────────────────────────────────


def test_every_guild_table_is_listed(user_db):
    listed = {table.__tablename__ for table in service.FORGET}
    assert listed == FORGOTTEN
    assert not listed & service.KEEP.keys()
    by_guild = {
        name for name, columns in tables(user_db).items() if "guild_id" in columns
    }
    assert by_guild == listed | service.KEEP.keys() | {CLOSED}


def test_leaving_removes_only_that_guilds_settings_and_participation(db):
    before = dump(db)
    # 채우지 않은 표가 있으면 '그대로'라는 확인이 비어 있게 된다
    assert {t for t, rows in before.items() if not rows} <= {
        "history_cache",
        "learned_equipment_level",
    }

    async def work(bot):
        await bot.start_in(G, STAY)
        await bot.gateway_delete(G)

    assert run(db, work).asked == [G]
    after = dump(db)
    assert unmarked(after) == unmarked(without(before, G))
    for table in FORGOTTEN:
        assert len(after[table]) == 1, table
    left = f"SELECT code, guild_id, closed_at IS NULL FROM {CLOSED} ORDER BY 1"
    assert fetch(db, left) == [("code0", None, False), ("code1", STAY, True)]
    for table in ("news_enhance_mark", "news_game_achievement"):
        assert len(after[table]) == 1  # 유저 단위라 남는다


def test_the_mark_goes_when_nothing_is_left(db):
    """돌던 소식 확인이 뒤늦게 저장한 행까지 다음 확인이 지운다."""

    async def leave(bot):
        await bot.start_in(G, STAY)
        await bot.gateway_delete(G)

    run(db, leave)
    run(db, leave)  # 같은 신호를 두 번 받아도 표시는 남는다
    assert marks(db) == {G: f"-{BOT}", STAY: str(BOT)}
    late = {"guild_id": G, "realm": "본서버", "ocid": "a", "level": 1, "progress": 1.0}
    insert(db, "news_state", [late])
    next_day(db)
    run(db, restart)
    assert fetch(db, "SELECT guild_id FROM news_state") == [(STAY,)]
    run(db, restart)
    assert marks(db) == {STAY: str(BOT)}
    assert run(db, restart).asked == []


def test_a_failure_midway_removes_nothing(db):
    before = dump(db)
    on_db(
        db,
        lambda conn: conn.exec_driver_sql("ALTER TABLE news_card_day RENAME TO moved"),
    )

    async def work(bot):
        await bot.start_in(G, STAY)
        await bot.gateway_delete(G)

    assert run(db, work).asked == [G]
    on_db(
        db,
        lambda conn: conn.exec_driver_sql("ALTER TABLE moved RENAME TO news_card_day"),
    )
    assert dump(db) == before


# ── 지우지 않는 때 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("answer", NOT_GONE.values(), ids=NOT_GONE)
def test_an_outage_removes_nothing(db, answer):
    before = dump(db)

    async def signal(bot):
        await bot.start_in(G, STAY)
        bot.answer = answer
        await bot.gateway_delete(G, unavailable=True)
        await cleanup.sync(bot, bot.deps)
        assert bot.asked == []  # 장애 신호는 퇴장이 아니다
        await bot.gateway_delete(G)

    async def missing(bot):  # 다시 켰는데 서버 목록에 없다
        await bot.start_in(STAY)
        bot.answer = answer
        await bot.on_ready()

    for work in (signal, missing):
        assert run(db, work).asked == [G]
        assert dump(db) == before


def test_a_guild_still_down_after_a_restart_is_kept(db):
    before = dump(db)

    async def work(bot):
        await bot.start_in(STAY, down=(G,))
        await bot.on_ready()

    assert run(db, work).asked == []
    assert dump(db) == before


def test_not_being_ready_removes_nothing(db):
    before = dump(db)

    async def work(bot):
        await bot.start_in()
        bot._ready.clear()
        await cleanup.sync(bot, bot.deps)

    assert run(db, work).asked == []
    assert dump(db) == before


def test_an_old_mark_does_not_shorten_the_wait(db):
    """한 시간은 첫 확인부터 센다. 운영의 표시는 며칠 전에 적힌 것이다."""
    next_day(db)
    before = unmarked(dump(db))
    for _ in range(3):  # 첫 확인은 적기만 하고, 바로 이은 확인은 지우지 않는다
        run(db, restart)
        assert unmarked(dump(db)) == before
        assert marks(db)[G] == f"-{BOT}"
    next_day(db)
    run(db, restart)
    assert unmarked(dump(db)) == unmarked(without(before, G))


def test_leaving_again_after_an_invite_back_waits_again(db):
    """신호로 지운 뒤 다시 초대된 서버도, 꺼진 동안 또 나가면 두 번 확인한다."""

    async def back(bot):
        await bot.start_in(G, STAY)
        await bot.gateway_delete(G)
        bot.invite(G)
        await cleanup.joined(bot, bot.deps, G)
        await news.enable_channel(bot.deps.session_factory, G, 7)

    run(db, back)
    assert marks(db)[G] == str(BOT)
    next_day(db)
    before = unmarked(dump(db))
    for _ in range(2):
        run(db, restart)
        assert unmarked(dump(db)) == before
    next_day(db)
    run(db, restart)
    assert unmarked(dump(db)) == unmarked(without(before, G))


def test_an_immediate_invite_back_keeps_everything(db):
    before = dump(db)

    async def before_the_check(bot):
        await bot.start_in(G, STAY)
        bot.answer = None
        bot.meanwhile = lambda: bot.invite(G)
        await bot.gateway_delete(G)
        await cleanup.joined(bot, bot.deps, G)

    async def after_the_check(bot):
        await bot.start_in(G, STAY)
        bot.meanwhile = lambda: bot.invite(G)  # "없다"는 답을 받는 사이
        await bot.gateway_delete(G)

    for work in (before_the_check, after_the_check):
        assert run(db, work).asked == [G]
        assert dump(db) == before


def test_an_invite_back_during_the_delete_rolls_it_back(db):
    before = dump(db)

    async def work(sf):
        for signalled in (True, False):
            deleted = await service.forget(
                sf, BOT, G, signalled=signalled, still_gone=lambda: False
            )
            assert deleted == 0

    with_db(db, work)
    assert dump(db) == before


def test_what_is_set_up_after_the_invite_back_stays(db):
    """지운 뒤 다시 초대돼 새로 고른 채널은 다음 확인에도 남는다."""

    async def work(bot):
        await bot.start_in(G, STAY)
        await bot.gateway_delete(G)
        bot.invite(G)
        await cleanup.joined(bot, bot.deps, G)
        await news.enable_channel(bot.deps.session_factory, G, 7)
        await news.join(bot.deps.session_factory, G, USER, achievements=True)
        await cleanup.sync(bot, bot.deps)

    assert run(db, work).asked == [G]
    assert fetch(
        db, f"SELECT channel_id FROM channel_settings WHERE guild_id = {G}"
    ) == [(7,)]
    assert fetch(db, "SELECT count(*) FROM news_member") == [(2,)]
    assert marks(db) == {G: str(BOT), STAY: str(BOT)}


# ── 꺼져 있던 동안의 퇴장 ───────────────────────────────────────────────────


def test_a_leave_while_the_bot_was_off_needs_two_checks(db):
    before = dump(db)

    for _ in range(3):  # 곧바로 다시 켜져도 한 번으로 친다
        assert run(db, restart).asked == [G]
        assert unmarked(dump(db)) == unmarked(before)
        assert marks(db) == {G: f"-{BOT}", STAY: str(BOT)}

    next_day(db)
    assert run(db, restart).asked == [G]
    assert unmarked(dump(db)) == unmarked(without(before, G))


@pytest.mark.parametrize("answer", NOT_GONE.values(), ids=NOT_GONE)
def test_an_unclear_check_in_between_starts_over(db, answer):
    before = dump(db)

    async def unclear(bot):
        await bot.start_in(STAY)
        bot.answer = answer
        await bot.on_ready()

    async def back(bot):
        await bot.start_in(G, STAY)
        await bot.on_ready()

    for between in (unclear, back):
        run(db, restart)
        next_day(db)
        run(db, between)
        assert marks(db) == {G: str(BOT), STAY: str(BOT)}
    next_day(db)
    run(db, restart)
    assert unmarked(dump(db)) == unmarked(before)


def test_guilds_without_a_mark_are_left_alone(user_db):
    """이 기능보다 먼저 나간 서버. 일괄 삭제는 정하지 않았다."""
    seed(user_db)
    before = dump(user_db)

    async def work(bot):
        await bot.start_in(STAY)
        await bot.on_ready()

    assert run(user_db, work).asked == []
    after = dump(user_db)
    assert marks(user_db) == {STAY: str(BOT)}
    for rows in (before, after):
        del rows["notice_state"]
    assert after == before


# ── 다른 봇 토큰 ────────────────────────────────────────────────────────────


def test_another_bot_on_the_same_db_removes_nothing(db):
    """테스트 봇이 아무 서버에도 없는 채로 뜬다."""
    before = dump(db)

    async def work(bot):
        await bot.start_in()
        await bot.on_ready()

    assert run(db, work, OTHER_BOT).asked == []
    assert dump(db) == before


@pytest.mark.parametrize(
    "first", [BOT, OTHER_BOT], ids=["운영 봇 먼저", "테스트 봇 먼저"]
)
def test_a_guild_the_other_bot_is_still_in_is_kept(user_db, first):
    seed(user_db)

    async def ready(bot):
        await bot.start_in(G, STAY)
        await bot.on_ready()
        await bot.on_ready()  # 다시 연결돼도 한 번만 적는다

    async def leave(bot):
        await bot.start_in(G, STAY)
        await bot.gateway_delete(G)

    async def off(bot):
        await bot.start_in()
        await bot.on_ready()

    for bot_id in (first, BOT + OTHER_BOT - first):
        run(user_db, ready, bot_id)
    assert {*marks(user_db)[G].split()} == {str(BOT), str(OTHER_BOT)}
    before = dump(user_db)

    run(user_db, leave, OTHER_BOT)
    run(user_db, off, OTHER_BOT)
    assert {*marks(user_db)[STAY].split()} == {str(BOT), f"-{OTHER_BOT}"}
    next_day(user_db)
    run(user_db, off, OTHER_BOT)
    assert marks(user_db) == {G: str(BOT), STAY: str(BOT)}
    after = dump(user_db)
    assert {t for t in after if after[t] != before[t]} == {"notice_state"}

    run(user_db, leave, BOT)  # 마지막 봇이 나가면 지운다
    assert {t for t in FORGOTTEN if len(dump(user_db)[t]) == 1} == FORGOTTEN
