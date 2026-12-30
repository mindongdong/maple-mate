"""`전체 순위` 화면 (#115) — 첫 쪽은 시상대와 작은 칸, 둘째 쪽부터 목록이다."""

from __future__ import annotations

import time

import pytest

from maple_mate.bot import texts
from maple_mate.bot.canvas import ACCENT, TEXT
from maple_mate.compare import commands, ids, rank
from maple_mate.compare.fields import power
from maple_mate.registration.realm import Realm

from .card_helpers import texts as drawn_texts
from .compare_helpers import Click, custom_ids, files, labels

CHAL = Realm.CHALLENGERS


async def _press(server, user_id: int, custom_id: str | None, **kwargs) -> Click:
    click = Click(server, user_id, custom_id, **({"opened_by": user_id} | kwargs))
    if custom_id:
        await commands.handle_component(click)
    else:
        await commands.handle_compare(server.deps, click)
    return click


@pytest.fixture
def cards(monkeypatch):
    """그린 카드. 시상대는 (단상들, 칸들, 나머지), 목록은 (제목, 인원, 칸들)."""
    seen = []

    def podium(stands, *, cells=(), **rest):
        seen.append((stands, cells, rest))
        return b"GIF"

    def page(title, count, cells, **marks):
        seen.append((title, count, cells))
        return b"PNG"

    monkeypatch.setattr(power, "render_podium", podium)
    monkeypatch.setattr(rank, "render_rank_page", page)
    return seen


def _names(people) -> list[str]:
    return [person.name for person in people]


# ── 버튼 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("field", ["power", "level"])
async def test_the_button_comes_with_the_tenth_person(server, field):
    server.fill(9)
    nine = await _press(server, 5, f"mm:compare:{field}:main")
    assert texts.COMPARE_RANK not in labels(nine.result)
    server.join(10, 1, 270.0)
    server.join(5, 1, 270.0, CHAL)
    ten = await _press(server, 5, f"mm:compare:{field}:main", at=60)
    graph = [texts.GRAPH_TITLE] if field == "level" else []
    assert labels(ten.result, 1) == [*graph, texts.COMPARE_RANK, "챌린저스"]
    assert custom_ids(ten.result)[texts.COMPARE_RANK] == f"mm:rank:{field}:main:0"


@pytest.mark.parametrize("me", [1, 5, 9])
async def test_everyone_is_on_the_card_until_the_button_comes(server, cards, me):
    """9명까지는 카드에 모두가 있고, 10명부터는 `전체 순위` 에 모두가 있다(#277)."""
    server.fill(9)
    nine = await _press(server, me, None)
    assert texts.COMPARE_RANK not in labels(nine.result)
    server.join(10, 1)
    ten = await _press(server, me, None, at=60)
    assert texts.COMPARE_RANK in labels(ten.result)
    (_, everyone, _), (_, row, _) = cards
    assert [cell.rank for cell in everyone] == [*range(4, 10)]
    assert [c.rank for c in row] == {1: [], 5: [4, 5, 6], 9: [8, 9, 10]}[me]


async def test_worlds_count_on_their_own(server):
    server.fill(10)
    for uid in (1, 2, 3):
        server.join(uid, uid, 280.0 + uid, CHAL)
    click = await _press(server, 1, "mm:compare:power:chal")
    assert texts.COMPARE_RANK not in labels(click.result)


# ── 쪽 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("index", "page"), [(0, 1), (9, 1), (10, 2), (19, 2), (20, 3), (22, 3), (None, 1)]
)
def test_page_zero_is_where_i_am(index, page):
    assert rank.page_of(23, index, 0) == page


@pytest.mark.parametrize(("asked", "page"), [(1, 1), (3, 3), (4, 3), (99, 3)])
def test_a_page_past_the_end_is_the_last(asked, page):
    assert rank.page_of(23, 0, asked) == page


def test_rank_id_round_trip():
    assert ids.rank_id("power", Realm.MAIN, 0) == "mm:rank:power:main:0"
    assert ids.read_rank(["level", "chal", "12"]) == ("level", CHAL, 12)
    assert ids.read_rank(["luck", "-", "1"]) == ("luck", None, 1)


