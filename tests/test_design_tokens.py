"""디자인 토큰 (#96) — 봇과 사이트가 `site/app/tokens.css` 하나를 읽고, DESIGN.md 의 표와 맞는다."""

from __future__ import annotations

import io
import re
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

import pytest
from PIL import Image

from maple_mate.bot import canvas, embeds, table_image, tokens
from maple_mate.bot.canvas import Canvas
from maple_mate.bot.character_card import (
    CharacterTile,
    render_character_list,
    render_registered,
)
from maple_mate.bot.news_card import Gap, RaceCard, Runner, render_race_card
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.rank_card import RankCell, render_rank_page
from maple_mate.bot.solo_card import render_solo
from maple_mate.bot.spec_card import Climber, render_spec_card

_ROOT = Path(__file__).resolve().parents[1]
_SITE = _ROOT / "site"
_TOKENS_CSS = (_SITE / "app" / "tokens.css").read_text(encoding="utf-8")
_GLOBALS_CSS = (_SITE / "app" / "globals.css").read_text(encoding="utf-8")
_CHARACTER = (_SITE / "scripts/characters/archer_A00_E02.png").read_bytes()
_DEFINED = re.compile(r"(--[\w-]+)\s*:")


def _css_rgb(name: str) -> tuple[int, ...]:
    value = re.search(rf"--card-{name}:\s*#([0-9A-Fa-f]{{6}});", _TOKENS_CSS)
    assert value is not None, name
    return tuple(bytes.fromhex(value[1]))


# ── 봇이 읽는 값 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("constant", "name"),
    [
        ("IMG_BG", "bg"),
        ("PANEL", "panel"),
        ("TILE", "tile"),
        ("LINE", "line"),
        ("NAME", "name"),
        ("TEXT", "text"),
        ("MUTED", "muted"),
        ("DARK", "on-accent"),
        ("ACCENT", "accent"),
        ("NEUTRAL", "neutral"),
        ("CHALLENGERS", "badge"),
        ("BADGE_BG", "badge-bg"),
    ],
)
def test_canvas_colors_come_from_the_css(constant, name):
    assert getattr(canvas, constant) == _css_rgb(name)


def test_embed_and_grade_colors_come_from_the_css():
    assert embeds.BRAND_COLOR.to_rgb() == _css_rgb("accent")
    grades = {
        "레전드리": "legendary",
        "유니크": "unique",
        "에픽": "epic",
        "레어": "rare",
    }
    assert table_image.GRADE_COLORS == {
        grade: _css_rgb(f"grade-{name}") for grade, name in grades.items()
    }


def test_changing_the_css_changes_what_the_bot_reads(tmp_path):
    css = tmp_path / "tokens.css"
    css.write_text(
        ":root {\n  --teal: #0B7C82;\n  --card-accent: #010203; /* --card-x: 1px; */\n"
        "  --card-width: 700px;\n}\n",
        encoding="utf-8",
    )
    colors, sizes = tokens.read(css)
    assert colors == {"accent": (1, 2, 3)}
    assert sizes == {"width": 700}


@pytest.mark.parametrize("value", ["#FFF", "1rem", "var(--teal)"])
def test_unreadable_card_value_stops_the_bot(tmp_path, value):
    css = tmp_path / "tokens.css"
    css.write_text(f":root {{ --card-accent: {value}; }}", encoding="utf-8")
    with pytest.raises(ValueError, match="accent"):
        tokens.read(css)


