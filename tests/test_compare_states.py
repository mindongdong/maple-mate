"""`/비교` 의 예외 화면 (#119) — 키 무효, 참여 전, 넥슨 장애, 내 데이터 없음, 다시 시도."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.embeds import Mate, format_footer
from maple_mate.compare import commands, data, ids, people
from maple_mate.compare.people import my_character
from maple_mate.history.luck import Summary
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

from .card_helpers import texts as drawn_texts
from .compare_helpers import Click, custom_ids, files, labels, remember_powers

MAIN, CHAL = Realm.MAIN, Realm.CHALLENGERS
DOWN, MAINTENANCE = "OPENAPI00001", "OPENAPI00011"
FIELDS = ["전투력", "레벨", "강화 운", "아이템"]
BLUE = discord.ButtonStyle.primary
ITEM = "mm:item:compare:power:main:2.1.3:weapon"
# 분야 넷과 둘이 선 카드, 전체 순위
SCREENS = [
    "mm:compare:power:main",
    "mm:compare:level:main",
    "mm:compare:luck:-",
    ITEM,
    "mm:pair:power:main:1.2",
    "mm:pair:level:main:1.2",
    "mm:pair:luck:-:1.2",
    "mm:rank:power:main:0",
    "mm:rank:level:main:1",
    "mm:rank:luck:-:2",
]


@pytest.fixture(autouse=True)
def luck(server, monkeypatch):
    """강화 운은 `server.nexon.fail` 에 든 사람만 받지 못한다."""

    async def summarize(deps, target, now):
        if target.ocid in server.nexon.fail:
            raise RuntimeError("x")
        return Summary(target.discord_user_id * 5, 37, 18)

    monkeypatch.setattr(data, "summarize", summarize)


@pytest.fixture
def words(monkeypatch):
    """카드에 그린 글."""
    seen = drawn_texts(monkeypatch)
    return lambda: {value for value, *_ in seen}


async def _run(server, user_id: int, **kwargs) -> Click:
    click = Click(server, user_id, **kwargs)
    await commands.handle_compare(server.deps, click)
    return click


async def _press(server, user_id: int, custom_id: str, **kwargs) -> Click:
    kwargs = {"opened_by": user_id} | kwargs
    click = Click(server, user_id, custom_id, **kwargs)
    await commands.handle_component(click)
    return click


def _break(server, code: str, *users: int) -> None:
    server.nexon.fail |= {f"o{uid}": code for uid in users}


def _age(**past) -> datetime:
    """받아 둔 값을 past 만큼 전에 받은 것으로. 그 가운데 가장 오래된 시각을 준다."""
    for key, got in data._values.items():
        data._values[key] = data.Got(got.value, got.at - timedelta(**past))
    return min(got.at for got in data._values.values())


def _button(message: dict, label: str) -> discord.ui.Button:
    return next(b for b in message["view"].children if getattr(b, "label", "") == label)


def _blue(message: dict) -> list[str]:
    buttons = message["view"].children
    return [b.label for b in buttons if getattr(b, "style", None) is BLUE]


def _is_private(click: Click) -> bool:
    """공개 카드를 바꾸지 않고, 채널에 올리지도 않았는지."""
    if click.steps == ["defer", "followup"]:
        return click.result["ephemeral"] is True
    return click.steps == ["send", "edit"]


# ── 키 무효 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", [None, *SCREENS])
async def test_a_rejected_key_asks_for_a_new_one(server, custom_id):
    server.fill(10)
    server.dead_key.add(50)
    if custom_id:
        click = await _press(server, 50, custom_id)
    else:
        click = await _run(server, 50)
    assert _is_private(click) and files(click.result) == []
    embed = click.result["embed"]
    assert embed.title == "API 키가 더는 동작하지 않아요"
    assert embed.description == "새 키를 넣으면 설정과 참여가 그대로 돌아와요"
    assert embed.thumbnail.url == Mate.STUCK.value
    assert embed.color == discord.Color.red()
    buttons = click.result["view"].children
    assert [(b.label, b.custom_id or b.url) for b in buttons] == [
        ("키 다시 등록", "mm:start:key"),
        ("키 발급 방법", "https://maplemate.site/getting-started#api-key"),
    ]
    assert server.nexon.total == 0


async def test_no_key_is_not_a_rejected_key(server):
    server.fill(2)
    click = await _run(server, 50)
    assert click.result["embed"].description == texts.COMPARE_NO_KEY
    assert click.result["embed"].thumbnail.url == Mate.HELLO.value
    assert custom_ids(click.result) == {"시작하기": "mm:start:open"}


async def test_the_merged_key_is_told_after_the_result(server):
    """DM 으로 알리지 못한 사람에게 한 번(#109). 버튼을 누를 때는 부르지 않는다."""
    server.fill(2)
    await _press(server, 1, "mm:compare:power:main")
    assert server.merge_notices == []
    click = await _run(server, 1)
    assert server.merge_notices == [click.steps] and len(click.steps) == 3


# ── 참여 전의 내 카드 ───────────────────────────────────────────────────────


def _outsider(server, world: Realm = MAIN) -> None:
    server.has_key.add(50)
    server.members[50] = "별명50"
    server.outsiders[50] = world, Target(None, 50, "캐릭50", "o50", "스카니아")
    server.nexon.power["o50"], server.nexon.level["o50"] = 287_000_000, 285.34


@pytest.mark.parametrize("custom_id", [None, *SCREENS])
async def test_before_joining_i_see_only_my_card(server, words, custom_id):
    server.fill(10)
    _outsider(server)
    if custom_id:
        click = await _press(server, 50, custom_id, opened_by=1)
    else:
        click = await _run(server, 50)
    assert click.steps == ["send", "edit"]
    assert files(click.result)[0].filename == "compare.webp"
    mine = {"별명50", "2억 8700만", "참여하면 친구들과 비교할 수 있어요"}
    assert mine <= words()
    assert not any("캐릭1" in word or "별명1" in word for word in words())
    assert not click.result["embed"].description
    assert custom_ids(click.result) == {"참여하기": "mm:start:open"}
    assert server.nexon.calls.keys() <= {"o50", "guild"}


async def test_before_joining_my_public_card_stays(server):
    """참여를 취소한 사람이 전에 연 카드를 눌러도 채널의 카드는 그대로다."""
    server.fill(2)
    _outsider(server)
    click = await _press(server, 50, "mm:compare:level:main")
    assert _is_private(click) and files(click.result)


async def test_before_joining_the_other_world_has_its_mark(server, words):
    server.fill(2)
    _outsider(server, CHAL)
    await _run(server, 50)
    assert "챌린저스" in words()


@pytest.mark.parametrize("known", [True, False])
async def test_before_joining_without_a_value_only_the_words(server, known):
    server.fill(2)
    _outsider(server)
    if known:
        _break(server, DOWN, 50)
    else:
        server.outsiders.clear()
    click = await _run(server, 50)
    assert _is_private(click) and files(click.result) == []
    assert click.result["embed"].description == texts.COMPARE_NOT_JOINED
    assert labels(click.result) == ["참여하기"]


async def test_my_character_prefers_the_main_world(monkeypatch):
    found = {CHAL: "챌린저스 캐릭터"}

    async def get_my_target(session_factory, user_id, realm):
        return found.get(realm)

    monkeypatch.setattr(people, "get_my_target", get_my_target)
    assert await my_character(None, 1) == (CHAL, "챌린저스 캐릭터")
    found[MAIN] = "본서버 캐릭터"
    assert await my_character(None, 1) == (MAIN, "본서버 캐릭터")
    found.clear()
    assert await my_character(None, 1) is None


# ── 넥슨 장애 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("code", "line"),
    [
        (MAINTENANCE, "지금은 넥슨 점검 중이라 새로 불러올 수 없어요"),
        (DOWN, "지금은 넥슨에서 기록을 불러올 수 없어요"),
    ],
)
@pytest.mark.parametrize("custom_id", SCREENS)
async def test_an_outage_shows_the_last_values(server, words, custom_id, code, line):
    server.fill(11)
    if custom_id == ITEM:
        remember_powers(server)
    before = await _press(server, 1, custom_id)
    at = _age(hours=3)
    _break(server, code, *range(1, 12))
    click = await _press(server, 1, custom_id, at=60)
    assert click.steps == ["defer", "edit"] and files(click.result)
    assert any(word.endswith(texts.CARD_STALE) for word in words())
    # 받은 시각은 카드 밑의 기준 시각으로 읽는다.
    # 자정을 넘긴 새벽에는 어제의 값이라 시각 대신 날짜로 읽는다.
    assert format_footer(at, datetime.now(KST)) in click.result["embed"].footer.text
    # 강화 운은 앱 키를 쓰지 않아 점검인지는 모른다.
    want = texts.COMPARE_UNAVAILABLE if "luck" in custom_id else line
    assert click.result["embed"].description == want
    assert click.result["embed"].thumbnail.url is None  # 카드가 이미 크다
    # 평소 버튼은 그대로 두고 마지막 줄에 혼자 더한다.
    usual, now = custom_ids(before.result), custom_ids(click.result)
    assert now == usual | {texts.RETRY: ids.retry_id(custom_id)}
    assert _button(click.result, texts.RETRY).row == 2
    assert max(Counter(now.values()).values()) == 1
    assert len(_blue(click.result)) == 1


