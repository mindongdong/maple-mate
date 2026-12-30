"""경험치 그래프 화면 (#270, #271) — 레벨 카드의 버튼, 기간과 쪽과 월드, 남이 누를 때, 기록이 적을 때."""

from __future__ import annotations

import io
from datetime import datetime, timedelta

import pytest
from PIL import Image

from maple_mate.bot import texts
from maple_mate.bot.leaderboard_image import Graph
from maple_mate.compare import commands, data, graph, ids
from maple_mate.leaderboard import service as exp
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

from .compare_helpers import Click, custom_ids, files, forget_limits, labels

CHAL = Realm.CHALLENGERS
PREVIOUS, NEXT = texts.COMPARE_RANK_PREVIOUS, texts.COMPARE_RANK_NEXT
BACK = texts.BACK


async def _press(server, user_id: int, custom_id: str, **kwargs) -> Click:
    forget_limits()
    click = Click(server, user_id, custom_id, **({"opened_by": user_id} | kwargs))
    await commands.handle_component(click)
    return click


@pytest.fixture
def drawn(monkeypatch) -> list[Graph]:
    seen = []

    class Spy(Graph):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            seen.append(self)

    monkeypatch.setattr(graph, "Graph", Spy)
    return seen


def _remember(server, days: int = 30, gain: float = 0.01) -> None:
    """매일 10시 잡이 모두의 지난 days 일을 적어 두었다. 하루에 gain 만큼 올랐다."""
    today = datetime.now(KST).date()
    for target in (t for targets in server.targets.values() for t in targets):
        now = server.nexon.level[target.ocid]
        server.records[target.discord_user_id, target.ocid] = {
            today - timedelta(days=ago): now - gain * ago for ago in range(1, days + 1)
        }


def _rows(click: Click) -> list[list[str]]:
    return [labels(click.result, row) for row in (0, 1)]


def _blue(click: Click) -> list[str]:
    return [b.label for b in click.result["view"].children if b.style.name == "primary"]


def _picture(click: Click) -> Image.Image:
    [file] = files(click.result)
    return Image.open(io.BytesIO(file.fp.getvalue()))


# ── 레벨 카드의 버튼 ────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [2, 5, 9, 10, 20])
async def test_the_level_card_opens_the_graph(server, count):
    server.fill(count)
    level = await _press(server, 1, "mm:compare:level:main")
    assert labels(level.result, 1)[0] == texts.GRAPH_TITLE
    assert custom_ids(level.result)[texts.GRAPH_TITLE] == "mm:graph:main:30:0"
    for other in (
        "mm:compare:power:main",
        "mm:compare:luck:-",
        "mm:pair:level:main:1.2",
    ):
        click = await _press(server, 1, other)
        assert texts.GRAPH_TITLE not in labels(click.result), other


async def test_alone_there_is_no_graph(server):
    server.fill(1)
    click = await _press(server, 1, "mm:compare:level:main")
    assert labels(click.result) == [texts.INVITE_BUTTON]
    gone = await _press(server, 1, "mm:graph:main:30:0")
    assert gone.steps == ["defer", "followup"] and gone.result["ephemeral"]


@pytest.mark.parametrize(
    "values",
    [
        *([], ["main"], ["main", "30"], ["main", "14", "0"], ["mars", "30", "0"]),
        *(["main", "30", "-1"], ["main", "030", "0"], ["main", "30", "0", "1"]),
        *(["main", "30", "news"], ["main", "30", "0", "news", "news"]),
    ],
)
async def test_unknown_values_are_buttons_that_are_gone(server, values):
    assert ids.read_graph(values) is None
    server.fill(3)
    click = await _press(server, 1, ":".join(["mm:graph", *values]))
    assert click.steps == ["defer", "followup"]
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"


# ── 화면 ────────────────────────────────────────────────────────────────────


async def test_opens_in_the_same_message_with_thirty_days(server, drawn):
    server.fill(3)
    _remember(server)
    click = await _press(server, 2, "mm:graph:main:30:0")
    assert click.steps == ["defer", "edit"]
    [shown] = drawn
    assert (shown.period, shown.challengers, shown.stale) == (30, False, False)
    assert [e.name for e in shown.entries] == ["별명1", "별명2", "별명3"]
    assert [e.character for e in shown.entries] == ["캐릭1", "캐릭2", "캐릭3"]
    assert [e.mine for e in shown.entries] == [False, True, False]
    assert [(e.level, e.percent) for e in shown.entries][0] == (289, 65)
    today = datetime.now(KST).date()
    assert shown.entries[0].points[-1] == (today, 289.65)  # 레벨 카드와 같은 지금 값
    assert None not in [v for _, v in shown.entries[0].points]
    assert _rows(click) == [["7일", "30일", BACK], []]
    assert _blue(click) == ["30일"]
    assert custom_ids(click.result) == {
        "7일": "mm:graph:main:7:0",
        "30일": "mm:graph:main:30:0",
        BACK: "mm:compare:level:main",
    }
    picture = _picture(click)
    assert picture.format == "GIF" and "loop" not in picture.info
    assert server.counted["graph_view"] == 1


