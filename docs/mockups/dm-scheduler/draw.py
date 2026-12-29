"""스케줄러 홈 시안 (#181). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/dm-scheduler/draw.py
디스코드 화면과 시안 종이는 card-variants/draw.py 의 것을 쓴다.
"""

import importlib.util
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import (
    ACCENT,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    SCALE,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
)
from maple_mate.bot.tokens import PX

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location(
    "card_variants", HERE.parent / "card-variants/draw.py"
)
common = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(common)

S1, S2, S3, S4 = common.S1, common.S2, common.S3, common.S4
BAR = 10  # 격차 막대와 같다
TOP = 100  # 머리의 높이
WIDE_MAX = 4  # 넘으면 두 칸씩
WIDE_H, WIDE_FACE = 96, 64
HALF_H, HALF_FACE = 88, 52
DATE = "12월 28일 월요일"
FOOTER = "21:04 기준 · NEXON Open API"
BUCKETS = ("일일", "주간", "보스", "길드")


@dataclass(frozen=True)
class Row:
    name: str
    left: tuple[int, ...]  # 일일, 주간, 보스, 길드의 남은 수
    done: int
    look: str | None = "archer"

    @property
    def count(self) -> int:
        return sum(self.left)

    @property
    def status(self) -> str:
        return f"{self.count}개 남음" if self.count else "다 끝냈어요"

    @property
    def note(self) -> str:
        parts = [f"{b} {n}" for b, n in zip(BUCKETS, self.left) if n]
        return " · ".join(parts) or f"완료 {self.done}개"

    @property
    def face(self):
        return common.picture(self.look, "A00_E02" if self.count else "A00_E09")


# ── 부품 ─────────────────────────────────────────────────────────────────────


def progress(c: Canvas, x1, x2, y, r: Row) -> None:
    """진행 막대. 끝낸 수 ÷ 전체. 다 끝낸 막대는 한 단계 어둡게 물러난다."""
    c.box(x1, y, x2, y + BAR, BAR / 2, LINE)
    if r.done:
        w = max(BAR, (x2 - x1) * r.done / (r.done + r.count))
        c.box(x1, y, x1 + w, y + BAR, BAR / 2, TEXT if r.count else NEUTRAL)


def name_line(c: Canvas, r: Row, x, right, y, size, color) -> None:
    c.text(right, y, r.status, size, color, bold=True, anchor="ra")
    room = right - x - c.width(r.status, size, True) - S3
    c.text(x, y, c.fit(r.name, size, True, room), size, NAME, bold=True, anchor="la")


def wide_row(c: Canvas, r: Row, y, note_w, *, tile=True, accent=False) -> None:
    """스케줄러 줄, 넓은 것. 막대 길이는 카드 안에서 모두 같다."""
    if tile:
        c.box(S4, y, WIDTH - S4, y + WIDE_H, PX["radius-md"], TILE)
    c.face(r.face, S4 + S3, y + S3, WIDE_FACE)
    x, right = S4 + S3 * 2 + WIDE_FACE, WIDTH - S4 - S3
    color = ACCENT if accent else NAME if r.count else MUTED
    name_line(c, r, x, right, y + 14, SIZE_NAME, color)
    c.text(right, y + 54, r.note, SIZE_TITLE, MUTED, anchor="ra")
    progress(c, x, right - note_w - S3, y + 63, r)


def half_row(c: Canvas, r: Row, x, y, w) -> None:
    """스케줄러 줄, 좁은 것."""
    c.box(x, y, x + w, y + HALF_H, PX["radius-md"], TILE)
    c.face(r.face, x + S2, y + (HALF_H - HALF_FACE) / 2, HALF_FACE)
    left, right = x + S2 * 2 + HALF_FACE, x + w - S3
    name_line(c, r, left, right, y + 9, SIZE_TITLE, NAME if r.count else MUTED)
    progress(c, left, right, y + 42, r)
    c.text(left, y + 59, r.note, SIZE_SMALL, MUTED, anchor="la")


# ── 카드 ─────────────────────────────────────────────────────────────────────


