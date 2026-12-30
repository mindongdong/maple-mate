"""기존 서버에 한 번 올리는 개편 안내 (#275). 글과 버튼은 봇이 보내는 메시지에서 그대로 가져온다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/renewal-notice/draw.py
"""

import asyncio
import importlib.util
import re
from pathlib import Path

import discord
from PIL import Image

from maple_mate.bot.canvas import ACCENT, IMG_BG, MUTED, NAME, SCALE, TEXT, Canvas
from maple_mate.news.service import Place
from maple_mate.onboarding.renewal_notice import _message

HERE = Path(__file__).resolve().parent
LINK = (201, 205, 251)  # 디스코드가 명령 링크에 쓰는 색
FIELD = (30, 31, 34)


def _shared():
    """디스코드 화면을 흉내 내는 부품은 카드 변형 시안의 것을 쓴다."""
    path = HERE.parent / "card-variants" / "draw.py"
    spec = importlib.util.spec_from_file_location("card_variants_draw", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


chat = _shared()


def _line(c: Canvas, x: float, y: float, line: str) -> None:
    for i, part in enumerate(re.split(r"(/비교)", line)):
        c.text(x, y, part, 15, LINK if i % 2 else TEXT, bold=bool(i % 2), anchor="la")
        x += c.width(part, 15, bool(i % 2))


def draw(message: dict, w: int) -> Image.Image:
    embed: discord.Embed = message["embed"]
    c = Canvas(w, 700, chat.CHAT)
    mascot = Image.open("site/public/mascot.png").convert("RGBA")
    chat.paste(c, mascot, 14, 14, 40)
    x, room = 68, w - 68 - 14
    c.text(x, 14, "메이트", 16, chat.WHITE, bold=True, anchor="la")
    c.box(x + 54, 15, x + 82, 32, 4, chat.BLURPLE)
    c.text(x + 68, 23.5, "앱", 11, chat.WHITE, bold=True, anchor="mm")

    inner = min(516, room)
    text = embed.description.replace("`/비교`", "/비교")
    lines = chat.wrap(c, text, 15, inner - 34)
    footer = chat.wrap(c, embed.footer.text or "", 12, inner - 34)
    h = 46 + len(lines) * 22 + (len(footer) * 17 + 8 if embed.footer.text else 0)
    y = 42
    c.box(x, y, x + inner, y + h, 4, ACCENT)
    c.box(x + 4, y, x + inner, y + h, 4, chat.EMBED, corners=(False, True, True, False))
    c.text(x + 18, y + 13, embed.title, 16, NAME, bold=True, anchor="la")
    for i, line in enumerate(lines):
        _line(c, x + 18, y + 39 + i * 22, line)
    if embed.footer.text:
        for i, line in enumerate(footer):
            c.text(
                x + 18,
                y + 47 + len(lines) * 22 + i * 17,
                line,
                12,
                MUTED,
                anchor="la",
            )
    y += h + 8

    *menu, first, second, link = message["view"].children
    if menu:
        c.box(x, y, x + min(400, room), y + 40, 4, FIELD)
        c.text(x + 12, y + 20, menu[0].placeholder, 14, MUTED, anchor="lm")
        c.text(x + min(400, room) - 20, y + 20, "∨", 14, MUTED, anchor="mm")
        y += 48
    row = [f"*{first.label}", second.label, f"{link.label} ↗"]
    y = chat.button_rows(c, [row], x, y, room)
    return c.image.crop((0, 0, w * SCALE, round((y + 6) * SCALE)))


async def main() -> None:
    kinds = (
        ("소식이 올라가는 서버", Place.NEWS, False, True),
        ("소식이 올라가는 서버, 업적 소식을 닫았을 때", Place.NEWS, False, False),
        ("참여자만 보던 서버", Place.PRIVATE, True, True),
        ("소식 채널이 없는 서버", Place.NOTICE, False, True),
        ("소식 없이 쓰기를 고른 서버", Place.NOTICE, False, True, True),
    )
    gap, widths = 32, (620, 390)
    sheet = Canvas(sum(widths) + gap * 3, 2400, IMG_BG)
    y = gap
    for title, *kind in kinds:
        images = [draw(_message(*kind), w) for w in widths]
        sheet.text(gap, y, title, 20, NAME, bold=True, anchor="la")
        x, y = gap, y + 36
        for image, w in zip(images, widths, strict=True):
            sheet.image.paste(image, (x * SCALE, y * SCALE))
            x += w + gap
        y += max(i.height for i in images) // SCALE + gap
    out = sheet.image.crop((0, 0, sheet.image.width, y * SCALE))
    out.save(HERE / "notice.png", optimize=True)


if __name__ == "__main__":
    asyncio.run(main())  # 버튼을 담는 View 가 이벤트 루프를 찾는다