async def test_seven_days(server, drawn):
    server.fill(2)
    _remember(server)
    click = await _press(server, 1, "mm:graph:main:7:0")
    assert _blue(click) == ["7일"]
    assert drawn[0].period == 7 and len(drawn[0].entries[0].points) == 8


async def test_a_still_picture_without_motion(server):
    server.fill(2)
    _remember(server)
    server.deps.config.card_motion = False
    click = await _press(server, 1, "mm:graph:main:30:0")
    assert _picture(click).format == "PNG"


async def test_the_past_comes_only_from_the_records(server, drawn):
    """화면을 열 때 지난 기록을 채우려고 넥슨을 부르지 않는다."""
    server.fill(20)
    await _press(server, 1, "mm:compare:level:main")
    before = server.nexon.total
    click = await _press(server, 1, "mm:graph:main:30:0")
    assert server.nexon.total == before
    [shown] = drawn
    assert shown.collecting and shown.lines == [[]] * 10
    assert _picture(click).format == "PNG"


async def test_a_new_friend_and_a_missing_week(server, drawn):
    server.fill(3)
    _remember(server)
    today = datetime.now(KST).date()
    new, away = server.records[2, "o2"], server.records[3, "o3"]
    server.records[2, "o2"] = {d: v for d, v in new.items() if (today - d).days <= 2}
    server.records[3, "o3"] = {
        d: v for d, v in away.items() if not 5 <= (today - d).days <= 20
    }
    click = await _press(server, 2, "mm:graph:main:30:0")
    first, second, third = drawn[0].lines
    assert 2 <= len(second) < len(third) < len(first)
    assert first[0][0] == third[0][0] < second[0][0]  # 새 친구는 오른쪽에서 시작한다
    assert [e.climbed for e in drawn[0].entries] == [0, 0, 0]
    assert _picture(click).format == "GIF"


async def test_climbs_count_everyone_not_only_the_page(server, drawn):
    server.fill(12)
    _remember(server, gain=0)
    past = server.records[11, "o11"]
    server.records[11, "o11"] = dict.fromkeys(past, 200.0)
    server.records[12, "o12"] = dict.fromkeys(past, 201.0)
    await _press(server, 11, "mm:graph:main:30:0")
    assert [(e.rank, e.climbed) for e in drawn[0].entries] == [(11, 1), (12, 0)]


# ── 쪽과 월드 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("count", "me", "turns", "ranks"),
    [
        (10, 10, [], range(1, 11)),
        (11, 1, [NEXT], range(1, 11)),
        (11, 11, [PREVIOUS], range(11, 12)),
        (23, 14, [PREVIOUS, NEXT], range(11, 21)),
    ],
)
async def test_opens_on_my_page(server, drawn, count, me, turns, ranks):
    server.fill(count)
    click = await _press(server, me, "mm:graph:main:30:0")
    assert [e.rank for e in drawn[0].entries] == [*ranks]
    assert [e.rank for e in drawn[0].entries if e.mine] == [me]
    assert _rows(click) == [["7일", "30일", BACK], turns]


async def test_the_period_keeps_the_page_and_the_page_keeps_the_period(server, drawn):
    server.fill(23)
    mine = custom_ids((await _press(server, 14, "mm:graph:main:7:0")).result)
    assert (mine[PREVIOUS], mine[NEXT]) == ("mm:graph:main:7:1", "mm:graph:main:7:3")
    third = custom_ids((await _press(server, 14, mine[NEXT])).result)
    assert (third["7일"], third["30일"]) == ("mm:graph:main:7:3", "mm:graph:main:30:3")
    await _press(server, 14, "mm:graph:main:30:99")
    assert [e.rank for e in drawn[-1].entries] == [21, 22, 23]


async def test_someone_else_gets_their_own_page_alone(server, drawn):
    """내가 연 그래프의 기간을 남이 눌러도 그 사람의 쪽이다."""
    server.fill(20)
    mine = custom_ids((await _press(server, 2, "mm:graph:main:30:0")).result)
    click = await _press(server, 17, mine["7일"], opened_by=2)
    assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"]
    assert [e.rank for e in drawn[-1].entries if e.mine] == [17]