async def test_an_outage_card_goes_to_the_channel(server):
    server.fill(3)
    await _run(server, 1)
    _age(hours=1)
    _break(server, MAINTENANCE, 1, 2, 3)
    click = await _run(server, 1, at=60)
    assert click.steps == ["send", "followup", "delete"]
    assert not click.result.get("ephemeral") and files(click.result)
    assert custom_ids(click.result)[texts.RETRY] == "mm:retry:compare:power:-"


async def test_an_outage_with_one_person(server, words):
    server.fill(1)
    await _run(server, 1)
    _age(hours=1)
    _break(server, DOWN, 1)
    click = await _run(server, 1, at=60)
    assert files(click.result)[0].filename == "compare.webp"
    assert any("지금 값이 아니에요" in word for word in words())
    assert labels(click.result) == [texts.INVITE_BUTTON, texts.RETRY]


async def test_the_pill_follows_the_world(server, words):
    for uid in (1, 2):
        server.join(uid, uid, world=CHAL)
    await _run(server, 1)
    _age(hours=1)
    server.nexon.fail |= {"o1c": DOWN, "o2c": DOWN}
    await _run(server, 1, at=60)
    assert {"챌린저스", texts.CARD_STALE} <= words()


async def test_a_friend_without_a_last_value_is_left_out(server):
    server.fill(3)
    await _run(server, 1)
    _age(hours=1)
    server.join(4, 5_000)
    _break(server, MAINTENANCE, 1, 2, 3, 4)
    click = await _run(server, 1, at=60)
    assert click.result["embed"].description.split("\n") == [
        "지금은 넥슨 점검 중이라 새로 불러올 수 없어요",
        "별명4 님 기록은 지금 불러올 수 없어요",
    ]


