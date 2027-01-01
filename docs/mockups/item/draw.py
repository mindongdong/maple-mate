"""아이템 비교 시안 (#118). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/item/draw.py

`render_items` 가 새 부품인 아이템 표다. `icons/` 의 무기와 모자는 레포의 옛 시안에서 잘랐고,
보조무기, 엠블렘, 지팡이는 직접 그린 대역이다. 실제 카드는 넥슨의 장비 그림을 쓴다.
"""

import sys
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import (
    BADGE_ROW,
    DARK,
    GRADE_COLORS,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    PANEL,
    SCALE,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.tokens import PX

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "card-variants"))
import draw as base  # noqa: E402  디스코드 메시지와 시안 종이는 #97 의 것을 쓴다

S1, S2, S3, S4 = (PX[f"space-{i}"] for i in (1, 2, 3, 4))
FACE, ICON, ROW = 52, 64, 96
LEFT = S4 + 112  # 부위 이름 칸의 오른쪽 끝
TEXT_W = 70  # `레전드리` 의 폭
LINES = (12, 40, 64)  # 칸 안의 별, 잠재, 에디셔널 자리
MAIN = ("무기", "보조무기", "엠블렘")


@dataclass(frozen=True)
class Gear:
    """장비 한 개. star 0 은 적지 않는다."""

    icon: str | None
    star: int = 0
    potential: str | None = None
    additional: str | None = None


@dataclass(frozen=True)
class Wearer:
    name: str
    look: str | None
    gears: tuple[Gear | None, ...]  # 부위 차례. 끼지 않았으면 None
    me: bool = False


def render_items(
    slots: tuple[str, ...], people: list[Wearer], *, badge: str | None = None
) -> Image.Image:
    """위에 얼굴과 이름, 아래에 부위마다 한 줄. 높이는 네 명 세 줄에서도 440."""
    top = S3 + FACE + S2 + SIZE_BODY + S3
    bottom = top + len(slots) * (ROW + S2) - S2
    c = Canvas(WIDTH, bottom + (S3 + BADGE_ROW if badge else S4))
    column = (WIDTH - S4 - S2 - LEFT) / len(people)
    centers = [LEFT + column * (n + 0.5) for n in range(len(people))]
    for cx, person in zip(centers, people, strict=True):
        c.face(base.picture(person.look, "A00_E02"), cx - FACE / 2, S3, FACE)
        if person.me:
            x = cx + FACE / 2 + S1 + c.pill_width("나", SIZE_NOTE) / 2
            c.pill(x, S3, "나", SIZE_NOTE, DARK, NEUTRAL)
        name = c.fit(person.name, SIZE_BODY, True, int(column - S2))
        c.text(cx, S3 + FACE + S2, name, SIZE_BODY, NAME, bold=True)
    for i, slot in enumerate(slots):
        y, gears = top + i * (ROW + S2), [person.gears[i] for person in people]
        c.box(S4, y, WIDTH - S4, y + ROW, PX["radius-md"], IMG_BG)
        # 별이 하나도 없는 줄은 등급 두 줄만 가운데에 둔다. 첫 줄은 등급의 이름이 있어 세 줄이다
        lines = LINES if i == 0 or any(g and g.star for g in gears) else (None, 27, 51)
        if i == 0:
            c.text(S4 + S3, y + 14, slot, SIZE_SMALL, NAME, bold=True, anchor="la")
            c.text(S4 + S3, y + LINES[1] + 1, "잠재", SIZE_NOTE, MUTED, anchor="la")
            c.text(S4 + S3, y + LINES[2] + 1, "에디셔널", SIZE_NOTE, MUTED, anchor="la")
        else:
            middle = y + ROW / 2
            c.text(S4 + S3, middle, slot, SIZE_SMALL, NAME, bold=True, anchor="lm")
        for cx, gear in zip(centers, gears, strict=True):
            draw_gear(c, gear, cx, y, lines)
    if badge:
        c.badge(badge)
    return c.image


