# ruff: noqa  (시안을 그린 코드 그대로다)
"""메이플 업적 소식 카드 시안 (#310). 소식 카드 시안(`visual-refresh/code`)의 부품을 읽어 쓴다.
실행(레포 루트): python docs/mockups/game-achievement/draw.py"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path[:0] = ["docs/mockups/visual-refresh/code"]
sys.argv = sys.argv[:1]
import news_cards as nc
from news_cards import *

nc.OUT = Path(__file__).parent
save = nc.save
X = "챌린저스"


def tile(c, x, y, w, label, value, note="", color=NAME, h=70):
    c.box(x, y, x + w, y + h, 12, TILE)
    c.text(x + 16, y + 11, label, SIZE_SMALL, MUTED, anchor="la")
    c.text(x + 16, y + 35, value, SIZE_TITLE, color, bold=True, anchor="la")
    if note:
        c.text(
            x + 16 + c.width(value, SIZE_TITLE, True) + 8,
            y + 40,
            note,
            SIZE_SMALL,
            MUTED,
            anchor="la",
        )


def fitted(c, x, y, text, sizes, room, color):
    s = next((s for s in sizes if c.width(text, s, True) <= room), sizes[-1])
    c.text(
        x,
        y + (sizes[0] - s) * 0.6,
        c.fit(text, s, True, int(room)),
        s,
        color,
        bold=True,
        anchor="la",
    )


def moment_card(nick, what, how, game, place=None, badge=None, look=None):
    """what=하드 세렌, how=1인 격파!, game=게임 안의 업적 이름, place=가장 먼저
    업적은 계정에 붙어 어느 캐릭터가 이뤘는지 알 수 없다. 그래서 캐릭터 이름은 적지 않는다."""
    look = look if look is not None else P[nick][5]

    def make():
        b = Canvas(WIDTH, SH)
        d = 0 if place else 36  # 칸이 없으면 글을 가운데로
        who(b, 28 + d, nick, "", SROOM)
        fitted(b, SX - 2, 66 + d, what, (SIZE_MOMENT, 48, 40, 36), SROOM, NAME)
        b.text(SX, 136 + d, how, SIZE_VALUE, ACCENT, bold=True, anchor="la")
        t = "업적 "
        b.text(SX, 186 + d, t, SIZE_BODY, MUTED, anchor="la")
        tw = b.width(t, SIZE_BODY, False)
        b.text(
            SX + tw,
            186 + d,
            b.fit(f"‘{game}’", SIZE_BODY, False, int(SROOM - tw)),
            SIZE_BODY,
            TEXT,
            anchor="la",
        )
        x = SX
        if place:
            tile(b, x, 222, 206, "업적 소식을 켠 친구 중", place)
            x += 216
        return solo_frames(
            b, look, lambda c, s: None, [(u, 0) for u in UPS], first="E09"
        )

    return make


def together_card(people, what, how, game, badge=None):
    """같은 확인에서 같은 업적을 이룬 친구들. people = (별명, 캐릭터, 그림)"""
    n = len(people)
    centers = {2: (230, 550), 3: (150, 390, 630)}[n]
    room = {2: 300, 3: 220}[n]
    floor = 322
    H = floor + 14 + 28 + 22

    def make():
        b = Canvas(WIDTH, H)
        corner(b, badge)
        s = next(
            s
            for s in (44, 36, 28)
            if b.width(what, s, True) + 12 + b.width(how, s, True)
            <= WIDTH - 48 - (130 if badge else 0)
        )
        b.text(24, 20, what, s, NAME, bold=True, anchor="la")
        b.text(
            24 + b.width(what, s, True) + 12, 20, how, s, ACCENT, bold=True, anchor="la"
        )
        b.text(24, 20 + s + 12, "업적 ", SIZE_BODY, MUTED, anchor="la")
        b.text(
            24 + b.width("업적 ", SIZE_BODY, False),
            20 + s + 12,
            f"‘{game}’",
            SIZE_BODY,
            TEXT,
            anchor="la",
        )
        b.box(24, floor - 1, WIDTH - 24, floor + 2, 1, LINE)
        for (nick, char, look), x in zip(people, centers):
            person(b, x, floor + 14, nick, "", room)
        ims = [
            (
                pose(p[2], "E09"),
                pose(p[2], "E09", "A06") if p[2] == "archer" else pose(p[2], "E09"),
            )
            if p[2]
            else (None, None)
            for p in people
        ]
        out = []
        N = 4 * n + 1 if n == 3 else 4 * n + 2
        for k in range(N):
            c = copy(b)
            for i, x in enumerate(centers):
                j = k - 1 - i * 4
                up = (9, 18, 9)[j] if 0 <= j < 3 else 0
                body(c, ims[i][1] if up else ims[i][0], x, floor, 2.5, up, half=44)
            out.append(c.image)
        return out

    return make


def daily_text(nick, feats, look=None):
    """일일 소식 한 명. #301 의 배치에 업적 글을 넣는다. feats = (글, 게임 안의 이름)"""
    look = look if look is not None else P[nick][5]

    def make():
        b = Canvas(WIDTH, SH)
        y = 74 if len(feats) == 1 else 50
        who(b, y, nick, "", SROOM)
        for i, (t, n) in enumerate(feats):
            yy = y + 48 + i * 82
            fitted(
                b, SX, yy, t, (SIZE_VALUE, SIZE_NAME), SROOM, ACCENT if i == 0 else NAME
            )
            t = "업적 "
            tw = b.width(t, SIZE_BODY, False)
            b.text(SX, yy + 46, t, SIZE_BODY, MUTED, anchor="la")
            b.text(
                SX + tw,
                yy + 46,
                b.fit(f"‘{n}’", SIZE_BODY, False, int(SROOM - tw)),
                SIZE_BODY,
                TEXT,
                anchor="la",
            )
        return solo_frames(
            b, look, lambda c, s: None, [(u, 0) for u in UPS], first="E09"
        )

    return make


