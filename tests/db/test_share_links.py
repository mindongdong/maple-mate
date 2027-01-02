"""공유 링크의 저장과 지우기를 실제 Postgres 에서, 저장소는 지어낸 서버로 (#367)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa

from maple_mate.guilds import service as guilds
from maple_mate.news import service as news
from maple_mate.news.models import NewsMember
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm
from maple_mate.share import service
from maple_mate.share.models import ShareLink
from maple_mate.share.storage import StorageError

from ..share_helpers import FILES, FakeBucket, nothing_secret, share
from .helpers import alembic, bot, fetch, insert, on_db
from .test_account_merge import seed as seed_legacy
from .test_account_migration import ok, upgrade
from .test_accounts import CIPHER, add_characters, add_profile, join
from .test_luck_switch import COLUMNS

pytestmark = pytest.mark.db

BEFORE, HERE = "d9b5f2c8e1a4", "e1c6a3f7b248"
GUILD, OTHER_GUILD = 1, 2
ME, FRIEND, THIRD = 101, 102, 103
AS_OF = datetime(2026, 12, 31, 12, 12, tzinfo=UTC)
# 닫은 행에서 비우는 열
PRIVATE = "guild_id, discord_user_id, field, realm, slot, friend_ids"


class World:
    """봇 하나와 지어낸 저장소."""

    def __init__(self, sf, switch: str) -> None:
        self.sf = sf
        self.bucket = FakeBucket()
        self.deps = SimpleNamespace(
            session_factory=sf,
            config=SimpleNamespace(share_links=switch),
            share_storage=self.bucket.storage,
        )

    async def create(self, *friends: int, field: str = "power", **how) -> str | None:
        """그림에는 사람마다 `a<유저>` 캐릭터가 나온다."""
        how = {"guild_id": GUILD, "user_id": ME, "realm": Realm.MAIN} | how
        drawn = tuple((user, f"a{user}") for user in (how["user_id"], *friends))
        picture = share(*friends, characters=drawn)
        return await service.create(self.deps, picture, field=field, as_of=AS_OF, **how)

    async def execute(self, statement, *values) -> None:
        if isinstance(statement, str):
            statement = sa.text(statement)
        async with self.sf() as session:
            await session.execute(statement, *values)
            await session.commit()

    async def waiting(self) -> list[str]:
        """아직 지우지 못한 행의 코드."""
        async with self.sf() as session:
            return list(await session.scalars(sa.select(ShareLink.code)))

    async def settle(self) -> None:
        """뒤에서 지우는 일이 끝나기를 기다린다."""
        while service._clearing:
            await asyncio.gather(*service._clearing)
            await asyncio.sleep(0)  # 끝난 일은 양보해야 `_clearing` 에서 빠진다


@pytest.fixture
def run(monkeypatch):
    def go[T](
        url: str, work: Callable[[World], Awaitable[T]], switch: str = "1"
    ) -> tuple[T, World]:
        async def inside(sf):
            world = World(sf, switch)
            monkeypatch.setattr(service, "on_closed", lambda: service.clear(world.deps))
            monkeypatch.setattr(service, "_after", None)
            got = await work(world)
            await world.settle()
            return got, world

        return bot(url, inside)

    return go


@pytest.fixture
def db(user_db):
    """세 사람이 두 서버에 참여했고 모두 공유 링크에 나오기를 켰다."""
    for user in (ME, FRIEND, THIRD):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}", f"b{user}")
        join(user_db, (GUILD, user), (OTHER_GUILD, user))
    execute(user_db, "UPDATE news_member SET share_shown = true")
    return user_db


def execute(url: str, sql: str) -> None:
    on_db(url, lambda conn: conn.execute(sa.text(sql)))


def opened(url: str) -> set[str]:
    return {
        c for (c,) in fetch(url, "SELECT code FROM share_link WHERE closed_at IS NULL")
    }


def closed(url: str) -> dict[str, tuple]:
    """닫은 행. 코드 → 비워야 하는 열의 값."""
    sql = f"SELECT code, {PRIVATE} FROM share_link WHERE closed_at IS NOT NULL"
    return {code: tuple(rest) for code, *rest in fetch(url, sql)}


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def test_the_revision_adds_a_table_and_a_column_and_takes_only_them_back(user_db):
    def move(*args: str) -> None:
        ok(alembic(user_db, *args))

    def rest() -> tuple:
        columns = "guild_id, discord_user_id, created_at, luck_shown, enhance_news"
        return (
            fetch(user_db, f"SELECT {columns} FROM news_member ORDER BY 1, 2"),
            fetch(user_db, "SELECT * FROM user_profile ORDER BY 1"),
            fetch(user_db, "SELECT * FROM user_character ORDER BY 1, 2"),
        )

    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}")
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    execute(
        user_db, f"UPDATE news_member SET luck_shown = false WHERE guild_id = {GUILD}"
    )
    execute(user_db, "UPDATE news_member SET share_shown = true")
    now = datetime.now(UTC)
    insert(user_db, "share_link", [{"code": "c", "expires_at": now}])
    move("downgrade", HERE)  # 그 뒤의 리비전은 보지 않는다
    after, kept = set(fetch(user_db, COLUMNS)), rest()
    move("downgrade", BEFORE)
    before = set(fetch(user_db, COLUMNS))
    added = {(table, column) for table, column, *_ in after - before}
    links = {("share_link", column) for column in ShareLink.__table__.c.keys()}
    assert added == {("news_member", "share_shown"), *links} and before < after
    assert rest() == kept
    move("upgrade", HERE)
    assert set(fetch(user_db, COLUMNS)) == after
    assert rest() == kept
    assert fetch(user_db, "SELECT DISTINCT share_shown FROM news_member") == [(None,)]
    assert fetch(user_db, "SELECT count(*) FROM share_link") == [(0,)]
    move("upgrade", "head")
    move("check")


def test_who_has_not_been_told_is_neither_shown_nor_off(legacy_db):
    """이관된 사람과 공유 링크가 없는 동의 화면을 본 사람은 안내 전이다. 읽고 참여한 사람만 처음부터 나온다 (#369)."""
    seed_legacy(legacy_db)
    ok(upgrade(legacy_db))
    shown = "SELECT share_shown FROM news_member"
    assert set(fetch(legacy_db, shown)) == {(None,)}

    async def go(sf) -> list[bool | None]:
        got = []
        for shared in (False, True):
            await news.join(sf, 90, ME, achievements=True, shared=shared)
            got.append((await news.get_member(sf, 90, ME)).share_shown)
            for on in (True, False):
                await news.set_history_news(sf, 90, ME, share_shown=on)
                got.append((await news.get_member(sf, 90, ME)).share_shown)
            await news.join(sf, 90, ME, achievements=True, shared=True)  # 이미 참여 중
            got.append((await news.get_member(sf, 90, ME)).share_shown)
            await news.leave(sf, 90, ME)
        return got

    assert bot(legacy_db, go) == [None, True, False, False, True, True, False, False]


@pytest.mark.parametrize("state", ["NULL", "false"])
def test_a_friend_who_is_not_on_never_gets_into_a_link(db, run, state):
    """안내 전과 본인이 끔은 둘 다 가려진다. 그 사람의 이름이 든 그림은 열리지 않는다."""
    execute(
        db,
        f"UPDATE news_member SET share_shown = {state} WHERE discord_user_id = {FRIEND}",
    )

    async def go(world):
        who = await service.shown_in(world.sf, GUILD)
        return who, await world.create(FRIEND), await world.create(THIRD)

    (who, hidden, seen), world = run(db, go)
    assert who == {ME, THIRD} and hidden is None and seen
    assert opened(db) == {seen}


def test_a_picture_without_the_maker_or_a_friend_is_refused(db, run):
    """누구의 캐릭터인지 모르는 그림은 뺀 캐릭터인지 확인할 수 없다. 저장소에도 올리지 않는다."""

    async def go(world):
        got = []
        for drawn in ((), ((FRIEND, f"a{FRIEND}"),), ((ME, f"a{ME}"),)):
            picture = share(FRIEND, characters=drawn)
            how = {"guild_id": GUILD, "user_id": ME, "field": "power"}
            how |= {"realm": Realm.MAIN, "as_of": AS_OF}
            got.append(await service.create(world.deps, picture, **how))
        return got

    got, world = run(db, go)
    assert got == [None] * 3 and world.bucket.asked == []
    assert fetch(db, "SELECT count(*) FROM share_link") == [(0,)]


# ── 만들기 ──────────────────────────────────────────────────────────────────


def test_a_link_keeps_its_files_apart_from_who_made_it(db, run):
    async def go(world):
        return (
            await world.create(FRIEND),
            await world.create(field="brag", slot="hat", realm=Realm.CHALLENGERS),
        )

    (code, brag), world = run(db, go)
    assert len({code, brag}) == 2 and {len(code), len(brag)} == {22}
    assert world.bucket.of(code) == world.bucket.of(brag) == {*FILES}
    # 페이지는 `info.json` 이 있어야 열린다. 그래서 맨 나중이다
    order = ["card.png", "preview.png", "info.json"]
    assert world.bucket.asked == [("PUT", file) for file in order * 2]
    assert world.bucket.files[f"s/{code}/card.png"] == ("image/png", b"card")
    assert world.bucket.files[f"s/{code}/preview.png"] == ("image/png", b"preview")
    rows = fetch(db, f"SELECT code, {PRIVATE}, closed_at FROM share_link")
    assert set(map(str, rows)) == {
        str((code, GUILD, ME, "power", "본서버", None, [FRIEND], None)),
        str((brag, GUILD, ME, "brag", "챌린저스", "hat", [], None)),
    }
    life = "SELECT DISTINCT expires_at - created_at FROM share_link"
    assert fetch(db, life) == [(service.KEEP,)] and service.KEEP == timedelta(days=30)

    kind, body = world.bucket.files[f"s/{code}/info.json"]
    info = json.loads(body)
    [(until,)] = fetch(db, f"SELECT expires_at FROM share_link WHERE code = '{code}'")
    until = until.astimezone(KST).isoformat(timespec="seconds")
    assert until.endswith("+09:00")
    assert kind == "application/json" and info == {
        "version": 1,
        "title": "지우 님은 전투력 2위예요",
        "description": "친구 3명의 비교예요",
        "alt": "전투력. 1위 친구 4억대",
        "hidden": False,
        "as_of": "2026-12-31T21:12:00+09:00",
        "expires_at": until,
    }


@pytest.mark.parametrize("switch", ["0", "close"])
def test_nothing_is_made_while_sharing_is_off(db, run, switch):
    code, world = run(db, lambda world: world.create(), switch)
    assert code is None and world.bucket.asked == []
    assert fetch(db, "SELECT count(*) FROM share_link") == [(0,)]


# ── 닫히는 때 ───────────────────────────────────────────────────────────────

# 코드 → (서버, 만든 사람, 분야, 보이는 친구)
LINKS = {
    "mine": (GUILD, ME, "power", [FRIEND]),
    "mine-luck": (GUILD, ME, "luck", []),
    "mine-away": (OTHER_GUILD, ME, "luck", [THIRD]),
    "seen": (GUILD, FRIEND, "power", [THIRD, ME]),
    "seen-luck": (GUILD, FRIEND, "luck", [ME]),
    "seen-away": (OTHER_GUILD, FRIEND, "luck", [ME]),
    "other": (GUILD, FRIEND, "level", [THIRD]),
    "other-luck": (GUILD, THIRD, "luck", []),
    "other-away": (OTHER_GUILD, THIRD, "power", [FRIEND]),
}


def made(world: World) -> list[dict]:
    """만들어 둔 링크들의 행. 파일은 저장소에 넣는다."""
    now = datetime.now(UTC)
    rows = [
        {
            "code": code,
            "guild_id": guild,
            "discord_user_id": maker,
            "field": field,
            "realm": "본서버",
            "friend_ids": friends,
            "created_at": now,
            "expires_at": now + service.KEEP,
        }
        for code, (guild, maker, field, friends) in LINKS.items()
    ]
    for code in LINKS:
        world.bucket.files |= {f"s/{code}/{file}": ("", b"") for file in FILES}
    return rows


async def left_server(sf, guild: int = GUILD) -> None:
    await guilds.forget(sf, 7, guild, signalled=True, still_gone=lambda: True)


async def show_only(sf, user: int, *ocids: str) -> None:
    offered = [f"a{user}", f"b{user}"]
    assert await registration.show_characters(sf, user, offered, ocids)


EVENTS = {
    "만든 사람이 지움": (
        lambda sf: service.remove(sf, ME, ["mine", "seen", "other", "none"]),
        {"mine"},
    ),
    "참여 취소": (
        lambda sf: news.leave(sf, GUILD, ME),
        {"mine", "mine-luck", "seen", "seen-luck"},
    ),
    "키 삭제": (
        lambda sf: registration.delete_user(sf, CIPHER, ME),
        {"mine", "mine-luck", "mine-away", "seen", "seen-luck", "seen-away"},
    ),
    "공유 링크에 나오기 끄기": (
        lambda sf: news.set_history_news(sf, GUILD, ME, share_shown=False),
        {"seen", "seen-luck"},
    ),
    "캐릭터 빼기": (
        lambda sf: show_only(sf, ME, f"a{ME}"),
        {"seen", "seen-luck", "seen-away"},
    ),
    "캐릭터 빼기(옛 길)": (
        lambda sf: registration.exclude_characters(sf, ME, [f"a{ME}"]),
        {"seen", "seen-luck", "seen-away"},
    ),
    "강화 운 끄기": (
        lambda sf: news.set_history_news(sf, GUILD, ME, luck_shown=False),
        {"mine-luck", "seen-luck"},
    ),
    "봇이 서버에서 나감": (
        left_server,
        {"mine", "mine-luck", "seen", "seen-luck", "other", "other-luck"},
    ),
    "소식 끄기": (
        lambda sf: news.set_history_news(sf, GUILD, ME, enhance_news=False),
        set(),
    ),
    "켜기": (
        lambda sf: news.set_history_news(
            sf, GUILD, ME, share_shown=True, luck_shown=True
        ),
        set(),
    ),
    "캐릭터를 그대로 두기": (
        lambda sf: show_only(sf, ME, f"a{ME}", f"b{ME}"),
        set(),
    ),
}


@pytest.mark.parametrize("event", EVENTS)
def test_what_closes_and_what_stays(db, run, event):
    act, gone = EVENTS[event]

    async def go(world):
        await world.execute(sa.insert(ShareLink), made(world))
        await act(world.sf)

    _, world = run(db, go)
    assert opened(db) == {*LINKS} - gone
    # 행에는 코드와 시각만 남고, 파일은 바로 지운다
    assert closed(db) == dict.fromkeys(gone, (None,) * 6)
    assert {code for code in LINKS if world.bucket.of(code)} == {*LINKS} - gone
    for code in {*LINKS} - gone:
        assert world.bucket.of(code) == {*FILES}
    if gone:  # `info.json` 을 모두 지운 다음에 그림을 지운다
        deleted = [file for _, file in world.bucket.asked]
        assert {*deleted[: len(gone)]} == {"info.json"}
        assert "info.json" not in deleted[len(gone) :]


def test_my_list_has_every_open_link_of_mine_and_nothing_else(db, run):
    """다른 서버에서 만든 것도 지울 수 있다. 만드는 중이거나 기간이 지난 것은 없고, 남의 코드로는 지워지지 않는다 (#370)."""

    async def go(world):
        await world.execute(sa.insert(ShareLink), made(world))
        for code, when in (("mine", 1), ("mine-luck", 3), ("mine-away", 2)):
            await world.execute(
                f"UPDATE share_link SET created_at = now() - interval '{when} days'"
                f" WHERE code = '{code}'"
            )
        now = datetime.now(UTC)
        soon = {"created_at": now, "expires_at": now + service.SETTLED}
        past = {"created_at": now - timedelta(days=40), "expires_at": now}
        for code, when in (("making", soon), ("over", past)):
            row = {"code": code, "guild_id": GUILD, "discord_user_id": ME, **when}
            await world.execute(sa.insert(ShareLink), [row])
        listed = [link.code for link in await service.opened(world.sf, ME)]
        assert await service.count_open(world.sf, ME) == 4  # 만드는 중인 것도 센다
        alive = [await service.is_open(world.sf, c) for c in ("mine", "over", "no")]
        assert alive == [True, False, False]
        none = await service.remove(world.sf, ME, ["seen", "other", "no-such"])
        every = await service.remove(world.sf, ME)
        return listed, none, every, await service.opened(world.sf, ME)

    (listed, none, every, after), _ = run(db, go)
    assert listed == ["mine", "mine-away", "mine-luck"]
    assert (none, every, after) == (0, 5, [])
    assert opened(db) == {code for code, (_, maker, *_) in LINKS.items() if maker != ME}


def test_a_link_closes_after_thirty_days(db, run):
    async def go(world):
        old, new = await world.create(FRIEND), await world.create(FRIEND)
        past = f"UPDATE share_link SET expires_at = now() WHERE code = '{old}'"
        await world.execute(past)
        await service.sweep(world.deps)
        return old, new

    (old, new), world = run(db, go)
    assert opened(db) == {new} and closed(db) == {old: (None,) * 6}
    assert world.bucket.of(old) == set() and world.bucket.of(new) == {*FILES}


@pytest.mark.parametrize(("switch", "left"), [("0", 1), ("1", 1), ("close", 0)])
def test_the_switch_decides_only_what_is_still_open(db, run, switch, left):
    """꺼도 열린 링크는 그대로고, 지우는 일은 어느 값이어도 돈다."""

    async def go(world):
        await world.create(FRIEND)
        gone = await world.create(FRIEND)
        async with world.sf() as session:
            await service.close(session, ShareLink.code == gone)
            await session.commit()
        world.deps.config.share_links = switch
        await service.sweep(world.deps)

    _, world = run(db, go)
    assert len(opened(db)) == left
    assert len(world.bucket.files) == left * len(FILES)


# ── 지우기 ──────────────────────────────────────────────────────────────────


def test_the_row_goes_ten_minutes_after_the_files(db, run):
    async def go(world):
        code = await world.create(FRIEND)
        await service.remove(world.sf, ME, [code])
        await world.settle()
        rows = []
        for minutes in (0, 9, 1):
            later_in = f"closed_at - interval '{minutes} min'"
            await world.execute(f"UPDATE share_link SET closed_at = {later_in}")
            await service.sweep(world.deps)
            async with world.sf() as session:
                rows.append(
                    await session.scalar(sa.select(sa.func.count(ShareLink.code)))
                )
        return rows

    rows, world = run(db, go)
    assert rows == [1, 1, 0] and world.bucket.files == {}


@pytest.mark.parametrize("failure", [httpx.ConnectTimeout("mate-share"), 503])
@pytest.mark.parametrize("act", ["키 삭제", "참여 취소"])
def test_a_silent_bucket_does_not_stop_leaving(db, run, act, failure, caplog):
    """저장소가 답하지 않아도 끝나고, 닫은 행은 돌아올 때까지 남는다."""

    async def go(world):
        code = await world.create(FRIEND)
        world.bucket.failure = failure
        await EVENTS[act][0](world.sf)
        await world.settle()
        await world.execute(
            "UPDATE share_link SET closed_at = now() - interval '1 day'"
        )
        with pytest.raises(StorageError, match="1개의 파일을 지우지 못해"):
            await service.sweep(world.deps)
        still = world.bucket.of(code)
        async with world.sf() as session:
            waiting = list(await session.scalars(sa.select(ShareLink.code)))
        world.bucket.failure = None
        await service.sweep(world.deps)
        return code, still, waiting

    (code, still, waiting), world = run(db, go)
    assert still == {*FILES} and waiting == [code]
    assert world.bucket.files == {}
    assert fetch(db, "SELECT count(*) FROM share_link") == [(0,)]
    assert "지우지 못해" in caplog.text and nothing_secret(caplog, code)


def test_deleting_the_key_does_not_wait_for_the_bucket(db, run):
    async def go(world):
        code = await world.create(FRIEND)
        answer = asyncio.Event()

        async def hang(method, name):
            await answer.wait()

        world.bucket.before = hang
        async with asyncio.timeout(5):
            await registration.delete_user(world.sf, CIPHER, ME)
        kept = world.bucket.of(code)
        answer.set()
        return kept

    kept, world = run(db, go)
    assert kept == {*FILES} and world.bucket.files == {}


def test_without_a_bucket_the_rows_wait(db, run, caplog):
    """켜던 봇의 변수를 지웠다. 유저의 것은 비우고, 지우지 못한 것은 잊지 않는다."""

    async def go(world):
        code = await world.create(FRIEND)
        world.deps.share_storage = None
        world.deps.config.share_links = "0"
        await service.remove(world.sf, ME, [code])
        await world.settle()
        with pytest.raises(StorageError, match="저장소의 변수가 없어"):
            await service.sweep(world.deps)
        return code

    code, _ = run(db, go)
    assert closed(db) == {code: (None,) * 6}
    assert "저장소의 변수가 없어" in caplog.text and nothing_secret(caplog, code)


async def seed_closed(world: World, count: int, *, minutes: int) -> list[str]:
    """닫은 지 minutes 분이 지났고 파일이 남은 링크들. 먼저 닫은 것부터."""
    codes = [f"old{n}" for n in range(count)]
    at = datetime.now(UTC) - timedelta(minutes=minutes)
    rows = [
        {"code": c, "expires_at": at, "closed_at": at + timedelta(milliseconds=n)}
        for n, c in enumerate(codes)
    ]
    await world.execute(sa.insert(ShareLink), rows)
    for code in codes:
        world.bucket.files |= {f"s/{code}/{file}": ("", b"") for file in FILES}
    return codes


def sweep_as_a_job(world: World) -> Awaitable[None]:
    """봇의 스케줄러가 부르는 그대로."""
    job = ("share_links", scheduler.run_share_job, None, world.deps)
    return scheduler._run_once(*job)


@pytest.mark.parametrize("file", FILES)
@pytest.mark.parametrize("failure", [403, httpx.ReadTimeout("fake-sign")])
def test_a_refused_file_fails_the_job_but_not_the_others(
    db, run, file, failure, caplog
):
    """지우지 못한 것이 있으면 성공으로 적지 않아 `/health` 에서 늦은 잡이 된다."""

    async def go(world):
        codes = await seed_closed(world, 5, minutes=11)

        async def refuse(method, name):
            world.bucket.failure = failure if name == f"s/old1/{file}" else None

        world.bucket.before = refuse
        with pytest.raises(StorageError) as caught:
            await sweep_as_a_job(world)
        assert not any(code in str(caught.value) for code in codes)
        left = await world.waiting(), {*world.bucket.files}
        failed = await scheduler.last_runs(world.sf)
        world.bucket.before = world.bucket.failure = None
        await sweep_as_a_job(world)
        return left, failed, await scheduler.last_runs(world.sf)

    ((waiting, files), failed, after), world = run(db, go)
    assert waiting == ["old1"] and f"s/old1/{file}" in files
    assert all(name.startswith("s/old1/") for name in files)
    assert "share_links" not in failed and "share_links" in after
    assert fetch(db, "SELECT count(*) FROM share_link") == [(0,)]
    assert world.bucket.files == {} and nothing_secret(caplog, "old1")


def test_a_bucket_that_is_down_is_not_asked_for_every_link(db, run):
    """한 번에 10초를 기다린다. 이어서 답이 없으면 저장소가 멈춘 것이다."""

    async def go(world):
        await seed_closed(world, 9, minutes=11)
        world.bucket.failure = httpx.ConnectTimeout("mate-share")
        with pytest.raises(StorageError, match="ConnectTimeout"):
            await service.sweep(world.deps)
        return len(world.bucket.asked), len(await world.waiting())

    (asked, waiting), _ = run(db, go)
    assert (asked, waiting) == (service.GIVE_UP, 9)


def test_one_pass_clears_only_so_many_and_the_next_goes_on(db, run, monkeypatch):
    """맨 앞의 것을 지우지 못해도, 행이 아직 남아 있어도 뒤의 것까지 차례가 온다."""
    assert service.BATCH == 200
    monkeypatch.setattr(service, "BATCH", 2)

    async def go(world):
        await seed_closed(world, 5, minutes=1)

        async def refuse(method, name):
            world.bucket.failure = 403 if "/old0/" in name else None

        world.bucket.before = refuse
        passes = []
        for _ in range(4):
            world.bucket.asked.clear()
            try:
                await service.sweep(world.deps)
            except StorageError:
                pass
            left = {name.split("/")[1] for name in world.bucket.files}
            passes.append((len(world.bucket.asked), left))
        return passes

    passes, _ = run(db, go)
    assert passes == [
        (4, {"old0", "old2", "old3", "old4"}),
        (6, {"old0", "old4"}),
        (3, {"old0"}),
        (4, {"old0"}),  # 처음으로 돌아왔다
    ]


def test_the_job_runs_alone_without_holding_a_transaction(db, run):
    """저장소가 느린 동안 트랜잭션을 열어 두면 DB 가 지난 행을 치우지 못한다."""

    async def go(world):
        await seed_closed(world, 2, minutes=11)
        seen = []

        async def look(method, name):
            if not seen:
                seen.append(None)
                asked = len(world.bucket.asked)
                await sweep_as_a_job(world)  # 다른 봇. 잠금이 없어 지나친다
                assert len(world.bucket.asked) == asked
            async with world.sf() as session:
                seen.append(
                    await session.scalar(
                        sa.text(
                            "SELECT count(*) FROM pg_stat_activity"
                            " WHERE datname = current_database()"
                            " AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
                        )
                    )
                )

        world.bucket.before = look
        assert await scheduler.last_runs(world.sf) == {}
        await sweep_as_a_job(world)
        locks = sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
        async with world.sf() as session, asyncio.timeout(5):
            while await session.scalar(locks):  # 연결을 닫으며 놓는다
                await asyncio.sleep(0.05)
        return seen[1:], await scheduler.last_runs(world.sf)

    (held, runs), world = run(db, go)
    assert held == [0] * 6 and "share_links" in runs
    assert world.bucket.files == {}


def test_a_failed_cleanup_says_only_its_kind(db, run, caplog):
    async def go(world):
        code = await world.create(FRIEND)

        async def broken():
            raise OSError("postgresql://u:pw@db")

        service.on_closed = broken
        await service.remove(world.sf, ME, [code])
        await world.settle()

    run(db, go)
    assert "공유 링크 정리를 미룸: OSError" in caplog.text
    assert "postgresql" not in caplog.text


# ── 올리는 도중 ─────────────────────────────────────────────────────────────

# 그만두는 일 → (분야, 하는 일)
STOPS = {
    "내가 참여 취소": ("power", lambda sf: news.leave(sf, GUILD, ME)),
    "친구가 참여 취소": ("power", lambda sf: news.leave(sf, GUILD, FRIEND)),
    "내가 키 삭제": (
        "power",
        lambda sf: registration.delete_user(sf, CIPHER, ME),
    ),
    "친구가 키 삭제": (
        "power",
        lambda sf: registration.delete_user(sf, CIPHER, FRIEND),
    ),
    "친구가 이름 끄기": (
        "power",
        lambda sf: news.set_history_news(sf, GUILD, FRIEND, share_shown=False),
    ),
    "내가 강화 운 끄기": (
        "luck",
        lambda sf: news.set_history_news(sf, GUILD, ME, luck_shown=False),
    ),
    "친구가 강화 운 끄기": (
        "luck",
        lambda sf: news.set_history_news(sf, GUILD, FRIEND, luck_shown=False),
    ),
    "봇이 서버에서 나감": ("power", left_server),
    "친구가 그림의 캐릭터 빼기": (
        "power",
        lambda sf: show_only(sf, FRIEND, f"b{FRIEND}"),
    ),
}
WHILE = {
    **STOPS,
    "친구가 다른 캐릭터 빼기": ("power", lambda sf: show_only(sf, FRIEND, "a102")),
}
DRAWN = {
    **STOPS,
    "내가 그림의 캐릭터 빼기": ("power", lambda sf: show_only(sf, ME, f"b{ME}")),
}


def nothing_left(url: str, world: World) -> bool:
    return not opened(url) and world.bucket.files == {}


@pytest.mark.parametrize("file", ["card.png", "preview.png", "info.json"])
@pytest.mark.parametrize("stop", WHILE)
def test_someone_who_stops_while_it_uploads_is_not_shown(db, run, stop, file):
    field, act = WHILE[stop]

    async def go(world):
        async def meanwhile(method, name):
            if method == "PUT" and name.endswith(file):
                await act(world.sf)
                await (
                    world.settle()
                )  # 닫은 쪽이 먼저 지우고, 이 파일은 그 뒤에 올라간다

        world.bucket.before = meanwhile
        return await world.create(FRIEND, field=field)

    code, world = run(db, go)
    assert code is None and nothing_left(db, world)
    assert set(closed(db).values()) == {(None,) * 6}


@pytest.mark.parametrize("stop", DRAWN)
def test_someone_who_stopped_while_it_was_drawn_is_not_shown(db, run, stop):
    """그림을 그린 뒤 행을 넣기 전에 그만뒀다. 행이 없어 닫히지 않으니 다시 물어 안다."""
    field, act = DRAWN[stop]

    async def go(world):
        await act(world.sf)
        return await world.create(FRIEND, field=field)

    code, world = run(db, go)
    assert code is None and nothing_left(db, world)
    assert ("PUT", "info.json") not in world.bucket.asked


def test_others_may_stop(db, run):
    """그림에 이름이 없는 사람, 그 분야가 아닌 스위치, 만든 사람의 이름 스위치는 상관없다."""

    async def go(world):
        async def meanwhile(method, name):
            if name.endswith("preview.png"):
                await news.leave(world.sf, GUILD, THIRD)
                await news.leave(world.sf, OTHER_GUILD, FRIEND)
                off = {"share_shown": False, "luck_shown": False}
                await news.set_history_news(world.sf, GUILD, ME, **off)
                await news.set_history_news(world.sf, GUILD, FRIEND, luck_shown=False)
                await show_only(world.sf, ME, f"a{ME}")

        world.bucket.before = meanwhile
        return await world.create(FRIEND)

    code, world = run(db, go)
    assert opened(db) == {code} and world.bucket.of(code) == {*FILES}


def test_a_character_left_out_of_the_picture_does_not_matter(db, run):
    async def go(world):
        await show_only(world.sf, FRIEND, f"a{FRIEND}")
        await show_only(world.sf, ME, f"a{ME}")
        return await world.create(FRIEND)

    code, _ = run(db, go)
    assert opened(db) == {code}


def test_the_same_character_of_someone_else_does_not_count(db, run):
    """두 사람이 같은 키를 쓰면 캐릭터도 같다. 친구가 뺐으면 내게 남아 있어도 친구는 나오지 않는다."""
    add_characters(db, ME, f"a{FRIEND}")

    async def go(world):
        await show_only(world.sf, FRIEND, f"b{FRIEND}")
        return await world.create(FRIEND)

    code, world = run(db, go)
    assert code is None and nothing_left(db, world)


# 바꾸는 중 → (분야, SQL)
CHANGING = {
    "참여 취소": ("power", f"DELETE FROM news_member WHERE discord_user_id = {FRIEND}"),
    "이름 끄기": (
        "power",
        f"UPDATE news_member SET share_shown = false WHERE discord_user_id = {FRIEND}",
    ),
    "강화 운 끄기": (
        "luck",
        f"UPDATE news_member SET luck_shown = false WHERE discord_user_id = {FRIEND}",
    ),
    "캐릭터 빼기": (
        "power",
        f"UPDATE user_character SET excluded = true WHERE ocid = 'a{FRIEND}'",
    ),
}


async def while_changing(world: World, sql: str, field: str = "power") -> str | None:
    """바꾸는 쪽이 행이 생기기 전에 링크를 닫고 지나갔고, 확인할 때에도 아직 커밋하지 않았다."""
    async with world.sf() as session:
        await session.execute(sa.text(sql))
        assert await service.close(session, service.involving(FRIEND)) == 0
        making = asyncio.create_task(world.create(FRIEND, field=field))
        await asyncio.wait({making}, timeout=0.5)
        await session.commit()
    return await making


@pytest.mark.parametrize("change", CHANGING)
def test_a_change_not_yet_committed_is_seen(db, run, change):
    field, sql = CHANGING[change]
    code, world = run(db, lambda world: while_changing(world, sql, field))
    assert code is None and nothing_left(db, world)


def test_a_daily_refresh_of_the_character_does_not_stop_it(db, run):
    """매일 갱신이 그 캐릭터의 행을 고치는 중이면 기다렸다가 만든다."""
    sql = f"UPDATE user_character SET level = 250 WHERE ocid = 'a{FRIEND}'"
    code, _ = run(db, lambda world: while_changing(world, sql))
    assert code is not None and opened(db) == {code}


def test_a_link_lives_ten_minutes_until_it_is_finished(db, run):
    """올리다가 봇이 꺼지면 이 시각에 닫힌다."""

    async def go(world):
        lives = []

        async def look(method, name):
            async with world.sf() as session:
                life = ShareLink.expires_at - ShareLink.created_at
                lives.append(await session.scalar(sa.select(life)))

        world.bucket.before = look
        assert await world.create(FRIEND)
        return lives

    lives, _ = run(db, go)
    assert lives == [timedelta(minutes=10)] * 3


@pytest.mark.parametrize("file", ["preview.png", "info.json"])
def test_someone_who_is_just_stopping_is_not_shown(db, run, file):
    """참여 취소가 아직 커밋되지 않은 사이에 확인한다. 어느 쪽이 먼저여도 열린 채 남지 않는다."""

    async def go(world):
        leaving, done = [], asyncio.Event()

        async def leave():
            async with world.sf() as session:
                await session.execute(
                    sa.delete(NewsMember).where(NewsMember.discord_user_id == FRIEND)
                )
                await service.close(session, service.involving(FRIEND))
                done.set()
                await asyncio.sleep(0.3)
                await session.commit()
            service.clear_soon()

        async def meanwhile(method, name):
            if method == "PUT" and name.endswith(file):
                leaving.append(asyncio.create_task(leave()))
                await done.wait()

        world.bucket.before = meanwhile
        code = await world.create(FRIEND)
        await asyncio.gather(*leaving)
        return code

    code, world = run(db, go)
    assert code is None and nothing_left(db, world)


@pytest.mark.parametrize("file", ["card.png", "preview.png", "info.json"])
@pytest.mark.parametrize("failure", [httpx.ReadTimeout("fake-sign"), 503, None])
def test_a_link_that_cannot_be_uploaded_leaves_nothing(
    db, run, file, failure, monkeypatch, caplog
):
    """failure 가 None 이면 답이 오지 않는다. 시간이 다 되면 그만둔다."""
    monkeypatch.setattr(service, "UPLOAD_WAIT", 0.5)
    codes = []

    async def go(world):
        async def meanwhile(method, name):
            codes.append(name.split("/")[1])
            world.bucket.failure = None
            if method == "PUT" and name.endswith(file):
                world.bucket.failure = failure
                if failure is None:
                    await asyncio.sleep(60)

        world.bucket.before = meanwhile
        return await world.create(FRIEND)

    code, world = run(db, go)
    assert code is None and nothing_left(db, world)
    assert "공유 링크를 만들지 못함" in caplog.text and nothing_secret(caplog, *codes)


def test_a_bot_that_dies_while_uploading_leaves_nothing(db, run):
    """취소되면 바로 지운다. 그럴 새도 없이 꺼졌으면 행과 파일이 남았다가 10분 뒤에 닫힌다."""

    async def go(world):
        async def die(method, name):
            if name.endswith("info.json"):
                world.bucket.files[name] = ("", b"")
                asking.cancel()
                await asyncio.sleep(0)

        world.bucket.before = die
        await world.execute(
            sa.insert(ShareLink).values(
                code="stuck",
                guild_id=GUILD,
                discord_user_id=ME,
                friend_ids=[],
                expires_at=sa.func.now() + service.SETTLED,
            )
        )
        world.bucket.files["s/stuck/info.json"] = ("", b"")
        asking = asyncio.create_task(world.create(FRIEND))
        with pytest.raises(asyncio.CancelledError):
            await asking
        world.bucket.before = None
        await world.settle()
        before = {name.split("/")[1] for name in world.bucket.files}
        await world.execute(
            "UPDATE share_link SET expires_at = now() WHERE code = 'stuck'"
        )
        await service.sweep(world.deps)
        return before

    before, world = run(db, go)
    assert before == {"stuck"} and nothing_left(db, world)