def draw_gear(c: Canvas, gear: Gear | None, cx: float, y: float, lines) -> None:
    """왼쪽에 잠재 등급 색 테두리의 그림, 오른쪽에 별과 등급 두 줄."""
    if gear is None:
        c.text(cx, y + ROW / 2, "-", SIZE_BODY, MUTED, bold=True, anchor="mm")
        return
    x, top = cx - (ICON + S2 + TEXT_W) / 2, y + (ROW - ICON) / 2
    edge = GRADE_COLORS.get(gear.potential, LINE)
    c.box(x, top, x + ICON, top + ICON, PX["radius-sm"], PANEL, outline=edge)
    if gear.icon:
        icon = Image.open(HERE / "icons" / f"{gear.icon}.png").convert("RGBA")
        zoom = max(1, (ICON - S1) * SCALE // max(icon.size))
        icon = icon.resize([v * zoom for v in icon.size], Image.Resampling.NEAREST)
        at = (
            round((x + ICON / 2) * SCALE - icon.width / 2),
            round((top + ICON / 2) * SCALE - icon.height / 2),
        )
        c.image.paste(icon, at, icon)
    x += ICON + S2
    star, *grades = lines
    if gear.star:
        c.text(x, y + star, f"{gear.star}성", SIZE_BODY, NAME, bold=True, anchor="la")
    for grade, dy in zip((gear.potential, gear.additional), grades, strict=True):
        color = GRADE_COLORS.get(grade, MUTED)
        c.text(x, y + dy, grade or "-", SIZE_SMALL, color, bold=True, anchor="la")


# ── 디스코드 메시지 ──────────────────────────────────────────────────────────

L, U, E, R = "레전드리", "유니크", "에픽", "레어"
LONG = "WWMMWWMMWWMM"
PICK = "다른 부위 고르기"
FOOTER = "09:40 기준 · NEXON Open API"


def message(w, card, *lines, picked=None, private=False) -> Image.Image:
    """카드 밑에 선택 메뉴와 `돌아가기`."""
    embed = (NEUTRAL, "\n".join([*lines, FOOTER]), None)
    top = base.message(w, card=card, embed=embed)
    c = Canvas(w, 2000, base.CHAT)
    y = base.paste(c, top, 0, 0, w) - 6
    x, right = 68, min(w - 14, 68 + 400)
    c.box(x, y, right, y + 40, 8, IMG_BG)
    c.text(x + 12, y + 20, picked or PICK, 15, TEXT if picked else MUTED, anchor="lm")
    ax, ay = (right - 20) * SCALE, (y + 20) * SCALE
    c.draw.line([(ax - 10, ay - 5), (ax, ay + 5), (ax + 10, ay - 5)], TEXT, 4)
    y = base.button_rows(c, [["돌아가기"]], x, y + 48, w)
    if private:
        c.text(x, y + 2, "나만 볼 수 있어요", 13, MUTED, anchor="la")
        y += 24
    return c.image.crop((0, 0, w * SCALE, round((y + 6) * SCALE)))


PINK = Wearer(
    "핑크빈",
    "archer",
    (Gear("bow", 22, L, L), Gear("quiver", 0, L, U), Gear("emblem_gold", 0, L, L)),
)
STONE = Wearer(
    "돌의정령",
    "warrior",
    (Gear("sword", 22, L, U), Gear("medal", 0, U, E), Gear("emblem_gold", 0, L, U)),
)
ORANGE = Wearer(
    "주황버섯",
    "thief",
    (Gear("hammer", 21, U, E), Gear("shield", 0, E, R), Gear("emblem_silver", 0, U, E)),
)
MAPLE = Wearer(
    "단풍이",
    "mage",
    (Gear("staff", 17, E, R), Gear("book", 0, U), Gear("emblem_silver", 0, R)),
    me=True,
)
FOUR = [STONE, PINK, ORANGE, MAPLE]  # 시상대의 차례 그대로, 나는 맨 뒤


def wearing(*gears: Gear | None) -> list[Wearer]:
    return [replace(p, gears=(g,)) for p, g in zip(FOUR, gears, strict=True)]


HAT = wearing(
    Gear("hat_warrior", 21, L, E),
    Gear("hat_archer", 22, L, U),
    Gear("hat_thief", 17, U, E),
    Gear("hat_warrior", 0, R),
)
HARD = [
    Wearer(LONG, None, (Gear(None, 30, L, L), Gear(None, 0, L, L), None)),
    Wearer("가나다라마바", "archer", (Gear("bow", 0, L, L), None, None), me=True),
    Wearer(
        LONG, "thief", (None, Gear("shield", 15, None, E), Gear("emblem_gold", 0, E, E))
    ),
    Wearer("예티", None, (Gear("hammer"), Gear("medal"), Gear("emblem_silver"))),
]
MISSING = "하늘 님 기록은 지금 불러올 수 없어요"
LATE = "하늘 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요"


def people_sheet() -> None:
    base.sheet(
        "people.png",
        [
            [
                ("네 명", "시상대의 세 명과 나", render_items(MAIN, FOUR), []),
                ("세 명", "", render_items(MAIN, [STONE, PINK, MAPLE]), []),
            ],
            [
                ("두 명", "앞선 사람이 오른쪽", render_items(MAIN, [MAPLE, PINK]), []),
                ("한 명", "나만 불러왔을 때", render_items(MAIN, [MAPLE]), []),
                (
                    "다른 부위",
                    "고른 부위 한 줄. 0성은 별을 적지 않는다",
                    render_items(("모자",), HAT),
                    [],
                ),
            ],
        ],
        WIDTH,
        "아이템 비교",
    )


def edge_sheet() -> None:
    w = 640
    base.sheet(
        "edge.png",
        [
            [
                (
                    "긴 이름, 그림 없음, 끼지 않은 부위, 등급 없음",
                    "",
                    render_items(MAIN, HARD),
                    [],
                ),
                (
                    "챌린저스",
                    "표시 알약은 다른 카드와 같은 자리",
                    render_items(MAIN, FOUR, badge="챌린저스"),
                    [],
                ),
                (
                    "가장 긴 부위 이름, 별도 등급도 없는 부위",
                    "",
                    render_items(
                        ("포켓 아이템",),
                        wearing(Gear("book"), Gear("book"), None, Gear("book")),
                    ),
                    [],
                ),
            ],
            [
                (
                    "한 명을 불러오지 못함",
                    "표에서 빼고 이유 한 줄",
                    message(w, render_items(MAIN, [STONE, PINK, MAPLE]), MISSING),
                    [],
                ),
                (
                    "남이 누름",
                    "같은 사람들, 본인만 보인다. 표에 없는 사람이면 `나`도 없다",
                    message(
                        w,
                        render_items(("모자",), [replace(p, me=False) for p in HAT]),
                        picked="모자",
                        private=True,
                    ),
                    [],
                ),
            ],
        ],
        WIDTH,
        "아이템 비교의 예외",
    )


def phone_sheet() -> None:
    w = 422  # 카드가 340 으로 보이는 폭
    base.sheet(
        "phone.png",
        [
            [("네 명", "", message(w, render_items(MAIN, FOUR)), [])],
            [
                (
                    "다른 부위",
                    "",
                    message(w, render_items(("모자",), HAT), picked="모자"),
                    [],
                )
            ],
            [
                (
                    "두 명, 빠진 사람",
                    "",
                    message(w, render_items(MAIN, [MAPLE, PINK]), LATE),
                    [],
                )
            ],
        ],
        w,
        "휴대폰, 카드 폭 340",
    )


if __name__ == "__main__":
    base.HERE = HERE  # sheet 가 저장하는 곳
    people_sheet()
    edge_sheet()
    phone_sheet()