@pytest.mark.parametrize(
    "values",
    [
        [],
        ["power", "main"],
        ["power", "main", ""],
        ["power", "main", "-1"],
        ["power", "main", "둘"],
        ["power", "main", "²"],
        ["power", "main", "1" * 80],
        ["power", "main", "1", "2"],
        ["union", "main", "1"],
        ["power", "mars", "1"],
    ],
)
async def test_unknown_pages_are_buttons_that_are_gone(server, values):
    assert ids.read_rank(values) is None
    server.fill(10)
    click = await _press(server, 2, ":".join(["mm:rank", *values]))
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"


@pytest.mark.parametrize("custom_id", ["mm:rank:power:main:0", "mm:rank:luck:-:0"])
async def test_without_a_ranking_the_default_opens(server, custom_id):
    """인원이 10명 아래로 줄었다."""
    server.fill(9)
    click = await _press(server, 2, custom_id)
    assert click.steps == ["defer", "followup"]
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"


async def test_opens_where_i_am(server, cards):
    server.fill(20)
    click = await _press(server, 14, "mm:rank:power:main:0")
    assert click.steps == ["defer", "edit"]
    [(title, count, cells)] = cards
    assert (title, count) == ("전투력 전체 순위", 20)
    assert _names(cells) == [f"캐릭{i}" for i in range(11, 21)]
    assert [cell.rank for cell in cells if cell.mine] == [14]
    assert not any(cell.accent for cell in cells)
    assert custom_ids(click.result) == {
        texts.COMPARE_RANK_PREVIOUS: "mm:rank:power:main:1",
        texts.COMPARE_RANK_BACK: "mm:compare:power:main",
    }


async def test_page_buttons(server, cards):
    server.fill(23)
    first = await _press(server, 23, "mm:rank:level:main:1")
    assert custom_ids(first.result) == {
        texts.COMPARE_RANK_NEXT: "mm:rank:level:main:2",
        texts.COMPARE_RANK_BACK: "mm:compare:level:main",
    }
    second = await _press(server, 23, "mm:rank:level:main:2")
    assert labels(second.result) == [
        texts.COMPARE_RANK_PREVIOUS,
        texts.COMPARE_RANK_NEXT,
        texts.COMPARE_RANK_BACK,
    ]
    last = await _press(server, 1, "mm:rank:level:main:99")
    assert labels(last.result) == [texts.COMPARE_RANK_PREVIOUS, texts.COMPARE_RANK_BACK]
    title, count, cells = cards[-1]
    assert (title, count, len(cells)) == ("레벨 전체 순위", 23, 3)


async def test_one_page_only_goes_back(server, cards):
    server.fill(10)
    server.members[99] = "참여하지 않은 친구"  # `친구 초대하기` 는 없다
    click = await _press(server, 4, "mm:rank:power:main:0")
    assert labels(click.result) == [texts.COMPARE_RANK_BACK]


async def test_someone_else_sees_their_own_page_alone(server, cards):
    server.fill(20)
    click = await _press(server, 17, "mm:rank:power:main:0", opened_by=2)
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    assert [cell.rank for cell in cards[0][2] if cell.mine] == [17]


async def test_without_a_character_there_the_first_page_opens(server, cards):
    for uid in range(1, 13):
        server.join(uid, uid, 280.0 + uid, CHAL)
    server.join(50, 1)
    await _press(server, 50, "mm:rank:power:chal:0")
    [(stands, cells, _)] = cards
    assert not any(one.mine for one in (*stands, *cells))


# ── 첫 쪽 ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("me", [2, 6])
async def test_first_page_is_a_podium_and_cells(server, cards, me):
    server.fill(11)
    await _press(server, me, "mm:rank:power:main:0")
    [(stands, cells, rest)] = cards
    assert (rest["title"], rest["count"]) == ("전투력 전체 순위", 11)
    assert _names(stands) == ["캐릭2", "캐릭1", "캐릭3"]
    assert _names(cells) == [f"캐릭{i}" for i in range(4, 11)]
    assert [one.rank for one in (*stands, *cells) if one.accent] == [1]
    assert [one.rank for one in (*stands, *cells) if one.mine] == [me]
    subs = ["1위와 1억 차", "", "1위와 2억 차"]
    assert [stand.sub for stand in stands] == subs
    assert (stands[1].value, cells[0].value) == ("11억", "8억")
    assert (stands[1].owner, len(stands[1].frames)) == ("별명1", 4)


async def test_level_first_page(server, cards):
    server.fill(10)
    await _press(server, 1, "mm:rank:level:main:0")
    [(stands, cells, _)] = cards
    assert stands[1].value == "Lv.289 65%"
    assert cells[0].value == "Lv.288 60%"
    subs = ["1위와 0.4레벨 차", "", "1위와 0.7레벨 차"]
    assert [stand.sub for stand in stands] == subs