def home(rows: list[Row], *, badge: str | None = None) -> Image.Image:
    rows = sorted(rows, key=lambda r: -r.count)
    wide = len(rows) <= WIDE_MAX
    lines, h = (len(rows), WIDE_H) if wide else (-(-len(rows) // 2), HALF_H)
    height = TOP + lines * (h + S2) - S2 + S4
    c = Canvas(WIDTH, height + (common.BADGE_ROW - S2 if badge else 0))
    c.text(S4, 24, "오늘의 스케줄러", SIZE_TITLE, NAME, bold=True, anchor="la")
    c.text(S4, 58, DATE, SIZE_SMALL, MUTED, anchor="la")
    total = sum(r.count for r in rows)
    text, color = (f"{total}개 남음", ACCENT) if total else ("다 끝냈어요", NAME)
    c.text(WIDTH - S4, 34, text, SIZE_HERO, color, bold=True, anchor="ra")
    if wide:
        note_w = max(c.width(r.note, SIZE_TITLE, False) for r in rows)
        for i, r in enumerate(rows):
            wide_row(c, r, TOP + i * (h + S2), note_w)
    else:
        w = (WIDTH - S4 * 2 - S2) / 2
        for i, r in enumerate(rows):
            line, column = divmod(i, 2)
            half_row(c, r, S4 + column * (w + S2), TOP + line * (h + S2), w)
    common.badge_row(c, badge)
    return c.image


def detail(r: Row, info: str, sections) -> Image.Image:
    """캐릭터 상세(#182). 머리가 홈의 넓은 줄과 같다. 남은 것만 이름으로 적는다."""
    c = Canvas(WIDTH, 1600)
    c.face(r.face, S4, S4, WIDE_FACE)
    x, right = S4 + WIDE_FACE + S3, WIDTH - S4
    name_line(c, r, x, right, 22, SIZE_NAME, ACCENT)
    c.text(right, 63, info, SIZE_BODY, MUTED, anchor="ra")
    progress(c, x, right - c.width(info, SIZE_BODY, False) - S3, 70, r)
    y, w = S4 + WIDE_FACE + S4, (WIDTH - S4 * 2 - S2) / 2
    for title, due, items in sections:
        c.text(S4, y, title, SIZE_SMALL, TEXT, bold=True, anchor="la")
        if due:
            left = S4 + c.width(title, SIZE_SMALL, True)
            c.text(left, y, f" · {due}", SIZE_SMALL, MUTED, anchor="la")
        y += 30
        for i, (name, extra) in enumerate(items):
            line, column = divmod(i, 2)
            left, top = S4 + column * (w + S2), y + line * (44 + S2)
            c.box(left, top, left + w, top + 44, PX["radius-md"], TILE)
            c.text(left + S3, top + 22, name, SIZE_BODY, NAME, anchor="lm")
            left += S3 + c.width(name + " ", SIZE_BODY, False)
            c.text(left, top + 22, extra, SIZE_BODY, MUTED, anchor="lm")
        y += -(-len(items) // 2) * (44 + S2) + S3 - S2 + S1
    c.text(S4, y, f"완료 {r.done}개", SIZE_SMALL, MUTED, anchor="la")
    y += SIZE_SMALL + S4
    return c.image.crop((0, 0, c.image.width, round(y * SCALE)))


# ── 디스코드 메시지 ──────────────────────────────────────────────────────────

PICK = "캐릭터 골라서 자세히 보기"
BUTTONS = ["새로고침", "설정"]


def message(
    w, card=None, *, say="", notes=(), footer=FOOTER, color=NEUTRAL, pick=PICK, buttons
):
    """봇 DM의 메시지 한 개. 카드 밑에 안내 줄, 고르는 메뉴, 버튼이 온다."""
    c = Canvas(w, 2400, common.CHAT)
    mascot = Image.open("site/public/mascot.png").convert("RGBA")
    common.paste(c, mascot, 14, 14, 40)
    x, y = 68, 14
    room = min(550, w - x - 14)
    c.text(x, y, "메이트", 16, common.WHITE, bold=True, anchor="la")
    c.box(x + 54, y + 1, x + 82, y + 18, 4, common.BLURPLE)
    c.text(x + 68, y + 9.5, "앱", 11, common.WHITE, bold=True, anchor="mm")
    y += 28
    if say:
        c.text(x, y, say, 16, TEXT, anchor="la")
        y += 28
    if card is not None:
        y += common.paste(c, card, x, y, room) + 8
    lines = [part for note in notes for part in common.wrap(c, note, 15, room - 32)]
    if lines or footer:
        h = len(lines) * 22 + (18 if footer else 0) + 22
        widths = [c.width(line, 15, False) for line in lines]
        inner = max([*widths, c.width(footer, 12, False)]) + 32
        c.box(x, y, x + inner, y + h, 4, color)
        right = (False, True, True, False)
        c.box(x + 4, y, x + inner, y + h, 4, common.EMBED, corners=right)
        for i, line in enumerate(lines):
            c.text(x + 18, y + 12 + i * 22, line, 15, TEXT, anchor="la")
        c.text(x + 18, y + h - 26, footer, 12, MUTED, anchor="la")
        y += h + 8
    if pick:
        c.box(x, y, x + room, y + 40, 8, common.IMG_BG, outline=common.GRAY)
        c.text(x + 12, y + 20, pick, 15, TEXT, anchor="lm")
        tip = x + room - 20
        points = [(tip - 5, y + 18), (tip, y + 23), (tip + 5, y + 18)]
        c.draw.line([(a * SCALE, b * SCALE) for a, b in points], MUTED, 2 * SCALE)
        y += 48
    y = common.button_rows(c, [buttons], x, y, room)
    return c.image.crop((0, 0, w * SCALE, round((y + 6) * SCALE)))


# ── 견본 ─────────────────────────────────────────────────────────────────────

THREE = [
    Row("핑크빈", (3, 2, 3, 0), 9, "archer"),
    Row("별사탕", (2, 1, 3, 0), 9, "mage"),
    Row("초록달팽이", (0, 0, 0, 0), 11, "warrior"),
]
DONE = [
    Row("핑크빈", (0, 0, 0, 0), 17, "archer"),
    Row("별사탕", (0, 0, 0, 0), 15, "arc"),
    Row("초록달팽이", (0, 0, 0, 0), 11, "warrior"),
]
LOOKS = ["archer", "mage", "thief", "warrior", "arc", "pirate"]
NAMES = (
    "핑크빈 별사탕 돌의정령 주황버섯 슬라임 단풍이 예티 와일드보어 루팡 초록달팽이 "
    "스톤골렘 파란버섯 콜드아이 리본돼지 커즈아이 주니어발록 머쉬맘 페페 옥토퍼스 "
    "좀비버섯 스텀프 뿔버섯 크로노스 달팽이 이블아이"
).split()
LEFT = [
    (6, 3, 8, 1), (5, 3, 6, 0), (4, 2, 6, 1), (4, 2, 4, 0), (3, 2, 3, 0),
    (3, 1, 3, 0), (2, 1, 3, 0), (2, 0, 3, 0), (0, 1, 3, 0), (0, 0, 3, 0),
    (0, 0, 3, 0), (0, 1, 1, 0), (0, 0, 2, 0), (0, 0, 2, 0), (1, 0, 0, 0),
    (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 1, 0),
]  # fmt: skip


def many(count: int, working: int) -> list[Row]:
    return [
        Row(
            NAMES[i],
            LEFT[i] if i < working else (0, 0, 0, 0),
            3 + (i * 5) % 9,
            LOOKS[i % 6],
        )
        for i in range(count)
    ]


LONG = common.LONG
HARD = [
    Row(LONG, (14, 12, 12, 3), 8, "thief"),
    Row("가나다라마바", (10, 10, 12, 3), 0, None),
    Row("별사탕", (0, 0, 1, 0), 40, "mage"),
]
HARD_MANY = [
    *HARD,
    Row("다라마바사아", (0, 0, 0, 0), 41, "arc"),
    Row(LONG, (0, 0, 0, 0), 41, None),
    *many(4, 3)[2:],
]


LEFT_OVER = [
    ("일일", "오늘까지", [("유령선 EX", ""), ("스타포스 필드", ""), ("경험치 획득", "")]),
    ("주간", "", [("몬스터파크", "7/14"), ("에픽 던전", "")]),
    ("주간 보스", "수요일까지", [("루시드", "하드"), ("윌", "하드")]),
    ("월간 보스", "이달 말까지", [("검은 마법사", "하드")]),
]  # fmt: skip
RETRY = ["*다시 시도", "설정"]
EMPTY = (
    "아직 보여 줄 것이 없어요\n"
    "게임의 메이플 스케줄러에 일일·주간·보스를 등록하면 여기에 나와요"
)


def screens(w: int) -> dict[str, Image.Image]:
    """메시지 전체. 이름 → 그림."""
    old = home(THREE, badge="09:40 기준 · 지금 값이 아니에요")
    asleep = "지금은 넥슨 점검 중이라 새로 불러올 수 없어요"
    return {
        "캐릭터 1명": message(w, home(THREE[:1]), buttons=BUTTONS),
        "캐릭터 3명": message(w, home(THREE), buttons=BUTTONS),
        "캐릭터 10명": message(w, home(many(10, 8)), buttons=BUTTONS),
        "캐릭터 25명": message(w, home(many(25, 18)), buttons=BUTTONS),
        "모두 끝남": message(w, home(DONE), pick="", buttons=BUTTONS),
        "길드를 끔": message(w, home(THREE), notes=["길드 숨김"], buttons=BUTTONS),
        "알림이 꺼져 있고 길드를 끔": message(
            w,
            home(THREE),
            notes=["알림이 꺼져 있어요 · 길드 숨김"],
            buttons=["*알림 켜기", *BUTTONS],
        ),
        "별사탕만 조회 실패": message(
            w,
            home([THREE[0], THREE[2]]),
            notes=["별사탕은 지금 불러올 수 없어요"],
            buttons=BUTTONS,
        ),
        "조회 실패, 오늘 받은 값 있음": message(
            w, old, notes=[asleep], footer="NEXON Open API", pick="", buttons=RETRY
        ),
        "조회 실패, 오늘 받은 값 없음": message(
            w,
            notes=["지금은 넥슨에서 기록을 불러올 수 없어요"],
            footer="",
            color=common.RED,
            pick="",
            buttons=RETRY,
        ),
        "등록한 것이 없음": message(
            w, notes=[EMPTY], footer="", color=ACCENT, pick="", buttons=BUTTONS
        ),
        "긴 이름, 큰 수, 그림 없음": message(w, home(HARD_MANY), buttons=BUTTONS),
        "캐릭터 상세 (#182)": message(
            w,
            detail(THREE[0], "Lv.287 · 스카니아", LEFT_OVER),
            pick="핑크빈 · 8개 남음",
            buttons=["전체 보기", "새로고침"],
        ),
        "정시 알림 (#183)": message(
            w,
            home(THREE),
            say="오늘 스케줄러가 14개 남았어요",
            footer="21:00 기준 · NEXON Open API",
            buttons=BUTTONS,
        ),
    }


def main() -> None:
    def items(shown, *names):
        return [(name, "", shown[name], []) for name in names]

    sheet, pc, phone = common.sheet, screens(640), screens(360)
    sheet(
        str(HERE / "home.png"),
        [
            [
                ("캐릭터 1명", "", home(THREE[:1]), []),
                ("캐릭터 3명", "4명까지 한 줄에 하나", home(THREE), []),
                ("모두 끝남", "환호하는 얼굴. 주황은 없다", home(DONE), []),
                ("긴 이름, 큰 수, 그림 없음", "", home(HARD), []),
            ],
            [
                ("캐릭터 10명", "5명부터 한 줄에 둘", home(many(10, 8)), []),
                ("긴 이름, 큰 수, 그림 없음, 7명", "", home(HARD_MANY), []),
            ],
            [("캐릭터 25명", "", home(many(25, 18)), [])],
        ],
        WIDTH,
        "스케줄러 홈",
    )
    sheet(
        str(HERE / "home-states.png"),
        [
            items(pc, "길드를 끔", "모두 끝남"),
            items(pc, "알림이 꺼져 있고 길드를 끔", "별사탕만 조회 실패"),
            items(
                pc,
                "조회 실패, 오늘 받은 값 있음",
                "조회 실패, 오늘 받은 값 없음",
                "등록한 것이 없음",
            ),
        ],
        640,
        "스케줄러 홈의 상태",
    )
    sheet(
        str(HERE / "home-phone.png"),
        [
            items(phone, "캐릭터 1명", "캐릭터 3명", "모두 끝남"),
            items(phone, "캐릭터 10명", "긴 이름, 큰 수, 그림 없음"),
            items(phone, "캐릭터 25명", "조회 실패, 오늘 받은 값 없음"),
            items(phone, "알림이 꺼져 있고 길드를 끔", "조회 실패, 오늘 받은 값 있음"),
        ],
        360,
        "휴대폰 폭 360",
    )
    sheet(
        str(HERE / "home-next.png"),
        [items(pc, "캐릭터 상세 (#182)"), items(pc, "정시 알림 (#183)")],
        640,
        "같은 모양으로 이어지는 화면",
    )


if __name__ == "__main__":
    main()