async def test_a_blocked_app_key_is_an_outage(server, words):
    """남은 값이 새것이어도, 앱 키가 막혔으면 받지 못한 사람은 마지막 값으로 선다."""
    server.fill(3)
    await _run(server, 1)
    data._values["power", "o3"] = data.Got(
        data._values["power", "o3"].value, datetime.now(KST) - timedelta(hours=2)
    )
    _break(server, "OPENAPI00005", 3)
    click = await _run(server, 1, at=60)
    assert "별명3" in words()
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE


@pytest.mark.parametrize("custom_id", SCREENS)
@pytest.mark.parametrize("hours", [None, 25])
async def test_an_outage_without_a_last_value(server, words, custom_id, hours):
    server.fill(11)
    if hours:
        await _press(server, 1, custom_id)
        _age(hours=hours)
    drawn = words()
    _break(server, DOWN, *range(1, 12))
    click = await _press(server, 1, custom_id, at=60)
    assert _is_private(click) and files(click.result) == [] and words() == drawn
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    assert click.result["embed"].color == discord.Color.red()
    assert click.result["embed"].thumbnail.url == Mate.SLEEP.value
    assert custom_ids(click.result) == {texts.RETRY: ids.retry_id(custom_id)}


async def test_maintenance_without_a_last_value_says_so(server):
    server.fill(2)
    _break(server, MAINTENANCE, 1, 2)
    click = await _run(server, 1)
    assert _is_private(click)
    assert click.result["embed"].description == texts.COMPARE_MAINTENANCE


