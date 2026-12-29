"""카드 공통 부품의 전후 그림 (#295). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/card-parts/draw.py
"""

from __future__ import annotations

from pathlib import Path

from maple_mate.bot.canvas import (
    ACCENT,
    BADGE_BG,
    CHALLENGERS,
    DARK,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NOTE,
    SIZE_SMALL,
    SIZE_TITLE,
    SIZE_VALUE,
    STAND,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.card_parts import corner_badge, exp_bar, name_tag, title_row
from maple_mate.bot.tokens import COLOR

LONG = "WWMMWWMMWWMM"  # 가장 넓은 영문 12자
STALE = "챌린저스 · 12월 28일 09:40 기준 · 지금 값이 아니에요"
CENTERS = (140, 390, 640)
ROOM = 236


def old_names() -> Canvas:
    """지금 시상대의 바닥선 아래."""
    c = Canvas(WIDTH, 104)
    people = (("2위", "돌의정령", "지우"), ("1위", "핑크빈", "서준 (나)"))
    for x, (rank, name, owner) in zip(CENTERS, (*people, ("3위", LONG, LONG))):
        color = ACCENT if rank == "1위" else MUTED
        c.text(x, 13, rank, SIZE_NOTE, color, bold=True)
        c.text(x, 35, c.fit(name, SIZE_BODY, True, 210), SIZE_BODY, NAME, bold=True)
        c.text(x, 62, c.fit(owner, SIZE_NOTE, False, 210), SIZE_NOTE, MUTED)
    return c


def new_names() -> Canvas:
    c = Canvas(WIDTH, 168)
    left, center, right = CENTERS
    name_tag(c, left, 14, ROOM, owner="지우", name="돌의정령", rank="2위")
    first = {"rank": "1위", "accent": True, "mine": True}
    name_tag(c, center, 14, ROOM, owner="서준", name="핑크빈", **first)
    name_tag(c, right, 14, ROOM, owner=LONG, name=LONG[::-1], rank="3위", mine=True)
    name_tag(c, left, 94, ROOM, owner="단풍이", name="단풍이", rank="공동 3위")
    name_tag(c, center, 94, ROOM, owner="민지", name="단풍이")
    name_tag(c, right, 94, ROOM, owner="단풍이", name="단풍이")
    return c


def old_title() -> Canvas:
    """지금은 화면 이름이 없고 표시는 카드 맨 아래 가운데에 있다."""
    c = Canvas(WIDTH, 64)
    c.badge(STALE)
    return c


def new_title() -> Canvas:
    c = Canvas(WIDTH, 64 * 4)
    rows = (
        ("전투력", {}),
        ("강화 운", {"note": "최근 7일 · 재미로 봐요", "stale": True}),
        ("전투력 전체 순위", {"challengers": True, "count": 13, "stale": True}),
    )
    for i, (title, extra) in enumerate(rows):
        row = Canvas(WIDTH, 64)
        title_row(row, title, **extra)
        c.image.paste(row.image, (0, i * 64 * SCALE))
    alone = Canvas(WIDTH, 64)
    corner_badge(alone, "챌린저스")
    c.image.paste(alone.image, (0, 3 * 64 * SCALE))
    return c


def bars() -> Canvas:
    c = Canvas(WIDTH, 60)
    for x, ratio, color in (
        (24, 0, TEXT),
        (212, 0.01, TEXT),
        (400, 0.54, TEXT),
        (588, 1, ACCENT),
    ):
        exp_bar(c, x, x + 168, 14, ratio, color)
        c.text(x, 34, f"{ratio:.0%}", SIZE_SMALL, MUTED, anchor="la")
    return c


def stands() -> Canvas:
    """단상 색과 새 크기. 왼쪽이 지금, 오른쪽이 새 값."""
    c = Canvas(WIDTH, 110)
    boxes = (
        (24, LINE, SIZE_SMALL),
        (276, STAND, SIZE_VALUE),
        (528, ACCENT, SIZE_VALUE),
    )
    for x, fill, size in boxes:
        c.box(x, 14, x + 228, 96, 8, fill, corners=(True, True, False, False))
        color = DARK if fill == ACCENT else NAME
        c.text(x + 114, 55, "4억 1050만", size, color, bold=True, anchor="mm")
    return c


def shapes() -> Canvas:
    c = Canvas(WIDTH, 100)
    for i in range(5):
        c.star(44 + i * 28, 50, 12, COLOR["starforce"] if i < 3 else LINE)
    c.arrow_down(220, 44, MUTED)
    c.box(300, 30, 560, 70, 8, STAND)
    c.outlined(430, 20, "역전!", SIZE_MOMENT, ACCENT)
    c.pill(670, 32, "챌린저스", SIZE_BODY, CHALLENGERS, BADGE_BG)
    return c


def main() -> None:
    parts = (
        ("이름표, 지금", old_names()),
        ("이름표, 새 부품", new_names()),
        ("제목과 표시, 지금", old_title()),
        ("제목 줄, 새 부품", new_title()),
        ("경험치 막대", bars()),
        ("단상 색과 숫자 크기, 지금과 새 값", stands()),
        ("작은 도형", shapes()),
    )
    pad, head = 32, 40
    height = sum(c.image.height // SCALE + head + 20 for _, c in parts) + pad
    page = Canvas(WIDTH + pad * 2, height, IMG_BG)
    y = pad
    for label, c in parts:
        page.text(pad, y, label, SIZE_TITLE, TEXT, bold=True, anchor="la")
        page.image.paste(c.image, (pad * SCALE, (y + head) * SCALE))
        y += head + c.image.height // SCALE + 20
    Path(__file__).with_name("parts.png").write_bytes(page.png())


if __name__ == "__main__":
    main()
