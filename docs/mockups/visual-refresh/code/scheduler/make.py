# ruff: noqa  (시안을 그린 코드 그대로다)
from cards import *

ONE = R("핑크빈", 3, 5, 9, "archer")
THREE = [ONE, R("별사탕", 2, 4, 9, "warrior"), R("초록달팽이", 0, 0, 11, "arc")]
N = [
    "핑크빈",
    "돌의정령",
    "주황버섯",
    "슬라임",
    "별사탕",
    "단풍이",
    "예티",
    "초록달팽이",
    "와일드보어",
    "루팡",
]


def ten():
    v = [
        (6, 12, 3),
        (5, 10, 5),
        (4, 9, 6),
        (3, 7, 7),
        (2, 6, 9),
        (0, 5, 10),
        (0, 3, 8),
        (0, 0, 11),
        (0, 0, 7),
        (0, 0, 3),
    ]
    return [R(N[i], *x, LOOKS[i % 4]) for i, x in enumerate(v)]


def many(n=25):
    out = []
    for i in range(n):
        k = i < n * 3 // 4
        t = max(6 - i // 3, 0) if k else 0
        l = max(12 - i // 2, 1) if k else 0
        out.append(
            R(
                N[i % 10] + (str(i // 10) if i > 9 else ""),
                t,
                l,
                3 + i * 5 % 9,
                LOOKS[i % 4],
            )
        )
    return out


DONE3 = [
    R("핑크빈", done=17, look="archer"),
    R("별사탕", done=15, look="warrior"),
    R("초록달팽이", done=11, look="arc"),
]


def dones(n):
    return [
        R(
            N[i % 10] + (str(i // 10) if i > 9 else ""),
            done=3 + i * 5 % 9,
            look=LOOKS[i % 4],
        )
        for i in range(n)
    ]


WIDE = "WWMMWWMMWWMM"
HARD = [
    R(WIDE, 14, 27, 8, None),
    R("가나다라마바", 0, 25, 3, "warrior"),
    R("별사탕", 1, 0, 40, "arc"),
    R("다라마바사아", done=41, look="pirate"),
]
TODAY = [("유령선 EX", ""), ("스타포스 필드", ""), ("경험치 획득", "")]
LATER = [
    ("루시드", "하드", "수요일까지"),
    ("윌", "하드", "수요일까지"),
    ("몬스터파크", "7/14", "주간"),
    ("에픽 던전", "", "주간"),
    ("검은 마법사", "하드", "이달 말까지"),
]


def main():
    for r, n in (
        (THREE, "세 명"),
        (ten(), "열 명"),
        (many(), "스물다섯 명"),
        ([ONE], "한 명"),
    ):
        before_home(r, f"전-홈 {n}.png")
    for r, n in (
        (THREE, "세 명"),
        (ten(), "열 명"),
        (many(), "스물다섯 명"),
        (HARD, "긴 이름과 그림 없음"),
        (
            [
                *HARD,
                *dones(3)[:2],
                R("주황버섯", 0, 3, 4, "archer"),
                R(WIDE + "", 12, 20, 4, "arc"),
            ],
            "한 줄에 둘 긴 이름",
        ),
    ):
        save(home(r), f"후-홈 {n}.png")
    save(
        home(
            [
                R("핑크빈", 0, 5, 12, "archer"),
                R("별사탕", 0, 4, 11, "warrior"),
                R("초록달팽이", 0, 0, 11, "arc"),
            ]
        ),
        "후-홈 오늘은 끝.png",
    )
    save(home(THREE, badge="09:40 기준 · 지금 값이 아니에요"), "후-홈 넥슨 장애.png")
    save(home([*THREE[:1], *dones(25)[1:]]), "후-홈 거의 다 끝냄.png")
    save(detail(ONE, "Lv.287 · 스카니아", TODAY, LATER), "후-홈 한 명과 상세.png")
    save(
        detail(R("핑크빈", 0, 5, 12), "Lv.287 · 스카니아", [], LATER),
        "후-상세 오늘은 끝.png",
    )
    wed = [*TODAY, ("루시드", "하드"), ("윌", "하드")]
    save(
        detail(R("핑크빈", 5, 3, 9), "Lv.287 · 스카니아", wed, LATER[2:]),
        "후-상세 수요일.png",
    )
    L = "최초의 대적자와 함께 오는 아주 긴 이름의 보스"
    save(
        detail(
            R(WIDE, 3, 4, 1, None),
            "Lv.300 · 챌린저스4",
            [(L, "익스트림"), ("몬스터파크", "7/14"), (L, "")],
            [
                (L, "익스트림", "이달 말까지"),
                (L, "", "수요일까지"),
                (L, "", "주간"),
                ("길드 지하수로", "", "길드"),
            ],
        ),
        "후-상세 긴 이름과 그림 없음.png",
    )
    before_home(
        [
            R("핑크빈", 0, 5, 12, "archer"),
            R("별사탕", 0, 4, 11, "warrior"),
            R("초록달팽이", 0, 0, 11, "arc"),
        ],
        "전-홈 오늘은 끝.png",
    )
    before_home(THREE, "전-홈 넥슨 장애.png", badge="09:40 기준 · 지금 값이 아니에요")
    (D / "전-상세.png").write_bytes((REPO / ".cards/스케줄러 상세.png").read_bytes())
    save(
        detail(
            R("핑크빈", 15, 25, 3),
            "Lv.300 · 스카니아",
            [(f"일일 할 일 {i + 1}", "") for i in range(15)],
            [(f"보스 {i + 1}", "하드", "수요일까지") for i in range(25)],
        ),
        "후-상세 마흔 개.png",
    )
    for r, n in (
        (DONE3[:1], "한 명"),
        (DONE3, "세 명"),
        (dones(10), "열 명"),
        (many(25), "스물다섯 명"),
    ):
        r = [R(x.name, 0, 0, x.done, x.look) for x in r]
        before_home(r, f"전-다 끝낸 날 {n}.png")
        done_gif(r, D / f"후-다 끝낸 날 {n}.gif")
    for n, t in (
        (2, "두 명"),
        (4, "네 명"),
        (5, "다섯 명"),
        (7, "일곱 명"),
        (13, "열세 명"),
    ):
        save(all_done(dones(n))(), f"후-다 끝낸 날 {t} 멈춘 장.png")
    save(
        all_done(
            [
                R(WIDE, done=41, look=None),
                R("가나다라마바", done=8, look="pirate"),
                R(WIDE, done=8, look="arc"),
            ]
        )(),
        "후-다 끝낸 날 긴 이름과 그림 없음.png",
    )


if __name__ == "__main__":
    main()