async def test_an_outage_does_not_show_my_friends_without_me(server):
    server.fill(3)
    await _run(server, 1)
    _age(hours=1)
    del data._values["power", "o1"]
    _break(server, MAINTENANCE, 1, 2, 3)
    click = await _run(server, 1, at=60)
    assert _is_private(click) and files(click.result) == []
    assert click.result["embed"].description == texts.COMPARE_MAINTENANCE


@pytest.mark.parametrize("custom_id", ["mm:compare:luck:-", ITEM])
async def test_the_last_picture_is_used_too(server, monkeypatch, custom_id):
    """강화 운과 아이템의 그림 주소는 레벨 조회가 준다."""
    asked = []

    async def pose_image(nexon, url, *args):
        asked.append(url)

    async def walk_frames(nexon, url, *args):
        asked.append(url)
        return []

    monkeypatch.setattr("maple_mate.compare.item.pose_image", pose_image)
    monkeypatch.setattr("maple_mate.compare.fields.power.walk_frames", walk_frames)
    server.fill(3)
    await _press(server, 1, custom_id)
    _age(hours=1)
    _break(server, DOWN, 1, 2, 3)
    asked.clear()
    await _press(server, 1, custom_id, at=60)
    assert len(asked) == 3 and all(asked)


async def test_an_old_app_key_state_is_not_an_outage(server, words):
    """점검이 끝난 뒤 한 친구의 강화 기록만 받지 못했다. 강화 운은 앱 키를 쓰지 않는다."""
    server.fill(3)
    await _press(server, 1, "mm:compare:luck:-")
    _age(hours=1)
    ended = datetime.now(KST) - timedelta(minutes=20)
    server.client.app_key_result = "maintenance", ended
    _break(server, DOWN, 3)
    click = await _press(server, 1, "mm:compare:luck:-", at=60)
    assert click.result["embed"].description == "별명3 님 기록은 지금 불러올 수 없어요"


# ── 일부만 실패 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", SCREENS)
async def test_one_failing_friend_is_left_out_without_the_last_value(
    server, words, custom_id
):
    server.fill(12)
    if custom_id == ITEM:
        remember_powers(server)
    await _press(server, 1, custom_id)
    _age(hours=1)
    _break(server, DOWN, 2)
    click = await _press(server, 1, custom_id, at=60)
    assert click.steps == ["defer", "edit"]
    assert click.result["embed"].description == "별명2 님 기록은 지금 불러올 수 없어요"
    assert not any("지금 값이 아니에요" in word for word in words())
    now = custom_ids(click.result)
    assert now[texts.RETRY] == ids.retry_id(custom_id)
    assert len(set(now.values())) == len(now) == len(click.result["view"].children)
    assert len(_blue(click.result)) == 1


async def test_a_friend_waiting_for_the_update_has_no_retry(server):
    server.fill(3)
    _break(server, "OPENAPI00009", 2)
    click = await _run(server, 1)
    assert texts.RETRY not in labels(click.result)


# ── 내 데이터 없음 ──────────────────────────────────────────────────────────

_COMPARE = {
    "전투력": "mm:compare:power:main",
    "레벨": "mm:compare:level:main",
    "강화 운": "mm:compare:luck:-",
}


