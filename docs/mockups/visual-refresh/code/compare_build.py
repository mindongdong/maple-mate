# ruff: noqa  (시안을 그린 코드 그대로다)
"""비교 시안을 모두 그린다: python compare_build.py [이름 일부]"""

import sys, statistics, json
from compare_cards import *

V = Path("/tmp/cmp/v")
M = {}
only = sys.argv[1] if len(sys.argv) > 1 else ""
N = [
    "서준",
    "지우",
    "하늘",
    "도윤",
    "서연",
    "민지",
    "준호",
    "수아",
    "유나",
    "시우",
    "태오",
    "채원",
    "은우",
]
C = [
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
PW = [
    "4억 8210만",
    "4억 1050만",
    "3억 2400만",
    "3억 380만",
    "2억 9100만",
    "2억 8700만",
    "2억 4100만",
    "1억 9800만",
    "1억 5200만",
    "9870만",
]
LK = [
    "archer",
    "warrior",
    "thief",
    "arc",
    "pirate",
    "mage",
    "warrior",
    "thief",
    "archer",
    "arc",
]
LV = [288.54, 288.19, 287.84, 287.49, 287.14, 286.79, 286.44, 286.09, 285.74, 285.39]


def F(i, **k):
    a = (
        dict(
            nick=N[i - 1],
            char=C[i - 1],
            value=PW[i - 1],
            rank=i,
            look=LK[i - 1],
            prog=LV[i - 1],
        )
        | k
    )
    return P(**a)


def save(folder, name, draw, gif):
    if only and only not in f"{folder}/{name}":
        return
    ts = []
    for _ in range(3):
        t = time.time()
        b = gif4(draw) if gif else draw(0).png()
        ts.append(time.time() - t)
    p = OUT / folder / f"후-{name}.{'gif' if gif else 'png'}"
    p.write_bytes(b)
    im = Image.open(p)
    im2 = im.convert("RGB")
    M[f"{folder}/{name}"] = (
        len(b) // 1024,
        round(statistics.median(ts), 2),
        im.width // 2,
        im.height // 2,
    )
    print(folder, name, M[f"{folder}/{name}"], "KB, 초, 폭, 높이")
    shown(p, V / f"{folder}-{name}.png")
    shown(p, V / f"{folder}-{name}-d.png", "desktop")


D2, D3 = "1위와 7160만 차", "1위와 1억 5810만 차"
top3 = lambda **k: [F(2, sub=D2, mine=k.get("me") == 2), F(1), F(3, sub=D3)]


def go():
    save("시상대", "세 명", lambda i: podium(top3(me=2), frame=i), 1)
    save(
        "시상대",
        "내가 6위",
        lambda i: podium(
            top3(), [F(5), F(6, mine=True), F(7)], challengers=True, stale=True, frame=i
        ),
        1,
    )
    save(
        "시상대",
        "아래 칸 여섯",
        lambda i: podium(top3(), [F(j, mine=j == 6) for j in range(4, 10)], frame=i),
        1,
    )
    save(
        "시상대",
        "공동 1위",
        lambda i: podium(
            [F(2, rank=1, tied=True, value=PW[0]), F(1, tied=True), F(3, sub=D3)],
            challengers=True,
            frame=i,
        ),
        1,
    )
    BIG = "1234억 5678만"
    L = lambda r, **k: P(LONG * 2, LONG, BIG, r, None, True, **k)
    save(
        "시상대",
        "긴 이름과 그림 없음",
        lambda i: podium(
            [
                L(2, sub="1위와 1234억 5678만 차"),
                L(1, mine=True),
                L(3, sub="1위와 1234억 5678만 차"),
            ],
            [L(99), L(100, mine=True), L(101)],
            challengers=True,
            stale=True,
            frame=i,
        ),
        1,
    )
    n = "최근 7일 · 재미로 봐요"
    luck = lambda i, v, r=None, e="", **k: F(i, value=v, rank=r or i, extra=e, **k)
    save(
        "강화운",
        "세 명",
        lambda i: podium(
            [
                luck(2, "상위 21%", sub="강화 38번"),
                luck(1, "상위 8%", sub="강화 112번"),
                luck(3, "상위 91%", sub="강화 7번", mine=True),
            ],
            title="강화 운",
            note=n,
            frame=i,
        ),
        1,
    )
    save(
        "강화운",
        "내가 6위",
        lambda i: podium(
            [
                luck(2, "상위 8%", 1, tied=True, sub="강화 24번"),
                luck(1, "상위 8%", 1, tied=True, sub="강화 61번"),
                luck(3, "상위 34%", sub="강화 12번"),
            ],
            [
                F(5, value="상위 52%"),
                F(6, value="상위 61%", mine=True),
                F(7, value="상위 78%"),
            ],
            title="강화 운",
            note=n,
            frame=i,
        ),
        1,
    )
    save(
        "강화운",
        "긴 이름과 그림 없음",
        lambda i: podium(
            [
                P(LONG, LONG, "상위 99%", 2),
                P(LONG, LONG, "상위 1% 미만", 1, mine=True),
                P(LONG, LONG, "상위 99% 초과", 3),
            ],
            [
                P(LONG, LONG, "상위 1% 미만", 99, tied=True),
                P(LONG, LONG, "상위 1% 미만", 100, tied=True, mine=True),
            ],
            title="강화 운",
            note=n,
            stale=True,
            frame=i,
        ),
        1,
    )
    save(
        "강화운",
        "한 명",
        lambda i: solo(F(6, value="상위 34%"), "단풍이", title="강화 운", note=n),
        0,
    )
    save(
        "전체순위",
        "첫 쪽",
        lambda i: podium(
            top3(),
            [F(j, mine=j == 6) for j in range(4, 11)],
            title="전투력 전체 순위",
            count="10명",
            frame=i,
        ),
        1,
    )
    save(
        "전체순위",
        "레벨 첫 쪽",
        lambda i: podium(
            [
                F(2, value="Lv.288 33%", tied=True, sub="1위와 0.8레벨 차"),
                F(1, value="Lv.289 12%"),
                F(3, value="Lv.288 33%", rank=2, tied=True, sub="1위와 0.8레벨 차"),
            ],
            [F(j, value=f"Lv.{291 - j} {j * 9}%", mine=j == 10) for j in range(4, 11)],
            title="레벨 전체 순위",
            count="10명",
            challengers=True,
            frame=i,
        ),
        1,
    )
    save(
        "전체순위",
        "첫 쪽 긴 이름과 그림 없음",
        lambda i: podium(
            [L(1), L(1, mine=True), L(1)],
            [L(1), L(1)] + [L(6)] * 5,
            title="전투력 전체 순위",
            count="10명",
            challengers=True,
            stale=True,
            frame=i,
        ),
        1,
    )
    pg = [F(j - 0, rank=j + 3) for j in (8, 9, 10)]
    save(
        "전체순위",
        "둘째 쪽",
        lambda i: rank_page(pg, "전투력 전체 순위", 13, stale=True),
        0,
    )
    save(
        "전체순위",
        "열 명 목록",
        lambda i: rank_page(
            [F(j, mine=j == 6) for j in range(1, 11)], "전투력 전체 순위", 10
        ),
        0,
    )
    save(
        "전체순위",
        "목록 긴 이름과 그림 없음",
        lambda i: rank_page(
            [L(1), L(1, mine=True), L(98), L(99), L(100)],
            "전투력 전체 순위",
            120,
            challengers=True,
            stale=True,
        ),
        0,
    )
    save(
        "두명",
        "전투력",
        lambda i: podium_two(F(2, mine=True), F(1), "7160만 차", frame=i),
        1,
    )
    save(
        "두명",
        "전투력 1위 없음",
        lambda i: podium_two(F(7), F(6, mine=True), "4600만 차", frame=i),
        1,
    )
    save(
        "두명",
        "전투력 동률",
        lambda i: podium_two(
            F(2, rank=1, tied=True, value=PW[0], mine=True),
            F(1, tied=True),
            "동률",
            frame=i,
        ),
        1,
    )
    save(
        "두명",
        "전투력 긴 이름과 그림 없음",
        lambda i: podium_two(
            L(2),
            L(1, mine=True),
            "1234억 5678만 차",
            challengers=True,
            stale=True,
            frame=i,
        ),
        1,
    )
    g = ("0.35레벨 차", True)
    g0 = ("0.35레벨 차", False)
    save(
        "두명",
        "레벨",
        lambda i: level(
            [F(2, mine=True, act="me"), F(1, act="ahead")], [g], stale=True
        ),
        0,
    )
    save(
        "레벨",
        "1위 있음",
        lambda i: level(
            [F(3, act="behind"), F(2, mine=True, act="me"), F(1, act="ahead")],
            [g0, g],
            caption=("지우", " 님은 7일 동안 0.4레벨 올랐어요"),
        ),
        0,
    )
    save(
        "레벨",
        "1위 없음",
        lambda i: level(
            [F(7, act="behind"), F(6, mine=True, act="me"), F(5, act="ahead")], [g0, g]
        ),
        0,
    )
    save(
        "레벨",
        "나 없음",
        lambda i: level(
            [F(3, act="behind"), F(2, act="behind"), F(1, act="ahead")],
            [g0, g0],
            challengers=True,
        ),
        0,
    )
    save(
        "레벨",
        "동률",
        lambda i: level(
            [
                F(3, act="behind"),
                F(2, rank=1, tied=True, mine=True, act="me", prog=LV[0]),
                F(1, tied=True, act="ahead"),
            ],
            [("0.7레벨 차", False), ("동률", True)],
        ),
        0,
    )
    H = lambda r, v, **k: P(LONG * 2, LONG, "", r, None, True, prog=v, **k)
    save(
        "레벨",
        "긴 이름과 그림 없음",
        lambda i: level(
            [
                H(119, 199.0, act="behind"),
                H(118, 199.0, mine=True, act="me"),
                H(117, 299.99, act="ahead"),
            ],
            [("거의 동률", False), ("100.5레벨 차", True)],
            caption=(LONG * 2, " 님은 7일 동안 0.4레벨 올랐어요"),
            challengers=True,
            stale=True,
        ),
        0,
    )
    save(
        "한명",
        "전투력",
        lambda i: solo(
            F(6),
            "Lv.286 79% · 단풍이",
            caption="친구가 참여하면 여기에서 함께 비교해요",
        ),
        0,
    )
    save(
        "한명",
        "레벨",
        lambda i: solo(F(6, value="Lv.286"), "단풍이", title="레벨", bar=0.79),
        0,
    )
    save(
        "한명", "마지막 값", lambda i: solo(F(6), "Lv.286 79% · 단풍이", stale=True), 0
    )
    save(
        "한명",
        "긴 이름과 그림 없음",
        lambda i: solo(L(1), "Lv.299 99% · " + LONG, challengers=True, stale=True),
        0,
    )


go()
json.dump(
    M, open("/tmp/cmp/measure.json", "w"), ensure_ascii=False, indent=0
) if not only else None