if __name__ == "__main__":
    G = "대적자! 대적자! 대적자!"
    save(
        "즉시-1인 격파.gif",
        moment_card("서준", "하드 세렌", "1인 격파!", G, "가장 먼저"),
        ONE_MS,
    )
    save(
        "즉시-첫 격파.gif",
        moment_card("하늘", "노멀 림보", "첫 격파!", "느림보 처치 완료", "두 번째로"),
        ONE_MS,
    )
    save(
        "즉시-해방.gif",
        moment_card(
            "지우", "제네시스 무기", "해방!", "붉은 마녀 진 힐라의 흔적", "세 번째로"
        ),
        ONE_MS,
    )
    save(
        "즉시-칸이 없을 때.gif",
        moment_card("민지", "하드 카링", "첫 격파!", "일어날 수 있겠냐?"),
        ONE_MS,
    )
    save(
        "즉시-긴 이름과 그림 없음.gif",
        moment_card(
            LONG * 2,
            "카오스 가디언 엔젤 슬라임",
            "1인 격파!",
            "이제부턴 정말 슬라임 뿐이야 그리고 아주 긴 업적 이름",
            "가장 먼저",
            look="",
        ),
        ONE_MS,
    )
    T3 = [("서준", "", "archer"), ("지우", "", "warrior"), ("하늘", "", "thief")]
    save(
        "즉시-세 명이 같은 업적.gif",
        together_card(T3, "노멀 칼로스", "첫 격파!", "지나가도 될까요?"),
        together_ms(3),
    )
    save(
        "즉시-두 명이 같은 업적.gif",
        together_card(T3[:2], "하드 검은 마법사", "첫 격파!", "Finale"),
        together_ms(2),
    )
    save(
        "일일-한 명.gif",
        daily_text("도윤", [("하드 스우 1인 격파", "어케했스우?")]),
        ONE_MS,
    )
    save(
        "일일-한 명, 여러 건.gif",
        daily_text(
            "서연",
            [
                ("노멀 루시드 첫 격파", "루시드는 츤츤"),
                ("이지 윌 첫 격파", "거미줄에 묶여도 정신만 차리면 산다"),
            ],
        ),
        ONE_MS,
    )
    save(
        "일일-세 명.gif",
        together(
            [
                ("서준", "핑크빈", "archer", ["Lv.288"]),
                ("도윤", "슬라임", "arc", ["하드 스우", "1인 격파"]),
                ("서연", "별사탕", "pirate", ["노멀 루시드", "첫 격파"]),
            ]
        ),
        together_ms(3),
    )
    F = [
        ("서준", "핑크빈", "archer", ["Lv.288", "하드 듄켈 1인 격파"]),
        ("지우", "돌의정령", "warrior", ["하드 윌 1인 격파"]),
        ("하늘", "주황버섯", "thief", ["전투력 5억"]),
        ("도윤", "슬라임", "arc", ["하드 스우 1인 격파"]),
        ("서연", "별사탕", "pirate", ["노멀 루시드 첫 격파", "이지 윌 첫 격파"]),
        ("민지", "단풍이", "mage", ["카오스 벨룸 첫 격파"]),
    ]
    save("일일-여섯 명.png", rows(F, two=True))
