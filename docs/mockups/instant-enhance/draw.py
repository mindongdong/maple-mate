"""강화 즉시 카드 시안 (#125). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/instant-enhance/draw.py

캐릭터의 자세는 대역이다. 실제 카드는 성공과 레전드리가 A10·E22, 파괴가 A33·E23 이다.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import (
    ACCENT,
    BADGE_ROW,
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.tokens import COLOR, PX

# 디스코드 화면을 흉내 내는 부분은 카드 변형 시안의 것을 그대로 쓴다
sys.path.insert(0, str(Path(__file__).parents[1] / "card-variants"))
from draw import BLURPLE, CHAT, EMBED, WHITE, button_rows, paste, picture, sheet

COLORS = {
    "star": COLOR["starforce"],
    "legend": COLOR["potential"],
    "destroy": COLOR["destroy"],
}


@dataclass(frozen=True)
class Feat:
    """강화 소식 하나."""

    kind: str  # star, legend, destroy
    name: str  # 서버 별명
    character: str  # 강화한 캐릭터
    look: str | None  # 캐릭터 그림. None 이면 실루엣
    item: str
    star: int = 0  # 성공은 강화 뒤, 파괴는 강화 전
    additional: bool = False  # 에디셔널 잠재

    @property
    def tail(self) -> str:
        if self.kind != "legend":
            return ""
        # 줄바꿈 없는 빈칸. 휴대폰에서 `· 잠재` 만 다음 줄로 떨어지지 않는다
        return "\u00a0·\u00a0" + ("에디셔널" if self.additional else "잠재")

    @property
    def first(self) -> str:
        """카드의 첫 줄."""
        return {
            "star": f"★ {self.star}성 성공!",
            "legend": "레전드리!",
            "destroy": f"{self.star}성에서 파괴",
        }[self.kind]

    @property
    def title(self) -> str:
        """임베드 제목. 아이템 이름은 아래 줄에 둬서 조사가 붙지 않는다."""
        return {
            "star": f"{self.name} 님이 {self.star}성에 성공했어요",
            "legend": f"{self.name} 님이 레전드리를 띄웠어요",
            "destroy": f"{self.name} 님의 {self.star}성이 파괴됐어요",
        }[self.kind]

    @property
    def line(self) -> str:
        """한 회차에 여러 건일 때의 한 줄. `*` 사이는 굵게."""
        label = {
            "star": f"{self.star}성 성공",
            "legend": "레전드리",
            "destroy": f"{self.star}성 파괴",
        }[self.kind]
        return f"*{label}* {self.name} 님 {self.item}{self.tail}"


# ── 카드 ─────────────────────────────────────────────────────────────────────


def card(feat: Feat, *, badge=None):
    """소식 카드의 한 명 모양에 아이템과 캐릭터 이름을 더한다."""
    c = Canvas(WIDTH, 236 + (BADGE_ROW if badge else 0))
    pose = "A06_E09" if feat.look == "archer" and feat.kind != "destroy" else "A00_E09"
    c.character(picture(feat.look, pose), 150, 216, zoom=2.5, half=44, height=78)
    x, room = 290, WIDTH - 290 - PX["space-4"]
    # 별명과 캐릭터 이름이 같으면 한 번만 적는다
    note = feat.character if feat.character != feat.name else ""
    y = 52 if note else 66
    c.text(x, y, feat.first, SIZE_TITLE, COLORS[feat.kind], bold=True, anchor="la")
    name = c.fit(feat.name, SIZE_HERO, True, room)
    c.text(x, y + 36, name, SIZE_HERO, NAME, bold=True, anchor="la")
    # 잠재의 종류는 남기고 아이템 이름만 줄인다
    item = c.fit(
        feat.item, SIZE_BODY, False, room - c.width(feat.tail, SIZE_BODY, False)
    )
    c.text(x, y + 84, item + feat.tail, SIZE_BODY, TEXT, anchor="la")
    if note:
        note = c.fit(note, SIZE_NOTE, False, room)
        c.text(x, y + 114, note, SIZE_NOTE, MUTED, anchor="la")
    if badge:
        c.badge(badge)
    return c.image


# ── 디스코드 메시지 ──────────────────────────────────────────────────────────

FOOTER = "{at} 기준 · NEXON Open API"


def wrap(c: Canvas, text: str, size: int, limit: float, *, bold=False):
    """줄마다 (낱말, 굵게)의 목록. `*` 사이는 굵게, 칸보다 긴 낱말은 자른다."""
    lines = []
    for paragraph in text.split("\n"):
        line, used, strong = [], 0.0, bold
        for word in paragraph.split(" "):
            strong = strong or word.startswith("*")
            closing, plain = word.endswith("*"), word.strip("*")
            while plain:
                space = c.width(" ", size, strong) if line else 0
                if used + space + c.width(plain, size, strong) <= limit:
                    line.append((plain, strong))
                    used += space + c.width(plain, size, strong)
                    break
                if line:
                    lines.append(line)
                    line, used = [], 0.0
                    continue
                cut = len(plain)
                while c.width(plain[:cut], size, strong) > limit:
                    cut -= 1
                lines.append([(plain[:cut], strong)])
                plain = plain[cut:]
            strong = bold or (strong and not closing)
        lines.append(line)
    return lines


def message(w: int, embeds, buttons=("*비교하기", "내 설정"), at="21:04"):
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

    def write(lines, y, size, color) -> float:
        for line in lines:
            left = x + 18
            for word, strong in line:
                c.text(left, y, word, size, color, bold=strong, anchor="la")
                left += c.width(word + " ", size, strong)
            y += 22 if line else 10
        return y

    for title, text, image in embeds:
        inner = room - 32
        head = wrap(c, title, 16, inner, bold=True)
        body = wrap(c, text, 15, inner)
        text_h = 22 * len(head) + 4 + sum(22 if line else 10 for line in body)
        picture_h = inner * image.height / image.width + 12 if image else 0
        h = 14 + text_h + 8 + picture_h + 26
        c.box(x, y, x + room, y + h, 4, ACCENT)
        c.box(x + 4, y, x + room, y + h, 4, EMBED, corners=(False, True, True, False))
        below = write(head, y + 14, 16, WHITE)
        below = write(body, below + 4, 15, TEXT)
        if image:
            paste(c, image, x + 18, below + 8, inner)
        c.text(x + 18, y + h - 26, FOOTER.format(at=at), 12, MUTED, anchor="la")
        y += h + 8
    y = button_rows(c, [buttons], x, y, room)
    return c.image.crop((0, 0, w * SCALE, round((y + 6) * SCALE)))


# ── 문구 ─────────────────────────────────────────────────────────────────────

# 종류마다 3가지를 돌려 쓴다. 파괴의 농담은 아이템과 별에게만 하고 응원으로 끝낸다
CHEERS = {
    "star": (
        "별이 하나 더 반짝여요. 축하해요!",
        "오늘은 별이 편을 들어 줬어요",
        "숨 참고 지켜본 보람이 있어요",
    ),
    "legend": (
        "초록빛이 반짝반짝해요. 축하해요!",
        "오늘 운은 여기에 다 모였나 봐요",
        "기다리던 순간이 왔어요. 축하해요!",
    ),
    "destroy": (
        "아이템이 별을 보러 먼저 떠났어요. 다음에는 꼭 붙을 거예요!",
        "메이트도 눈을 질끈 감았어요. 다음 도전을 응원할게요",
        "오늘은 별이 조금 무거웠나 봐요. 다음 별은 가벼울 거예요",
    ),
}


def one(feat: Feat, cheer: int = 0, *others: Feat | str, badge=None, drawn=True):
    """맨 앞 소식은 제목과 카드로, 함께 온 소식은 한 줄씩."""
    lines = [feat.item + feat.tail, CHEERS[feat.kind][cheer]]
    if others:
        lines += ["", *(o if isinstance(o, str) else o.line for o in others)]
    title = f"챌린저스 {feat.title}" if badge else feat.title
    return title, "\n".join(lines), card(feat, badge=badge) if drawn else None


# ── 예시 ─────────────────────────────────────────────────────────────────────

STAR = Feat("star", "민지", "단풍이", "archer", "앱솔랩스 케이프", 22)
LEGEND = Feat("legend", "하늘", "핑크빈", "warrior", "아케인셰이드 완드")
EXTRA = Feat("legend", "지우", "주황버섯", "arc", "몽환의 벨트", additional=True)
DESTROY = Feat("destroy", "도윤", "슬라임", "pirate", "파프니르 해머", 21)
SECOND = Feat("star", "민지", "단풍이", "archer", "마이스터링", 21)
THIRD = Feat("legend", "민지", "단풍이", "archer", "마이스터링", additional=True)
RACE = "*추격* 서연 님이 하늘 님을 바짝 따라붙었어요"
SAME = Feat("star", "단풍이", "단풍이", "archer", "앱솔랩스 케이프", 20)
CHALLENGER = Feat("star", "서연", "예티", "mage", "앱솔랩스 슈즈", 20)

LONG = "WWMMWWMMWWMMWWMMWWMMWWMMWWMMWWMM"  # 별명 상한 32자
LONG_KO = "주말에는메이플만하는우리서버길드마스터"
WIDE = "WWMMWWMMWWMM"  # 가장 넓은 캐릭터 이름 12자
LONG_ITEM = "아케인셰이드 에인션트보우"
OVER = "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비"
C = "챌린저스"


def screens(w: int):
    """(제목, 설명, 메시지)"""
    night = [STAR, LEGEND, EXTRA, DESTROY]
    return {
        "성공": message(w, [one(STAR)]),
        "레전드리": message(w, [one(LEGEND)]),
        "파괴": message(w, [one(DESTROY)]),
        "파괴, 둘째 문구": message(w, [one(DESTROY, 1)]),
        "파괴, 셋째 문구": message(w, [one(DESTROY, 2)]),
        "여러 사람": message(w, [one(STAR, 1, LEGEND, RACE, DESTROY)]),
        "한 사람이 여러 건": message(w, [one(STAR, 2, SECOND, THIRD)]),
        "밤사이 묶음": message(
            w,
            [
                (
                    "밤사이 소식 6건",
                    "\n".join(
                        [*(f.line for f in night[:3]), RACE, DESTROY.line, "외 1건"]
                    ),
                    card(STAR),
                )
            ],
            at="08:00",
        ),
        "본서버와 챌린저스": message(w, [one(LEGEND, 1), one(CHALLENGER, badge=C)]),
        "긴 이름": message(
            w,
            [one(Feat("legend", LONG_KO, WIDE, "arc", LONG_ITEM, additional=True), 2)],
        ),
        "카드를 못 그렸을 때": message(w, [one(STAR, drawn=False)]),
    }


def cards_sheet() -> None:
    sheet(
        "../instant-enhance/cards.png",
        [
            [
                ("20성 이상 성공", "", card(STAR), []),
                ("레전드리, 잠재", "", card(LEGEND), []),
                ("레전드리, 에디셔널", "", card(EXTRA), []),
                ("파괴", "", card(DESTROY), []),
                ("챌린저스", "", card(CHALLENGER, badge=C), []),
            ],
            [
                ("별명과 캐릭터 이름이 같을 때", "한 번만 적는다", card(SAME), []),
                (
                    "긴 아이템 이름과 긴 별명",
                    "",
                    card(Feat("legend", LONG, WIDE, "arc", LONG_ITEM, additional=True)),
                    [],
                ),
                (
                    "칸을 넘는 아이템 이름",
                    "아이템만 줄이고 잠재의 종류는 남긴다",
                    card(Feat("legend", LONG_KO, WIDE, "warrior", OVER)),
                    [],
                ),
                (
                    "캐릭터 그림 없음",
                    "그 자리만 실루엣",
                    card(Feat("destroy", "도윤", "슬라임", None, LONG_ITEM, 29)),
                    [],
                ),
            ],
        ],
        WIDTH,
        "강화 즉시 카드",
    )


def screen_sheet(name: str, w: int, title: str, columns) -> None:
    items = screens(w)
    sheet(
        f"../instant-enhance/{name}",
        [[(key, "", items[key], []) for key in column] for column in columns],
        w,
        title,
    )


if __name__ == "__main__":
    cards_sheet()
    screen_sheet(
        "messages.png",
        600,
        "강화 즉시 카드 메시지",
        [
            ("성공", "레전드리", "파괴", "파괴, 둘째 문구"),
            ("파괴, 셋째 문구", "여러 사람", "한 사람이 여러 건"),
            ("밤사이 묶음", "본서버와 챌린저스", "카드를 못 그렸을 때"),
        ],
    )
    screen_sheet(
        "phone.png",
        360,
        "휴대폰 폭 360",
        [
            ("성공", "레전드리", "파괴"),
            ("여러 사람", "한 사람이 여러 건"),
            ("밤사이 묶음", "긴 이름", "카드를 못 그렸을 때"),
            ("본서버와 챌린저스",),
        ],
    )
