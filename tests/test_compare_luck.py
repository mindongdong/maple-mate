"""강화 운 분야 (#117) — 최근 1년 스타포스 운의 시상대."""

from __future__ import annotations

import io
import re
import time
from copy import copy
from dataclasses import replace
from datetime import timedelta

import pytest
from PIL import Image

from maple_mate.bot import texts
from maple_mate.bot.canvas import ACCENT
from maple_mate.compare import commands, data, people, rank
from maple_mate.compare.fields import luck, power
from maple_mate.history.luck import Summary
from maple_mate.registration.realm import Realm

from .card_helpers import texts as drawn_texts
from .card_helpers import tinted
from .compare_helpers import (
    GUILD_ID,
    LUCKY,
    Click,
    attempt,
    custom_ids,
    files,
    labels,
    personal_key,
)

CHAL = Realm.CHALLENGERS
LUCK = "mm:compare:luck:-"


async def _press(server, user_id: int, custom_id: str = LUCK, **kwargs) -> Click:
    click = Click(server, user_id, custom_id, **({"opened_by": user_id} | kwargs))
    await commands.handle_component(click)
    return click


@pytest.fixture
def lucky(monkeypatch) -> dict[int, tuple[int, int] | None | Exception]:
    """유저 → (`상위 N%` 의 N, 강화 횟수). 절반이 성공이다. 없으면 기록이 없는 사람이다."""
    found = {}

    async def summarize(deps, target, now):
        got = found.get(target.discord_user_id)
        if isinstance(got, Exception):
            raise got
        return got and Summary(*got, got[1] // 2)

    monkeypatch.setattr(data, "summarize", summarize)
    return found


@pytest.fixture
def cards(monkeypatch):
    """그린 시상대의 (단상들, 칸들, 나머지)와 목록의 (제목, 인원, 칸들, 표시)."""
    seen = []

    def podium(stands, *, cells=(), **rest):
        seen.append((stands, cells, rest))
        return b"GIF"

    def page(title, count, cells, **marks):
        seen.append((title, count, cells, marks))
        return b"PNG"

    monkeypatch.setattr(power, "render_podium", podium)
    monkeypatch.setattr(rank, "render_rank_page", page)
    return seen


# ── 카드 ────────────────────────────────────────────────────────────────────


async def test_three_on_the_podium(server, lucky, cards):
    server.fill(4)
    lucky |= {1: (34, 42), 2: (8, 35), 3: (21, 1204)}
    click = await _press(server, 1)
    assert click.steps == ["defer", "edit"]
    [(stands, cells, rest)] = cards
    assert [(s.name, s.rank, s.value) for s in stands] == [
        ("캐릭3", 2, "상위 21%"),
        ("캐릭2", 1, "상위 8%"),
        ("캐릭1", 3, "상위 34%"),
    ]
    assert [s.owner for s in stands] == ["별명3", "별명2", "별명1"]
    # 차이 대신 시도와 성공을 적는다. 순위는 쓴 메소로 매긴 그대로다
    assert [s.sub for s in stands] == [
        "1,204번 중 602번 성공",
        "35번 중 17번 성공",
        "42번 중 21번 성공",
    ]
    assert all(len(s.frames) == 4 for s in stands)
    assert (cells, rest["gap"]) == ([], "")
    assert (rest["title"], rest["note"]) == ("강화 운", "최근 1년 · 재미로 봐요")


async def test_seven_people_are_all_on_the_card(server, lucky, cards):
    """두 월드를 합친 참여 인원이 9명까지면 4위부터 모두가 칸으로 나온다(#277)."""
    server.fill(6)
    server.join(7, 1, world=CHAL)
    lucky |= {uid: (uid * 10, uid + 34) for uid in range(1, 8)}
    click = await _press(server, 5)
    [(_, cells, _)] = cards
    assert [(c.rank, c.name, c.owner, c.value, c.sub) for c in cells] == [
        (4, "캐릭4", "별명4", "상위 40%", "38번 중 19번"),
        (5, "캐릭5", "별명5", "상위 50%", "39번 중 19번"),
        (6, "캐릭6", "별명6", "상위 60%", "40번 중 20번"),
        (7, "캐릭7", "별명7", "상위 70%", "41번 중 20번"),
    ]
    assert all(c.image for c in cells)
    # 아이템은 시상대의 셋과 나를 비교한다.
    assert custom_ids(click.result)["아이템"] == "mm:item:open:luck:-:5:weapon"


async def test_same_percent_shares_the_rank(server, lucky, cards):
    server.fill(4)
    lucky |= {1: (0, 35), 2: (0, 39), 3: (99, 35), 4: (100, 999)}
    await _press(server, 4)
    [(stands, [cell], _)] = cards
    assert [(s.value, s.rank) for s in stands] == [
        ("상위 1% 미만", 1),
        ("상위 1% 미만", 1),
        ("상위 99%", 3),
    ]
    assert (cell.value, cell.sub, cell.rank) == ("상위 99% 초과", "999번 중 499번", 4)


async def test_drawn_words(server, lucky, monkeypatch):
    """재미용임이 카드에 있고 금액은 없다."""
    server.fill(3)
    lucky |= {1: (8, 35), 2: (21, 30), 3: (91, 128)}
    seen = drawn_texts(monkeypatch)
    await _press(server, 3)
    words = {value for value, *_ in seen}
    assert {"상위 91%", "별명3", "강화 운", "최근 1년 · 재미로 봐요"} <= words
    assert {
        "35번 중 17번 성공",
        "30번 중 15번 성공",
        "128번 중 64번 성공",
    } <= words
    assert not [word for word in words if "잠재" in word or "1위와" in word]
    assert not [word for word in words if "억" in word or "메소" in word]
    assert not any(tinted(color, ACCENT) for *_, color in seen)  # 1위는 금색 단상이다


async def test_one_with_a_record_stands_alone(server, lucky, monkeypatch):
    server.fill(3)
    lucky[2] = (34, 42)
    seen = drawn_texts(monkeypatch)
    click = await _press(server, 2)
    assert click.steps == ["defer", "edit"]
    words = {value for value, *_ in seen}
    assert words == {
        "별명2",
        "강화 운",
        "상위 34%",
        "42번 중 21번 성공 · 캐릭2",
        "최근 1년 · 재미로 봐요",
    }
    assert not any(tinted(color, ACCENT) for *_, color in seen)
    assert (
        click.result["embed"].description
        == "별명1 님 외 1명은 이 기간에 강화 기록이 없어요"
    )


# ── 월드와 버튼 ─────────────────────────────────────────────────────────────


async def test_worlds_are_counted_together(server, lucky, cards):
    server.fill(2)
    server.join(2, 1, world=CHAL)
    server.join(3, 1, world=CHAL)
    lucky |= {1: (30, 35), 2: (20, 35), 3: (10, 35)}
    for user_id in (1, 3):  # 어느 월드에서 눌러도 같다
        click = await _press(server, user_id, at=user_id * 60)
        assert labels(click.result) == ["전투력", "레벨", "강화 운", "아이템"]
    for stands, _, rest in cards:
        assert {s.name: s.value for s in stands} == {
            "캐릭1": "상위 30%",
            "캐릭2": "상위 20%",
            "캐릭3": "상위 10%",
        }
        assert rest["note"] == texts.LUCK_NOTE and not rest["challengers"]
    # 두 월드에 다 있으면 본서버 대표다.
    assert ("level", "o2") in data._values and ("level", "o2c") not in data._values


async def test_alone_in_my_world_but_not_in_luck(server, lucky, cards):
    server.join(1, 1)
    server.join(2, 1, world=CHAL)
    server.join(3, 1, world=CHAL)
    lucky |= {1: (30, 35), 2: (20, 35)}
    await _press(server, 1)
    [(stands, _, _)] = cards
    assert [s.name for s in stands] == ["캐릭1", "캐릭2"]


# ── 두 사람 카드 ────────────────────────────────────────────────────────────


async def test_pair_keeps_the_rank_of_the_server(server, lucky, cards):
    server.fill(4)
    lucky |= {1: (8, 35), 2: (21, 35), 3: (34, 36), 4: (50, 37)}
    click = await _press(server, 4, "mm:pair:luck:-:4.3")
    [(stands, cells, rest)] = cards
    assert [(s.name, s.rank, s.owner) for s in stands] == [
        ("캐릭4", 4, "별명4"),
        ("캐릭3", 3, "별명3"),
    ]
    assert [s.sub for s in stands] == ["37번 중 18번 성공", "36번 중 18번 성공"]
    assert (cells, rest["gap"]) == ([], "16%p")
    assert custom_ids(click.result) == {
        "전투력": "mm:pair:power:main:4.3",
        "레벨": "mm:pair:level:main:4.3",
        "강화 운": "mm:pair:luck:-:4.3",
        "아이템": "mm:item:pair:luck:-:4.3:weapon",
    }


async def test_a_tie_is_written_between_two(server, lucky, cards):
    server.fill(3)
    lucky |= {1: (8, 35), 2: (21, 35), 3: (21, 39)}
    await _press(server, 3, "mm:pair:luck:-:3.2")
    [(_, _, rest)] = cards
    assert rest["gap"] == "동률"


async def test_pair_without_records(server, lucky, cards):
    """둘 다 기록이 없으면 다른 친구에게 기록이 있어도 카드가 없다."""
    server.fill(3)
    lucky[1] = (8, 35)
    click = await _press(server, 3, "mm:pair:luck:-:3.2")
    assert cards == [] and click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert click.result["embed"].description == texts.LUCK_NOBODY
    assert custom_ids(click.result)["전투력"] == "mm:pair:power:main:3.2"


# ── 전체 순위 ───────────────────────────────────────────────────────────────


async def test_ranking(server, lucky, cards):
    server.fill(8)
    for uid in range(9, 13):
        server.join(uid, 1, world=CHAL)
    lucky |= {uid: (uid * 5, uid + 34) for uid in range(1, 12)}
    card = await _press(server, 11)
    assert custom_ids(card.result)[texts.COMPARE_RANK] == "mm:rank:luck:-:0"
    assert labels(card.result, 1) == [texts.COMPARE_RANK]
    cards.clear()

    second = await _press(server, 11, "mm:rank:luck:-:0")
    [(title, count, [cell], marks)] = cards
    assert (title, count) == ("강화 운 전체 순위", 11)
    assert marks == {"challengers": False, "note": texts.LUCK_NOTE, "stale": False}
    assert cell.name == "캐릭11"
    assert (cell.value, cell.sub) == ("상위 55%", "45번 중 22번 성공")
    assert cell.image
    assert "별명12 님은 이 기간에" in second.result["embed"].description
    assert custom_ids(second.result) == {
        texts.COMPARE_RANK_PREVIOUS: "mm:rank:luck:-:1",
        texts.BACK: LUCK,
    }
    cards.clear()

    first = await _press(server, 11, "mm:rank:luck:-:1")
    [(stands, cells, rest)] = cards
    assert [(s.name, s.owner, s.value) for s in stands] == [
        ("캐릭2", "별명2", "상위 10%"),
        ("캐릭1", "별명1", "상위 5%"),
        ("캐릭3", "별명3", "상위 15%"),
    ]
    assert [s.sub for s in stands] == [
        "36번 중 18번 성공",
        "35번 중 17번 성공",
        "37번 중 18번 성공",
    ]
    assert [c.rank for c in cells] == [*range(4, 11)]
    assert (cells[0].value, cells[0].sub) == ("상위 20%", "38번 중 19번")
    assert (rest["title"], rest["note"]) == ("강화 운 전체 순위", texts.LUCK_NOTE)
    assert custom_ids(first.result)[texts.COMPARE_RANK_NEXT] == "mm:rank:luck:-:2"


async def test_ranking_without_any_record(server, lucky, cards):
    server.fill(10)
    empty = await _press(server, 1)
    assert texts.COMPARE_RANK not in labels(empty.result)
    click = await _press(server, 1, "mm:rank:luck:-:1")  # 전에 나온 버튼
    assert cards == [] and click.steps == ["defer", "followup"]
    assert click.result["embed"].description == texts.LUCK_NOBODY
    assert custom_ids(click.result) == {
        "전투력": "mm:compare:power:main",
        "레벨": "mm:compare:level:main",
        "강화 운": LUCK,
        "아이템": "mm:item:open:luck:-:1:weapon",
        texts.RETRY: "mm:retry:rank:luck:-:1",
    }


# ── 기록이 없거나 받지 못할 때 ──────────────────────────────────────────────


async def test_i_have_no_record(server, lucky, cards):
    """나에게는 이유만 알리고, 기록이 있는 친구가 부르면 시상대가 나온다(#119)."""
    server.fill(6)
    lucky |= {4: (10, 35), 5: (20, 35), 6: RuntimeError("x")}
    click = await _press(server, 1)
    assert click.steps == ["defer", "followup"] and cards == []
    assert click.result["ephemeral"] is True
    assert (
        click.result["embed"].description == "별명1 님은 이 기간에 강화 기록이 없어요"
    )
    click = await _press(server, 4)
    assert click.steps == ["defer", "edit"] and len(cards) == 1
    assert click.result["embed"].description.split("\n") == [
        "별명1 님 외 2명은 이 기간에 강화 기록이 없어요",
        "별명6 님 기록은 지금 불러올 수 없어요",
    ]


async def test_nobody_has_a_record(server, lucky, cards):
    server.fill(3)
    click = await _press(server, 2)
    # 채널의 카드는 그대로 두고 본인에게만 알린다.
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True and files(click.result) == []
    assert click.result["embed"].description == "최근 1년 동안 강화 기록이 없어요"
    assert custom_ids(click.result) == {
        "전투력": "mm:compare:power:main",
        "레벨": "mm:compare:level:main",
        "강화 운": LUCK,
        "아이템": "mm:item:open:luck:-:2:weapon",
        texts.RETRY: "mm:retry:compare:luck:-",
    }


async def test_some_failed_and_the_rest_have_no_record(server, lucky, cards):
    """받지 못한 사람이 있으면 아무도 기록이 없다고 하지 않는다."""
    server.fill(3)
    lucky[3] = RuntimeError("x")
    click = await _press(server, 1)
    assert click.result["ephemeral"] is True
    assert click.result["embed"].description.split("\n") == [
        "별명1 님 외 1명은 이 기간에 강화 기록이 없어요",
        "별명3 님 기록은 지금 불러올 수 없어요",
    ]


LOADING = "지난 1년의 강화 기록을 받는 중이에요. 다 받으면 순위가 나와요"


async def test_everyone_is_still_being_filled(server, cards):
    """배포한 직후다. 화면은 넥슨을 부르지 않고, 이름을 늘어놓지 않는다."""
    server.deps.config.luck_backfill = False
    server.fill(3)
    server.unfilled = {1, 2, 3}
    click = await _press(server, 2)
    assert cards == [] and click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True and files(click.result) == []
    assert click.result["embed"].description == LOADING
    assert labels(click.result) == [
        "전투력",
        "레벨",
        "강화 운",
        "아이템",
        texts.RETRY,
    ]
    assert server.nexon.history == []
    pair = await _press(server, 2, "mm:pair:luck:-:2.3", at=60)
    assert (
        pair.result["embed"].description
        == "별명2 님 외 1명은 지난 강화를 받는 중이에요"
    )


async def test_some_are_still_being_filled(server, cards):
    """다 받은 사람만 카드에 서고, 아직인 사람은 카드 밑에 이유가 나온다. 본인에게는 이유만 나온다."""
    server.deps.config.luck_backfill = False
    server.fill(4)
    server.unfilled = {4}
    for uid in (1, 2, 3):
        server.strengthen(uid, *LUCKY)
    click = await _press(server, 1)
    [(stands, cells, _)] = cards
    assert {s.name for s in stands} == {"캐릭1", "캐릭2", "캐릭3"} and cells == []
    assert click.result["embed"].description == "별명4 님은 지난 강화를 받는 중이에요"
    click = await _press(server, 4)
    assert len(cards) == 1 and click.result["ephemeral"] is True
    assert click.result["embed"].description == "별명4 님은 지난 강화를 받는 중이에요"


@pytest.mark.parametrize(
    ("tries", "sub", "listed", "cell"),
    [
        (999, "999번 중 499번 성공", "999번 중 499번 성공", "999번 중 499번"),
        (1204, "1,204번 중 602번 성공", "999+번 중 602번 성공", "999+번 중 602번"),
        (9999, "9,999번 중 4,999번 성공", "999+번 중 999+번 성공", "999+번 중 999+번"),
        (
            10000,
            "9,999+번 중 5,000번 성공",
            "999+번 중 999+번 성공",
            "999+번 중 999+번",
        ),
    ],
)
def test_the_tries_are_written_with_commas(tries, sub, listed, cell):
    """목록과 시상대 밑의 좁은 칸은 세 자리까지 적는다."""
    value = data.Luck(50, tries, tries // 2)
    assert luck.sub(value) == sub
    assert (luck.listed(value), luck.cell(value)) == (listed, cell)


FEW = "최근 1년 동안 10성 이상 강화를 30번 이상 한 친구가 없어요"


async def test_29_tries_are_left_out_and_30_stand(server, lucky, cards):
    """빠진 사람은 순위와 칸에 들지 않고 이유가 나온다."""
    server.fill(6)
    lucky |= {1: (1, 29), 2: (20, 30), 3: (30, 36), 4: (40, 37), 5: (50, 38), 6: (2, 1)}
    click = await _press(server, 2)
    [(stands, cells, _)] = cards
    assert [(s.name, s.rank) for s in stands] == [
        ("캐릭3", 2),
        ("캐릭2", 1),
        ("캐릭4", 3),
    ]
    assert [(c.name, c.rank) for c in cells] == [("캐릭5", 4)]
    assert (
        click.result["embed"].description
        == "별명1 님 외 1명은 10성 이상 강화가 30번보다 적어 빠졌어요"
    )


async def test_i_have_too_few_tries(server, lucky, cards):
    server.fill(3)
    lucky |= {1: (8, 29), 2: (20, 35), 3: (30, 35)}
    click = await _press(server, 1)
    assert click.steps == ["defer", "followup"] and cards == []
    assert click.result["ephemeral"] is True
    assert (
        click.result["embed"].description
        == "별명1 님은 10성 이상 강화가 30번보다 적어 빠졌어요"
    )
    assert labels(click.result)[-1] == texts.RETRY


async def test_only_the_friend_has_too_few_tries(server, lucky, monkeypatch):
    server.fill(3)
    lucky |= {1: (8, 35), 2: (20, 29), 3: (30, 35)}
    seen = drawn_texts(monkeypatch)
    click = await _press(server, 1, "mm:pair:luck:-:1.2")
    words = {value for value, *_ in seen}
    assert {"별명1", "35번 중 17번 성공 · 캐릭1"} <= words and "별명2" not in words
    assert "별명2 님은 10성" in click.result["embed"].description


@pytest.mark.parametrize("found", [{1: (8, 29), 2: (20, 29)}, {1: (8, 29)}])
async def test_nobody_has_thirty_tries(server, lucky, cards, found):
    """기록이 없는 사람과 섞여 있어도 이름을 늘어놓지 않는다."""
    server.fill(2)
    lucky |= found
    click = await _press(server, 1)
    assert cards == [] and click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True and files(click.result) == []
    assert click.result["embed"].description == FEW
    assert labels(click.result)[-1] == texts.RETRY


async def test_a_pair_with_too_few_tries(server, lucky, cards):
    """다른 친구는 순위에 있을 수 있어 그런 친구가 없다고 하지 않는다."""
    server.fill(3)
    lucky |= {1: (8, 35), 2: (20, 29), 3: (30, 29)}
    click = await _press(server, 3, "mm:pair:luck:-:3.2")
    assert cards == []
    assert (
        click.result["embed"].description
        == "별명2 님 외 1명은 10성 이상 강화가 30번보다 적어 빠졌어요"
    )


async def test_people_with_few_tries_still_count_for_the_ranking(server, lucky, cards):
    """`전체 순위` 버튼은 값이 있는 사람이 아니라 참여 인원으로 센다."""
    server.fill(10)
    lucky |= {uid: (uid * 5, 30 if uid < 4 else 29) for uid in range(1, 11)}
    click = await _press(server, 1)
    assert labels(click.result, 1) == [texts.COMPARE_RANK]


async def test_everyone_failed(server, lucky, cards):
    server.fill(2)
    lucky |= dict.fromkeys((1, 2), RuntimeError("x"))
    click = await _press(server, 1)
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    assert custom_ids(click.result) == {texts.RETRY: "mm:retry:compare:luck:-"}


async def test_interval_is_thirty_seconds_and_only_for_lookups(server, lucky, cards):
    server.fill(3)
    lucky |= {1: (8, 35), 2: (9, 35), 3: RuntimeError("x")}
    for at in (0, 1, 2):  # 받아 둔 값과 방금 실패한 사람은 다시 묻지 않는다
        await _press(server, 1, at=at)
    assert len(cards) == 3
    data._failed.clear()
    click = await _press(server, 1, at=29)
    assert len(cards) == 3 and "잠시 뒤에" in click.result["embed"].description
    await _press(server, 1, at=31)
    assert len(cards) == 4


async def test_a_slow_picture_does_not_hold_the_card(server, lucky, cards, monkeypatch):
    monkeypatch.setattr(data, "PICTURE_LIMIT", 0.05)
    server.fill(2)
    lucky |= {1: (8, 35), 2: (9, 35)}
    server.nexon.latency = 0.5
    started = time.monotonic()
    await _press(server, 1)
    [(stands, _, _)] = cards
    assert [s.frames for s in stands] == [[], []]
    assert time.monotonic() - started < 0.4


# ── 누구의 기록을 읽는지 ────────────────────────────────────────────────────


async def test_the_same_character_shows_each_ones_own_luck(server, cards):
    """예전에 직접 고른 캐릭터는 소유를 확인하지 않아 두 사람의 대표가 같을 수 있다."""
    server.fill(4)
    main = server.targets[Realm.MAIN]
    main[2] = replace(main[2], ocid="o1")  # 기록이 있다
    main[3] = replace(main[3], ocid="o1")  # 기록이 없다
    failed = attempt(15, 15, result="실패(유지)")
    server.strengthen(1, *LUCKY)
    server.strengthen(3, *[failed] * 29, attempt(15, 16))
    for at in (0, 60):  # 처음과, 받아 둔 값으로 다시
        click = await _press(server, 1, at=at)
        stands, _, _ = cards[-1]
        values = {s.name: (s.rank, s.value) for s in stands}
        assert values.keys() == {"캐릭1", "캐릭3"}
        assert values["캐릭1"][0] == 1 and values["캐릭3"][0] == 2
        assert values["캐릭1"][1] != values["캐릭3"][1]
        assert (
            click.result["embed"].description
            == "별명2 님 외 1명은 이 기간에 강화 기록이 없어요"
        )
    assert sorted(server.asked) == [1, 2, 3, 4]


async def test_the_last_values_in_an_outage_are_each_ones_own(server, lucky, cards):
    """장애 때 쓰는 마지막 값도 사람으로 찾는다. 대표가 같은 사람의 값이 나오지 않는다."""
    server.fill(3)
    main = server.targets[Realm.MAIN]
    main[2] = replace(main[2], ocid="o1")
    lucky |= {1: (5, 36), 2: (20, 35), 3: (40, 37)}
    await _press(server, 1)
    for key, got in data._values.items():
        data._values[key] = data.Got(got.value, got.at - timedelta(hours=3))
    lucky |= dict.fromkeys((1, 2, 3), RuntimeError())
    click = await _press(server, 1, at=60)
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    (before, _, _), (after, _, _) = cards
    values = {s.name: (s.value, s.sub) for s in after}
    assert values == {s.name: (s.value, s.sub) for s in before}
    assert values["캐릭1"] != values["캐릭3"]


async def test_my_luck_stays_out_of_a_server_i_did_not_join(server, cards, monkeypatch):
    """값을 두는 곳은 서버를 가리지 않는다. 대표가 같은 사람이 다른 서버에 있어도 내 값이 나오지 않는다."""
    server.fill(4)
    main = server.targets[Realm.MAIN]
    main[2] = replace(main[2], ocid="o1")
    joined = {GUILD_ID: main[:2], 2: main[2:]}  # 1, 2번과 3, 4번

    async def participants(session_factory, guild_id):
        return {Realm.MAIN: joined[guild_id], CHAL: []}

    monkeypatch.setattr(people, "participants", participants)
    for uid in (1, 2, 4):
        server.strengthen(uid, *LUCKY)
    await _press(server, 1)
    [(stands, _, _)] = cards
    assert {s.name for s in stands} == {"캐릭1", "캐릭2"}

    click = Click(server, 4, LUCK, opened_by=4)
    click.guild, click.guild_id = copy(server.guild), 2
    click.guild.id = 2
    seen = drawn_texts(monkeypatch)
    await commands.handle_component(click)
    assert len(cards) == 1  # 기록이 있는 사람이 하나라 시상대가 아니다
    words = " ".join(value for value, *_ in seen)
    assert "캐릭4" in words
    assert not [name for name in ("캐릭1", "캐릭2", "캐릭3") if name in words]
    assert (
        click.result["embed"].description == "별명3 님은 이 기간에 강화 기록이 없어요"
    )


@pytest.mark.parametrize("custom_id", [LUCK, "mm:pair:luck:-:1.2", "mm:rank:luck:-:1"])
async def test_only_participants_are_read(server, cards, custom_id):
    """참여하지 않은 사람과 서버를 떠난 사람의 키는 쓰지 않고 카드에도 없다."""
    server.fill(12)
    server.has_key.add(50)  # 키만 있고 참여하지 않았다
    server.members[50] = "별명50"
    for uid in (*range(1, 13), 50):
        server.strengthen(uid, *LUCKY)
    del server.members[12]  # 참여했지만 떠났다
    await _press(server, 1, custom_id)
    here = set(range(1, 12))
    assert set(server.asked) == here
    assert {key for key, *_ in server.nexon.history} == {*map(personal_key, here)}
    [(stands, cells, _)] = cards
    assert not {"캐릭12", "캐릭50"} & {one.name for one in (*stands, *cells)}


async def test_outsiders_read_nothing(server, cards):
    server.fill(3)
    server.has_key.add(50)
    for user_id in (50, 99):
        for custom_id in (LUCK, "mm:pair:luck:-:1.2", "mm:rank:luck:-:1"):
            await _press(server, user_id, custom_id, opened_by=1)
    assert cards == [] and server.asked == [] and server.nexon.history == []


# ── 강화 운을 끈 사람 (#287) ────────────────────────────────────────────────

OFF = "강화 운을 꺼 두었어요. 켜면 친구들과 함께 볼 수 있어요"


def _words(cards) -> str:
    """그린 카드에 넘긴 모든 이름."""
    return repr([[(s.name, s.owner) for s in (*a, *b)] for a, b, _ in cards])


async def test_who_turned_it_off_is_nowhere_on_the_card(server, lucky, cards):
    """시상대, 아래 칸, 빠진 이유 어디에도 없고 남은 사람끼리 순위를 매긴다."""
    server.fill(6)
    lucky |= {uid: (uid * 10, 35) for uid in range(1, 6)}
    server.luck_off = {1, 5}
    click = await _press(server, 4)
    [(stands, cells, _)] = cards
    assert [(s.name, s.rank) for s in stands] == [
        ("캐릭3", 2),
        ("캐릭2", 1),
        ("캐릭4", 3),
    ]
    assert cells == []
    assert (
        click.result["embed"].description == "별명6 님은 이 기간에 강화 기록이 없어요"
    )


async def test_the_ranking_counts_only_who_left_it_on(server, lucky, cards):
    """`전체 순위` 버튼과 시상대 밑의 규칙이 켠 사람의 수를 따른다."""
    server.fill(12)
    lucky |= {uid: (uid * 5, 35) for uid in range(1, 13)}
    server.luck_off = {1, 2}
    ten = await _press(server, 12)
    assert texts.COMPARE_RANK in labels(ten.result)
    await _press(server, 12, "mm:rank:luck:-:1", at=1)
    server.luck_off = {1, 2, 3}
    nine = await _press(server, 12, at=2)
    assert texts.COMPARE_RANK not in labels(nine.result)
    (_, few, _), (stands, cells, rest), (_, everyone, _) = cards
    assert [c.rank for c in few] == [9, 10] and [c.rank for c in everyone] == [
        *range(4, 10)
    ]
    assert (len(stands), len(cells), rest["count"]) == (3, 7, 10)
    assert not re.search(r"캐릭[12]\b|별명[12]\b", _words(cards))


@pytest.mark.parametrize("custom_id", [LUCK, "mm:pair:luck:-:1.2", "mm:rank:luck:-:1"])
async def test_the_key_of_who_turned_it_off_is_not_read(server, cards, custom_id):
    server.fill(12)
    for uid in range(1, 13):
        server.strengthen(uid, *LUCKY)
    server.luck_off = {2, 12}
    await _press(server, 1, custom_id)
    here = set(range(1, 13)) - server.luck_off
    assert set(server.asked) == here
    assert {key for key, *_ in server.nexon.history} == {*map(personal_key, here)}


async def test_a_friend_who_turned_it_off_gets_a_reason_only_in_a_pair(
    server, lucky, monkeypatch
):
    """둘이 선 카드에는 내 한 명 카드와 이유 한 줄. 월드에 켠 사람이 나뿐이어도 분야 버튼이 있다."""
    server.fill(2)
    lucky |= {1: (34, 42), 2: (8, 35)}
    server.luck_off = {2}
    seen = drawn_texts(monkeypatch)
    pair = await _press(server, 1, "mm:pair:luck:-:1.2")
    assert files(pair.result)
    assert pair.result["embed"].description == "별명2 님은 강화 운에 나오지 않아요"
    assert labels(pair.result) == ["전투력", "레벨", "강화 운", "아이템"]
    alone = await _press(server, 1, at=60)
    assert files(alone.result) and not alone.result["embed"].description
    assert labels(alone.result) == ["전투력", "레벨", "강화 운", "아이템"]
    words = {value for value, *_ in seen}
    assert {"42번 중 21번 성공 · 캐릭1", "별명1", "상위 34%"} <= words
    assert "별명2" not in words
    assert not {"캐릭2", texts.SOLO_CAPTION} & words


async def test_a_pair_that_both_turned_it_off(server, lucky, cards):
    """버튼에는 두 사람만 담겨 있어 다른 친구도 누를 수 있다."""
    server.fill(4)
    lucky |= {uid: (uid * 5, 35) for uid in range(1, 5)}
    server.luck_off = {2, 3}
    click = await _press(server, 1, "mm:pair:luck:-:2.3", opened_by=2)
    assert cards == [] and click.steps == ["send", "edit"]
    assert (
        click.result["embed"].description == "별명2 님 외 1명은 강화 운에 나오지 않아요"
    )
    assert custom_ids(click.result)["전투력"] == "mm:pair:power:main:2.3"


async def test_everyone_with_a_character_turned_it_off(
    server, lucky, cards, monkeypatch
):
    """참여했지만 캐릭터가 없는 사람이 눌렀다. 끈 사람의 이름은 적지 않는다."""
    server.fill(2)
    server.luck_off = {1, 2}

    async def ready(*_):
        return people.Standing.READY

    monkeypatch.setattr(people, "standing", ready)
    click = await _press(server, 50)
    assert cards == []
    assert click.result["embed"].description == "강화 운에 나오는 친구가 없어요"


# ── 성능 예산 (`PRODUCT.md`) ────────────────────────────────────────────────


@pytest.mark.slow
@pytest.mark.parametrize("count", [9, 20])
async def test_first_look_within_the_budget(server, count):
    """개인 키 간격 0.2초, 넥슨의 답 0.1초. 사람마다 장비 두 개를 올렸다."""
    server.nexon.latency = 0.1
    server.deps.nexon = client = server.nexon.client(throttle=0.02, personal=0.2)
    server.fill(count)
    for uid in range(1, count + 1):
        server.strengthen(
            uid,
            *(attempt(12 + uid % 5, 13 + uid % 5) for _ in range(30)),
            attempt(17, 18, item="아케인셰이드 메이지로브"),
        )
    started = time.monotonic()
    click = await _press(server, 1)
    took = time.monotonic() - started
    assert files(click.result) and "embed" in click.result
    assert not click.result["embed"].description
    assert took < 10
    calls = len(server.nexon.history)
    assert calls == count  # 지난 기록은 미리 받아 두었다

    started = time.monotonic()
    again = await _press(server, 1, at=60)
    assert files(again.result) and time.monotonic() - started < 3
    assert len(server.nexon.history) == calls
    await client.aclose()


def test_the_field_is_ready():
    assert luck.READY and not luck.WORLDS


async def test_the_card_is_drawn_from_the_real_history(server):
    """가짜 넥슨의 기록부터 그림까지 한 번에."""
    server.fill(3)
    for uid in (1, 2, 3):
        server.strengthen(uid, *[attempt(12 + uid, 13 + uid)] * 30)
    click = await _press(server, 1)
    [file] = files(click.result)
    assert Image.open(io.BytesIO(file.fp.read())).format == "WEBP"
