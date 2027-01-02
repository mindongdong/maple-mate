"""카드 갤러리 (#97, #98) — 모든 예시가 기준 이미지와 같고 토큰과 `PRODUCT.md` 의 예산 안이다."""

from __future__ import annotations

import ast
import hashlib
import io
import sys
from itertools import combinations
from pathlib import Path

import discord
import pytest
from PIL import Image

from maple_mate.bot import canvas, tokens
from maple_mate.bot.card_parts import moving
from scripts import card_gallery
from scripts.card_gallery import BASELINES, SAMPLES, compare, sheet, snapshot

from .card_helpers import OLD_CARDS, colors, text_boxes, texts

_FONTS = {
    "Pretendard-Bold": "2e91915fab54df71",
    "Pretendard-Medium": "d39e50e4bb52b499",
    "Pretendard-SemiBold": "c89bc43027dc7cde",
}

# 맥은 글꼴 파일이 다를 수 있어 견주지 않는다. CI 와 클라우드 세션은 항상 본다.
linux_only = pytest.mark.skipif(
    sys.platform != "linux", reason="기준은 리눅스에서 만든다"
)


@pytest.fixture(scope="module", params=SAMPLES)
def drawn(request):
    """(이름, 결과, 그린 글, 글의 네모). 예시마다 한 번만 그려 아래 테스트가 함께 쓴다."""
    with pytest.MonkeyPatch.context() as patch:
        written, boxes = texts(patch, parts=True), text_boxes(patch)
        sample = SAMPLES[request.param]()
    return request.param, sample, written, boxes


def test_sample_fits_the_budget(drawn):
    name, sample, *_ = drawn
    if isinstance(sample, discord.Embed):
        assert len(sample.description.split("\n")) <= 2
        return
    image = Image.open(io.BytesIO(sample))
    if name.startswith("공유"):  # 카카오톡이 받는 것은 JPG 와 PNG 다(#366)
        assert image.format == "PNG"
        assert image.size == (800, 400) if "미리보기" in name else image.width == 1560
    else:
        assert image.width == 1560 and image.format == "WEBP"
    assert len(sample) <= (1_000_000 if image.is_animated else 300_000)


def test_text_uses_only_token_sizes_and_colors(drawn):
    name, sample, written, _ = drawn
    # 순위를 메달로만 적는 그림(#366)
    medals = ("두 명", "두 명 가림", "두 명 동률", "레벨", "레벨 두 명", "아이템 자랑")
    silent = name in {f"공유 미리보기, {kind}" for kind in medals}
    assert bool(written) is (isinstance(sample, bytes) and not silent)
    sizes = {v for k, v in tokens.PX.items() if k.startswith("size-")}
    assert {size for *_, size, _ in written} <= sizes
    shown = set().union(*(colors(fill) for *_, fill in written))
    assert shown <= set(tokens.COLOR.values())


def test_text_stays_inside_and_apart(drawn):
    """기준 이미지를 새로 만들어도 넘치거나 겹친 글은 들어오지 못한다."""
    *_, boxes = drawn
    seen = {(value, box): size for value, box, size in boxes if value}  # 프레임은 한 번
    for (value, (x1, y1, x2, y2)), (width, height) in seen.items():
        assert 0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height, value
    for (one, a), (other, b) in combinations(seen, 2):
        apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        assert apart, f"{one}와 {other}가 겹친다"


@linux_only
def test_sample_matches_the_baseline(drawn):
    name, sample, *_ = drawn
    baseline = BASELINES / f"{name}.png"
    assert baseline.exists(), f"{name}: 기준 이미지가 없다. {card_gallery.UPDATE}"
    with Image.open(baseline) as before:
        message = compare(name, before, snapshot(sample))
    assert message is None, message


def test_every_baseline_has_a_sample():
    assert {path.stem for path in BASELINES.glob("*.png")} == set(SAMPLES)


@linux_only
def test_baselines_come_from_the_packaged_font():
    """기준은 봇에 담은 프리텐다드로 그렸다. 글꼴이 바뀌면 기준도 다시 만든다."""
    folder = Path(canvas.__file__).parent / "assets/fonts"
    fonts = sorted(folder.glob("*.otf"))
    found = {p.stem: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in fonts}
    assert found == _FONTS


