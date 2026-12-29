"""카드 변형과 상태 화면 시안 (#97). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/card-variants/draw.py
"""

from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import (
    ACCENT,
    BADGE_BG,
    CHALLENGERS,
    DARK,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    SCALE,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NOTE,
    SIZE_SMALL,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from maple_mate.bot.tokens import PX

HERE = Path(__file__).parent
CHARACTERS = Path("site/scripts/characters")
S1, S2, S3, S4 = (PX[f"space-{i}"] for i in (1, 2, 3, 4))
CELL_H, FACE = 72, 52
BADGE_ROW = SIZE_NOTE + S2 * 2 + S3  # 알약 높이 + 위 간격
STALE = "12월 28일 09:40 기준 · 지금 값이 아니에요"
BOTH = f"챌린저스 · {STALE}"

# 디스코드 화면을 흉내 내는 색
CHAT, EMBED, BLURPLE, GRAY, RED = (
    (49, 51, 56),
    (43, 45, 49),
    (88, 101, 242),
    (78, 80, 88),
    (237, 66, 69),
)
WHITE = (255, 255, 255)


@dataclass(frozen=True)
class Person:
    name: str
    value: str
    look: str | None  # 캐릭터 그림. None 이면 실루엣
    rank: int
    owner: str = ""
    ratio: float = 1
    tied: bool = False
    me: bool = False


def picture(look: str | None, pose: str):
    if look is None:
        return None
    # 없는 자세는 있는 그림으로 대신한다
    for path in (
        CHARACTERS / f"{look}_{pose}.png",
        *sorted(CHARACTERS.glob(f"{look}_{pose.split('_')[0]}_*.png")),
    ):
        if path.exists():
            return load_character(path.read_bytes())
    raise FileNotFoundError(look, pose)


def badge_row(c: Canvas, text: str | None) -> None:
    """표시 알약은 어느 카드든 맨 아래 가운데."""
    if text:
        y = c.image.height / SCALE - S3 - (SIZE_NOTE + S2 * 2)
        c.pill(WIDTH / 2, y, text, SIZE_NOTE, CHALLENGERS, BADGE_BG)


# ── 카드 ─────────────────────────────────────────────────────────────────────


def solo(name, detail, label, value, *, caption="", look=None, badge=None):
    base = 304  # 바닥선
    height = base + S4 + (40 if caption else 0) + (BADGE_ROW if badge else 0)
    c = Canvas(WIDTH, height)
    c.character(picture(look, "A00_E02"), 212, base, zoom=3.5, half=42, height=80)
    c.box(64, base, 360, base + 3, 1, LINE)
    x, room = 408, WIDTH - 408 - S4
    c.text(
        x,
        84,
        c.fit(name, SIZE_HERO, True, room),
        SIZE_HERO,
        NAME,
        bold=True,
        anchor="la",
    )
    c.text(x, 129, detail, SIZE_BODY, TEXT, anchor="la")
    c.text(x, 186, label, SIZE_SMALL, MUTED, anchor="la")
    c.text(x, 212, value, SIZE_HERO, NAME, bold=True, anchor="la")
    if caption:
        c.text(WIDTH / 2, base + 24, caption, SIZE_SMALL, TEXT)
    badge_row(c, badge)
    return c.image


def cell(c: Canvas, p: Person, x: float, y: float, w: float) -> None:
    """순위 얼굴 칸. 공동 순위는 `공동`을 숫자 위에 작게 올린다."""
    c.box(x, y, x + w, y + CELL_H, PX["radius-md"], TILE)
    color, cx = ACCENT if p.rank == 1 else MUTED, x + 21
    size = SIZE_TITLE if p.rank < 100 else SIZE_SMALL
    if p.tied:
        c.text(cx, y + 24, "공동", SIZE_NOTE, color, bold=True, anchor="mm")
        c.text(cx, y + 47, str(p.rank), size, color, bold=True, anchor="mm")
    else:
        c.text(cx, y + CELL_H / 2, str(p.rank), size, color, bold=True, anchor="mm")
    c.face(picture(p.look, "A00_E02"), x + 42, y + 10, FACE)
    left, right = x + 104, x + w - S2
    if p.me:
        half = c.width("나", SIZE_NOTE, True) / 2 + 12
        c.pill(right - half, y + S2, "나", SIZE_NOTE, DARK, NEUTRAL)
        right -= half * 2 + S1
    name = c.fit(p.name, SIZE_BODY, True, int(right - left))
    c.text(left, y + 12, name, SIZE_BODY, NAME, bold=True, anchor="la")
    c.text(left, y + 41, p.value, SIZE_NOTE, MUTED, anchor="la")


def cell_rows(c: Canvas, people: list[Person], y: float) -> None:
    """시상대 아래. 한 줄에 세 칸, 모자란 줄은 가운데로 모은다."""
    w = (WIDTH - S4 * 2 - S2 * 2) / 3
    for start in range(0, len(people), 3):
        row = people[start : start + 3]
        x = (WIDTH - len(row) * w - (len(row) - 1) * S2) / 2
        for i, p in enumerate(row):
            cell(c, p, x + i * (w + S2), y, w)
        y += CELL_H + S2


def rank_page(title: str, count: int, people: list[Person], *, badge=None):
    """전체 순위 한 쪽. 두 줄로 나눠 왼쪽 줄부터 채운다."""
    per_column = -(-len(people) // 2)
    top = 68
    height = (
        top + per_column * (CELL_H + S2) - S2 + S4 + (BADGE_ROW - S2 if badge else 0)
    )
    c = Canvas(WIDTH, height)
    c.text(S4, 24, title, SIZE_TITLE, NAME, bold=True, anchor="la")
    x = S4 + c.width(title, SIZE_TITLE, True) + 10
    c.text(x, 30, f"{count}명", SIZE_SMALL, MUTED, anchor="la")
    w = (WIDTH - S4 * 2 - S2) / 2
    for i, p in enumerate(people):
        column, row = divmod(i, per_column)
        cell(c, p, S4 + column * (w + S2), top + row * (CELL_H + S2), w)
    badge_row(c, badge)
    return c.image


def podium(first, second, third, *, cells=(), badge=None):
    """parts.png 의 시상대 그대로. 아래에 얼굴 칸과 표시 알약이 붙는 자리만 새로 본다."""
    floor, w, gap = 350, 170, 44
    rows = -(-len(cells) // 3)
    extra = rows * (CELL_H + S2) - S2 + S4 if rows else 0
    c = Canvas(WIDTH, 450 + extra + (BADGE_ROW - S2 if badge else 0))
    left = (WIDTH - 3 * w - 2 * gap) / 2
    for slot, p, pose in (
        (2, third, "A02.1_E02"),
        (0, second, "A02.1_E01"),
        (1, first, "A02.1_E09"),
    ):
        x, top = left + slot * (w + gap), floor - round(46 + 74 * p.ratio)
        cx, one = x + w / 2, p.rank == 1
        c.character(
            picture(p.look, pose),
            cx,
            top + 3,
            zoom=3,
            half=40,
            height=int((top - 5) / 3),
        )
        c.box(
            x,
            top,
            x + w,
            floor,
            PX["radius-sm"],
            ACCENT if one else LINE,
            corners=(True, True, False, False),
        )
        c.text(cx, top + 12, p.value, SIZE_SMALL, DARK if one else NAME, bold=True)
        rank = f"{'공동 ' if p.tied else ''}{p.rank}위"
        c.text(cx, floor + 13, rank, SIZE_NOTE, ACCENT if one else MUTED, bold=True)
        c.text(
            cx,
            floor + 35,
            c.fit(p.name, SIZE_BODY, True, w + gap - 4),
            SIZE_BODY,
            NAME,
            bold=True,
        )
        c.text(cx, floor + 62, p.owner + (" (나)" if p.me else ""), SIZE_NOTE, MUTED)
    c.box(34, floor, WIDTH - 34, floor + 3, 1, LINE)
    cell_rows(c, list(cells), 450)
    badge_row(c, badge)
    return c.image


# ── 디스코드 메시지 ──────────────────────────────────────────────────────────


def wrap(c: Canvas, text: str, size: int, limit: float) -> list[str]:
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split(" "):
            joined = f"{line} {word}".strip()
            if line and c.width(joined, size, False) > limit:
                lines.append(line)
                line = word
            else:
                line = joined
        lines.append(line)
    return lines


def paste(c: Canvas, image, x, y, w) -> float:
    """논리 폭 w 로 붙이고 논리 높이를 돌려준다."""
    h = w * image.height / image.width
    size = (round(w * SCALE), round(h * SCALE))
    fitted = (
        image if image.size == size else image.resize(size, Image.Resampling.LANCZOS)
    )
    c.image.paste(
        fitted,
        (round(x * SCALE), round(y * SCALE)),
        fitted if fitted.mode == "RGBA" else None,
    )
    return h


def button_rows(c: Canvas, rows, x, y, limit) -> float:
    """`*` 로 시작하는 이름이 파랑 버튼이다."""
    for row in rows:
        left = x
        for text in row:
            blue = text.startswith("*")
            text = text.lstrip("*")
            w = c.width(text, 14, True) + 32
            if left > x and left + w > x + limit:
                left, y = x, y + 40
            c.box(left, y, left + w, y + 32, 8, BLURPLE if blue else GRAY)
            c.text(left + w / 2, y + 16, text, 14, WHITE, bold=True, anchor="mm")
            left += w + 8
        y += 40
    return y


def message(w, *, card=None, embed=None, buttons=(), private=False):
    """디스코드 메시지 한 개. embed = (줄 색, 글, 이모지 이름). 폭 w 는 논리 픽셀."""
    c = Canvas(w, 1400, CHAT)
    mascot = Image.open("site/public/mascot.png").convert("RGBA")
    paste(c, mascot, 14, 14, 40)
    x, y = 68, 14
    room = w - x - 14
    c.text(x, y, "메이트", 16, WHITE, bold=True, anchor="la")
    c.box(x + 54, y + 1, x + 82, y + 18, 4, BLURPLE)
    c.text(x + 68, y + 9.5, "앱", 11, WHITE, bold=True, anchor="mm")
    y += 28
    if card is not None:
        y += paste(c, card, x, y, min(550, room)) + 8
    if embed:
        color, text, emoji = embed
        icon = 30 if emoji else 0
        lines = wrap(c, text, 15, min(516, room) - 32 - icon)
        inner = max(c.width(line, 15, False) for line in lines) + 32 + icon
        h = len(lines) * 22 + 22
        c.box(x, y, x + inner, y + h, 4, color)
        c.box(x + 4, y, x + inner, y + h, 4, EMBED, corners=(False, True, True, False))
        if emoji:
            gif = Image.open(f"maple_mate/bot/assets/emoji/mate_{emoji}.gif")
            paste(c, gif.convert("RGBA"), x + 14, y + 10, 24)
        for i, line in enumerate(lines):
            c.text(x + 18 + icon, y + 13 + i * 22, line, 15, TEXT, anchor="la")
        y += h + 8
    y = button_rows(c, buttons, x, y, room)
    if private:
        c.text(x, y + 2, "나만 볼 수 있어요", 13, MUTED, anchor="la")
        y += 24
    return c.image.crop((0, 0, w * SCALE, round((y + 6) * SCALE)))


# ── 시안 종이 ────────────────────────────────────────────────────────────────


def sheet(name: str, columns, width: int, title: str) -> None:
    """columns = 줄마다 (제목, 설명, 그림, 버튼 줄들)."""
    pad, gap = 40, 40
    c = Canvas(pad * 2 + len(columns) * width + (len(columns) - 1) * gap, 5200, IMG_BG)
    c.text(pad, 36, title, SIZE_HERO, NAME, bold=True, anchor="la")
    bottom = 0
    for i, column in enumerate(columns):
        x, y = pad + i * (width + gap), 104
        for head, note, image, buttons in column:
            c.text(x, y, head, SIZE_TITLE, NAME, bold=True, anchor="la")
            y += 36
            if note:
                c.text(x, y, note, SIZE_SMALL, MUTED, anchor="la")
                y += 32
            y += paste(c, image, x, y + 4, image.width / SCALE) + 14
            y = button_rows(c, buttons, x, y, width) + 32
        bottom = max(bottom, y)
    c.image = c.image.crop((0, 0, c.image.width, round(bottom * SCALE)))
    c.image.save(HERE / name, optimize=True)  # 색을 줄이면 빨강과 주황이 섞인다


FIELDS = ["*전투력", "레벨", "강화 운", "아이템"]
LONG = "WWMMWWMMWWMM"  # 가장 넓은 영문 12자
BIG = "1234억 5678만"

TOP3 = (
    Person("핑크빈", "4억 8210만", "archer", 1, "수찬"),
    Person("돌의정령", "4억 1050만", "warrior", 2, "지우", 0.85),
    Person("주황버섯", "3억 2400만", "thief", 3, "하늘", 0.67),
)
NAMES = "핑크빈 돌의정령 주황버섯 슬라임 별사탕 단풍이 예티 초록달팽이 와일드보어 루팡".split()
POWERS = "4억 8210만|4억 1050만|3억 2400만|3억 380만|2억 9100만|2억 8700만|2억 4100만|1억 9800만|1억 5200만|9870만".split(
    "|"
)
FACES = [
    "archer",
    "warrior",
    "thief",
    "pirate",
    "arc",
    "mage",
    "warrior",
    "thief",
    "archer",
    "pirate",
]
TEN = [
    Person(n, v, look, i + 1, me=n == "단풍이")
    for i, (n, v, look) in enumerate(zip(NAMES, POWERS, FACES, strict=True))
]
SECOND = [
    Person(n, v, look, i + 11, me=i == 3)
    for i, (n, v, look) in enumerate(
        zip(
            "스톤골렘 파란버섯 콜드아이 단풍이 리본돼지 커즈아이 주니어발록 머쉬맘 페페 옥토퍼스".split(),
            "9410만 9120만 8800만 8230만 7600만 7150만 6900만 5400만 4820만 3110만".split(),
            [
                "arc",
                "pirate",
                "archer",
                "mage",
                "thief",
                "warrior",
                "arc",
                "pirate",
                "archer",
                "thief",
            ],
            strict=True,
        )
    )
]
HARD = [
    Person(LONG, BIG, "archer", 11, tied=True),
    Person("가나다라마바", BIG, "mage", 11, tied=True, me=True),
    Person("주황버섯", "3억 2400만", None, 13),
    Person("슬라임", "3억 380만", "pirate", 14),
    Person("별사탕", "2억 9100만", "arc", 15),
    Person("예티", "2억 4100만", "warrior", 16),
    Person("루팡", "2억 1000만", "thief", 17),
    Person("와일드보어", "1억 5200만", None, 18, tied=True),
    Person("초록달팽이", "1억 5200만", "archer", 18, tied=True),
    Person(LONG, "9870만", "mage", 20, tied=True),
]
ME = TEN[5]

SOLO = dict(
    name="단풍이",
    detail="Lv.285 (34%)",
    label="전투력",
    value="2억 8700만",
    look="mage",
)
INVITE = "친구가 참여하면 여기에서 함께 비교해요"


def solo_sheet() -> None:
    sheet(
        "solo.png",
        [
            [
                (
                    "참여 1명",
                    "순위가 없으니 주황도 없다",
                    solo(**SOLO, caption=INVITE),
                    [["*친구 초대하기"]],
                ),
                (
                    "이 서버에 참여하기 전",
                    "본인만 보인다",
                    solo(**SOLO, caption="참여하면 친구들과 비교할 수 있어요"),
                    [["*참여하기"]],
                ),
                (
                    "나만 값이 있을 때",
                    "문구 없이. 이유는 카드 밖에 적는다",
                    solo(**SOLO),
                    [FIELDS],
                ),
            ],
            [
                (
                    "넥슨 점검 중, 마지막 값",
                    "표시 알약은 맨 아래 가운데",
                    solo(**SOLO, caption=INVITE, badge=STALE),
                    [["*다시 시도"]],
                ),
                (
                    "가장 긴 이름과 큰 숫자",
                    "",
                    solo(
                        LONG,
                        "Lv.300 (99.999%)",
                        "전투력",
                        BIG,
                        look="thief",
                        badge="챌린저스",
                    ),
                    [],
                ),
                (
                    "그림을 받지 못했을 때",
                    "",
                    solo(**{**SOLO, "look": None}, caption=INVITE),
                    [],
                ),
            ],
        ],
        WIDTH,
        "한 명 카드",
    )


def rank_sheet() -> None:
    sheet(
        "rank.png",
        [
            [
                (
                    "10명",
                    "첫 쪽은 시상대, 4위부터 작은 칸",
                    podium(*TOP3, cells=TEN[3:]),
                    [["돌아가기"]],
                ),
                (
                    "20명, 내가 14위",
                    "내가 있는 쪽부터 열린다. 둘째 쪽부터 목록",
                    rank_page("전투력 전체 순위", 20, SECOND),
                    [["이전", "돌아가기"]],
                ),
            ],
            [
                (
                    "13명의 마지막 쪽",
                    "남은 사람만큼 카드가 낮아진다",
                    rank_page(
                        "전투력 전체 순위",
                        13,
                        [replace(p, me=False) for p in SECOND[:3]],
                    ),
                    [["이전", "돌아가기"]],
                ),
                (
                    "공동 순위, 긴 이름, 큰 숫자, 그림 없음",
                    "",
                    rank_page("전투력 전체 순위", 24, HARD),
                    [["이전", "다음", "돌아가기"]],
                ),
            ],
        ],
        WIDTH,
        "전체 순위",
    )


def badge_sheet() -> None:
    tied = [
        replace(TEN[3], rank=4, tied=True),
        replace(ME, rank=4, tied=True, value=TEN[3].value),
        replace(TEN[6], rank=6),
    ]
    pair = [
        Person("가나다라마바", BIG, "mage", 10, tied=True, me=True),
        Person("가나다라마바", BIG, None, 10, tied=True),
    ]
    sheet(
        "badge.png",
        [
            [
                ("시상대", "챌린저스", podium(*TOP3, badge="챌린저스"), []),
                (
                    "시상대와 얼굴 칸",
                    "마지막 값",
                    podium(*TOP3, cells=TEN[4:7], badge=STALE),
                    [],
                ),
            ],
            [
                (
                    "전체 순위",
                    "챌린저스의 마지막 값",
                    rank_page("전투력 전체 순위", 14, SECOND[:4], badge=BOTH),
                    [],
                ),
                (
                    "얼굴 칸의 공동 순위",
                    "`공동`을 숫자 위에 작게",
                    podium(*TOP3, cells=tied),
                    [],
                ),
                (
                    "두 자리 공동 순위와 여섯 글자 이름",
                    "내 이름은 `나` 알약 앞에서 줄인다",
                    podium(*TOP3, cells=pair),
                    [],
                ),
            ],
        ],
        WIDTH,
        "표시 알약과 공동 순위",
    )


def screens(w: int):
    """상태 화면. (제목, 설명, 메시지)"""
    asleep = "지금은 넥슨 점검 중이라 새로 불러올 수 없어요"
    missing = "민지 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요\n수아 님 외 2명은 새 캐릭터라 아직 넥슨에 기록이 없어요"
    fields = [f.lstrip("*") for f in FIELDS]
    return [
        (
            "키 없음",
            "빈 상태",
            message(
                w,
                embed=(
                    ACCENT,
                    "API 키를 한 번 등록하면 바로 비교할 수 있어요",
                    "hello",
                ),
                buttons=[["*시작하기"]],
                private=True,
            ),
        ),
        (
            "불러오는 중",
            "끝나면 사라진다",
            message(
                w,
                embed=(NEUTRAL, "친구들의 기록을 불러오고 있어요", "loading"),
                private=True,
            ),
        ),
        (
            "내 데이터 없음",
            "빈 상태. 다른 분야는 볼 수 있다",
            message(
                w,
                embed=(ACCENT, "민지 님은 새 캐릭터라 아직 넥슨에 기록이 없어요", None),
                buttons=[fields, ["*다시 시도"]],
                private=True,
            ),
        ),
        (
            "넥슨 장애, 보여 줄 값 없음",
            "오류",
            message(
                w, embed=(RED, asleep, None), buttons=[["*다시 시도"]], private=True
            ),
        ),
        (
            "일부 누락",
            "카드는 그대로, 이유는 두 줄까지",
            message(
                w, card=podium(*TOP3), embed=(NEUTRAL, missing, None), buttons=[FIELDS]
            ),
        ),
        (
            "넥슨 장애, 24시간 안의 값 있음",
            "카드에 표시 알약",
            message(
                w,
                card=podium(*TOP3, cells=TEN[4:7], badge=STALE),
                embed=(NEUTRAL, asleep, None),
                buttons=[["*다시 시도"]],
            ),
        ),
    ]


def status_sheet() -> None:
    items = [(a, b, c, []) for a, b, c in screens(640)]
    sheet("status.png", [items[:4], items[4:]], 640, "상태 화면")


def phone_sheet() -> None:
    """휴대폰 폭 360 에서 보이는 크기."""
    items = [(a, "", c, []) for a, b, c in screens(360)]
    cards = [
        (
            "한 명 카드",
            "",
            message(
                360, card=solo(**SOLO, caption=INVITE), buttons=[["*친구 초대하기"]]
            ),
            [],
        ),
        (
            "전체 순위의 첫 쪽",
            "",
            message(
                360, card=podium(*TOP3, cells=TEN[3:]), buttons=[["다음", "돌아가기"]]
            ),
            [],
        ),
        (
            "전체 순위의 둘째 쪽",
            "",
            message(
                360,
                card=rank_page("전투력 전체 순위", 24, HARD),
                buttons=[["이전", "다음", "돌아가기"]],
            ),
            [],
        ),
    ]
    sheet("phone.png", [items[:4], items[4:], cards], 360, "휴대폰 폭 360")


def podium_page_sheet() -> None:
    sheet(
        "rank-podium.png",
        [
            [
                (
                    "목록으로 시작",
                    "고르지 않은 배치",
                    rank_page("전투력 전체 순위", 10, TEN),
                    [],
                )
            ],
            [
                (
                    "시상대로 시작",
                    "정한 배치. 1~3위는 시상대, 4위부터 작은 칸. 둘째 쪽부터는 목록",
                    podium(*TOP3, cells=TEN[3:]),
                    [],
                )
            ],
        ],
        WIDTH,
        "전체 순위의 첫 쪽",
    )


if __name__ == "__main__":
    for draw in (
        solo_sheet,
        rank_sheet,
        badge_sheet,
        status_sheet,
        phone_sheet,
        podium_page_sheet,
    ):
        draw()
