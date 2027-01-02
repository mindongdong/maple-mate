"""소개 자료 (#169) — 새 컨셉의 문구와, 봇이 그린 카드로 만든 소개 그림."""

from __future__ import annotations

import re
import sys
from itertools import combinations
from pathlib import Path

import pytest
from PIL import Image

from maple_mate.bot import tokens
from maple_mate.bot.canvas import SCALE
from scripts import promo_images
from scripts.card_gallery import compare, snapshot
from scripts.promo_images import CARD_X, OUT, PROMOS

from .card_helpers import colors, text_boxes, texts

ROOT = Path(__file__).resolve().parents[1]
COPY = (OUT / "copy.md").read_text(encoding="utf-8")
SITE_TS = (ROOT / "site/lib/site.ts").read_text(encoding="utf-8")
# 이름 셋은 실제 유저의 이름으로 보여 예시에도 쓰지 않는다
UNWANTED = ["숙제", "분발", "조심하세요", "AI", "인공지능", "수찬", "동민", "진혁"]

# ── 문구 ────────────────────────────────────────────────────────────────────

SECTIONS = dict(re.findall(r"^## ([^\n]+)\n\n(.*?)(?=^## |\Z)", COPY, re.M | re.S))


def _pasted(section: str) -> str:
    """그대로 붙여 넣는 글(코드 블록 안)."""
    (text,) = re.findall(r"```text\n(.*?)\n```", SECTIONS[section], re.S)
    return text


def test_every_section_is_there():
    assert list(SECTIONS) == [
        "한 줄 소개",
        "짧은 소개",
        "긴 소개",
        "기능 세 줄",
        "하지 않는 것",
        "태그",
        "붙이는 줄",
        "그림",
        "올릴 곳과 순서",
    ]


def test_the_words_match_the_site():
    (tagline,) = re.findall(r"SITE_TAGLINE = '([^']+)'", SITE_TS)
    assert _pasted("한 줄 소개") == tagline
    assert _pasted("짧은 소개") in SITE_TS


def test_lengths():
    whole = "\n\n".join(_pasted(name) for name in ("긴 소개", "붙이는 줄"))
    assert len(whole) <= 400
    lines = _pasted("기능 세 줄").split("\n")
    assert len(lines) == 3 and all(len(line) <= 40 for line in lines)
    assert len(_pasted("태그").split(", ")) == 5


def test_only_the_three_commands_are_named():
    named = r"(?<![\w가-힣)])/([가-힣]+?)(?:를|가|와|으로)?(?![가-힣])"  # 조사는 뗀다
    assert set(re.findall(named, COPY)) == {"비교", "일정", "스케줄러"}


def test_nothing_says_there_is_one_server_command():
    """서버의 명령은 `/비교` 와 `/일정` 둘이다(ADR-0039)."""
    landing = (ROOT / "site/components/Landing.tsx").read_text(encoding="utf-8")
    titles = "\n".join(" ".join(promo.title) for promo in PROMOS.values())
    landing = re.sub(r"</?Name>", "", landing)
    for words in (COPY, landing, titles):
        assert "명령은 /비교 하나" not in words
    assert "/일정" in landing


@pytest.mark.parametrize("word", UNWANTED)
def test_words_we_do_not_use(word):
    assert word not in COPY


def test_nexon_is_credited():
    line = _pasted("붙이는 줄")
    assert "NEXON Open API" in line and "넥슨과 관계없는" in line
    assert "저작권은 넥슨" in line


# ── 그림 ────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module", params=PROMOS)
def drawn(request):
    """(파일, 결과, 그린 글, 글의 네모)."""
    with pytest.MonkeyPatch.context() as patch:
        written, boxes = texts(patch, parts=True), text_boxes(patch)
        image = promo_images.draw(PROMOS[request.param])
    return request.param, image, written, boxes


def test_every_picture_is_listed_once():
    assert {path.name for path in OUT.glob("*.png")} == set(PROMOS)
    assert all(f"({name})" in SECTIONS["그림"] for name in PROMOS)


@pytest.mark.parametrize("name", PROMOS)
def test_size_and_weight(name):
    with Image.open(OUT / name) as image:
        assert image.size == (1200, 630 if name == "og.png" else 675)
    assert (OUT / name).stat().st_size <= 1_000_000


def test_the_site_shares_the_main_picture():
    shared = ROOT / "site/public/og.png"
    assert shared.read_bytes() == (OUT / "og.png").read_bytes()


def test_words_are_ours_and_credited(drawn):
    *_, written, _ = drawn
    whole = "\n".join(value for value, *_ in written)
    assert [word for word in UNWANTED if word in whole] == []
    assert "NEXON Open API" in whole and "넥슨과 관계없는" in whole
    sizes = {v for k, v in tokens.PX.items() if k.startswith("size-")}
    assert {size for *_, size, _ in written} <= sizes
    used = {color for *_, fill in written for color in colors(fill)}
    assert used <= set(tokens.COLOR.values())


def test_words_stay_beside_the_cards(drawn):
    name, *_, boxes = drawn
    ours = [box for _, box, (width, _) in boxes if width == 1200]
    assert ours
    height = PROMOS[name].height
    for x1, y1, x2, y2 in ours:
        assert 0 <= x1 and x2 < CARD_X * SCALE and 0 <= y1 and y2 <= height
    for a, b in combinations(ours, 2):
        assert a[3] <= b[1] or b[3] <= a[1]


@pytest.mark.skipif(sys.platform != "linux", reason="기준은 리눅스에서 만든다")
def test_pictures_are_what_the_script_draws(drawn):
    name, image, *_ = drawn
    message = compare(name, snapshot((OUT / name).read_bytes()), snapshot(image))
    again = "`PYTHONPATH=. uv run python scripts/promo_images.py` 로 다시 뽑는다"
    assert message is None, f"{message} {again}"