@pytest.mark.parametrize("custom_id", SCREENS)
async def test_without_my_value_the_friends_are_not_shown(server, words, custom_id):
    server.fill(12)
    _break(server, DOWN, 1)
    click = await _press(server, 1, custom_id)
    assert _is_private(click) and files(click.result) == [] and words() == set()
    embed = click.result["embed"]
    assert embed.description == "별명1 님 기록은 지금 불러올 수 없어요"
    assert embed.color != discord.Color.red()
    now = custom_ids(click.result)
    assert now.pop(texts.RETRY) == ids.retry_id(custom_id)
    assert _blue(click.result) == [texts.RETRY]
    if custom_id == ITEM:
        assert now == {texts.BACK: "mm:compare:power:main"}
    else:
        now.pop("아이템")
        start = "mm:pair" if "pair" in custom_id else "mm:compare"
        assert list(now) == FIELDS[:3]
        assert all(to.startswith(start) for to in now.values())
        assert _button(click.result, texts.RETRY).row == 2


async def test_without_my_value_the_command_posts_nothing(server):
    server.fill(4)
    _break(server, "OPENAPI00009", 1)
    click = await _run(server, 1)
    assert click.steps == ["send", "edit"] and files(click.result) == []
    assert click.result["embed"].description == (
        "별명1 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요"
    )
    assert custom_ids(click.result) == _COMPARE | {
        "아이템": "mm:item:open:power:main:1:weapon",
        texts.RETRY: "mm:retry:compare:power:-",
    }


@pytest.mark.parametrize("custom_id", SCREENS)
async def test_someone_else_still_sees_the_card(server, custom_id):
    server.fill(12)
    if custom_id == ITEM:
        remember_powers(server)
    _break(server, DOWN, 1)
    click = await _press(server, 3, custom_id)
    assert click.steps == ["defer", "edit"] and files(click.result)
    assert click.result["embed"].description == "별명1 님 기록은 지금 불러올 수 없어요"


# ── 강화 운을 끈 사람 (#287) ────────────────────────────────────────────────


@pytest.mark.parametrize("opened_by", [1, 2])
@pytest.mark.parametrize(
    "custom_id", ["mm:compare:luck:-", "mm:pair:luck:-:1.2", "mm:rank:luck:-:1"]
)
async def test_who_turned_luck_off_is_told_how_to_turn_it_on(
    server, words, custom_id, opened_by
):
    """내 카드에서도 남의 카드에서도 본인만 본다. 남은 친구의 이름과 수는 나오지 않는다."""
    server.fill(10)
    server.luck_off = {1}
    click = await _press(server, 1, custom_id, opened_by=opened_by)
    assert _is_private(click) and files(click.result) == [] and words() == set()
    assert server.asked == []
    embed = click.result["embed"]
    assert embed.description == (
        "강화 운을 꺼 두었어요. 켜면 친구들과 함께 볼 수 있어요"
    )
    assert embed.thumbnail.url == Mate.HELLO.value
    assert labels(click.result, 0) == FIELDS
    assert labels(click.result, 1) == _blue(click.result) == ["내 설정"]
    now = custom_ids(click.result)
    assert now["내 설정"] == "mm:me:home"
    start = "mm:pair" if "pair" in custom_id else "mm:compare"
    assert now["전투력"].startswith(start)


async def test_items_of_two_friends_open_from_the_notice(server):
    """끈 내가 남 둘의 카드에서 받은 안내. `아이템` 에 나까지 담으면 셋이라 다른 화면이 열린다."""
    server.fill(3)
    server.luck_off = {1}
    click = await _press(server, 1, "mm:pair:luck:-:2.3", opened_by=2)
    item = custom_ids(click.result)["아이템"]
    assert item == "mm:item:pair:luck:-:2.3:weapon"
    opened = await _press(server, 1, item, at=60)
    assert files(opened.result) and "돌아가기" in custom_ids(opened.result)


