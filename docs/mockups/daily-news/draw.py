"""일일 소식 시안 (#126). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/daily-news/draw.py
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import (
    ACCENT,
    BADGE_ROW,
    LINE,
    MUTED,
    NAME,
    SCALE,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
)
from maple_mate.bot.tokens import PX

# 디스코드 화면을 흉내 내는 부분은 카드 변형 시안의 것을 그대로 쓴다
sys.path.insert(0, str(Path(__file__).parents[1] / "card-variants"))
from draw import BLURPLE, CHAT, EMBED, WHITE, button_rows, paste, picture, sheet, wrap

S2, S3, S4 = (PX[f"space-{i}"] for i in (2, 3, 4))
FACE, ROW = 52, 72
MAX_ROWS = 10


@dataclass(frozen=True)
class Star:
    """소식의 주인공 한 명. feats 는 레벨 → 전투력 → 유니온 순서로 최대 3개."""

    name: str  # 서버 별명
    look: str | None  # 캐릭터 그림. None 이면 실루엣
    feats: tuple[str, ...]


def jumping(look: str | None):
    """뛰는 그림은 궁수만 있다. 다른 직업은 서 있는 그림으로 대신한다."""
    return picture(look, "A06_E09" if look == "archer" else "A00_E09")


# ── 카드 ─────────────────────────────────────────────────────────────────────


def one(star: Star, *, badge=None):
    """한 명. 즉시 카드(강화·레전드리·파괴)와 같은 틀이다."""
    floor = 216
    c = Canvas(WIDTH, 236 + (BADGE_ROW if badge else 0))
    c.character(jumping(star.look), 150, floor, zoom=2.5, half=44, height=78)
    x, room = 290, WIDTH - 290 - S4
    feats = f"{' · '.join(star.feats)} 달성!"  # 세 가지가 가장 길 때도 한 줄이다
    c.text(x, 80, feats, SIZE_TITLE, ACCENT, bold=True, anchor="la")
    name = c.fit(star.name, SIZE_HERO, True, room)
    c.text(x, 116, name, SIZE_HERO, NAME, bold=True, anchor="la")
    if badge:
        c.badge(badge)
    return c.image


def together(stars: list[Star], *, badge=None):
    """두세 명. 역전 카드처럼 바닥선 위에 나란히 선다."""
    floor, lines = 254, max(len(s.feats) for s in stars)
    centers = {2: (234, 546), 3: (138, 390, 642)}[len(stars)]
    height = floor + 56 + lines * 32 + S3
    c = Canvas(WIDTH, height + (BADGE_ROW if badge else 0))
    c.box(40, floor - 1, 740, floor + 2, 1, LINE)
    for star, x in zip(stars, centers, strict=True):
        image = picture(star.look, "A00_E09")
        c.character(image, x, floor, zoom=3, half=42, height=78)
        name = c.fit(star.name, SIZE_NAME, True, 236)
        c.text(x, floor + 14, name, SIZE_NAME, NAME, bold=True)
        for i, feat in enumerate(star.feats):
            c.text(x, floor + 54 + i * 32, feat, SIZE_TITLE, TEXT, bold=True)
    if badge:
        c.badge(badge)
    return c.image


def rows(stars: list[Star], *, badge=None):
    """네 명부터. 순위 얼굴 칸에서 순위를 뺀 줄을 한 줄에 한 명씩."""
    stars = stars[:MAX_ROWS]
    bottom = S4 + len(stars) * (ROW + S2) - S2
    c = Canvas(WIDTH, bottom + (S3 + BADGE_ROW if badge else S4))
    for i, star in enumerate(stars):
        y = S4 + i * (ROW + S2)
        c.box(S4, y, WIDTH - S4, y + ROW, PX["radius-md"], TILE)
        c.face(picture(star.look, "A00_E09"), S4 + 10, y + 10, FACE)
        left, right, middle = S4 + 10 + FACE + S3, WIDTH - S4 - S3, y + ROW / 2
        feats = " · ".join(star.feats)
        c.text(right, middle, feats, SIZE_TITLE, TEXT, bold=True, anchor="rm")
        room = right - c.width(feats, SIZE_TITLE, True) - S3 - left
        name = c.fit(star.name, SIZE_NAME, True, int(room))
        c.text(left, middle, name, SIZE_NAME, NAME, bold=True, anchor="lm")
    if badge:
        c.badge(badge)
    return c.image


def card(stars: list[Star], *, badge=None):
    if len(stars) == 1:
        return one(stars[0], badge=badge)
    return (together if len(stars) <= 3 else rows)(stars, badge=badge)


# ── 디스코드 메시지 ──────────────────────────────────────────────────────────

FOOTER = "10:00 기준 · NEXON Open API"


def message(w: int, embeds, buttons=("*비교하기", "내 설정")):
    """embeds = (제목, 글, 카드)의 목록. 폭 w 는 논리 픽셀."""
    c = Canvas(w, 2400, CHAT)
    mascot = Image.open("site/public/mascot.png").convert("RGBA")
    paste(c, mascot, 14, 14, 40)
    x, y = 68, 14
    room = min(516, w - x - 14)
    c.text(x, y, "메이트", 16, WHITE, bold=True, anchor="la")
    c.box(x + 54, y + 1, x + 82, y + 18, 4, BLURPLE)
    c.text(x + 68, y + 9.5, "앱", 11, WHITE, bold=True, anchor="mm")
    y += 28
    for title, text, image in embeds:
        inner = room - 32
        lines = wrap(c, text, 15, inner)
        picture_h = inner * image.height / image.width + 12 if image else 0
        h = 14 + 26 + len(lines) * 22 + 8 + picture_h + 26
        c.box(x, y, x + room, y + h, 4, ACCENT)
        c.box(x + 4, y, x + room, y + h, 4, EMBED, corners=(False, True, True, False))
        c.text(x + 18, y + 14, title, 16, WHITE, bold=True, anchor="la")
        for i, line in enumerate(lines):
            c.text(x + 18, y + 40 + i * 22, line, 15, TEXT, anchor="la")
        if image:
            paste(c, image, x + 18, y + 48 + len(lines) * 22, inner)
        c.text(x + 18, y + h - 26, FOOTER, 12, MUTED, anchor="la")
        y += h + 8
    y = button_rows(c, [buttons], x, y, room)
    return c.image.crop((0, 0, w * SCALE, round((y + 6) * SCALE)))


# ── 예시 ─────────────────────────────────────────────────────────────────────

SOLO = Star("민지", "archer", ("Lv.288",))
MANY = Star("민지", "archer", ("Lv.280", "전투력 5억", "유니온 9,000"))
THREE = [
    Star("민지", "archer", ("Lv.288",)),
    Star("하늘", "warrior", ("Lv.286",)),
    Star("지우", "arc", ("유니온 10,000",)),
]
MIXED = [MANY, Star("하늘", "warrior", ("Lv.286",)), THREE[2]]
FIVE = [
    Star("민지", "archer", ("Lv.288",)),
    Star("하늘", "warrior", ("Lv.286", "전투력 5억")),
    Star("서연", "mage", ("Lv.270",)),
    Star("도윤", "pirate", ("전투력 3억",)),
    Star("지우", "arc", ("유니온 10,000",)),
]
TWELVE = [
    Star("민지", "archer", ("Lv.288",)),
    Star("수찬", "thief", ("Lv.287",)),
    Star("하늘", "warrior", ("Lv.286", "전투력 5억")),
    Star("유나", "mage", ("Lv.285",)),
    Star("태오", "pirate", MANY.feats),
    Star("서연", "arc", ("Lv.270",)),
    Star("도윤", "warrior", ("Lv.260", "유니온 8,000")),
    Star("가온", "archer", ("전투력 3억",)),
    Star("지우", "arc", ("유니온 10,000",)),
    Star("은호", "thief", ("유니온 9,000",)),
    Star("다온", "mage", ("유니온 8,000",)),
    Star("라임", "pirate", ("유니온 8,000",)),
]
LONG = "WWMMWWMMWWMMWWMMWWMMWWMMWWMMWWMM"  # 별명 상한 32자
LONG_KO = "주말에는메이플만하는우리서버길드마스터"
FULL = ("Lv.300", "전투력 10억", "유니온 12,000")
HARD = [
    Star(LONG, "warrior", FULL),
    Star(LONG_KO, None, FULL),
    Star("민지", "archer", ("Lv.288",)),
    Star(LONG_KO, "arc", ("유니온 12,000",)),
    Star("하늘", None, ("전투력 10억",)),
]
CHALLENGERS = [Star("서연", "mage", ("Lv.281",)), Star("하늘", "warrior", ("Lv.280",))]
C = "챌린저스"

TITLE = "오늘의 소식"
SAY_ONE = "민지 님 Lv.288 달성!\n함께하는 친구 중 두 번째예요"
SAY_ALONE = "민지 님 Lv.288 달성!\n다음 기록도 응원할게요"
SAY_MANY = "민지 님이 새 기록을 3개나 세웠어요\n함께 축하해 주세요!"


def say(count: int, rest: str = "함께 축하해 주세요!") -> str:
    return f"친구 {count}명이 새 기록을 세웠어요\n{rest}"


def screens(w: int):
    """(제목, 설명, 메시지)"""
    text = "\n".join(f"{s.name} 님 {' · '.join(s.feats)}" for s in THREE)
    return [
        ("1명", "", message(w, [(TITLE, SAY_ONE, card([SOLO]))])),
        ("참여 1명", "", message(w, [(TITLE, SAY_ALONE, card([SOLO]))])),
        ("한 사람이 여러 건", "", message(w, [(TITLE, SAY_MANY, card([MANY]))])),
        ("3명", "", message(w, [(TITLE, say(3), card(THREE))])),
        ("5명", "", message(w, [(TITLE, say(5), card(FIVE))])),
        (
            "12명",
            "",
            message(w, [(TITLE, say(12, "다온 님 외 1명도 해냈어요"), card(TWELVE))]),
        ),
        (
            "본서버와 챌린저스",
            "",
            message(
                w,
                [
                    (TITLE, say(3), card(THREE)),
                    (f"챌린저스 {TITLE}", say(2), card(CHALLENGERS, badge=C)),
                ],
            ),
        ),
        ("카드를 못 그렸을 때", "", message(w, [(TITLE, say(3, text), None)])),
    ]


def cards_sheet() -> None:
    sheet(
        "../daily-news/cards.png",
        [
            [
                ("1명", "즉시 카드와 같은 틀", card([SOLO]), []),
                ("한 사람이 여러 건", "첫 줄에 모두 적는다", card([MANY]), []),
                ("2명", "역전 카드처럼 나란히", card(THREE[:2]), []),
                ("3명", "", card(THREE), []),
            ],
            [
                ("3명, 한 사람이 여러 건", "한 사람은 한 자리", card(MIXED), []),
                ("5명", "네 명부터 얼굴 줄", card(FIVE), []),
                ("12명", "10명까지 그리고 나머지는 글로", card(TWELVE), []),
            ],
        ],
        WIDTH,
        "일일 소식 카드",
    )


def edges_sheet() -> None:
    sheet(
        "../daily-news/edges.png",
        [
            [
                ("긴 별명과 큰 숫자, 1명", "", card(HARD[:1]), []),
                ("그림 없음, 1명", "그 자리만 실루엣", card(HARD[1:2]), []),
                ("긴 별명과 그림 없음, 3명", "", card(HARD[:3]), []),
                ("긴 별명과 그림 없음, 5명", "", card(HARD), []),
            ],
            [
                ("챌린저스 1명", "", card(CHALLENGERS[:1], badge=C), []),
                ("챌린저스 2명", "", card(CHALLENGERS, badge=C), []),
                ("챌린저스 5명", "", card(FIVE, badge=C), []),
            ],
        ],
        WIDTH,
        "일일 소식 카드의 예외",
    )


def screen_sheet(name: str, w: int, title: str, columns) -> None:
    items = [(*screen, []) for screen in screens(w)]
    sheet(
        f"../daily-news/{name}", [[items[i] for i in col] for col in columns], w, title
    )


if __name__ == "__main__":
    cards_sheet()
    edges_sheet()
    screen_sheet(
        "messages.png", 600, "일일 소식 메시지", [(0, 1, 2, 7), (3, 4), (5, 6)]
    )
    screen_sheet("phone.png", 360, "휴대폰 폭 360", [(0, 1, 2), (3, 4, 7), (5,), (6,)])
