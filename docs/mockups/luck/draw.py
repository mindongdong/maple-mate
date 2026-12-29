"""강화 운 분야 시안 (#117). 이름과 수치는 지어낸 값이다.

카드는 봇의 `render_podium`, `render_solo` 로 그대로 그린다. 새 부품은 없다.
레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/luck/draw.py
"""

import io
import sys
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import ACCENT, NEUTRAL, SIZE_BODY, WIDTH, Canvas
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.rank_card import RankCell
from maple_mate.bot.solo_card import render_solo

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "card-variants"))
import draw as base  # noqa: E402  디스코드 메시지와 시안 종이는 #97 의 것을 쓴다

BADGE = "재미로 보는 최근 7일 스타포스 운"
STALE = f"{BADGE} · 12월 28일 09:40 기준 · 지금 값이 아니에요"
FOOTER = "09:40 기준 · NEXON Open API"
FIELDS = ["전투력", "레벨", "*강화 운", "아이템"]
LONG = "WWMMWWMMWWMM"  # 가장 넓은 영문 12자

# 캐릭터 → (별명, 그림). 그림은 있는 자세로 고른다
FRIENDS = {
    "슬라임": ("도윤", "arc"),
    "돌의정령": ("지우", "warrior"),
    "핑크빈": ("수찬", "archer"),
    "주황버섯": ("하늘", "thief"),
    "별사탕": ("서연", "pirate"),
    "단풍이": ("민지", "mage"),
    "예티": ("준호", "warrior"),
}
EMOTIONS = {1: "E09", 2: "E01", 3: "E02"}


def luck(top: int) -> str:
    if top < 1:
        return "상위 1% 미만"
    return "상위 99% 초과" if top > 99 else f"상위 {top}%"


def owner_line(owner: str, tierups: int) -> str:
    """별명 줄. 횟수가 앞이라 별명이 길어도 별명만 줄어든다."""
    return f"잠재 등업 {tierups}번 · {owner}" if tierups else owner


def stand(name, rank, top, tierups=0, *, tied=False, me=False) -> Stand:
    owner, look = FRIENDS[name]
    paths = sorted(base.CHARACTERS.glob(f"{look}_A02.?_{EMOTIONS[rank]}.png"))
    paths = paths or sorted(base.CHARACTERS.glob(f"{look}_A02.?_*.png"))[:4]
    return Stand(
        name,
        owner_line(owner, tierups),
        luck(top),
        ratio=1 - top / 100,
        rank=rank,
        tied=tied,
        accent=rank == 1,
        mine=me,
        frames=[path.read_bytes() for path in paths],
    )


def cell(name, rank, top, *, tied=False, me=False) -> RankCell:
    image = (base.CHARACTERS / f"{FRIENDS[name][1]}_A00_E02.png").read_bytes()
    return RankCell(rank, name, luck(top), image, tied=tied, mine=me)


def podium(*stands, cells=(), badge=BADGE) -> Image.Image:
    """왼쪽부터 세운다."""
    data = render_podium(stands, cells=cells, badge=badge, frame_ms=200)
    gif = Image.open(io.BytesIO(data))
    gif.seek(min(1, gif.n_frames - 1))  # 움직이지 않는 그림의 걷기는 둘째 장
    return gif.convert("RGB")


def solo(name, top, tierups, *, owner=None, image=True) -> Image.Image:
    known, look = FRIENDS.get(name, ("", "mage"))
    png = (base.CHARACTERS / f"{look}_A00_E02.png").read_bytes() if image else None
    detail = owner_line(owner or known, tierups)
    detail = Canvas(1, 1).fit(detail, SIZE_BODY, False, 348)  # 카드가 줄여야 한다
    data = render_solo(name, detail, "스타포스 운", luck(top), image=png, badge=BADGE)
    return Image.open(io.BytesIO(data)).convert("RGB")


def message(w, card, *lines, buttons=(FIELDS,)) -> Image.Image:
    return base.message(
        w,
        card=card,
        embed=(NEUTRAL, "\n".join([*lines, FOOTER]), None),
        buttons=buttons,
    )


