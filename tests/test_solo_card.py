"""한 명 카드 (#97) — 참여 1명, 참여 전, 나만 값이 있을 때."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, TEXT
from maple_mate.bot.solo_card import render_solo

from .card_helpers import PICTURE, opened, painted, texts

_ME = ("단풍이", "Lv.285 (34%)", "전투력", "2억 8700만")
_INVITE = "친구가 참여하면 여기에서 함께 비교해요"


def test_shows_the_values_and_the_caption(monkeypatch):
    drawn = texts(monkeypatch)
    render_solo(*_ME, caption=_INVITE, image=PICTURE)
    assert {*_ME, _INVITE} <= {value for value, *_ in drawn}


@pytest.mark.parametrize("image", [PICTURE, None, b"broken"])
def test_nobody_is_orange(image):
    card = opened(render_solo(*_ME, caption=_INVITE, image=image))
    assert painted(card, ACCENT) is None


@pytest.mark.parametrize(
    ("extra", "height"),
    [
        ({}, 328),
        ({"caption": _INVITE}, 368),
        ({"caption": _INVITE, "badge": "챌린저스"}, 416),
    ],
)
def test_height_follows_what_is_below(extra, height):
    card = opened(render_solo(*_ME, **extra))
    assert (card.width / 2, card.height / 2) == (780, height)


def test_long_name_stays_inside(monkeypatch):
    drawn = texts(monkeypatch)
    card = opened(render_solo("WWMMWWMMWWMM🍁", *_ME[1:], image=PICTURE))
    assert drawn[0][0].endswith("…")
    assert painted(card, TEXT, (770, 0, 780, 328)) is None


def test_long_detail_stays_inside(monkeypatch):
    """강화 운은 이름 아래에 서버 별명을 적는다. 32자까지 온다."""
    drawn = texts(monkeypatch)
    detail = f"잠재 등업 12번 · {'W' * 32}"
    card = opened(render_solo("단풍이", detail, *_ME[2:], image=PICTURE))
    [line] = [value for value, *_ in drawn if value.startswith("잠재 등업 12번")]
    assert line.endswith("…")
    assert painted(card, TEXT, (757, 0, 780, 328)) is None