async def test_level_tie(server, cards):
    server.fill(10)
    server.nexon.level["o3"] = server.nexon.level["o2"]
    await _press(server, 1, "mm:rank:level:main:0")
    [(stands, _, _)] = cards
    assert [(s.rank, s.tied) for s in stands] == [(2, True), (1, False), (2, True)]


async def test_ties_that_do_not_fit_go_to_the_cells(server, cards):
    server.fill(10)
    server.nexon.power["o4"] = server.nexon.power["o5"] = server.nexon.power["o3"]
    await _press(server, 5, "mm:rank:power:main:0")
    [(stands, cells, _)] = cards
    assert _names(stands) == ["캐릭2", "캐릭1", "캐릭3"]
    assert [(c.name, c.rank, c.tied, c.mine) for c in cells[:3]] == [
        ("캐릭4", 3, True, False),
        ("캐릭5", 3, True, True),
        ("캐릭6", 6, False, False),
    ]


@pytest.mark.parametrize("count", [1, 2])
async def test_few_values_stand_alone(server, cards, count):
    server.fill(10)
    for uid in range(count + 1, 11):
        server.nexon.fail[f"o{uid}"] = "OPENAPI00009"
    click = await _press(server, count, "mm:rank:power:main:0")
    [(stands, cells, _)] = cards
    assert (_names(stands), cells) == (["캐릭2", "캐릭1"][-count:], [])
    assert not any(stand.sub for stand in stands)
    assert "갱신되기 전" in click.result["embed"].description
    assert labels(click.result) == [texts.COMPARE_RANK_BACK]


async def test_drawn_colors(server, monkeypatch):
    """주황은 1위만, 나는 회색 표시."""
    server.fill(10)
    seen = drawn_texts(monkeypatch)
    click = await _press(server, 6, "mm:rank:power:main:0")
    colors = {value: color for value, *_, color in seen}
    assert files(click.result)[0].filename == "compare.gif"
    assert colors["1위"] == ACCENT and colors["2위"] == colors["4"] == TEXT
    assert "나" in colors and " (나)" not in colors
    assert {"별명4", "별명10", "전투력 전체 순위", "10명"} <= {*colors}


async def test_the_list_has_nicknames(server, monkeypatch):
    server.fill(12)
    seen = drawn_texts(monkeypatch)
    await _press(server, 11, "mm:rank:power:main:0")
    assert {"별명11", "캐릭11", "별명12", "캐릭12"} <= {value for value, *_ in seen}


# ── 나오면 안 되는 사람 ─────────────────────────────────────────────────────


async def test_people_who_left_are_on_no_page(server, cards):
    server.fill(22)
    del server.members[4], server.members[15]
    for page in (1, 2):
        await _press(server, 1, f"mm:rank:power:main:{page}")
    (stands, small, _), (_, count, cells) = cards
    shown = _names([*stands, *small, *cells])
    assert count == len(shown) == 20
    assert not {"캐릭4", "캐릭15"} & set(shown)


async def test_only_participants_may_look(server, cards):
    server.fill(20)
    click = await _press(server, 99, "mm:rank:power:main:0", opened_by=1)
    assert click.result["embed"].description == texts.COMPARE_NO_KEY
    assert cards == [] and server.nexon.total == 0


# ── 성능 예산 (`PRODUCT.md`) ────────────────────────────────────────────────


@pytest.mark.parametrize("count", [20, 50])
async def test_only_that_page_is_fetched(server, cards, count):
    server.fill(count)
    await _press(server, 1, "mm:compare:power:main")
    called = server.nexon.total
    for page, pictures in ((1, 3 * 4 + 7), (2, 10)):
        server.nexon.pictures = 0
        await _press(server, 1, f"mm:rank:power:main:{page}")
        assert server.nexon.pictures == pictures
    assert server.nexon.total == called


@pytest.mark.slow
@pytest.mark.parametrize(
    ("name", "limit"),
    [("전체 순위, 레벨 첫 쪽", 1.0), ("전체 순위, 10명", 0.5)],
)
def test_drawing_within_the_budget(name, limit):
    from scripts.card_gallery import SAMPLES

    def took() -> float:
        started = time.perf_counter()
        SAMPLES[name]()
        return time.perf_counter() - started

    assert min(took() for _ in range(3)) < limit