def test_bot_image_keeps_the_css():
    """`.dockerignore` 가 빼면 봇이 뜨지 못한다."""
    path = "site/app/tokens.css"
    parts = [path, "site/app", "site", "tokens.css", "app"]
    for line in (_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines():
        pattern = line.strip().removeprefix("**/").strip("/")
        if pattern and not pattern.startswith(("#", "!")):
            assert not any(fnmatch(part, pattern) for part in parts), line


# ── 사이트가 읽는 값 ────────────────────────────────────────────────────────


def test_site_reads_the_same_css_and_does_not_redefine_it():
    assert "@import './tokens.css';" in _GLOBALS_CSS
    for css in (_SITE / "app").glob("*.css"):
        if css.name != "tokens.css":
            redefined = set(_DEFINED.findall(css.read_text(encoding="utf-8")))
            assert not redefined & set(_DEFINED.findall(_TOKENS_CSS)), css.name


def test_every_site_variable_is_defined():
    used, defined = set(), set()
    for folder in ("app", "components", "content", "data", "lib"):
        for path in (_SITE / folder).rglob("*"):
            if path.suffix in {".css", ".tsx", ".ts", ".mdx"}:
                text = path.read_text(encoding="utf-8")
                used |= set(re.findall(r"var\((--[\w-]+)", text))
                defined |= set(_DEFINED.findall(text))
    assert used and used <= defined


# ── 값의 규칙 ───────────────────────────────────────────────────────────────


def test_card_tokens_match_the_design_doc():
    names = re.findall(r"--card-([\w-]+)\s*:", _TOKENS_CSS)
    assert [n for n, count in Counter(names).items() if count > 1] == []
    section = (_ROOT / "DESIGN.md").read_text(encoding="utf-8").split("\n## ")
    table = next(s for s in section if s.startswith("토큰\n"))
    rows = [line for line in table.splitlines() if line.startswith("| `")]
    documented = {}
    for row in rows:
        name, value = re.match(r"\| `([\w-]+)` \| `([^`]+)`", row).groups()
        documented[name] = value
    in_css = dict(re.findall(r"--card-([\w-]+):\s*([^;]+);", _TOKENS_CSS))
    assert documented == in_css


def _luminance(color) -> float:
    channels = [
        v / 255 / 12.92 if v / 255 <= 0.03928 else ((v / 255 + 0.055) / 1.055) ** 2.4
        for v in color
    ]
    return sum(k * v for k, v in zip((0.2126, 0.7152, 0.0722), channels, strict=True))


def _contrast(a: str, b: str) -> float:
    high, low = sorted(
        (_luminance(tokens.COLOR[a]), _luminance(tokens.COLOR[b])), reverse=True
    )
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(
    ("text", "background"),
    [
        *(
            (text, background)
            for text in ("name", "text", "muted", "accent")
            for background in ("bg", "panel", "tile")
        ),
        *((text, "panel") for text in ("starforce", "potential", "destroy")),
        *(
            ("on-accent", background)
            for background in tokens.COLOR
            if background in ("accent", "neutral") or background.startswith("grade-")
        ),
        ("name", "line"),  # 단상 숫자
        ("badge", "badge-bg"),
    ],
)
def test_text_is_readable_on_its_background(text, background):
    assert _contrast(text, background) >= 4.5


def test_smallest_text_is_16px():
    assert min(v for k, v in tokens.PX.items() if k.startswith("size-")) == 16


# ── 남는 카드 3종 ───────────────────────────────────────────────────────────


def _runner(value: float) -> Runner:
    return Runner("긴이름의메이플친구들", "Lv.288 (99%) · 19위", value, _CHARACTER)


def _cards():
    climber = Climber("닉", "별명", 123_456_780_000, "1234억 5678만", [_CHARACTER])
    tile = CharacterTile("닉", 287, challengers=True, representative=True)
    race = RaceCard(
        [_runner(287.1), _runner(288.5)], [Gap("역전!")], "이제 1위", "챌린저스"
    )
    trio = RaceCard(
        [_runner(v) for v in (1.1, 2, 3)], [Gap("1레벨")] * 2, "", "챌린저스"
    )
    stand = Stand("닉", "별명", "1억", 1, 1, tied=True)
    cells = [RankCell(rank, "닉", "1억", tied=True, mine=True) for rank in (10, 100)]
    render_podium([stand] * 3, cells=cells, badge="챌린저스", frame_ms=180)
    render_rank_page("순위", 2, cells, badge="챌린저스")
    render_solo("닉", "Lv.287", "전투력", "1억", caption="안내", badge="챌린저스")
    render_spec_card([climber] * 5, frame_ms=180)
    render_character_list([tile] * 3, 10)
    render_character_list([tile] * 10, 10)
    render_registered("닉", 287, "스카니아", None)
    render_race_card(race)
    return render_race_card(trio)


def test_cards_use_only_token_text_sizes(monkeypatch):
    used = set()
    original = Canvas.text

    def text(self, x, y, value, size, fill, **kwargs):
        used.add(size)
        original(self, x, y, value, size, fill, **kwargs)

    monkeypatch.setattr(Canvas, "text", text)
    _cards()
    assert used <= {v for k, v in tokens.PX.items() if k.startswith("size-")}


def test_news_card_has_no_outer_frame():
    """다른 카드처럼 카드 바탕이 그림 끝까지 온다."""
    image = Image.open(io.BytesIO(_cards())).convert("RGB")
    corner = image.getpixel((0, 0))
    assert max(abs(a - b) for a, b in zip(corner, canvas.PANEL, strict=True)) <= 3
    assert image.width == tokens.PX["width"] * canvas.SCALE


def test_longest_power_fits_the_narrow_podium():
    column = 138  # 네다섯 명일 때의 단상 폭 (podium_card._layout)
    size = tokens.PX["size-small"]
    assert Canvas(1, 1).width("1234억 5678만", size, True) <= column - 8


def test_nanum_gothic_is_tried_first():
    """맥에서도 운영과 같은 글꼴로 그린다."""
    apple = [i for i, c in enumerate(canvas._FONT_CANDIDATES) if "/System/" in c[0]]
    nanum = [i for i, c in enumerate(canvas._FONT_CANDIDATES) if "Nanum" in c[0]]
    assert max(nanum) < min(apple)
