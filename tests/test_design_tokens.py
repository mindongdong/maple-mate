"""디자인 토큰 (#96) — 봇과 사이트가 `site/app/tokens.css` 하나를 읽고, DESIGN.md 의 표와 맞는다."""

from __future__ import annotations

import ast
import io
import re
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

import pytest
from PIL import Image, ImageColor, ImageFont

from maple_mate.bot import canvas, embeds, tokens
from maple_mate.bot.canvas import Canvas
from scripts.card_gallery import SAMPLES

from .card_helpers import OLD_CARDS

_ROOT = Path(__file__).resolve().parents[1]
_SITE = _ROOT / "site"
_TOKENS_CSS = (_SITE / "app" / "tokens.css").read_text(encoding="utf-8")
_GLOBALS_CSS = (_SITE / "app" / "globals.css").read_text(encoding="utf-8")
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
        ("TRACK", "track"),
        ("LINE", "line"),
        ("NAME", "name"),
        ("TEXT", "text"),
        ("MUTED", "muted"),
    ],
)
def test_canvas_colors_come_from_the_css(constant, name):
    assert getattr(canvas, constant) == _css_rgb(name)


@pytest.mark.parametrize(
    "name",
    ["accent", "gold", "silver", "bronze", "neutral", "legend", "destroy"],
)
def test_metals_go_from_light_to_dark(name):
    light, middle, dark = getattr(canvas, name.upper())
    assert light == _css_rgb(f"{name}-light")
    assert (middle, dark) == (_css_rgb(name), _css_rgb(f"{name}-dark"))
    assert _luminance(light) > _luminance(middle) > _luminance(dark)


def test_embed_and_grade_colors_come_from_the_css():
    assert embeds.BRAND_COLOR.to_rgb() == _css_rgb("accent")
    grades = {
        "레전드리": "legendary",
        "유니크": "unique",
        "에픽": "epic",
        "레어": "rare",
    }
    assert canvas.GRADE_COLORS == {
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
    assert not _ignored("site/app/tokens.css")


@pytest.mark.parametrize(
    "path", ["site/app/layout.tsx", "site/public/og.png", ".github/workflows/ci.yml"]
)
def test_bot_image_has_no_site_or_ci(path):
    assert _ignored(path)


def _ignored(path: str) -> bool:
    """도커처럼 마지막에 맞은 줄을 따른다."""
    parts = path.split("/")
    names = {path, *parts, *("/".join(parts[:n]) for n in range(1, len(parts)))}
    ignored = False
    for line in (_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines():
        pattern = line.strip().removeprefix("!").removeprefix("**/").strip("/")
        if pattern and not pattern.startswith("#"):
            if any(fnmatch(name, pattern) for name in names):
                ignored = not line.startswith("!")
    return ignored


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
            for text in ("name", "text", "muted", "accent", "gold", "legend", "destroy")
            for background in ("bg", "panel")
        ),
        *((text, "track") for text in ("name", "text", "muted")),
        *(  # 아이템의 등급 글자
            (grade, "panel") for grade in tokens.COLOR if grade.startswith("grade-")
        ),
    ],
)
def test_text_is_readable_on_its_background(text, background):
    assert _contrast(text, background) >= 4.5


PHONE_WIDTH = 310  # 휴대폰 디스코드가 카드를 보여 주는 폭(어림). 순회표 10번에서 잰다
MIN_ON_PHONE = 7


def test_smallest_text_reads_on_a_phone():
    smallest = min(v for k, v in tokens.PX.items() if k.startswith("size-"))
    assert smallest * PHONE_WIDTH / tokens.PX["width"] >= MIN_ON_PHONE


# ── 카드 코드 ───────────────────────────────────────────────────────────────

_BOT = Path(canvas.__file__).parent
_CANVAS_ONLY = {"ImageFont", "ImageDraw", "_load_font", "draw"}


def _strays(source: str) -> list[str]:
    """토큰을 거치지 않은 색 값과, `Canvas` 를 거치지 않은 글꼴·그리기."""
    found = []
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.Tuple(elts=parts) | ast.List(elts=parts) if len(parts) in (3, 4):
                values = [getattr(part, "value", None) for part in parts]
                stray = all(type(v) is int and 0 <= v <= 255 for v in values)
            case ast.Constant(value=str(text)):
                stray = bool(re.fullmatch(r"#[0-9A-Fa-f]{3,8}", text))
                stray |= text.lower() in ImageColor.colormap
            case ast.Call(func=ast.Attribute(attr="Color" | "Colour" | "from_rgb")):
                stray = any(isinstance(arg, ast.Constant) for arg in node.args)
            case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name):
                stray = name in _CANVAS_ONLY
            case _:
                stray = False
        if stray:
            found.append(ast.unparse(node))
    return found


def test_new_cards_use_only_tokens():
    names = {path.name for path in _BOT.glob("*.py")}
    assert OLD_CARDS <= names
    for name in names - OLD_CARDS:
        strays = _strays((_BOT / name).read_text(encoding="utf-8"))
        if name == "canvas.py":  # 글꼴과 그리기는 여기에만 있다
            strays = [s for s in strays if s.split(".")[-1] not in _CANVAS_ONLY]
            # `tint("gold")` 의 이름은 토큰이지 색 이름이 아니다
            strays = [s for s in strays if s.strip("'") not in tokens.COLOR]
        assert strays == [], name


@pytest.mark.parametrize(
    "code",
    [
        "c.box(0, 0, 9, 9, 0, (255, 156, 56))",
        "COLOR = [255, 156, 56, 128]",
        "ORANGE = '#FF9C38'",
        "c.dot(0, 0, 1, 'orange')",
        "discord.Color(0xFF9C38)",
        "discord.Color.from_rgb(255, 156, 56)",
        "from PIL import ImageFont",
        "PIL.ImageDraw.Draw(image)",
        "from .canvas import _load_font",
        "c.draw.text((0, 0), '글')",
    ],
)
def test_stray_style_is_caught(code):
    assert _strays(code)


def test_text_is_placed_the_same_everywhere():
    """시스템에 `libfribidi` 가 있는지에 따라 글자 자리가 달라지지 않는다."""
    runs = canvas._runs("단풍 楓 33%", 20, True)
    assert {font.layout_engine for _, font in runs} == {ImageFont.Layout.BASIC}


def test_news_card_has_no_outer_frame():
    """다른 카드처럼 카드 바탕이 그림 끝까지 온다."""
    image = Image.open(io.BytesIO(SAMPLES["레벨, 나 없음"]())).convert("RGB")
    corner = image.getpixel((0, 0))
    assert max(abs(a - b) for a, b in zip(corner, canvas.PANEL, strict=True)) <= 3
    assert image.width == tokens.PX["width"] * canvas.SCALE


def test_level_and_world_fit_the_character_tile():
    tile = (tokens.PX["width"] - canvas.PAD * 2) / 5  # 한 줄에 다섯 명
    size = tokens.PX["size-note"]
    assert Canvas(1, 1).width("챌린저스", size, False) <= tile


def test_the_font_is_packaged_with_the_bot():
    """서버에 깔린 글꼴과 상관없이 어디서나 같게 그린다."""
    folder = Path(canvas.__file__).parent / "assets/fonts"
    assert (folder / "LICENSE.txt").exists()
    for bold, size in ((False, 20), (True, 20), (True, 56)):
        [(_, font)] = canvas._runs("단풍이 Lv.288", size, bold)
        assert Path(font.path).parent == folder
