"""모든 카드와 상태 화면을 파일로 뽑고 기준 이미지와 견준다 (#97, #98).

이름과 수치는 지어낸 값이고 캐릭터 그림은 `site/scripts/characters/`, 장비 그림은
`docs/mockups/item/icons/` 에 있는 것만 쓴다.

실행(레포 루트):
    PYTHONPATH=. uv run python scripts/card_gallery.py            # .cards/ 에 원본과 gallery.png
    PYTHONPATH=. uv run python scripts/card_gallery.py --update   # 기준 이미지 tests/cards/ 도
"""

from __future__ import annotations

import argparse
import io
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import discord
from PIL import Image, ImageChops, ImageDraw, ImageSequence

from maple_mate.bot import status, texts
from maple_mate.bot.achievement_card import (
    Ahead,
    Goal,
    Winner,
    render_achievement,
    render_achievement_day,
    render_achievement_together,
    render_aims,
)
from maple_mate.bot.canvas import (
    ACCENT,
    IMG_BG,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.character_card import (
    CharacterTile,
    render_character_list,
)
from maple_mate.bot.daily_card import FRIEND, MAX_STARS, Deed, Star, render_daily
from maple_mate.bot.embeds import KST, Mate
from maple_mate.bot.enhance_card import (
    EnhanceStar,
    render_destroy,
    render_legend,
    render_success,
)
from maple_mate.bot.item_brag_card import render_brag
from maple_mate.bot.item_compare_card import Gear, Wearer, render_items
from maple_mate.bot.item_detail_card import render_item_detail
from maple_mate.bot.leaderboard_image import ExpEntry, Graph, render_progress_graph
from maple_mate.bot.level_card import Racer, render_level
from maple_mate.bot.newcomer_card import render_newcomer
from maple_mate.bot.news_card import Passing, render_gap, render_overtake
from maple_mate.bot.plan_card import Member, render_plan
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.preview_card import (
    render_brag_preview,
    render_level_preview,
    render_preview,
)
from maple_mate.bot.rank_card import RankCell, render_rank_page
from maple_mate.bot.scheduler_detail_card import Item, render_scheduler_detail
from maple_mate.bot.scheduler_done_card import render_scheduler_done
from maple_mate.bot.scheduler_home_card import HomePlan, render_scheduler_home
from maple_mate.bot.scheduler_week_card import Line, render_scheduler_week
from maple_mate.bot.solo_card import render_solo
from maple_mate.bot.spec_card import Climber, render_spec_card
from maple_mate.bot.status import Missing, missing_lines
from maple_mate.bot.waiting_card import render_waiting
from maple_mate.character.item_summary import Detail, Note
from maple_mate.character.motion import FRAME_COUNT, FRAME_MS
from maple_mate.compare import data
from maple_mate.compare.fields import level, luck, power
from maple_mate.onboarding.key_notice import dead_key
from maple_mate.scheduler.service import HomeRow
from maple_mate.share.picture import rough_power

_ROOT = Path(__file__).resolve().parents[1]
OUT = _ROOT / ".cards"
BASELINES = _ROOT / "tests/cards"
_CHARACTERS = _ROOT / "site/scripts/characters"
_ICONS = _ROOT / "docs/mockups/item/icons"
_MASCOTS = _ROOT / "site/public/mascot"
UPDATE = "의도한 변경이면 `PYTHONPATH=. uv run python scripts/card_gallery.py --update`"

LONG, BIG = "WWMMWWMMWWMM", "1234억 5678만"  # 가장 넓은 영문 12자, 가장 긴 전투력
MARKS = {"challengers": True, "stale": True}  # 제목 줄의 표시 둘
CHALLENGERS = "챌린저스"

# 순위 순서대로 (캐릭터, 별명, 전투력, 억 단위 값, 그림, 걷는 표정)
_FRIENDS = [
    ("핑크빈", "서준", "4억 8210만", 4.821, "archer", "E09"),
    ("돌의정령", "지우", "4억 1050만", 4.105, "warrior", "E01"),
    ("주황버섯", "하늘", "3억 2400만", 3.24, "thief", "E01"),
    ("슬라임", "도윤", "3억 380만", 3.038, "arc", "E01"),
    ("별사탕", "서연", "2억 9100만", 2.91, "pirate", ""),
    ("단풍이", "민지", "2억 8700만", 2.87, "mage", "E02"),
    ("예티", "준호", "2억 4100만", 2.41, "warrior", "E01"),
    ("초록달팽이", "", "1억 9800만", 1.98, "thief", "E01"),
    ("와일드보어", "", "1억 5200만", 1.52, "archer", "E02"),
    ("루팡", "", "9870만", 0.987, "arc", "E01"),
]


def _picture(look: str) -> bytes:
    return (_CHARACTERS / f"{look}_A00_E02.png").read_bytes()


def masked(png: bytes, ears: int = 24) -> bytes:
    """얼굴을 다 덮는 토끼 탈을 씌운 그림(#377). ears 는 귀의 길이(원본 px)다. 게임에 없는 지어낸 탈이다."""
    image = Image.open(io.BytesIO(png)).convert("RGBA")
    draw = ImageDraw.Draw(image)
    skin, line, pink = (126, 196, 178), (36, 70, 66), (240, 150, 176)
    for x in (130, 153):
        ear = (x, 128 - ears, x + 13, 142)
        draw.rounded_rectangle(ear, 6, fill=skin, outline=line)
        draw.rounded_rectangle((x + 4, 134 - ears, x + 9, 134), 3, fill=pink)
    draw.ellipse((116, 126, 176, 170), fill=skin, outline=line)
    for x in (126, 148):
        draw.ellipse((x, 142, x + 8, 152), fill="white", outline=line)
        draw.rectangle((x + 2, 146, x + 4, 149), fill=line)
    draw.ellipse((137, 154, 143, 158), fill=pink, outline=line)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _stand(place: int, /, **kwargs) -> Stand:
    """place = 순위. 1위가 아니면 1위와의 차이를 적는다."""
    name, owner, power, value, look, emotion = _FRIENDS[place - 1]
    frames = [
        (_CHARACTERS / f"{look}_A02.{i}_{emotion}.png").read_bytes()
        for i in range(FRAME_COUNT)
    ]
    behind = {2: "−7160만", 3: "−1.6억"}.get(place, "")
    given = {
        "rank": place,
        "sub": behind,
        "place": _at(kwargs.get("rank", place)),
    } | kwargs
    given = {"value": power, "frames": frames} | given
    return Stand(name, owner, **given)


def _at(rank: int | str) -> str:
    return texts.PAIR_PLACE.format(rank=rank)


def _cell(place: int, **kwargs) -> RankCell:
    """뒤의 셋은 별명이 없어 캐릭터 이름이 나온다."""
    name, owner, power, _, look, _ = _FRIENDS[place - 1]
    given = {"value": power, "rank": place} | kwargs
    return RankCell(name=name, owner=owner, image=_picture(look), **given)


def _podium(*stands: Stand, title="전투력", **kwargs) -> bytes:
    return render_podium(stands, title=title, frame_ms=FRAME_MS, **kwargs)


def _top(**kwargs) -> bytes:
    """1·2·3위의 시상대."""
    return _podium(*(_stand(i) for i in (2, 1, 3)), **kwargs)


def _pair(behind: Stand, ahead: Stand, gap: str, **kwargs) -> bytes:
    """둘이면 차이를 사이에만 적는다."""
    given = {"gap_note": (ahead.owner, texts.PAIR_POWER.format(percent=17))} | kwargs
    return _podium(replace(behind, sub=""), replace(ahead, sub=""), gap=gap, **given)


def _spec(count: int, **kwargs) -> bytes:
    """내 캐릭터 전투력. 4위만 챌린저스다."""
    climbers = []
    for place in (1, 2, 3, 4, 6)[:count]:  # 5위의 그림은 걷는 장이 없다
        name, _, power, *_ = _FRIENDS[place - 1]
        gap = {2: "+7160만" if count == 2 else "−7160만", 3: "−1.6억"}.get(place, "")
        world = "챌린저스2" if place == 4 else ""
        frames = _stand(place).frames
        climbers.append(Climber(name, world, power, gap, frames))
    return render_spec_card(climbers, frame_ms=FRAME_MS)


def _hardest_spec(count: int) -> bytes:
    climbers = [Climber(LONG, "챌린저스2", BIG, "−1234.5억")] * count
    return render_spec_card(climbers, frame_ms=FRAME_MS)


def _racer(place: int, value: float = 0, **kwargs) -> Racer:
    name, owner, *_, look, _ = _FRIENDS[place - 1]
    value = value or 288.89 - place * 0.35
    given = {"name": name, "owner": owner, "rank": place} | kwargs
    return Racer(level=int(value), ratio=value % 1, image=_picture(look), **given)


def _level(*racers: Racer, me: int = -1, **kwargs) -> bytes:
    """뒤 → 앞. 나(me 번째)와 바로 위 친구 사이만 주황이다."""
    values = [racer.level + racer.ratio for racer in racers]
    gaps = [
        (level.gap(ahead, behind), i == me)
        for i, (behind, ahead) in enumerate(pairwise(values))
    ]
    return render_level(racers, gaps, **kwargs)


def _solo(
    name="단풍이", owner="민지", value="2억 8700만", look="mage", **kwargs
) -> bytes:
    image = _picture(look) if look else None
    given = {"title": "전투력", "detail": "Lv.286 79%"} | kwargs
    return render_solo(name, owner, value, image=image, **given)


def _overtake(note="67일 만에", *, motion=True, **kwargs) -> bytes:
    """2위가 되는 지우와 앞지르는 서준. 없는 자세는 다른 그림으로 대신한다 — 엎드린 사람과 앉은 사람이 서 있다."""
    stand, jump = (
        (_CHARACTERS / f"archer_{action}_E09.png").read_bytes()
        for action in ("A00", "A06")
    )
    behind, ahead = _racer(2), replace(_racer(1), image=stand)
    passing = Passing(behind.image, _stand(1).frames, jump)
    return render_overtake(behind, ahead, passing, note=note, motion=motion, **kwargs)


def _gap(
    behind: float, ahead: float, before: str, title=texts.NEWS_CARD_APPROACH
) -> bytes:
    """4위와 3위의 레벨. 지금의 차이는 봇과 같은 글이다."""
    racers = [
        replace(racer, image=(_CHARACTERS / f"{look}_A02.1_E01.png").read_bytes())
        for racer, look in (
            (_racer(4, behind), "arc"),
            (_racer(3, ahead), "thief"),
        )
    ]
    return render_gap(*racers, title, before, level.gap(ahead, behind))


def _long_racers() -> list[Racer]:
    return [
        Racer(LONG, LONG * 2, lv, ratio, rank)
        for rank, lv, ratio in ((119, 199, 0.98), (118, 300, 0.03))
    ]


def _deed(text: str) -> Deed:
    """`전투력으로 {지우} 님을 역전` 처럼 적은 한 일. 중괄호 안이 상대 이름이다."""
    if found := re.search(r"{(.+)}", text):
        text = text.replace(found[0], FRIEND)
        return Deed(text, found[1], brief=text.replace("전투력으로", "전투력"))
    level = int(text[3:]) if text.startswith("Lv.") else 0
    return Deed(text, reached=text.startswith(("Lv.", "전투력", "유니온")), level=level)


def _posed(look: str, action: str) -> bytes:
    """환호하는 그림. 없는 자세는 다른 그림으로 대신한다."""
    pose = _CHARACTERS / f"{look}_{action}_E09.png"
    return pose.read_bytes() if pose.exists() else _picture(look)


def _stars(*feats: str) -> list[Star]:
    """일일 소식의 주인공. feats 는 한 사람이 한 일을 ` · ` 로 이은 것이다."""
    stars = []
    for (name, owner, *_, look, _), done in zip(_FRIENDS, feats, strict=False):
        done, _, rest = done.partition(" · 외 ")
        deeds = [_deed(text) for text in done.split(" · ")]
        poses = _posed(look, "A00"), _posed(look, "A06")
        more = int(rest[:-1]) if rest else 0
        stars.append(Star(owner or name, name, deeds, *poses, more=more))
    return stars


def _daily(*feats: str, **kwargs) -> bytes:
    return render_daily(_stars(*feats), **{"motion": True} | kwargs)


_THREE_FEATS = "Lv.280 · 전투력 5억 · 유니온 9,000"
_DAILY = (
    "Lv.288",
    "Lv.286 · 전투력 5억",
    _THREE_FEATS,
    "Lv.270",
    "Lv.260 · 유니온 8,000",
    "전투력 3억",
    "유니온 10,000",
    "유니온 9,000",
    "유니온 8,000",
    "유니온 8,000",
)
# 전투력 역전 (#285). 뒤의 일이 함께면 넘치는 것을 `외 N건` 으로 넘긴다
_PASSED = (
    "전투력으로 {도윤} 님을 역전 · Lv.288 · 전투력 5억 · 외 1건",
    "Lv.286",
    "전투력으로 {초록달팽이} 님 외 1명을 역전 · Lv.280 · 유니온 9,000",
    "전투력으로 {서연} 님을 역전",
    "전투력으로 {민지} 님을 역전 · 전투력 3억",
    "유니온 10,000",
)


def _hardest_daily(count: int) -> bytes:
    done = f"전투력으로 {{{LONG}}} 님 외 10명을 역전 · Lv.300 · 전투력 10억 · 외 1건"
    [star] = _stars(done)
    star = replace(star, name=LONG * 3, character=LONG, image=None, jump=None)
    return render_daily([star] * count, total=20, badge=CHALLENGERS, motion=True)


# 하루 상한을 넘친 소식이 든 일일 소식 (#128)
_SPILLED = (
    "Lv.288 · {도윤} 님 외 1명을 다시 역전 · 22성 성공 · 외 1건",
    "레전드리",
    "{지우} 님 외 1명을 추격 · 22성에서 파괴",
    "22성 성공 2번",
    "{단풍이} 님과 차이 벌림",
    "Lv.270",
)


def _hardest_spilled() -> bytes:
    races = (
        f"{{{LONG}}} 님 외 10명을 다시 역전",
        f"{{{LONG}}} 님 외 10명을 추격",
        "22성 성공 10번",
    )
    deeds = [_deed(text) for text in races]
    star = Star(LONG * 3, LONG, deeds, None, more=10)
    return render_daily([star], badge=CHALLENGERS, rows=True, motion=True)


def _newcomer(place: int, **kwargs) -> bytes:
    character, name, *_, look, emotion = _FRIENDS[place - 1]
    walk = [
        (_CHARACTERS / f"{look}_A02.{i}_{emotion}.png").read_bytes()
        for i in range(FRAME_COUNT)
    ]
    jump = _CHARACTERS / f"{look}_A06_E09.png"
    image = _picture(look)
    given = {
        "name": name,
        "character": character,
        "level": 288,
        "image": image,
        "walk": walk,
        "jump": jump.read_bytes() if jump.exists() else image,
        "motion": True,
    }
    return render_newcomer(**given | kwargs)


_LONG_ITEM = "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비"


def _masked_newcomer() -> bytes:
    walk = [masked(frame) for frame in _stand(3).frames]
    image = masked(_picture("thief"))
    return _newcomer(3, image=image, walk=walk, jump=image)


def _masked_luck() -> bytes:
    """1위와 4위가 큰 탈을 썼다."""
    frames = [masked(frame) for frame in _stand(1).frames]
    image = masked(_picture("arc"))
    return _luck(
        _lucky(2, 21, 34),
        _lucky(1, 8, 42, frames=frames),
        _lucky(3, 34, 128),
        cells=[
            replace(_cell(4, **_luck_cell(42, 56)), image=image),
            _cell(5, **_luck_cell(55, 37)),
        ],
    )


def _enhanced(place: int, item: str, **kwargs) -> EnhanceStar:
    """강화 소식의 주인공. place 는 `_FRIENDS` 의 순서. 없는 자세는 다른 그림으로 대신한다."""
    character, name, *_, look, _ = _FRIENDS[place - 1]
    jump = _CHARACTERS / f"{look}_A06_E09.png"
    still = _picture(look)
    given = {"image": still, "jump": jump.read_bytes() if jump.exists() else still}
    return EnhanceStar(
        **{"name": name, "character": character} | given | kwargs, item=item
    )


def _hardest_enhance() -> EnhanceStar:
    long = {"name": LONG * 3, "character": LONG, "image": None, "jump": None}
    return _enhanced(1, _LONG_ITEM, **long)


# 메이플 업적 소식 (#310). 이름은 게임 안의 것이다
_SEREN = ("하드 세렌", "1인 격파", "대적자! 대적자! 대적자!")
_KALOS = ("노멀 칼로스", "첫 격파", "지나가도 될까요?")
_SLIME = ("카오스 가디언 엔젤 슬라임", "1인 격파", "이제부턴 정말 슬라임 뿐이야")
_ANVIL = "[무릉도장] 지금 올라 갑니다 - 각성한 무공 " * 2


def _winner(place: int, **kwargs) -> Winner:
    """place 는 `_FRIENDS` 의 순서. 없는 자세는 다른 그림으로 대신한다."""
    character, name, *_, look, _ = _FRIENDS[place - 1]
    cheer, jump = (_CHARACTERS / f"{look}_{pose}_E09.png" for pose in ("A00", "A06"))
    image = cheer.read_bytes() if cheer.exists() else _picture(look)
    given = {"name": name, "character": character, "image": image}
    given["jump"] = jump.read_bytes() if jump.exists() else image
    return Winner(**given | kwargs)


def _hardest_winner() -> Winner:
    return Winner(LONG * 3, LONG, None, None)


def _aims(*lines: tuple[int, ...], **kwargs) -> bytes:
    """같이 노릴 업적(#312). lines = 줄마다 먼저 이룬 친구의 `_FRIENDS` 의 순서."""
    feats = (
        ("하드 검은 마법사", "첫 격파"),
        ("노멀 세렌", "첫 격파"),
        ("이지 칼로스", "첫 격파"),
    )
    goals = []
    for feat, places in zip(feats, lines, strict=False):
        friends = [_FRIENDS[place - 1] for place in places[:2]]
        ahead = [
            Ahead(who, name, _picture(look)) for name, who, _, _, look, _ in friends
        ]
        goals.append(Goal(*feat, ahead, len(places)))
    return render_aims(goals, **{"alone": False} | kwargs)


def _hardest_aims() -> bytes:
    long, short = Ahead(LONG * 3, LONG, None), Ahead("서준", "핑크빈", None)
    lines = ((long, long), 1000), ((short, long), 2), ((long,), 1)
    goals = [Goal(*_SLIME[:1], "첫 격파", *line) for line in lines]
    return render_aims(goals, alone=False)


def _characters(count: int) -> bytes:
    """본서버 먼저. 본서버와 챌린저스에 대표가 하나씩 있다."""
    mains = 2 if count == 3 else 8
    tiles = [
        CharacterTile(name, 288 - i * 3, i >= mains, i in (0, mains), _picture(look))
        for i, (name, *_, look, _) in enumerate(_FRIENDS[:count])
    ]
    return render_character_list(tiles, 10)


def _hardest_podium(*ranks: int, **kwargs) -> bytes:
    stands = [
        Stand(
            LONG,
            LONG * 2,
            BIG,
            rank,
            sub="−1234.5억" if rank > 1 and len(ranks) == 3 else "",
            place=_at(rank),
        )
        for rank in ranks
    ]
    return _podium(*stands, **MARKS, **kwargs)


def _long_cell(rank: int, value=BIG, **kwargs) -> RankCell:
    return RankCell(rank, LONG, LONG * 2, value, **kwargs)


def _hardest_level(count: int) -> bytes:
    racers = [
        Racer(LONG, LONG * 2, lv, ratio, rank)
        for rank, lv, ratio in (
            (119, 199, 0.9951),
            (118, 199, 0.9999),
            (117, 300, 0.5),
        )
    ]
    week = LONG * 3, "0.4레벨"
    return _level(*racers[-count:], me=count - 2, week=week, **MARKS)


def _hardest_characters() -> bytes:
    return render_character_list([CharacterTile(LONG, 300, True, True)] * 10, 10)


def _first_level_page() -> bytes:
    """전체 순위 레벨의 첫 쪽. 공동 2위는 단상 높이가 같다."""
    tie = {"value": "Lv.288 33%", "rank": 2, "sub": level.behind(289.12, 288.33)}
    stands = _stand(2, **tie), _stand(1, value="Lv.289 12%"), _stand(3, **tie)
    cells = [_cell(i, value=f"Lv.{291 - i} {i * 9}%") for i in range(4, 11)]
    title = "레벨 전체 순위"
    return _podium(*stands, title=title, cells=cells, count=10, challengers=True)


def _hardest_first_page() -> bytes:
    """공동 1위가 시상대 자리보다 많다."""
    cells = [_long_cell(rank) for rank in (1, 1, 6, 6, 6, 6, 6)]
    return _hardest_podium(1, 1, 1, title="전투력 전체 순위", cells=cells, count=10)


def _hardest_page(**marks) -> bytes:
    cells = [_long_cell(rank) for rank in (1, 1, 98, 99, 100)]
    return render_rank_page("전투력 전체 순위", 120, cells, **marks)


def _won(top: int, tries: int) -> data.Luck:
    return data.Luck(100 - top, tries, tries * 2 // 5)


def _tried(top: int, tries: int) -> dict:
    """`상위 N%` 와 성공 횟수. 단상과 한 명 카드의 두 줄이다."""
    got = _won(top, tries)
    return {"value": luck.label(got), "sub": luck.sub(got)}


def _listed(top: int, tries: int) -> dict:
    """전체 순위 목록의 두 줄."""
    got = _won(top, tries)
    return {"value": luck.label(got), "sub": luck.listed(got)}


def _luck_cell(top: int, tries: int) -> dict:
    got = _won(top, tries)
    return {"value": luck.label(got), "sub": luck.cell(got)}


def _luck(*stands: Stand, **kwargs) -> bytes:
    return _podium(*stands, title=luck.LABEL, note=texts.LUCK_NOTE, **kwargs)


def _lucky(place: int, top: int, tries: int, **kwargs) -> Stand:
    """top = `상위 N%` 의 N."""
    return _stand(place, **_tried(top, tries), **kwargs)


def _waiting(frames: Sequence[bytes], name="주황버섯", owner="하늘") -> bytes:
    given = {"title": luck.LABEL, "note": texts.LUCK_NOTE, "frame_ms": FRAME_MS}
    return render_waiting(name, owner, frames, **given)


def _hardest_luck() -> bytes:
    """양 끝의 값."""
    stands = [
        Stand(LONG, LONG, rank=rank, **_tried(top, 20_000))
        for rank, top in ((2, 99), (1, 0), (3, 100))
    ]
    cells = [
        _long_cell(rank, **_luck_cell(top, tries))
        for rank, top, tries in ((98, 42, 20_000), (99, 100, 37), (100, 100, 20_000))
    ]
    return _luck(*stands, cells=cells, stale=True)


_L, _U, _E, _R = "레전드리", "유니크", "에픽", "레어"


def _gear(name: str, icon: str | None, *args, **kwargs) -> Gear:
    """args = 별, 잠재 등급, 에디셔널 등급, 잠재 합의 묶음, 추옵과 작."""
    picture = (_ICONS / f"{icon}.png").read_bytes() if icon else None
    return Gear(name, picture, *args, **kwargs)


def _wearer(place: int, gear: Gear | None, **kwargs) -> Wearer:
    name, owner, _, _, look, _ = _FRIENDS[place - 1]
    return Wearer(name, owner, _picture(look), gear, **kwargs)


_WEAPONS = {
    1: _gear(
        "아케인셰이드 보우",
        "bow",
        22,
        _L,
        _L,
        ("보뎀58%", "공36%"),
        ("1추 보뎀14%", "공10.2작"),
    ),
    2: _gear(
        "제네시스 투핸드소드",
        "sword",
        22,
        _L,
        _L,
        ("보뎀58%", "공42%"),
        ("1추 보뎀20%", "주흔15%"),
    ),
    3: _gear(
        "앱솔랩스 핀쳐케인",
        "hammer",
        21,
        _L,
        _U,
        ("보뎀40%", "공30%", "올6%"),
        ("보뎀10%", "7/9작"),
    ),
    6: _gear(
        "아케인셰이드 스태프",
        "staff",
        17,
        _U,
        _E,
        ("보뎀30%", "마24%"),
        ("2추 보뎀10%", "주흔30%"),
    ),
}


def _weapons(*places: int, **marks) -> bytes:
    people = [_wearer(place, _WEAPONS[place]) for place in places]
    return render_items("무기", people, **marks)


def _emblems() -> bytes:
    """별이 없는 부위라 등급이 왼쪽에서 시작한다. 하나는 잠재가 없다."""
    worn = {
        2: ("골드 메이플리프 엠블렘", "emblem_gold", 0, _L, _L, ("공33%",)),
        1: ("골드 메이플리프 엠블렘", "emblem_gold", 0, _L, _U, ("공30%", "STR 4%")),
        3: ("실버 메이플리프 엠블렘", "emblem_silver", 0, _U, None, ("공12%",)),
        6: ("실버 메이플리프 엠블렘", "emblem_silver"),
    }
    people = [_wearer(n, _gear(*gear)) for n, gear in worn.items()]
    return render_items("엠블렘", people)


def _rings() -> bytes:
    """특수 반지, 끼지 않은 사람, 잠재가 없는 반지, 직업을 몰라 합이 빠진 반지."""
    worn = {
        2: _gear("리스트레인트 링", "ring_seed", ring_level=4),
        1: None,
        3: _gear("마이스터링", "ring_gold", 17, _U, _E, (), ("주흔30%",)),
        6: _gear("실버블라썸 링", "ring_silver", 15, notes=("주흔30%",)),
    }
    people = [_wearer(n, gear) for n, gear in worn.items()]
    return render_items("반지1", people)


def _bottoms() -> bytes:
    gear = _gear(
        "에테르넬 나이트아머", None, 18, _U, None, ("STR 21%",), ("164급", "주흔30%")
    )
    people = [_wearer(2, gear), _wearer(1, None, empty=texts.CARD_OVERALL)]
    return render_items("하의", people)


def _medals() -> bytes:
    """이름 말고는 적을 것이 없는 부위."""
    worn = {
        2: "칠요의 몬스터파커",
        1: "선택받은 자의 아주 오래된 훈장, 긴 이름",
        6: "우르스 슬레이어",
    }
    people = [_wearer(n, _gear(x, "medal")) for n, x in worn.items()]
    return render_items("훈장", people)


_FLAT_HATS = {
    2: _gear(
        "에테르넬 나이트헬름",
        "hat_warrior",
        22,
        _L,
        _L,
        ("쿨감 3초", "올스탯 23%"),
        ("154급", "주흔15%"),
        flat=("9레벨당 STR 1",),
    ),
    1: _gear(
        "앱솔랩스 아처후드",
        "hat_archer",
        18,
        _U,
        _E,
        ("DEX 9%",),
        ("92급", "주흔30%"),
        flat=("공 12", "DEX 18", "9레벨당 DEX 1"),
    ),
    6: _gear("앱솔랩스 메이지크라운", "helm", 12, _R, None, flat=("INT 12",)),
}


def _flat_hats() -> bytes:
    """잠재의 고정값. 다 드는 줄, 넘쳐서 뒤를 뺀 줄, 고정값뿐인 줄."""
    wide = ("쿨감 3초", "보뎀100%", "올스탯 23%")
    widest = replace(_FLAT_HATS[2], total=wide, flat=("공 12", "9레벨당 STR 1"))
    people = [_wearer(place, gear) for place, gear in _FLAT_HATS.items()]
    return render_items("모자", [*people, _wearer(4, widest)])


def _hardest_items(**marks) -> bytes:
    """남이 연 카드에서 누른 다섯 줄. 넘치는 글, 그림 없음, 끼지 않은 사람이 섞인다."""
    long = "아케인셰이드에너지체인", None
    wide = (
        ("쿨감 14초", "보뎀100%", "크뎀 100%"),
        ("HP+14,200 공+107", "공10.3 STR13.2작"),
    )
    people = [
        Wearer(LONG, LONG, None, _gear(*long, 30, _L, _L, *wide)),
        Wearer(
            "가나다라마바", "주말에는메이플하는친구", None, _gear(*long, 0, None, _E)
        ),
        _wearer(3, None),
        _wearer(4, _gear("에테르넬 시프햇", "hat_thief", 17, _U, _E, ("올12%",))),
        Wearer("단풍이", LONG, None, _gear("모자", "helm", 0, _R)),
    ]
    return render_items("포켓 아이템", people, **marks)


def _open(place: int, gear: Gear | None, *lines) -> tuple[Wearer, Detail]:
    """lines = 잠재, 에디셔널, 추옵(이름, 재료), 작. 6번이 나다."""
    potential, additional, *notes = (*lines, *((),) * (4 - len(lines)))
    person = replace(_wearer(place, gear), image=None)
    return person, Detail(potential, additional, *(Note(*note) for note in notes))


def _open_hats(**marks) -> bytes:
    people = [
        _open(
            2,
            _gear("에테르넬 나이트헬름", "hat_warrior", 22, _L, _L),
            ("쿨감 2초", "STR 12%", "쿨감 2초"),
            ("STR 7%", "공격력 12", "DEX 5%"),
            ("164급", "STR 84 · 올스탯 6% · 공 5"),
            ("12작", "공 72 · STR 32"),
        ),
        _open(
            6,
            _gear("앱솔랩스 메이지크라운", "helm", 18, _U, _R),
            ("INT 9%", "INT 6%", "최대 MP 6%"),
            ("마력 6", "DEX 2%", "이동속도 4"),
            ("92급", "INT 32 · 올스탯 4% · 마 5"),
            ("12작", "모두 주흔 30%"),
        ),
    ]
    return render_item_detail("모자", people, **marks)


def _open_weapons(*places: int) -> bytes:
    lines = {
        2: (
            ("보공 40%", "공격력 12%", "공격력 9%"),
            ("공격력 12%", "공격력 9%", "보공 18%"),
            ("1추", "공 182 · 보공 14% · 데미지 6% · 올스탯 6%"),
            ("9작", "모두 주흔 15%"),
        ),
        6: (
            ("보공 30%", "마력 9%", "마력 6%"),
            ("마력 6%", "마력 3%", "최대 MP 5%"),
            ("일반 2추", "마 167 · 보공 6% · 데미지 4%"),
            ("9작", "모두 주흔 30%"),
        ),
    }
    people = [_open(place, _WEAPONS[place], *lines[place]) for place in places]
    return render_item_detail("무기", people)


def _open_xenon() -> bytes:
    """재료가 많은 제논과 급이 없는 데몬어벤져."""
    people = [
        _open(
            3,
            _gear("아케인셰이드 시프햇", "hat_thief", 17, _U, _E),
            ("올스탯 6%", "STR 9%", "LUK 9%"),
            ("공격력 10", "INT 4%", "최대 HP 3%"),
            ("제논 307급", "STR 30 · DEX 77 · LUK 30 · 올스탯 7% · 공 5"),
            ("9/12작", "모두 주흔 30%"),
        ),
        _open(
            6,
            _gear("아케인셰이드 나이트햇", "hat_warrior", 21, _L, _U),
            ("최대 HP 12%", "최대 HP 9%", "방어력 9%"),
            ("공격력 12", "DEX 5%", "최대 MP 5%"),
            ("HP 4,200", "공 7"),
            ("12작", "모두 주흔 15%"),
        ),
    ]
    return render_item_detail("모자", people)


def _open_ring() -> bytes:
    """특수 반지와 잠재가 없는 반지."""
    people = [
        _open(2, _gear("리스트레인트 링", "ring_seed", ring_level=4)),
        _open(
            6,
            _gear("실버블라썸 링", "ring_silver", 15),
            *((), (), ()),
            ("3작", "모두 주흔 30%"),
        ),
    ]
    return render_item_detail("반지1", people)


def _open_unknown_job() -> bytes:
    """직업을 몰라 추옵의 이름이 없는 사람과 끼지 않은 나."""
    gear = _gear("앱솔랩스 아처후드", "hat_archer", 17, _U, None)
    options = ("DEX 9%", "올스탯 6%", "피격 시 5% 확률로 2초간 무적")
    flame = ("", "STR 12 · DEX 48 · 올스탯 5%")
    people = [_open(4, gear, options, (), flame, ("0/12작",)), _open(6, None)]
    return render_item_detail("모자", people)


def _open_long_options() -> bytes:
    """두 줄로 쓰는 긴 옵션. 위는 추옵과 작이 있고 아래는 없다."""
    recovery = "HP 회복 아이템 및 회복 스킬 효율 30%"
    people = [
        _open(
            2,
            _gear("앱솔랩스 나이트슈즈", None, 17, _U, _E),
            ("DEX 6%", "9레벨당 STR 2", recovery),
            ("INT 2%", "피격 시 5% 확률로 2초간 무적", "방어력 60"),
            ("92급", "STR 52 · 올스탯 4%"),
            ("7작", "모두 주흔 30%"),
        ),
        _open(
            6,
            _gear("앱솔랩스 메이지슈즈", None, 0, _U, _R),
            (recovery, "공격 시 20% 확률로 240의 HP 회복", "INT 6%"),
            ("마력 6", "9레벨당 INT 1", "이동속도 4"),
        ),
    ]
    return render_item_detail("신발", people)


def _hardest_open(**marks) -> bytes:
    """긴 이름, 긴 옵션, 넘치는 재료, 그림 없음."""
    option = "공격 시 20% 확률로 240의 HP 회복"
    everything = "STR 130 · DEX 177 · INT 130 · LUK 130 · HP 4,200 · 올스탯 7% · 공 150"
    lines = (option,) * 3, (option,) * 3, ("", everything), ("12/12작", everything)
    name = "아케인셰이드에너지체인 오브 더 가디언 엔젤"
    people = [
        (replace(person, name=LONG, owner=LONG), detail)
        for person, detail in (
            _open(2, _gear(name, None, 30, _L, _L), *lines),
            _open(6, _gear("선택받은 자의 아주 오래된 증표", None, 0, _E), *lines),
        )
    ]
    return render_item_detail("포켓 아이템", people, **marks)


def _proud(place: int, gear: Gear) -> Wearer:
    """축하하는 표정으로 선다."""
    *_, look, _ = _FRIENDS[place - 1]
    image = (_CHARACTERS / f"{look}_A00_E09.png").read_bytes()
    return replace(_wearer(place, gear), image=image)


def _brag(place: int, gear: Gear, **kwargs) -> bytes:
    return render_brag(_proud(place, gear), **kwargs)


def _hardest_brag() -> bytes:
    """긴 이름, 넘치는 글, 그림 없음."""
    wide = ("보뎀120%", "공120%", "올스탯60%"), ("제논 9,999급", "공99.9 STR99.9작")
    gear = _gear(_LONG_ITEM, None, 30, _L, _L, *wide)
    return render_brag(Wearer(LONG, LONG * 3, None, gear), challengers=True)


# 공유용 그림 (#366). 돌의정령이 만든 링크다. 이름은 모두 캐릭터 이름이고, 가린 친구는 두건 캐릭터와 `친구` 다


def _named(person: Stand | Racer | Wearer) -> Stand | Racer | Wearer:
    return replace(person, owner=person.name)


def _hooded(stand: Stand, value: str) -> Stand:
    """가린 친구에게서 지우는 것."""
    friend = texts.SHARE_FRIEND
    return replace(stand, name="", owner=friend, value=value, sub="", frames=())


def _share(*seen: int, me: int = 2) -> bytes:
    """seen = 이름이 나오는 친구의 순위. 4위 아래의 나는 네 번째 단상에 선다."""
    shown, stands = {me, *seen}, []
    score = {place: round(_FRIENDS[place - 1][3] * 10**8) for place in range(1, 11)}
    for place in (2, 1, 3, *([me] if me > 3 else [])):
        stand = _named(_stand(place, sub=""))
        if place not in shown:
            stand = _hooded(stand, rough_power(score[place]))
        elif place > 1 and 1 in shown:
            stand = replace(stand, sub=power.behind(score[1], score[place]))
        stands.append(stand)
    return _podium(*stands, motion=False, png=True)


def _share_pair(*, hidden: bool = False) -> bytes:
    me, friend = (
        replace(_named(_stand(i)), sub="", place=texts.SHARE_PLACE.format(rank=i))
        for i in (2, 1)
    )
    if hidden:
        friend = _hooded(friend, rough_power(482_100_000))
        return _podium(me, friend, close=True, motion=False, png=True)
    return _pair(me, friend, "+7160만", motion=False, png=True)


def _share_luck(*seen: int, me: int = 2) -> bytes:
    """가린 친구의 단상에는 순위뿐이다."""
    stands = []
    for place in (2, 1, 3, *([me] if me > 3 else [])):
        got = _won({1: 8, 2: 21, 3: 34}.get(place, 57), 42 + place)
        sub = (luck.cell if me > 3 else luck.sub)(got)
        stand = _named(_stand(place, value=luck.label(got), sub=sub))
        stands.append(stand if place in (me, *seen) else _hooded(stand, ""))
    return _luck(*stands, motion=False, png=True)


def _hardest_share(draw: Callable[..., bytes], value: str, sub: str) -> bytes:
    """네 단상에 가장 긴 이름과 값. 그림이 없는 사람도 두건 캐릭터다."""
    stands = [Stand(LONG, LONG, value, rank=rank, sub=sub) for rank in (2, 1, 3, 117)]
    return draw(*stands, motion=False, png=True, **MARKS)


def _share_level(*others: int, seen: Sequence[int] = ()) -> bytes:
    """나는 2위다. others = 함께 선 친구의 순위. 이름이 나오는 이웃 사이에만 차이가 있다."""
    racers = [_named(_racer(i)) for i in sorted((2, *others), reverse=True)]
    for i, racer in enumerate(racers):
        if racer.rank not in (2, *seen):
            friend = texts.SHARE_FRIEND
            racers[i] = replace(racer, name="", owner=friend, ratio=None, image=None)
    gaps = [
        (level.gap(a.level + a.ratio, b.level + b.ratio), b.rank == 2)
        if a.name and b.name
        else ("", False)
        for b, a in pairwise(racers)
    ]
    return render_level(racers, gaps, week=("돌의정령", "0.4레벨"), png=True)


def _walker(place: int, *seen: int) -> tuple[int, bytes | None]:
    """미리보기에 서는 한 사람. 가린 친구는 그림이 없다."""
    return place, _stand(place).frames[1] if place in seen else None


def _brag_preview() -> bytes:
    image = (_CHARACTERS / "warrior_A00_E09.png").read_bytes()
    return render_brag_preview(image, _FLAT_HATS[2])


def _row(name: str, today: int = 0, later: int = 0, *, done: int = 0) -> HomeRow:
    return HomeRow(name, name, today, later, done)


def _faces(rows: Sequence[HomeRow]) -> dict[str, bytes | None]:
    """그림이 있는 직업만 다 끝낸 표정(E09)이 있다. 긴 이름은 그림 없이 그린다."""
    looks, faces = ("archer", "warrior", "arc", "pirate"), {}
    for i, row in enumerate(rows):
        emotion = "E02" if row.today else "E09"
        picture = _CHARACTERS / f"{looks[i % 4]}_A00_{emotion}.png"
        faces[row.ocid] = None if row.name == LONG else picture.read_bytes()
    return faces


def _home(*rows: HomeRow, **kwargs) -> bytes:
    return render_scheduler_home(rows, _faces(rows), date(2026, 12, 28), **kwargs)


_THREE_LEFT = (
    _row("핑크빈", 3, 5, done=9),
    _row("별사탕", 2, 4, done=9),
    _row("초록달팽이", done=11),
)


def _home_of(count: int) -> bytes:
    """뒤의 1/4 은 다 끝냈다."""
    rows = []
    for i in range(count):
        left = [max(6 - i // 3, 0), 12 - i // 3] if i < count * 3 // 4 else []
        name = f"{_FRIENDS[i % 10][0]}{i // 10 or ''}"
        rows.append(_row(name, *left, done=3 + i * 5 % 9))
    return _home(*rows)


_PLANS = (
    HomePlan("하드 세렌", datetime(2026, 12, 28, 21, 30, tzinfo=KST), 3, 6),
    HomePlan("이벤트 코인 쓰기", datetime(2026, 12, 30, 18, 0, tzinfo=KST), alone=True),
    HomePlan("길드 플래그 레이스", datetime(2027, 1, 2, 20, 0, tzinfo=KST), 12),
)


def _hardest_plans() -> list[HomePlan]:
    """20자 제목, 가장 긴 시각, `외 100개`."""
    late = datetime(2026, 12, 30, 22, 30, tzinfo=KST)
    return [HomePlan(LONG * 2, late, 25), HomePlan("가" * 20, late, 6, 6)] * 51


def _members(count: int) -> list[Member]:
    """들어온 순서. 여섯째는 키가 없는 친구고, 걷는 그림이 없는 사람은 서 있는다."""
    members = []
    for name, owner, *_, look, emotion in _FRIENDS * 3:
        walk = [_CHARACTERS / f"{look}_A02.{i}_{emotion}.png" for i in range(4)]
        walk = [frame.read_bytes() for frame in walk if frame.exists()]
        members.append(Member(owner or name, name, _picture(look), walk))
    members.insert(5, Member("수아"))
    return members[:count]


def _plan(count: int, capacity: int = 6, title="하드 세렌 약속", **kwargs) -> bytes:
    at = datetime(2027, 1, 5, 21, 30, tzinfo=KST)
    given = {"capacity": capacity, "frame_ms": FRAME_MS} | kwargs
    return render_plan(title, at, _members(count), **given)


def _hardest_plan(count: int, **kwargs) -> bytes:
    """20자 제목, 긴 이름, 가장 긴 시각."""
    at = datetime(2027, 12, 29, 22, 30, tzinfo=KST)
    people = [Member(LONG * 2, LONG)] * count
    return render_plan("가" * 20, at, people, frame_ms=FRAME_MS, **kwargs)


def _done_day(count: int, **kwargs) -> bytes:
    rows = [
        _row(f"{_FRIENDS[i % 10][0]}{i // 10 or ''}", done=3 + i * 5 % 9)
        for i in range(count)
    ]
    given = {"motion": True} | kwargs
    return render_scheduler_done(rows, _faces(rows), date(2026, 12, 28), **given)


def _hardest_done() -> bytes:
    """긴 이름 셋. 둘은 그림이 없고, 장애 때의 마지막 값이다."""
    rows = [HomeRow(str(i), LONG, 0, 0, 41) for i in range(3)]
    faces = {"1": (_CHARACTERS / "arc_A00_E09.png").read_bytes()}
    day = date(2026, 12, 28)
    return render_scheduler_done(rows, faces, day, badge=_STALE, motion=False)


def _hardest_home(*more: HomeRow, **kwargs) -> bytes:
    """가장 긴 이름, 두 자리 수, 하나도 안 끝낸 캐릭터와 주간 하나만 남은 캐릭터."""
    return _home(
        _row(LONG, 14, 27, done=8),
        _row("가나다라마바", 10, 25),
        _row("별사탕", 0, 1, done=40),
        *more,
        **kwargs,
    )


def _detail(
    row: HomeRow,
    info: str,
    today: Sequence[Item] = (),
    later: Sequence[Item] = (),
    *,
    look: str | None = "archer_A00_E02",
    **kwargs,
) -> bytes:
    picture = (_CHARACTERS / f"{look}.png").read_bytes() if look else None
    day = date(2026, 12, 28)
    return render_scheduler_detail(row, info, today, later, picture, day, **kwargs)


_STALE = "09:40 기준 · 지금 값이 아니에요"
_DAILY_LEFT = (Item("유령선 EX"), Item("스타포스 필드"), Item("경험치 획득"))
_LATER = (
    Item("루시드", "하드", "수요일까지"),
    Item("윌", "하드", "수요일까지"),
    Item("몬스터파크", "7/14", "주간"),
    Item("에픽 던전", when="주간"),
    Item("검은 마법사", "하드", "이달 말까지"),
)


def _hardest_detail(count: int, name="선택받은 세렌", **kwargs):
    """남은 것 count 개. 앞의 반은 오늘까지다."""
    whens = ("수요일까지", "주간", "길드", "이달 말까지", "보스")
    names = [Item(f"{name}{i or ''}", "익스트림") for i in range(count)]
    today = names[: count // 2]
    later = [
        item._replace(when=whens[i % 5]) for i, item in enumerate(names[count // 2 :])
    ]
    row = _row(LONG, len(today), len(later), done=3)
    return _detail(row, "Lv.300 · 챌린저스4", today, later, **kwargs)


def _last_week(
    blocks: Sequence[Line],
    days: Sequence[Line],
    *,
    who=("돌의정령", "Lv.288 · 스카니아"),
    look: str | None = "warrior_A00_E02",
) -> bytes:
    picture = (_CHARACTERS / f"{look}.png").read_bytes() if look else None
    span = texts.SCHEDULER_LAST_WEEK, "12월 24일 목 ~ 12월 30일 수"
    missed = texts.SCHEDULER_MISSED
    return render_scheduler_week(*who, *span, missed, blocks, days, picture)


def _this_week() -> bytes:
    """말일이 든 주. 지난 말일에 못 한 것만 놓친 것이라고 적는다."""
    return render_scheduler_week(
        "돌의정령",
        "Lv.288 · 스카니아",
        texts.SCHEDULER_THIS_WEEK,
        "12월 31일 목 ~ 어제",
        texts.SCHEDULER_LEFT_TODO,
        [
            Line("주간 보스", 11, 12, ("하드 세렌",)),
            Line("주간", 4, 6, ("몬스터파크", "지하 수로")),
            Line("12월 월간", 0, 1, ("놓친 것 하드 검은 마법사",)),
        ],
        [Line("1/1 금", 17, 17), Line("12/31 목", 16, 17, ("스타포스 필드",))],
        (_CHARACTERS / "warrior_A00_E02.png").read_bytes(),
    )


_WEEK_DAYS = [f"12/{30 - i} {'수화월일토금목'[i]}" for i in range(7)]
_AWAY = texts.SCHEDULER_NO_RECORD
_FIVE_MISSED = ("유령선 EX", "경험치 획득", "스타포스 필드", "몬스터파크", "세르니움")


def _hardest_week() -> bytes:
    """긴 이름과 가장 긴 레벨, 두 자리 수, 하나도 안 들어가는 이름, 못 받은 날, 그림 없음."""
    boss = "익스트림 최초의 대적자와 함께 오는 아주 긴 이름의 보스"
    days = [Line(day, 0, 40, (f"{LONG} 퀘스트",) * 40) for day in _WEEK_DAYS]
    days[3] = Line(_WEEK_DAYS[3], said=texts.SCHEDULER_NOT_FETCHED)
    blocks = [
        Line("주간 보스", 12, 14, (boss, boss)),
        Line("주간", 0, 23, ("무릉",) * 23),
    ]
    who = LONG * 2, "Lv.300 · 챌린저스4"
    return _last_week(blocks, days, who=who, look=None)


_TODAY = date(2026, 12, 28)
# 순위 순서대로 (30일 동안 오른 레벨, 오른 때)
_GROWTH = [
    (0.42, "꾸준히"),
    (1.89, "막판"),
    (0.17, "쉬다가"),
    (1.05, "꾸준히"),
    (2.31, "한 번에"),
    (0.74, "꾸준히"),
    (1.12, "막판"),
    (0.0, "꾸준히"),
    (1.6, "한 번에"),
    (2.05, "막판"),
]


def _days_of(period: int) -> list[date]:
    """봇이 뽑는 날짜 — 30일은 3일 간격과 어제, 7일은 매일. 끝은 오늘이다."""
    days = [_TODAY - timedelta(days=i) for i in range(period, 0, -1)]
    picked = days if period == 7 else [d for d in days if d.toordinal() % 3 == 0]
    return sorted({*picked, days[-1], _TODAY})


def _grown(when: str, part: float) -> float:
    """기간의 part(0~1)까지 오른 비율."""
    return {
        "꾸준히": part,
        "막판": part * 0.3 if part < 0.7 else 0.21 + (part - 0.7) / 0.3 * 0.79,
        "쉬다가": min(part, 0.4) + max(0, part - 0.8) * 3,
        "한 번에": 0.15 * part + 0.85 * min(1, max(0, (part - 0.45) / 0.15)),
    }[when]


def _exp(place: int, *, period=30, step=0.41, **kwargs) -> ExpEntry:
    """place 위의 한 줄. step = 앞사람과의 레벨 차."""
    name, *_, look, _ = _FRIENDS[(place - 1) % 10]
    gain, when = _GROWTH[(place - 1) % 10]
    gain = kwargs.pop("gain", gain)
    now = 287.92 - (place - 1) * step
    points = [
        (day, now - gain * (1 - _grown(when, 1 - (_TODAY - day).days / period)))
        for day in _days_of(period)
    ]
    given = {
        "name": name,
        "level": int(now),
        "percent": int(now % 1 * 100),
        "rank": place,
        "points": points,
        "face": _picture(look),
    }
    return ExpEntry(**given | kwargs)


def _missing(entry: ExpEntry, *lost: int, keep: int = 99) -> ExpEntry:
    """기록이 빠진 줄. lost = 빠진 점의 차례, keep = 끝에서 남길 점의 수."""
    count = len(entry.points)
    points = [
        (day, None if i in lost or i < count - keep else value)
        for i, (day, value) in enumerate(entry.points)
    ]
    return replace(entry, points=points)


def _graph(*rows: ExpEntry, period=30, **kwargs) -> bytes:
    return render_progress_graph(rows, period=period, **kwargs)


def _moving_graph(count: int, period: int, **kwargs) -> bytes:
    """주간 글과 `/비교` 의 그래프 — 선이 한 번 그려지고 멈춘다. 셋째는 사흘 전에 왔고 넷째는 며칠이 비었다."""
    rows = [_exp(i, period=period) for i in range(1, count + 1)]
    rows[2] = _missing(rows[2], keep=3)
    rows[3] = _missing(rows[3], 2, 3, 4)
    return Graph(rows, period=period, **kwargs).picture(motion=True)


def _climbing_graph(count: int) -> bytes:
    """레벨이 비슷해 순위가 바뀐 서버."""
    climbed = {2: 2, 5: 2, 7: 1}
    return _graph(*(_exp(i, climbed=climbed.get(i, 0)) for i in range(1, count + 1)))


def _second_graph_page() -> bytes:
    """11위부터. 메달이 없다."""
    rows = [_exp(i) for i in range(11, 21)]
    rows[1] = replace(rows[1], climbed=12)
    rows[4:6] = [replace(row, rank=15) for row in rows[4:6]]
    return _graph(*rows)


def _fallen_graph() -> bytes:
    """레벨이 내려간 날이 있는 줄. 셋째는 첫날보다 낮아졌다."""

    def moved(entry: ExpEntry, *moves: float) -> ExpEntry:
        now, count = entry.points[-1][1], len(entry.points)
        values = [now + moves[i * len(moves) // count] for i in range(count - 1)]
        days = [day for day, _ in entry.points]
        return replace(entry, points=list(zip(days, [*values, now], strict=True)))

    return _graph(
        _exp(1),
        moved(_exp(2), -0.6, -0.5, -1.4, -0.8, -0.2),
        moved(_exp(3), 0.9, 0.4, 0.6, 0.2),
        _exp(4),
    )


def _hardest_graph(count: int, **kwargs) -> bytes:
    """긴 이름, 그림 없음, 빠진 날, 그대로인 사람, 새 친구, 기록 없음, 하루뿐인 사람."""
    rows = [
        _exp(1, name=LONG * 2, face=None),
        _missing(_exp(2, name="가나다라마바", face=None), 3, 4, 5),
        _exp(3, name="MapleMate123", gain=0, challengers=count == 5),
        _missing(_exp(4), keep=2),
        _missing(_exp(5), keep=0),
        _missing(_exp(6), keep=1),
        *(_exp(i, name=LONG, step=9, gain=9) for i in range(7, 10)),
        _exp(10, name=LONG, gain=30),
    ]
    rows[1] = replace(rows[1], rank=1)
    return _graph(*rows[:count], stale=True, **kwargs)


# 이름 → 그리는 함수. 카드는 WebP 바이트, 상태 화면은 임베드다. 새 카드는 여기에
# 더하고 `--update` 한다.
SAMPLES: dict[str, Callable[[], bytes | discord.Embed]] = {
    "한 명": lambda: _solo(caption=texts.SOLO_CAPTION),
    "한 명, 마지막 값": lambda: _solo(stale=True),
    "한 명, 레벨": lambda: _solo(value="Lv.286", title="레벨", detail="", exp=0.79),
    "한 명, 긴 이름과 그림 없음": lambda: _solo(
        LONG, LONG * 2, BIG, None, detail="Lv.299 99%", **MARKS
    ),
    "두 명": lambda: _pair(_stand(2), _stand(1), "+7160만"),
    "두 명, 1위 없음": lambda: _pair(_stand(7), _stand(6), "+4600만"),
    "두 명, 동률": lambda: _pair(
        _stand(2, value="4억 8210만", rank=1, place=_at("공동 1")),
        _stand(1, place=_at("공동 1")),
        texts.COMPARE_TIED,
        gap_note=("", ""),
    ),
    "두 명, 긴 이름과 그림 없음": lambda: _hardest_podium(2, 1, gap=f"+{BIG}"),
    "두 명, 레벨": lambda: _level(_racer(2), _racer(1), stale=True),
    "두 명, 레벨 동률": lambda: _level(_racer(2, 288.54, rank=1), _racer(1, 288.54)),
    "시상대, 내가 2위": lambda: _top(),
    # 누가 불러도 9명까지는 4위부터 모두가 나온다(#277)
    "시상대, 다섯 명": lambda: _top(cells=[_cell(4), _cell(5)]),
    "시상대, 내가 6위": lambda: _top(cells=[_cell(5), _cell(6), _cell(7)], **MARKS),
    "시상대, 내가 4위": lambda: _top(cells=[_cell(4)]),
    "시상대, 아홉 명": lambda: _top(cells=[_cell(i) for i in range(4, 10)]),
    "시상대, 아홉 명 긴 이름과 그림 없음": lambda: _hardest_podium(
        2, 1, 3, cells=[_long_cell(i) for i in range(4, 10)]
    ),
    "시상대, 공동 1위": lambda: _podium(
        _stand(2, value="4억 8210만", rank=1, sub=""),
        _stand(1),
        _stand(3),
        challengers=True,
    ),
    "시상대, 공동 3위": lambda: _podium(
        _stand(2),
        _stand(1),
        _stand(3),
        cells=[_cell(4, value="3억 2400만", rank=3), _cell(5)],
    ),
    "시상대, 긴 이름과 그림 없음": lambda: _hardest_podium(
        2, 1, 3, cells=[_long_cell(rank) for rank in (99, 100, 101)]
    ),
    "강화 운, 세 명": lambda: _luck(
        _lucky(2, 21, 34), _lucky(1, 8, 42), _lucky(3, 91, 1204)
    ),
    "강화 운, 두 명": lambda: _luck(
        _lucky(2, 42, 37),
        _lucky(1, 8, 42),
        gap="34%p",
        gap_note=("서준", texts.PAIR_LUCK),
    ),
    "강화 운, 두 명 동률": lambda: _luck(
        _lucky(2, 21, 35, rank=1), _lucky(1, 21, 207), gap=texts.COMPARE_TIED
    ),
    "강화 운, 내가 6위": lambda: _luck(
        _lucky(2, 8, 35, rank=1),
        _lucky(1, 8, 61),
        _lucky(3, 34, 42),
        cells=[
            _cell(i, **_luck_cell(top, tries))
            for i, top, tries in ((5, 52, 37), (6, 61, 53), (7, 78, 128))
        ],
    ),
    "강화 운, 아홉 명": lambda: _luck(
        _lucky(2, 3, 39),
        _lucky(1, 0, 40),
        _lucky(3, 8, 35),
        cells=[
            _cell(i, **_luck_cell(top, tries))
            for i, top, tries in (
                (4, 9, 36),
                (5, 42, 37),
                (6, 55, 31),
                (7, 78, 128),
                (8, 99, 35),
                (9, 100, 230),
            )
        ],
    ),
    "강화 운, 큰 머리 장식": _masked_luck,
    "강화 운, 긴 이름과 그림 없음": _hardest_luck,
    "강화 운, 받는 중": lambda: _waiting(_stand(3).frames),
    "강화 운, 받기가 멈춤": lambda: _waiting([_picture("thief")]),
    "강화 운, 받는 중 긴 이름과 그림 없음": lambda: _waiting(
        [], name=LONG, owner=LONG * 2
    ),
    "강화 운, 한 명": lambda: _solo(
        **_tried(34, 42), title=luck.LABEL, detail="", note=texts.LUCK_NOTE
    ),
    "강화 운, 한 명 긴 이름과 그림 없음": lambda: _solo(
        LONG,
        LONG * 2,
        look=None,
        **_tried(100, 20_000),
        title=luck.LABEL,
        detail="",
        note=texts.LUCK_NOTE,
        stale=True,
    ),
    "내 캐릭터 전투력, 두 명": lambda: _spec(2),
    "내 캐릭터 전투력, 세 명": lambda: _spec(3),
    "내 캐릭터 전투력, 네 명": lambda: _spec(4),
    "내 캐릭터 전투력, 다섯 명": lambda: _spec(5),
    "내 캐릭터 전투력, 네 명 긴 이름과 그림 없음": lambda: _hardest_spec(4),
    "내 캐릭터 전투력, 다섯 명 긴 이름과 그림 없음": lambda: _hardest_spec(5),
    "레벨, 1위 있음": lambda: _level(
        _racer(3), _racer(2), _racer(1), me=1, week=("지우", "0.4레벨")
    ),
    "레벨, 1위 없음": lambda: _level(_racer(7), _racer(6), _racer(5), me=1),
    "레벨, 나 없음": lambda: _level(_racer(3), _racer(2), _racer(1), challengers=True),
    "레벨, 동률": lambda: _level(
        _racer(3),
        _racer(2, 288.54, rank=1),
        _racer(1, 288.54, rank=1),
        me=1,
    ),
    # % 가 같으면 둘째 자리까지 적는다. 세 사람의 레벨이 크게 다르다
    "레벨, 같은 퍼센트": lambda: _level(
        _racer(3, 270),
        _racer(2, 288.5409),
        _racer(1, 288.5482),
        me=1,
    ),
    "레벨, 긴 이름과 그림 없음": lambda: _hardest_level(3),
    "레벨, 두 명 긴 이름과 그림 없음": lambda: _hardest_level(2),
    "전체 순위, 첫 쪽": lambda: _top(
        title="전투력 전체 순위",
        cells=[_cell(i) for i in range(4, 11)],
        count=10,
    ),
    "전체 순위, 레벨 첫 쪽": _first_level_page,
    "전체 순위, 첫 쪽 긴 이름과 그림 없음": _hardest_first_page,
    "전체 순위, 10명": lambda: render_rank_page(
        "전투력 전체 순위", 10, [_cell(i) for i in range(1, 11)]
    ),
    "전체 순위, 마지막 쪽": lambda: render_rank_page(
        "전투력 전체 순위", 13, [_cell(i, rank=i + 3) for i in (8, 9, 10)], stale=True
    ),
    "전체 순위, 긴 이름과 그림 없음": lambda: _hardest_page(**MARKS),
    "전체 순위, 강화 운 마지막 쪽": lambda: render_rank_page(
        "강화 운 전체 순위",
        120,
        [
            _long_cell(99, **_listed(42, 20_000)),
            _long_cell(100, **_listed(100, 20_000)),
        ],
        note=texts.LUCK_NOTE,
        stale=True,
    ),
    "전체 순위, 강화 운 둘째 쪽": lambda: render_rank_page(
        "강화 운 전체 순위",
        20,
        [
            _cell(
                i,
                **_listed(top, tries),
                rank=i + 10,
            )
            for i, top, tries in (
                (1, 8, 37),
                (2, 34, 35),
                (3, 42, 42),
                (4, 48, 53),
                (5, 55, 128),
                (6, 61, 999),
                (7, 78, 31),
                (8, 91, 1200),
                (9, 99, 46),
                (10, 100, 64),
            )
        ],
        note=texts.LUCK_NOTE,
    ),
    "경험치 그래프, 한 명": lambda: _graph(_exp(1)),
    "경험치 그래프, 두 명": lambda: _graph(_exp(1), _exp(2)),
    "경험치 그래프, 세 명": lambda: _graph(
        *(_exp(i, period=7, gain=0.2 * i) for i in (1, 2, 3)), period=7
    ),
    "경험치 그래프, 다섯 명": lambda: _climbing_graph(5),
    "경험치 그래프, 여섯 명": lambda: _climbing_graph(6),
    "경험치 그래프, 10명": lambda: _climbing_graph(10),
    "경험치 그래프, 11위부터": _second_graph_page,
    "경험치 그래프, 공동 순위": lambda: _graph(
        _exp(1, climbed=1),
        _exp(2),
        replace(_exp(3), level=287, percent=51, rank=2),
        _exp(4, challengers=True),
    ),
    "경험치 그래프, 한 사람만 30레벨": lambda: _graph(
        *(_exp(i, step=5) for i in range(1, 5)), _exp(5, step=5, gain=30)
    ),
    "경험치 그래프, 내려간 기록": _fallen_graph,
    "경험치 그래프, 기록이 이틀": lambda: _graph(
        *(_missing(_exp(i), keep=2) for i in (1, 2, 3))
    ),
    "경험치 그래프, 기록이 하루": lambda: _graph(
        *(_missing(_exp(i), keep=1) for i in range(1, 6))
    ),
    "경험치 그래프, 한 명 기록이 하루": lambda: _graph(_missing(_exp(1), keep=1)),
    "경험치 그래프, 그려지는 다섯 명": lambda: _moving_graph(5, 7),
    "경험치 그래프, 그려지는 10명": lambda: _moving_graph(10, 30, challengers=True),
    "경험치 그래프, 긴 이름과 그림 없음": lambda: _hardest_graph(5),
    "경험치 그래프, 10명 긴 이름과 그림 없음": lambda: _hardest_graph(
        10, challengers=True
    ),
    "아이템, 한 명": lambda: _weapons(6),
    "아이템, 두 명": lambda: _weapons(6, 1),
    "아이템, 네 명": lambda: _weapons(2, 1, 3, 6),
    "아이템, 별 없는 부위": _emblems,
    "아이템, 특수 반지와 빈 칸": _rings,
    "아이템, 한벌옷": _bottoms,
    "아이템, 이름뿐인 부위": _medals,
    "아이템, 고정값": _flat_hats,
    "아이템, 챌린저스": lambda: _weapons(6, 1, challengers=True),
    "아이템, 마지막 값": lambda: _weapons(2, 1, 3, 6, stale=True),
    "아이템, 긴 이름과 그림 없음": _hardest_items,
    "아이템, 긴 이름과 표시 둘": lambda: _hardest_items(**MARKS),
    "아이템 자세히": _open_hats,
    "아이템 자세히, 무기": lambda: _open_weapons(2, 6),
    "아이템 자세히, 한 명": lambda: _open_weapons(2),
    "아이템 자세히, 제논과 데몬어벤져": _open_xenon,
    "아이템 자세히, 특수 반지와 잠재 없음": _open_ring,
    "아이템 자세히, 직업을 모름과 끼지 않음": _open_unknown_job,
    "아이템 자세히, 긴 옵션": _open_long_options,
    "아이템 자세히, 긴 이름과 긴 옵션": _hardest_open,
    "아이템 자세히, 챌린저스": lambda: _open_hats(challengers=True),
    "아이템 자세히, 긴 이름과 표시 둘": lambda: _hardest_open(**MARKS),
    "아이템 자랑": lambda: _brag(2, _WEAPONS[2]),
    "아이템 자랑, 고정값": lambda: _brag(2, _FLAT_HATS[2]),
    "아이템 자랑, 특수 반지": lambda: _brag(
        1, _gear("리스트레인트 링", "ring_seed", ring_level=4)
    ),
    "아이템 자랑, 챌린저스와 잠재 없음": lambda: _brag(
        4, _gear("실버블라썸 링", "ring_silver", 15), challengers=True
    ),
    "아이템 자랑, 이름만 있는 훈장": lambda: _brag(
        5, _gear("칠요의 몬스터파커", "medal")
    ),
    "아이템 자랑, 긴 이름과 그림 없음": _hardest_brag,
    "공유, 모두 보임": lambda: _share(1, 3),
    "공유, 한 명만 가림": lambda: _share(1),
    "공유, 1위를 가림": lambda: _share(3),
    "공유, 모두 가림": _share,
    "공유, 내가 6위": lambda: _share(1, 2, 3, me=6),
    "공유, 내가 6위 모두 가림": lambda: _share(me=6),
    "공유, 긴 이름과 그림 없음": lambda: _hardest_share(_podium, BIG, "−1234.5억"),
    "공유, 두 명": _share_pair,
    "공유, 두 명 가림": lambda: _share_pair(hidden=True),
    "공유, 레벨": lambda: _share_level(1, 3, seen=(1, 3)),
    "공유, 레벨 1위를 가림": lambda: _share_level(1, 3, seen=(3,)),
    "공유, 레벨 모두 가림": lambda: _share_level(1, 3),
    "공유, 레벨 두 명": lambda: _share_level(1, seen=(1,)),
    "공유, 레벨 두 명 가림": lambda: _share_level(1),
    "공유, 강화 운": lambda: _share_luck(1, 3),
    "공유, 강화 운 한 명만 가림": lambda: _share_luck(3),
    "공유, 강화 운 내가 6위": lambda: _share_luck(1, me=6),
    "공유, 강화 운 긴 이름과 그림 없음": lambda: _hardest_share(
        _luck, luck.label(_won(100, 1)), luck.cell(_won(100, 20_000))
    ),
    "공유, 아이템 자랑": lambda: render_brag(
        _named(_proud(2, _FLAT_HATS[2])), png=True
    ),
    "공유 미리보기, 모두 보임": lambda: render_preview(
        [_walker(i, 1, 2, 3) for i in (2, 1, 3)]
    ),
    "공유 미리보기, 모두 가림": lambda: render_preview(
        [_walker(i, 2) for i in (2, 1, 3)]
    ),
    "공유 미리보기, 내가 6위": lambda: render_preview(
        [_walker(i, 1, 6) for i in (2, 1, 3, 6)]
    ),
    "공유 미리보기, 두 명": lambda: render_preview([_walker(i, 1, 2) for i in (2, 1)]),
    "공유 미리보기, 두 명 가림": lambda: render_preview(
        [_walker(i, 2) for i in (2, 1)]
    ),
    "공유 미리보기, 두 명 동률": lambda: render_preview(
        [(1, _picture("warrior")), (1, _picture("archer"))]
    ),
    "공유 미리보기, 레벨": lambda: render_level_preview(
        [(3, _picture("thief")), (2, _picture("warrior")), (1, None)]
    ),
    "공유 미리보기, 레벨 두 명": lambda: render_level_preview(
        [(2, _picture("warrior")), (1, _picture("archer"))]
    ),
    "공유 미리보기, 세 자리 순위": lambda: render_level_preview(
        [(119, _picture("mage")), (118, None), (117, None)]
    ),
    "공유 미리보기, 네 번째가 세 자리": lambda: render_preview(
        [(2, None), (1, None), (3, None), (117, _picture("mage"))]
    ),
    "공유 미리보기, 아이템 자랑": _brag_preview,
    "소식, 역전": _overtake,
    "소식, 역전 걷는 그림 없음": lambda: _overtake(motion=False),
    "소식, 다시 역전": lambda: _overtake("사흘 만에", again=True),
    "소식, 다시 역전 긴 이름과 그림 없음": lambda: render_overtake(
        *_long_racers(),
        None,
        again=True,
        note="일주일 만에",
        motion=True,
        challengers=True,
    ),
    "소식, 추격": lambda: _gap(287.5, 287.84, "0.8레벨"),
    "소식, 거의 동률": lambda: _gap(287.5009, 287.503, "0.2레벨"),
    "소식, 벌리기": lambda: _gap(287.5, 287.84, "0.1레벨", texts.NEWS_CARD_WIDEN),
    "소식, 벌리기 긴 이름과 그림 없음": lambda: render_gap(
        *_long_racers(),
        texts.NEWS_CARD_WIDEN,
        "98.5레벨",
        "100.5레벨",
        challengers=True,
    ),
    "일일 소식, 한 명": lambda: _daily("Lv.288"),
    "일일 소식, 한 명 전투력": lambda: _daily("전투력 5억"),
    "일일 소식, 한 명이 여러 건": lambda: _daily(_THREE_FEATS),
    "일일 소식, 한 명 전투력 역전": lambda: _daily("전투력으로 {지우} 님을 역전"),
    "일일 소식, 두 명": lambda: _daily("Lv.281", "Lv.280", badge=CHALLENGERS),
    "일일 소식, 세 명": lambda: _daily(*_DAILY[:3]),
    "일일 소식, 세 명 전투력 역전": lambda: _daily(*_PASSED[:3]),
    "일일 소식, 다섯 명": lambda: _daily(*_DAILY[:5]),
    "일일 소식, 다섯 명 전투력 역전": lambda: _daily(*_PASSED[:5]),
    "일일 소식, 여섯 명": lambda: _daily(*_DAILY[:6]),
    "일일 소식, 여섯 명 전투력 역전": lambda: _daily(*_PASSED),
    "일일 소식, 10명": lambda: _daily(*_DAILY),
    "일일 소식, 한 명 긴 이름과 그림 없음": lambda: _hardest_daily(1),
    "일일 소식, 두 명 긴 이름과 그림 없음": lambda: _hardest_daily(2),
    "일일 소식, 세 명 긴 이름과 그림 없음": lambda: _hardest_daily(3),
    "일일 소식, 다섯 명 긴 이름과 그림 없음": lambda: _hardest_daily(5),
    "일일 소식, 10명 긴 이름과 그림 없음": lambda: _hardest_daily(MAX_STARS),
    "일일 소식, 넘친 소식 두 명": lambda: _daily(*_SPILLED[:2], rows=True),
    "일일 소식, 넘친 소식 다섯 명": lambda: _daily(*_SPILLED[:5], rows=True),
    "일일 소식, 넘친 소식 여섯 명": lambda: _daily(*_SPILLED, rows=True),
    "일일 소식, 넘친 소식 긴 이름과 그림 없음": _hardest_spilled,
    "새 친구": lambda: _newcomer(2),
    "새 친구, 챌린저스": lambda: _newcomer(1, badge=CHALLENGERS),
    "새 친구, 걷는 그림 없음": lambda: _newcomer(4, walk=()),
    "새 친구, 큰 머리 장식": _masked_newcomer,
    "새 친구, 긴 이름": lambda: _newcomer(
        3, name=LONG * 3, character=LONG, level=300, badge=CHALLENGERS
    ),
    "강화 소식, 성공": lambda: render_success(
        _enhanced(6, "앱솔랩스 케이프"), 22, motion=True
    ),
    "강화 소식, 레전드리": lambda: render_legend(
        _enhanced(1, "아케인셰이드 보우"), texts.NEWS_POTENTIAL, motion=True
    ),
    "강화 소식, 레전드리 몇 번 만인지": lambda: render_legend(
        _enhanced(1, "아케인셰이드 보우"),
        texts.NEWS_POTENTIAL,
        tries=texts.NEWS_TRIES.format(count=43),
        motion=True,
    ),
    "강화 소식, 파괴": lambda: render_destroy(_enhanced(4, "파프니르 해머"), 21),
    "강화 소식, 챌린저스": lambda: render_success(
        _enhanced(5, "앱솔랩스 슈즈"), 25, badge=CHALLENGERS, motion=True
    ),
    "강화 소식, 별명과 캐릭터가 같을 때": lambda: render_success(
        _enhanced(6, "앱솔랩스 케이프", name="단풍이"), 20, motion=False
    ),
    "강화 소식, 성공 긴 이름과 그림 없음": lambda: render_success(
        _hardest_enhance(), 30, badge=CHALLENGERS, motion=True
    ),
    "강화 소식, 레전드리 긴 이름과 그림 없음": lambda: render_legend(
        _hardest_enhance(),
        texts.NEWS_ADDITIONAL,
        tries="128번 만에",
        badge=CHALLENGERS,
        motion=True,
    ),
    "강화 소식, 파괴 긴 이름과 그림 없음": lambda: render_destroy(
        _hardest_enhance(), 29, badge=CHALLENGERS
    ),
    "업적 소식, 1인 격파": lambda: render_achievement(
        _winner(1), *_SEREN, place="이 서버에서 첫 번째", motion=True
    ),
    "업적 소식, 순서가 없을 때": lambda: render_achievement(
        _winner(6), "하드 카링", "첫 격파", "일어날 수 있겠냐?", motion=True
    ),
    "업적 소식, 챌린저스": lambda: render_achievement(
        _winner(2),
        "제네시스 무기",
        "해방",
        "[제네시스 무기] 붉은 마녀 진 힐라의 흔적",
        place="세 번째로",
        badge=CHALLENGERS,
        motion=True,
    ),
    "업적 소식, 긴 이름과 그림 없음": lambda: render_achievement(
        _hardest_winner(),
        *_SLIME[:2],
        _ANVIL,
        place="이 서버에서 두 번째",
        badge=CHALLENGERS,
        motion=True,
    ),
    "업적 소식, 두 명": lambda: render_achievement_together(
        [_winner(1), _winner(2)], "하드 검은 마법사", "첫 격파", "Finale", motion=True
    ),
    "업적 소식, 세 명": lambda: render_achievement_together(
        [_winner(1), _winner(2), _winner(3)], *_KALOS, motion=True
    ),
    "업적 소식, 세 명 긴 이름과 그림 없음": lambda: render_achievement_together(
        [_hardest_winner()] * 3,
        "데스티니 결전",
        "최초의 대적자 격파",
        _ANVIL,
        badge=CHALLENGERS,
        motion=True,
    ),
    "같이 노릴 업적": lambda: _aims((), (1, 2, 3), (1,)),
    "같이 노릴 업적, 나뿐": lambda: _aims((), (), (), alone=True),
    "같이 노릴 업적, 한 줄": lambda: _aims((1, 2)),
    "같이 노릴 업적, 긴 이름과 그림 없음": _hardest_aims,
    "일일 소식, 한 명 업적": lambda: render_achievement_day(
        _winner(4), [("하드 스우 1인 격파", "어케했스우?")], motion=True
    ),
    "일일 소식, 한 명 레벨업과 업적": lambda: render_achievement_day(
        _winner(5),
        [("Lv.288", ""), ("노멀 루시드 첫 격파", "루시드는 츤츤")],
        motion=True,
    ),
    "일일 소식, 한 명 업적 여럿 긴 이름과 그림 없음": lambda: render_achievement_day(
        _hardest_winner(),
        [("노멀 가디언 엔젤 슬라임 1인 격파", "이름")] * 3,
        rest="외 2건",
        badge=CHALLENGERS,
        motion=True,
    ),
    "캐릭터 목록, 3명": lambda: _characters(3),
    "캐릭터 목록, 10명": lambda: _characters(10),
    "캐릭터 목록, 긴 이름과 그림 없음": _hardest_characters,
    "스케줄러 홈, 3명": lambda: _home(*_THREE_LEFT),
    "스케줄러 홈, 넥슨 장애": lambda: _home(*_THREE_LEFT, badge=_STALE),
    "스케줄러 홈, 5명": lambda: _home_of(5),
    "스케줄러 홈, 10명": lambda: _home_of(10),
    "스케줄러 홈, 25명": lambda: _home_of(25),
    "스케줄러 홈, 한 명만 남음": lambda: _home(
        _THREE_LEFT[0], *(_row(f"캐릭터{i}", done=9) for i in range(24))
    ),
    "스케줄러 홈, 오늘은 끝": lambda: _home(
        _row("핑크빈", 0, 5, done=12), _row("별사탕", 0, 1), _row("초록달팽이", done=11)
    ),
    "스케줄러 홈, 긴 이름과 그림 없음": _hardest_home,
    "스케줄러 홈, 한 줄에 둘 긴 이름": lambda: _hardest_home(
        _row("다라마바사아", 0, 12, done=41),
        _row("주황버섯", 1, done=4),
        *(HomeRow(str(i), "가나다라마바사아자차카타", 0, 0, 41) for i in range(3)),
    ),
    "스케줄러, 다 끝낸 날 한 명": lambda: _done_day(1),
    "스케줄러, 다 끝낸 날 두 명": lambda: _done_day(2),
    "스케줄러, 다 끝낸 날 세 명": lambda: _done_day(3),
    "스케줄러, 다 끝낸 날 네 명": lambda: _done_day(4),
    "스케줄러, 다 끝낸 날 다섯 명": lambda: _done_day(5),
    "스케줄러, 다 끝낸 날 10명": lambda: _done_day(10),
    "스케줄러, 다 끝낸 날 16명": lambda: _done_day(16),
    "스케줄러, 다 끝낸 날 25명": lambda: _done_day(25),
    "스케줄러, 다 끝낸 날 긴 이름과 넥슨 장애": _hardest_done,
    "스케줄러 상세": lambda: _detail(
        _THREE_LEFT[0], "Lv.287 · 스카니아", _DAILY_LEFT, _LATER
    ),
    "스케줄러 상세, 넥슨 장애": lambda: _detail(
        _THREE_LEFT[0], "Lv.287 · 스카니아", _DAILY_LEFT, _LATER, badge=_STALE
    ),
    "스케줄러 상세, 오늘은 끝": lambda: _detail(
        _row("핑크빈", 0, 5, done=12),
        "Lv.287 · 스카니아",
        later=_LATER,
        look="archer_A00_E09",
    ),
    "스케줄러 상세, 다 끝냄": lambda: _detail(
        _THREE_LEFT[2], "Lv.285 · 스카니아", look="warrior_A00_E09"
    ),
    "스케줄러 상세, 40개": lambda: _hardest_detail(40),
    "스케줄러 상세, 긴 이름과 그림 없음": lambda: _hardest_detail(
        7, "최초의 대적자와 함께 오는 아주 긴 이름의 보스", look=None
    ),
    "스케줄러 지난 기록, 지난주": lambda: _last_week(
        [
            Line("주간 보스", 10, 12, ("하드 스우", "카오스 벨룸")),
            Line("주간", 5, 6, ("지하 수로",)),
        ],
        [
            Line(_WEEK_DAYS[0], 15, 17, ("유령선 EX", "스타포스 필드")),
            Line(_WEEK_DAYS[1], 17, 17),
            Line(_WEEK_DAYS[2], said=_AWAY),
            Line(_WEEK_DAYS[3], 17, 17),
            Line(_WEEK_DAYS[4], 12, 17, _FIVE_MISSED),
            Line(_WEEK_DAYS[5], 17, 17),
            Line(_WEEK_DAYS[6], 16, 17, ("스타포스 필드",)),
        ],
    ),
    "스케줄러 지난 기록, 이번 주": _this_week,
    "스케줄러 지난 기록, 접속하지 않은 주": lambda: _last_week(
        [Line("주간 보스", said=_AWAY), Line("주간", said=_AWAY)],
        [Line(day, said=_AWAY) for day in _WEEK_DAYS],
    ),
    "스케줄러 지난 기록, 일일 숨김": lambda: _last_week([Line("주간", 6, 6)], []),
    "스케줄러 지난 기록, 긴 이름과 그림 없음": _hardest_week,
    "스케줄러 홈, 일정": lambda: _home(*_THREE_LEFT[:2], plans=_PLANS),
    "스케줄러 홈, 일정 하나와 다 끝낸 캐릭터": lambda: _home(
        *_THREE_LEFT, plans=_PLANS[:1]
    ),
    "스케줄러 홈, 긴 일정": lambda: _hardest_home(
        _row("핑크빈", 1), _row("슬라임", 2), plans=_hardest_plans()
    ),
    "일정, 한 명": lambda: _plan(1),
    "일정, 세 명": lambda: _plan(3),
    "일정, 가득": lambda: _plan(6),
    "일정, 정원 셋": lambda: _plan(2, 3),
    "일정, 정원 없이 네 명": lambda: _plan(4, 0, "길드 플래그 레이스"),
    "일정, 열두 명": lambda: _plan(12, 0, "길드 플래그 레이스"),
    "일정, 25명": lambda: _plan(25, 0, "길드 플래그 레이스"),
    "일정, 시작함": lambda: _plan(6, started=True),
    "일정, 긴 이름과 그림 없음": lambda: _hardest_plan(5, capacity=6),
    "일정, 얼굴 줄 긴 이름과 그림 없음": lambda: _hardest_plan(7),
    "빈 상태": lambda: status.empty(texts.COMPARE_NO_KEY, mate=Mate.HELLO),
    "불러오는 중": lambda: status.loading("친구들의 기록을 불러오고 있어요"),
    "오류": lambda: status.error(texts.COMPARE_MAINTENANCE, mate=Mate.SLEEP),
    "일부 누락": lambda: status.notice(
        "\n".join(
            missing_lines(
                [
                    ("민지", Missing.NOT_UPDATED),
                    ("수아", Missing.NEW_CHARACTER),
                    ("하늘", Missing.NEW_CHARACTER),
                ]
            )
        )
    ),
    "예외, 키 무효": dead_key,
    "예외, 참여 전 내 카드": lambda: _solo(caption=texts.COMPARE_NOT_JOINED),
    "예외, 내 데이터 없음": lambda: status.empty(
        "\n".join(missing_lines([("민지", Missing.NEW_CHARACTER)])), mate=Mate.HELLO
    ),
    "예외, 장애 안내": lambda: status.notice(
        "\n".join(
            [
                texts.COMPARE_MAINTENANCE,
                *missing_lines([("도윤", Missing.UNAVAILABLE)]),
            ]
        )
    ),
    # 사이트의 첫 화면(site/scripts/render_demo_shots.py). 1위의 별명만 지어낸 이름이다
    "사이트, 시상대": lambda: _podium(
        _stand(2), replace(_stand(1), owner="민지"), _stand(3)
    ),
    # 소개 그림(scripts/promo_images.py)과 사이트. 위 시상대의 1·2위다
    "소개, 아이템": lambda: render_items(
        "무기",
        [
            _wearer(2, _WEAPONS[2]),
            replace(_wearer(1, _WEAPONS[1]), owner="민지"),
        ],
    ),
}


def _embed(embed: discord.Embed) -> Image.Image:
    """디스코드 임베드 모양 — 왼쪽 색 줄, 제목과 글, 오른쪽 위의 마스코트."""
    lines = [*filter(None, [embed.title]), *embed.description.split("\n")]
    height = 32 + len(lines) * 30
    mate = embed.thumbnail.url
    c = Canvas(WIDTH, max(height, 104) if mate else height, ())
    c.box(0, 0, 6, c.height, 0, embed.color.to_rgb())
    for i, line in enumerate(lines):
        title = i == 0 and embed.title is not None
        c.text(
            24,
            18 + i * 30,
            c.printable(line),
            SIZE_BODY,
            NAME if title else TEXT,
            bold=title,
            anchor="la",
        )
    if mate:
        side = 80 * SCALE  # 디스코드 PC 의 썸네일 크기
        with Image.open(_MASCOTS / mate.rpartition("/")[2]) as face:
            face = face.convert("RGBA").resize((side, side), Image.LANCZOS)
        c.image.paste(face, ((WIDTH - 12) * SCALE - side, 12 * SCALE), face)
    return c.image


def _frames(sample: bytes | discord.Embed) -> list[Image.Image]:
    if isinstance(sample, discord.Embed):
        return [_embed(sample)]
    image = Image.open(io.BytesIO(sample))
    return [frame.convert("RGB") for frame in ImageSequence.Iterator(image)]


def snapshot(sample: bytes | discord.Embed) -> Image.Image:
    """기준 이미지 — 논리 크기로 줄인 그림. 움직이면 레포가 커지지 않게 그 반으로 줄인 모든 장을 위에서 아래로 잇는다."""
    frames = _frames(sample)
    small = SCALE if len(frames) == 1 else SCALE * 2
    frames = [frame.reduce(small) for frame in frames]
    width, height = frames[0].size
    strip = Image.new("RGB", (width, height * len(frames)))
    for i, frame in enumerate(frames):
        strip.paste(frame, (0, i * height))
    return strip.quantize(256)


def compare(
    name: str, before: Image.Image, now: Image.Image, folder: Path = OUT / "diff"
) -> str | None:
    """완전히 같으면 None. 다르면 folder 에 `기준 | 지금 | 달라진 곳`을 남기고 알릴 말을 준다."""
    size = tuple(map(max, before.size, now.size))
    pictures = [Image.new("RGB", size, IMG_BG) for _ in range(2)]
    for picture, image in zip(pictures, (before, now), strict=True):
        picture.paste(image.convert("RGB"))
    red, green, blue = ImageChops.difference(*pictures).split()
    difference = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    if before.size == now.size and difference.getbbox() is None:
        (folder / f"{name}.png").unlink(missing_ok=True)
        return None
    # 한 곳이 바뀌면 팔레트가 달라져 나머지도 조금씩 움직인다. 눈에 띄는 곳만 칠한다.
    changed = difference.point(lambda v: 255 * (v > 8))
    if changed.getbbox() is None:
        changed = difference.point(lambda v: 255 * (v > 0))
    marked = pictures[1].point(lambda v: v // 3)
    marked.paste(ACCENT[1], mask=changed)
    folder.mkdir(parents=True, exist_ok=True)
    joined = Image.new("RGB", (size[0] * 3, size[1]))
    for i, picture in enumerate([*pictures, marked]):
        joined.paste(picture, (i * size[0], 0))
    joined.save(folder / f"{name}.png")

    if before.size != now.size:
        what = "크기가 {}x{}에서 {}x{}로 달라졌다".format(*before.size, *now.size)
    else:
        x1, y1, x2, y2 = changed.getbbox()
        count = changed.histogram()[255]
        what = f"({x1}, {y1})-({x2}, {y2})에서 {count}픽셀이 달라졌다"
    return f"{name}: {what}. 그림은 {folder / name}.png. {UPDATE}"


def sheet(samples: Mapping[str, bytes | discord.Embed]) -> Image.Image:
    """그린 결과를 세 줄로 늘어놓는다. 가장 짧은 줄부터 채운다."""
    pad, head = 40, 44
    width = WIDTH // SCALE
    placed, bottoms = [], [pad] * 3
    for name, sample in samples.items():
        image = _frames(sample)[0]
        column = bottoms.index(min(bottoms))
        placed.append((name, image, pad + column * (width + pad), bottoms[column]))
        bottoms[column] += head + image.height / SCALE**2 + pad
    c = Canvas(pad + 3 * (width + pad), round(max(bottoms)), ())
    for name, image, x, y in placed:
        c.text(x, y, name, SIZE_TITLE, NAME, bold=True, anchor="la")
        c.image.paste(
            image.reduce(SCALE), (round(x * SCALE), round((y + head) * SCALE))
        )
    return c.image


def _emptied(folder: Path) -> Path:
    """없어진 예시의 그림이 남지 않게 비운 폴더."""
    folder.mkdir(parents=True, exist_ok=True)
    for path in folder.iterdir():
        if path.suffix in {".png", ".webp"}:
            path.unlink()
    return folder


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="모든 카드를 .cards/ 에 뽑는다")
    parser.add_argument("--update", action="store_true", help="기준 이미지도 새로 쓴다")
    update = parser.parse_args(argv).update
    drawn = {name: draw() for name, draw in SAMPLES.items()}
    out = _emptied(OUT)
    for name, sample in drawn.items():
        if isinstance(sample, discord.Embed):
            _embed(sample).save(out / f"{name}.png")
        else:
            suffix = "png" if sample.startswith(b"\x89PNG") else "webp"
            (out / f"{name}.{suffix}").write_bytes(sample)
    sheet(drawn).save(out / "gallery.png")
    print(f"{len(drawn)}장과 gallery.png: {out}")
    if update:
        baselines = _emptied(BASELINES)
        for name, sample in drawn.items():
            snapshot(sample).save(baselines / f"{name}.png", optimize=True)
        print(f"기준 이미지: {baselines}")


if __name__ == "__main__":
    main()
