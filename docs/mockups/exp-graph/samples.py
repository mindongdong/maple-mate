"""지어낸 이름과 값. 하루치 진행도 → 봇과 같은 샘플 날짜(30일은 3일 간격)로 뽑는다."""

import random
from datetime import date, timedelta
from pathlib import Path

CH = Path(__file__).resolve().parents[3] / "site/scripts/characters"
TODAY = date(2026, 12, 29)
STEP = {30: 3, 14: 2, 7: 1}
FACES = [
    "archer_A00_E09",
    "warrior_A00_E02",
    "mage_A00_E02",
    "pirate_A00_E02",
    "arc_A00_E02",
    "thief_A00_E02",
    "archer_A00_E02",
    "warrior_A00_E09",
    "pirate_A00_E09",
    "arc_A00_E09",
]
# (이름, 오늘 진행도, 30일 동안 오른 레벨, 모양)
SETS = {
    "close5": [
        ("단풍이", 286.42, 1.25, "steady"),
        ("핑크빈", 286.05, 1.92, "late"),
        ("주황버섯", 285.71, 0.35, "rest"),
        ("별사탕", 285.30, 1.05, "weekend"),
        ("리본돼지", 284.88, 1.48, "burst"),
    ],
    "wide5": [
        ("단풍이", 291.37, 0.42, "steady"),
        ("핑크빈", 287.64, 0.95, "late"),
        ("주황버섯", 284.12, 0.18, "rest"),
        ("별사탕", 276.55, 2.35, "weekend"),
        ("리본돼지", 265.20, 4.10, "burst"),
    ],
    "close2": [("단풍이", 286.42, 1.25, "steady"), ("핑크빈", 286.05, 1.92, "late")],
    "wide2": [("단풍이", 291.37, 0.42, "late"), ("리본돼지", 276.55, 2.35, "burst")],
    "wide10": [
        ("단풍이", 291.37, 0.42, "steady"),
        ("핑크빈", 289.81, 0.66, "late"),
        ("주황버섯", 288.90, 0.12, "rest"),
        ("별사탕", 287.64, 0.95, "weekend"),
        ("리본돼지", 286.21, 1.31, "burst"),
        ("초록달팽이", 285.02, 0.74, "steady"),
        ("하늘고래", 282.47, 1.12, "late"),
        ("밤송이", 279.33, 0.00, "rest"),
        ("파란리본", 272.18, 2.90, "weekend"),
        ("새싹이", 264.75, 4.85, "burst"),
    ],
    "close10": [
        ("단풍이", 287.92, 1.25, "steady"),
        ("핑크빈", 287.51, 1.92, "late"),
        ("주황버섯", 287.12, 0.35, "rest"),
        ("별사탕", 286.80, 1.05, "weekend"),
        ("리본돼지", 286.44, 1.48, "burst"),
        ("초록달팽이", 286.13, 0.74, "steady"),
        ("하늘고래", 285.67, 1.12, "late"),
        ("밤송이", 285.33, 0.00, "rest"),
        ("파란리본", 284.98, 1.60, "weekend"),
        ("새싹이", 284.41, 2.05, "burst"),
    ],
}


def daily(name, now, gain, shape, days=60):
    r = random.Random(name + shape)
    w = []
    for i in range(days + 1):  # i일 전
        d = TODAY - timedelta(days=i)
        x = 0.6 + 0.8 * r.random()
        if shape == "weekend":
            x *= 3.2 if d.weekday() >= 5 else 0.35
        if shape == "late":
            x *= 2.6 if i < 9 else 0.45
        if shape == "rest":
            x *= 0 if 4 < i < 17 else 1
        if shape == "burst":
            x *= 5 if 12 <= i <= 16 else 0.5
        w.append(x)
    k = gain / sum(w[:30])
    out = {TODAY: now}
    v = now
    for i in range(days):
        v -= w[i] * k
        out[TODAY - timedelta(days=i + 1)] = v
    return out


def dates(period):
    ref = TODAY - timedelta(days=1)
    s = STEP[period]
    ds = [ref - timedelta(days=i) for i in range(period)]
    return sorted({d for d in ds if d.toordinal() % s == 0} | {ref}) + [TODAY]


def people(key, period=30):
    """[(이름, 레벨, 퍼센트, [(날짜, 진행도)], 얼굴 PNG)] 순위순"""
    out = []
    for i, (n, now, g, sh) in enumerate(SETS[key]):
        h = daily(n, now, g, sh)
        p = h[TODAY]
        out.append(
            (
                n,
                int(p),
                round((p % 1) * 100),
                [(d, h[d]) for d in dates(period)],
                (CH / (FACES[i] + ".png")).read_bytes(),
            )
        )
    return out


# ── 깨지기 쉬운 표본
def cut(p, name=None, face=True, none=(), keep=None, flat=False, level=None):
    n, lv, q, pt, f = p
    if flat:
        pt = [(d, lv + q / 100) for d, _ in pt]
    pt = [
        (d, None if i in none or (keep and i < len(pt) - keep) else v)
        for i, (d, v) in enumerate(pt)
    ]
    return (name or n, lv, q, pt, f if face else None)


def edge5():
    p = people("wide5", 30)
    return [
        cut(p[0], "가나다라마바사아자차카타"),
        cut(p[1], face=False, none=(4, 5)),
        cut(p[2], flat=True),
        cut(p[3], keep=2),
        cut(p[4], "MapleMate123", none=tuple(range(12))),
    ]


def edge10():
    p = people("wide10", 30)
    return [
        cut(p[0], "가나다라마바사아자차카타"),
        cut(p[1], face=False),
        cut(p[2], flat=True),
        cut(p[3], keep=2),
        cut(p[4], "MapleMate123"),
        *p[5:9],
        cut(p[9], none=tuple(range(12))),
    ]


def tied5():
    """2위와 3위의 지금 레벨이 같다."""
    p = people("close5", 30)
    shift = p[1][3][-1][1] - p[2][3][-1][1]
    same = [(d, v + shift) for d, v in p[2][3]]
    return [p[0], p[1], (p[2][0], p[1][1], p[1][2], same, p[2][4]), p[3], p[4]]


def outlier5():
    """한 사람만 30레벨 오른 서버. 나머지의 선이 눕지 않는지 본다."""
    p = people("wide5", 30)
    n, lv, q, pt, f = p[4]
    last = pt[-1][1]
    far = [(d, last - 30 * (1 - i / (len(pt) - 1))) for i, (d, _) in enumerate(pt)]
    return [*p[:4], (n, lv, q, far, f)]


def one():
    return people("close5", 30)[:1]


def one_flat():
    return [cut(people("close5", 30)[2], flat=True)]


def two_days():
    p = people("close5", 30)
    return [(n, lv, q, pt[-2:], f) for n, lv, q, pt, f in p[:3]]


def six():
    p = people("close10", 30)[:6]
    p[5] = cut(p[5], "초록달팽이왕")
    return p


def early():
    """첫 주에 다 오르고 쉰 사람들 (숫자 자리가 선과 겹치기 쉬운 경우)"""
    out = []
    for n, lv, q, pt, f in people("close10", 30)[:7]:
        now = pt[-1][1]
        out.append(
            (
                n,
                lv,
                q,
                [(d, now - 1.3 * max(0, 1 - i / 2)) for i, (d, _) in enumerate(pt)],
                f,
            )
        )
    return out