FIRST = stand("슬라임", 1, 8, 2)
SECOND = stand("돌의정령", 2, 21)
THIRD = stand("핑크빈", 3, 34, 1)
TOP3 = (SECOND, FIRST, THIRD)
THREE = podium(SECOND, FIRST, stand("단풍이", 3, 91, 1, me=True))
TWO = podium(stand("단풍이", 2, 91, 1, me=True), stand("슬라임", 1, 8, 2))
FOURTH = podium(*TOP3, cells=[cell("단풍이", 4, 47, me=True), cell("별사탕", 5, 52)])
SIXTH = podium(
    *TOP3,
    cells=[
        cell("별사탕", 5, 52),
        cell("단풍이", 6, 61, me=True),
        cell("주황버섯", 7, 78),
    ],
)
ONE = solo("단풍이", 34, 1)
OTHER = "도윤 님은 이 기간에 강화 기록이 없어요"
OTHERS = "수아 님 외 3명은 이 기간에 강화 기록이 없어요"
MANY = "민지 님 외 11명은 이 기간에 강화 기록이 없어요"
DOWN = "하늘 님 기록은 지금 불러올 수 없어요"
NOBODY = "최근 7일 동안 강화 기록이 없어요"
WIDE = 640


def people_sheet() -> None:
    base.sheet(
        "people.png",
        [
            [
                ("세 명", "1위만 주황. 등업이 없으면 별명만", THREE, [FIELDS]),
                ("두 명", "앞선 사람이 오른쪽", TWO, [FIELDS]),
                (
                    "기록이 있는 사람이 한 명",
                    "순위가 없으니 주황도 없다",
                    ONE,
                    [FIELDS],
                ),
            ],
            [
                ("다섯 명, 내가 4위", "아래 줄은 나와 5위", FOURTH, [FIELDS]),
                (
                    "열 명 이상, 내가 6위",
                    "월드 버튼은 없다",
                    SIXTH,
                    [FIELDS, ["전체 순위"]],
                ),
            ],
        ],
        WIDTH,
        "강화 운",
    )


def edge_sheet() -> None:
    longest = [
        Stand(LONG, owner_line(LONG, 12), luck(top), 1 - min(top, 100) / 100, rank)
        for rank, top in ((2, 99), (3, 100))
    ]
    first = Stand(LONG, owner_line(LONG, 12), luck(0), 1, 1, accent=True, mine=True)
    tied = podium(
        stand("돌의정령", 1, 8, tied=True),
        stand("슬라임", 1, 8, 2, tied=True),
        stand("핑크빈", 3, 34, 1),
        cells=[
            cell("별사탕", 5, 52, tied=True),
            cell("단풍이", 5, 52, tied=True, me=True),
            cell("주황버섯", 7, 78),
        ],
    )
    empty = base.message(
        WIDE,
        embed=(ACCENT, NOBODY, None),
        buttons=[FIELDS],
        private=True,
    )
    base.sheet(
        "edge.png",
        [
            [
                (
                    "긴 이름, 양 끝 값, 그림 없음",
                    "별명이 줄고 등업 횟수는 남는다",
                    podium(longest[0], first, longest[1]),
                    [],
                ),
                ("공동 순위", "공동 1위는 모두 주황", tied, []),
                (
                    "한 명, 긴 이름과 그림 없음",
                    "",
                    solo(LONG, 100, 12, owner=LONG, image=False),
                    [],
                ),
            ],
            [
                (
                    "내 기록 없음, 일부 조회 불가",
                    "시상대는 채널에 그대로 나온다",
                    message(WIDE, podium(*TOP3), MANY, DOWN),
                    [],
                ),
                (
                    "마지막 값",
                    "버튼은 #119",
                    message(
                        WIDE,
                        podium(*TOP3, badge=STALE),
                        "지금은 넥슨 점검 중이라 새로 불러올 수 없어요",
                        buttons=[["*다시 시도"]],
                    ),
                    [],
                ),
                ("아무도 기록 없음", "본인만 보인다", empty, []),
            ],
        ],
        WIDTH,
        "강화 운의 예외",
    )


def phone_sheet() -> None:
    w = 420  # 카드가 약 340 으로 보이는 폭
    base.sheet(
        "phone.png",
        [
            [("세 명", "", message(w, THREE), [])],
            [
                (
                    "열 명 이상, 빠진 사람",
                    "",
                    message(w, SIXTH, OTHERS, buttons=(FIELDS, ["전체 순위"])),
                    [],
                )
            ],
            [
                ("한 명", "", message(w, ONE, OTHER), []),
                (
                    "아무도 기록 없음",
                    "",
                    base.message(
                        w,
                        embed=(ACCENT, NOBODY, None),
                        buttons=[FIELDS],
                        private=True,
                    ),
                    [],
                ),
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
