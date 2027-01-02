"""소개 그림을 `docs/promo/` 에 그린다 (#169). 카드는 갤러리의 예시를 그대로 붙인다.

실행(레포 루트):
    PYTHONPATH=. uv run python scripts/promo_images.py    # 사이트의 og.png 도
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from maple_mate.bot.canvas import (
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_VALUE,
    TEXT,
    Canvas,
)
from maple_mate.bot.tokens import PX
from scripts.card_gallery import SAMPLES

_ROOT = Path(__file__).resolve().parents[1]
OUT = _ROOT / "docs/promo"
_SITE_OG = _ROOT / "site/public/og.png"
_MASCOT = _ROOT / "site/public/mascot.png"

_WIDTH = 600
_LEFT = PX["space-4"]
CARD_X = 256  # 왼쪽은 글, 오른쪽은 카드
_CARD_WIDTH = _WIDTH - CARD_X - PX["space-4"]
_CREDIT = ("넥슨과 관계없는 봇이에요", "NEXON Open API")


@dataclass(frozen=True)
class Promo:
    title: tuple[str, ...]  # 줄마다 하나
    note: tuple[str, ...]
    cards: tuple[str, ...]  # 갤러리의 예시 이름, 위에서 아래로
    height: int = 675  # 실제 픽셀


PROMOS = {
    "og.png": Promo(
        ("서버 친구들이", "같이 쓰는", "메이플 비서"),
        ("메이플스토리 디스코드 봇",),
        ("사이트, 시상대",),
        630,
    ),
    "feature-news.png": Promo(
        ("먼저 알려", "주는 소식"),
        ("역전과 강화 성공을", "채널에 카드로 올려요"),
        ("소식, 역전", "강화 소식, 성공"),
    ),
    "feature-compare.png": Promo(
        ("궁금할 때는", "/비교"),
        ("레벨, 강화 운, 아이템은", "버튼으로 바꿔 봐요"),
        ("사이트, 시상대", "소개, 아이템"),
    ),
    "feature-scheduler.png": Promo(
        ("혼자 쓸 때는", "스케줄러"),
        ("남은 일일·주간·보스를", "봇 DM에서 보여 줘요"),
        ("스케줄러 홈, 3명",),
    ),
}


def _card(sample: str) -> Image.Image:
    """폭을 맞춘 카드. 걷는 카드는 첫 프레임, 한 번 움직이고 멈추는 카드는 멈춘 마지막 프레임이다."""
    image = Image.open(io.BytesIO(SAMPLES[sample]()))
    if image.info.get("loop") == 1:
        image.seek(image.n_frames - 1)
    image = image.convert("RGB")
    width = _CARD_WIDTH * SCALE
    size = (width, round(image.height * width / image.width))
    return image.resize(size, Image.Resampling.LANCZOS)


def draw(promo: Promo) -> bytes:
    c = Canvas(
        _WIDTH, -(-promo.height // SCALE), ((CARD_X + _CARD_WIDTH / 2, 160, 420, 0.3),)
    )
    c.image = c.image.crop((0, 0, _WIDTH * SCALE, promo.height))
    c.draw = ImageDraw.Draw(c.image)

    y = PX["space-3"] + PX["space-2"]
    side = 48
    mascot = Image.open(_MASCOT).convert("RGBA")
    mascot = mascot.resize((side * SCALE,) * 2, Image.Resampling.LANCZOS)
    c.image.paste(mascot, (_LEFT * SCALE, y * SCALE), mascot)
    x = _LEFT + side + PX["space-2"]
    c.text(x, y + side / 2, "메이트", SIZE_NAME, NAME, bold=True, anchor="lm")

    y = 80
    for line in promo.title:
        c.text(_LEFT, y, line, SIZE_VALUE, NAME, bold=True, anchor="la")
        y += SIZE_VALUE + PX["space-2"]
    y += PX["space-2"]
    for line in promo.note:
        c.text(_LEFT, y, line, SIZE_BODY, TEXT, anchor="la")
        y += SIZE_BODY + PX["space-2"]
    y = promo.height / SCALE - PX["space-3"] - PX["space-2"]
    for line in reversed(_CREDIT):
        c.text(_LEFT, y, line, SIZE_NOTE, MUTED, anchor="ls")
        y -= SIZE_NOTE + PX["space-1"]

    cards = [_card(sample) for sample in promo.cards]
    left = promo.height - sum(i.height for i in cards)
    gap = min(PX["space-3"] * SCALE, left // (len(cards) + 1))
    top = (left - gap * (len(cards) - 1)) // 2
    for image in cards:
        mask = Image.new("L", image.size, 0)
        corner = (0, 0, image.width - 1, image.height - 1)
        ImageDraw.Draw(mask).rounded_rectangle(
            corner, PX["radius-md"] * SCALE, fill=255
        )
        c.image.paste(image, (CARD_X * SCALE, top), mask)
        top += image.height + gap
    out = io.BytesIO()
    c.image.save(out, "PNG", optimize=True)
    return out.getvalue()


def main() -> None:
    for name, promo in PROMOS.items():
        (OUT / name).write_bytes(draw(promo))
    _SITE_OG.write_bytes((OUT / "og.png").read_bytes())
    print(f"{len(PROMOS)}장: {OUT}")


if __name__ == "__main__":
    main()