# ── 대조 ────────────────────────────────────────────────────────────────────


def _plain() -> Image.Image:
    return Image.new("RGB", (40, 30), canvas.PANEL)


def test_same_picture_passes(tmp_path):
    (tmp_path / "같은 카드.png").touch()  # 고치기 전에 남은 차이 그림
    assert compare("같은 카드", _plain(), _plain(), tmp_path) is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "color", [canvas.ACCENT[1], tuple(v + 1 for v in canvas.PANEL)]
)
def test_one_changed_pixel_is_reported(tmp_path, color):
    changed = _plain()
    changed.putpixel((7, 9), color)
    message = compare("바뀐 카드", _plain(), changed, tmp_path)
    assert "바뀐 카드: (7, 9)-(8, 10)에서 1픽셀" in message
    assert "scripts/card_gallery.py --update" in message
    with Image.open(tmp_path / "바뀐 카드.png") as picture:
        assert picture.width >= 40 * 3 and picture.height == 30


def test_changed_size_is_reported(tmp_path):
    message = compare("커진 카드", _plain(), _plain().resize((40, 50)), tmp_path)
    assert "커진 카드: 크기가 40x30에서 40x50" in message
    assert (tmp_path / "커진 카드.png").exists()


def _moving(*colors) -> bytes:
    frames = [_plain() for _ in colors]
    for frame, color in zip(frames, colors, strict=True):
        frame.paste(color, (0, 0, 20, 20))
    return moving(frames, [80] * len(frames))


def test_snapshot_keeps_every_frame():
    """움직이는 그림은 한 장만 달라져도 잡힌다."""
    shown = [canvas.LINE, canvas.NAME, canvas.ACCENT[1]]
    image = snapshot(_moving(*shown)).convert("RGB")
    assert image.size == (10, 24)
    for y, color in zip((1, 9, 17), shown, strict=True):
        got = image.getpixel((1, y))
        assert max(abs(a - b) for a, b in zip(got, color, strict=True)) < 12


# ── 빠진 카드 ───────────────────────────────────────────────────────────────


def test_every_card_is_in_the_gallery():
    """새 카드를 `SAMPLES` 에 넣지 않으면 여기서 막힌다."""
    folder = Path(canvas.__file__).parent
    renders = {
        node.name
        for path in folder.glob("*.py")
        if path.name not in OLD_CARDS
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("render_")
    }
    gallery = ast.parse(Path(card_gallery.__file__).read_text(encoding="utf-8"))
    used = {node.id for node in ast.walk(gallery) if isinstance(node, ast.Name)}
    assert renders and renders <= used


def test_sheet_grows_with_samples():
    screens = {n: SAMPLES[n]() for n in ("빈 상태", "불러오는 중", "오류", "일부 누락")}
    three = sheet(dict(list(screens.items())[:3]))
    four = sheet(screens)
    assert four.width == three.width and four.height > three.height


def test_command_writes_every_card(tmp_path, monkeypatch):
    """명령 하나로 카드마다 원본 하나와 한 장짜리가 나오고, `--update` 만 기준을 바꾼다."""
    walk = _moving(canvas.NAME, canvas.ACCENT[1])
    names = ("한 명", "빈 상태")
    samples = {n: SAMPLES[n] for n in names} | {"움직이는 카드": lambda: walk}
    monkeypatch.setattr(card_gallery, "SAMPLES", samples)
    monkeypatch.setattr(card_gallery, "OUT", tmp_path / "out")
    monkeypatch.setattr(card_gallery, "BASELINES", tmp_path / "cards")
    (tmp_path / "out").mkdir()
    (tmp_path / "out/없어진 카드.webp").touch()
    card_gallery.main([])
    files = {path.name for path in (tmp_path / "out").iterdir()}
    assert files == {"한 명.webp", "움직이는 카드.webp", "빈 상태.png", "gallery.png"}
    assert not (tmp_path / "cards").exists()

    (tmp_path / "cards").mkdir()
    (tmp_path / "cards/없어진 카드.png").touch()
    card_gallery.main(["--update"])
    files = {path.name for path in (tmp_path / "cards").iterdir()}
    assert files == {f"{name}.png" for name in samples}