async def test_the_weekly_post_opens_for_me_alone(server, drawn):
    """본 적 없는 카드로 돌아가지 않는다. 기간과 쪽과 월드를 바꿔도 `비교하기` 다(#354)."""
    server.fill(12)
    for uid in (1, 2):
        server.join(uid, 1, 270.0, CHAL)
    first = "mm:graph:main:30:0:news"
    click = await _press(server, 12, first, opened_by=None)
    assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"]
    assert [e.rank for e in drawn[0].entries] == [11, 12]
    assert _rows(click) == [["7일", "30일", "비교하기"], [PREVIOUS, "챌린저스"]]
    to = custom_ids(click.result)
    assert to.pop("비교하기") == "mm:compare:level:main"
    for custom_id in to.values():
        assert custom_id.endswith(":news")
        again = await _press(server, 12, custom_id)
        assert "비교하기" in labels(again.result) and BACK not in labels(again.result)


async def test_worlds(server, drawn):
    server.fill(3)
    server.join(1, 1, 270.5, CHAL)
    assert "챌린저스" not in labels(
        (await _press(server, 1, "mm:graph:main:30:0")).result
    )
    server.join(2, 1, 271.5, CHAL)
    main = await _press(server, 3, "mm:graph:main:7:0")
    assert _rows(main) == [["7일", "30일", BACK], ["챌린저스"]]
    chal = await _press(server, 3, custom_ids(main.result)["챌린저스"])
    shown = drawn[-1]
    assert shown.challengers and shown.period == 7
    assert [e.name for e in shown.entries] == ["별명2", "별명1"]
    assert not any(e.mine for e in shown.entries)  # 내 캐릭터가 없는 월드
    assert custom_ids(chal.result)["본서버"] == "mm:graph:main:7:0"
    assert custom_ids(chal.result)[BACK] == "mm:compare:level:chal"


@pytest.mark.parametrize("count", [2, 10, 11, 25])
async def test_ids_never_repeat_in_one_message(server, count):
    server.fill(count)
    for uid in (1, 2):
        server.join(uid, 1, 270.0, CHAL)
    server.nexon.fail["o2"] = "OPENAPI00001"  # `다시 시도` 까지 나온다
    for page in range(4):
        click = await _press(server, 1, f"mm:graph:main:30:{page}")
        found = [b.custom_id for b in click.result["view"].children]
        assert len(found) == len({*found}) and texts.RETRY in labels(click.result, 1)
        assert max(map(len, _rows(click))) <= 5


# ── 예외 ────────────────────────────────────────────────────────────────────


async def test_an_outage_draws_the_last_values(server, drawn):
    server.fill(2)
    _remember(server)
    await _press(server, 1, "mm:graph:main:30:0")
    for key, got in data._values.items():
        data._values[key] = got._replace(at=got.at - timedelta(hours=3))
    server.nexon.fail = {"o1": "OPENAPI00011", "o2": "OPENAPI00011"}
    click = await _press(server, 1, "mm:graph:main:30:0")
    assert drawn[-1].stale
    assert texts.COMPARE_MAINTENANCE in click.result["embed"].description
    assert custom_ids(click.result)[texts.RETRY] == "mm:retry:graph:main:30:0"


async def test_an_outage_without_a_last_value_changes_nothing(server):
    server.fill(2)
    server.nexon.fail = {"o1": "OPENAPI00001", "o2": "OPENAPI00001"}
    click = await _press(server, 1, "mm:graph:main:7:0")
    assert click.steps == ["defer", "followup"] and not files(click.result)
    assert labels(click.result) == [texts.RETRY]
    server.nexon.fail = {}
    data._failed.clear()
    again = custom_ids(click.result)[texts.RETRY]
    assert labels((await _press(server, 1, again)).result, 0) == ["7일", "30일", BACK]


async def test_before_joining_nobody_is_shown(server, drawn):
    server.fill(3)
    server.members[50] = "별명50"
    click = await _press(server, 50, "mm:graph:main:30:0", opened_by=1)
    assert labels(click.result) == ["시작하기"] and drawn == []


async def test_dates_are_those_the_daily_job_fills(server, monkeypatch):
    asked = []
    history = exp.history_of

    async def spy(session_factory, whose, dates):
        asked.append((whose, dates))
        return await history(session_factory, whose, dates)

    monkeypatch.setattr(exp, "history_of", spy)
    server.fill(2)
    await _press(server, 1, "mm:graph:main:30:0")
    yesterday = datetime.now(KST).date() - timedelta(days=1)
    assert asked == [([(1, "o1"), (2, "o2")], exp.sample_dates(yesterday, 30))]
