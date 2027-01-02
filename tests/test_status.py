"""상태 화면 (#97) — 빈 상태, 불러오는 중, 오류, 일부 누락."""

from __future__ import annotations

import discord
import pytest

from maple_mate.bot import status
from maple_mate.bot.embeds import Mate
from maple_mate.bot.status import Missing, missing_lines
from maple_mate.bot.tokens import COLOR


@pytest.mark.parametrize(
    ("screen", "color"),
    [
        (status.empty, COLOR["accent"]),
        (status.notice, COLOR["neutral"]),
        (status.error, discord.Color.red().to_rgb()),
    ],
)
def test_screens_show_one_text_with_their_color(screen, color):
    embed = screen("지금은 넥슨 점검 중이라 새로 불러올 수 없어요")
    assert embed.description == "지금은 넥슨 점검 중이라 새로 불러올 수 없어요"
    assert embed.color.to_rgb() == color
    assert embed.title is None and embed.footer.text is None
    assert embed.thumbnail.url is None


@pytest.mark.parametrize("mate", Mate)
@pytest.mark.parametrize("screen", [status.empty, status.error])
def test_the_mascot_is_a_small_picture_beside_the_text(screen, mate):
    embed = screen("지금은 넥슨에서 기록을 불러올 수 없어요", mate=mate)
    assert embed.thumbnail.url == mate.value and embed.image.url is None


def test_loading_has_the_moving_mate():
    embed = status.loading("친구들의 기록을 불러오고 있어요")
    assert embed.description == "⏳ 친구들의 기록을 불러오고 있어요"
    assert embed.color.to_rgb() == COLOR["neutral"]


@pytest.mark.parametrize(
    ("reason", "line"),
    [
        (
            Missing.NOT_UPDATED,
            "민지 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요",
        ),
        (Missing.NEW_CHARACTER, "민지 님은 새 캐릭터라 아직 넥슨에 기록이 없어요"),
        (Missing.NO_HISTORY, "민지 님은 이 기간에 강화 기록이 없어요"),
        (
            Missing.FEW_TRIES,
            "민지 님은 10성 이상 강화가 30번보다 적어 빠졌어요",
        ),
        (Missing.UNAVAILABLE, "민지 님 기록은 지금 불러올 수 없어요"),
    ],
)
def test_one_person_per_reason(reason, line):
    assert missing_lines([("민지", reason)]) == [line]


def test_nobody_missing():
    assert missing_lines([]) == []


def test_same_reason_is_grouped():
    people = [("민지", Missing.NO_HISTORY)]
    people += [(f"친구{i}", Missing.NO_HISTORY) for i in range(11)]
    assert missing_lines(people) == ["민지 님 외 11명은 이 기간에 강화 기록이 없어요"]


def test_two_reasons_follow_the_order_of_the_product_table():
    people = [
        ("수아", Missing.UNAVAILABLE),
        ("민지", Missing.NOT_UPDATED),
        ("하늘", Missing.UNAVAILABLE),
    ]
    assert missing_lines(people) == [
        "민지 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요",
        "수아 님 외 1명 기록은 지금 불러올 수 없어요",
    ]


def test_too_few_tries_come_after_no_record():
    people = [
        ("수아", Missing.UNAVAILABLE),
        ("민지", Missing.FEW_TRIES),
        ("하늘", Missing.FEW_TRIES),
        ("지우", Missing.FEW_TRIES),
    ]
    assert missing_lines(people) == [
        "민지 님 외 2명은 10성 이상 강화가 30번보다 적어 빠졌어요",
        "수아 님 기록은 지금 불러올 수 없어요",
    ]
    assert missing_lines([*people, ("서준", Missing.NO_HISTORY)]) == [
        "서준 님은 이 기간에 강화 기록이 없어요",
        "외 4명은 지금 비교할 수 없어요",
    ]


def test_three_reasons_are_cut_to_two_lines():
    people = [
        ("민지", Missing.NEW_CHARACTER),
        ("수아", Missing.NO_HISTORY),
        ("하늘", Missing.NO_HISTORY),
        ("지우", Missing.UNAVAILABLE),
    ]
    assert missing_lines(people) == [
        "민지 님은 새 캐릭터라 아직 넥슨에 기록이 없어요",
        "외 3명은 지금 비교할 수 없어요",
    ]


def test_names_cannot_become_markup_or_mentions():
    [line] = missing_lines([("**<@1>** @everyone", Missing.NO_HISTORY)])
    assert line.startswith(r"\*\*\<@1>\*\*") and "@everyone" not in line