async def test_turning_luck_off_changes_no_other_field(server):
    server.fill(3)
    server.luck_off = {1, 2}
    for at, user in enumerate((1, 3)):
        for custom_id in (*SCREENS[:2], ITEM, *SCREENS[4:6]):
            click = await _press(server, user, custom_id, at=at * 60)
            assert files(click.result), custom_id
            assert not click.result["embed"].description


async def test_alone_in_the_server_luck_opens_my_power(server, words):
    """참여자가 나 하나면 분야가 없다. 껐어도 전과 같이 전투력을 연다."""
    server.fill(1)
    server.luck_off = {1}
    click = await _press(server, 1, "mm:compare:luck:-")
    assert files(click.result) and texts.SOLO_CAPTION in words()
    assert labels(click.result) == [texts.INVITE_BUTTON]


async def test_a_notice_has_no_invite(server):
    """카드 대신 안내가 나오면 분야와 `다시 시도` 만 있다."""
    server.fill(3)
    server.members[99] = "참여하지 않은 친구"
    _break(server, "OPENAPI00009", 1)
    click = await _run(server, 1)
    assert _is_private(click) and files(click.result) == []
    assert labels(click.result) == [
        "전투력",
        "레벨",
        "강화 운",
        "아이템",
        texts.RETRY,
    ]


async def test_alone_without_my_value_there_is_only_a_retry(server):
    server.fill(1)
    _break(server, "OPENAPI00009", 1)
    click = await _run(server, 1)
    assert _is_private(click)
    assert "갱신되기 전" in click.result["embed"].description
    assert labels(click.result) == [texts.RETRY]


async def test_in_a_world_without_me_the_reasons_are_told(server):
    server.fill(1)
    for uid in (2, 3):
        server.join(uid, uid, world=CHAL)
        server.nexon.fail[f"o{uid}c"] = "OPENAPI00009"
    click = await _press(server, 1, "mm:compare:power:chal")
    assert _is_private(click)
    assert click.result["embed"].description == (
        "별명2 님 외 1명은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요"
    )


@pytest.mark.parametrize(
    ("days", "line"),
    [
        (0, "별명2 님은 새 캐릭터라 아직 넥슨에 기록이 없어요"),
        (1, "별명2 님은 새 캐릭터라 아직 넥슨에 기록이 없어요"),
        (3, "별명2 님 기록은 지금 불러올 수 없어요"),
    ],
)
async def test_a_new_character(server, monkeypatch, days, line):
    server.fill(3)
    born = datetime.now(KST) - timedelta(days=days)
    server.nexon.born["o2"] = f"{born:%Y-%m-%d}T00:00+09:00"
    fetch = data.fetch_best_power

    async def fetch_best_power(nexon, ocid, today, **kwargs):
        best = await fetch(nexon, ocid, today, **kwargs)
        return SimpleNamespace(value=None) if ocid == "o2" else best

    monkeypatch.setattr(data, "fetch_best_power", fetch_best_power)
    click = await _run(server, 1)
    assert click.result["embed"].description == line


# ── 다시 시도 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", SCREENS)
async def test_retry_draws_the_same_screen(server, custom_id):
    server.fill(12)
    want = await _press(server, 1, custom_id)
    click = await _press(server, 1, ids.retry_id(custom_id))
    assert click.steps == ["defer", "edit"] and files(click.result)
    assert custom_ids(click.result) == custom_ids(want.result)


async def test_retry_of_a_retry_is_the_same_button(server):
    server.fill(2)
    _break(server, DOWN, 1, 2)
    click = await _press(server, 1, "mm:retry:compare:level:main")
    assert custom_ids(click.result) == {texts.RETRY: "mm:retry:compare:level:main"}


async def test_retry_with_unknown_values_is_a_button_that_is_gone(server):
    server.fill(3)
    click = await _press(server, 1, "mm:retry:compare:union:main")
    assert click.steps == ["defer", "followup"] and click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"
    for custom_id in ("mm:retry", "mm:retry:retry:compare:power:main", "mm:retry:x"):
        assert (await _press(server, 1, custom_id)).log == []
