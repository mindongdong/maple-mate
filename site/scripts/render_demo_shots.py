"""데모 스크린샷 생성 — 봇의 실제 렌더러를 가짜 닉 픽스처로 호출해 진짜 PNG 를 만든다.

디스코드 메시지 캡처가 아니라 "그 기능이 만드는 이미지 출력물" 그 자체다. 실 유저
데이터는 없고(가짜 닉), 결과 PNG 는 site/public/shots/ 에 커밋해 사이트가 <img> 로
서빙한다(Vercel 빌드에 파이썬 불필요). 봇 렌더 코드가 바뀌면 이 스크립트를 재실행해
재커밋하면 사이트와 실제 출력의 드리프트가 0 이다.

실행(레포 루트):
    .venv/bin/python site/scripts/render_demo_shots.py

데모 캐스트(전 샷 일관, Embeds.tsx 값 계승): 홍길동전사 · 불꽃아크 · 바람궁수
(+ 경험치 그래프는 이글루법사 · 캐논슈터 추가).
"""

from __future__ import annotations

import base64
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))  # 레포 루트 기준 실행 — maple_mate 패키지 import

from maple_mate.bot.character_card import (  # noqa: E402
    CharacterTile,
    render_character_list,
    render_registered,
)
from maple_mate.bot.item_card import (  # noqa: E402
    CardPotential,
    ItemCard,
    render_item_cards,
)
from maple_mate.bot.leaderboard_image import (  # noqa: E402
    ExpEntry,
    render_progress_graph,
)
from maple_mate.bot.scheduler_card import render_scheduler_card  # noqa: E402
from maple_mate.bot.spec_card import Climber, render_spec_card  # noqa: E402
from maple_mate.bot.table_image import (  # noqa: E402
    GradeBadges,
    Highlight,
    render_table_image,
)
from maple_mate.character.commands import rank_emotions  # noqa: E402
from maple_mate.character.motion import FRAME_COUNT, FRAME_MS  # noqa: E402
from maple_mate.character.service import format_eok  # noqa: E402
from maple_mate.leaderboard.service import (  # noqa: E402
    sample_dates,
)
from maple_mate.scheduler.service import (  # noqa: E402
    CYCLE_DAILY,
    CYCLE_MONTHLY,
    CYCLE_WEEKLY,
    BossItem,
    ContentItem,
    Homework,
)

_OUT = _ROOT / "site" / "public" / "shots"
_ICONS = Path(__file__).resolve().parent / "icons"
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "demo"


def _icon(name: str) -> bytes:
    """데모 아이콘 — 참조 item.png 의 아이콘 칸(116²)을 그대로 잘라낸 PNG.

    같은 렌더러가 만든 칸이라 factor=1 로 재배치되어 원본과 픽셀 동일하게 얹힌다.
    """
    return (_ICONS / f"{name}.png").read_bytes()


# 데모 닉 → 외형. 랭킹에 공개된 캐릭터의 모습만 빌렸고 닉·수치는 가상이다.
_CHARACTERS = Path(__file__).resolve().parent / "characters"
_LOOKS = {
    "홍길동전사": "warrior",
    "불꽃아크": "arc",
    "바람궁수": "archer",
    "이글루법사": "mage",
    "눈꽃마법사": "mage",
    "캐논슈터": "pirate",
    "번개해적": "pirate",
    "나이트로드": "thief",
    "달빛기사": "thief",
}


def _character(nick: str, action: str, emotion: str) -> bytes:
    return (_CHARACTERS / f"{_LOOKS[nick]}_{action}_{emotion}.png").read_bytes()


def _exp_graph(series: dict[str, list[tuple[date, float]]]) -> bytes:
    """순위순 {닉: [(날짜, 진행도)]} → 봇과 같은 그래프."""
    entries = []
    for i, (nick, points) in enumerate(series.items()):
        level, rate = divmod(points[-1][1], 1)
        entries.append(
            ExpEntry(
                nick,
                int(level),
                min(round(rate * 100), 99),
                points,
                _character(nick, "A00", "E09" if i == 0 else "E02"),
            )
        )
    return render_progress_graph(entries)


def _spec_card(rows: list[tuple[str, str, int]]) -> bytes:
    """순위순 (닉, 이름 아래 글씨, 전투력) → 봇과 같은 카드."""
    climbers = [
        Climber(
            nick,
            caption,
            power,
            format_eok(power),
            [_character(nick, f"A02.{i}", emotion) for i in range(FRAME_COUNT)],
        )
        for (nick, caption, power), emotion in zip(rows, rank_emotions(len(rows)))
    ]
    return render_spec_card(climbers, frame_ms=FRAME_MS)


def build_list() -> bytes:
    """/캐릭터목록 — 본서버 2 + 챌린저스 1."""
    rows = [
        ("홍길동전사", 275, False, True),
        ("불꽃아크", 268, False, False),
        ("눈꽃마법사", 270, True, True),
    ]
    tiles = [
        CharacterTile(nick, level, challengers, rep, _character(nick, "A00", "E02"))
        for nick, level, challengers, rep in rows
    ]
    return render_character_list(tiles, 10)


def build_registered() -> bytes:
    """/캐릭터등록 완료."""
    image = _character("바람궁수", "A06", "E09")
    return render_registered("바람궁수", 261, "스카니아", image)


def build_exp() -> bytes:
    """/경험치 선 그래프 — 5명 × 30일(3일 간격 샘플), 절대레벨(level + exp%/100).

    봇과 같은 달력 앵커 샘플 날짜(sample_dates)를 쓴다. 성장 속도가 달라
    선이 서로 겹쳤다 역전되도록 구성(불꽃아크·바람궁수가 홍길동전사를 후반 추월, 이글루법사가
    캐논슈터를 초반 추월). 순위 경쟁의 재미를 보여준다.
    """
    days = sample_dates(date(2026, 10, 5), 30)  # 11점(09/07..10/05)
    tracks: dict[str, list[float]] = {
        "홍길동전사": [
            270.10,
            270.60,
            271.20,
            271.80,
            272.10,
            272.60,
            273.00,
            273.20,
            273.30,
            273.50,
            273.60,
        ],
        "불꽃아크": [
            267.20,
            267.90,
            268.60,
            269.50,
            270.40,
            271.50,
            272.30,
            273.10,
            273.80,
            274.20,
            274.40,
        ],
        "바람궁수": [
            268.80,
            269.30,
            269.80,
            270.30,
            270.60,
            270.90,
            271.60,
            272.50,
            273.20,
            273.60,
            273.90,
        ],
        "이글루법사": [
            265.10,
            265.80,
            266.70,
            267.50,
            268.40,
            269.30,
            270.10,
            270.90,
            271.80,
            272.30,
            272.60,
        ],
        "캐논슈터": [
            266.90,
            267.30,
            267.80,
            268.20,
            268.90,
            269.40,
            269.80,
            270.10,
            270.40,
            270.60,
            270.70,
        ],
    }
    series = {
        nick: [(d, v) for d, v in zip(days, track)] for nick, track in tracks.items()
    }
    ranked = sorted(series.items(), key=lambda kv: kv[1][-1][1], reverse=True)
    return _exp_graph(dict(ranked))


def build_spec() -> bytes:
    """/스펙 비교 카드."""
    return _spec_card(
        [
            ("홍길동전사", "수찬", 482_100_000),
            ("불꽃아크", "동민", 410_500_000),
            ("바람궁수", "민지", 324_000_000),
        ]
    )


def build_union() -> bytes:
    """/유니온 비교표."""
    headers = ["순위", "캐릭터", "유니온", "아티팩트", "챔피언"]
    aligns = ["center", "left", "center", "center", "left"]
    rows = [
        ["1", "홍길동전사", Highlight("9353"), "51 LV", "SS(1) A(2)"],
        ["2", "불꽃아크", "9333", Highlight("53 LV"), "SSS(1) S(1)"],
        ["3", "바람궁수", "9205", "50 LV", "A(3)"],
        ["4", "이글루법사", "8946", "37 LV", "B(2)"],
    ]
    return render_table_image(headers, rows, aligns=aligns)


def build_starforce() -> bytes:
    """/스타포스 비교표 — 대상=디스코드 유저(계정 합산), 10성 이상만 집계(ADR-0016)."""
    headers = ["순위", "대상", "운빨수치", "총 사용 메소", "기준건수"]
    aligns = ["center", "left", "right", "right", "right"]
    rows = [
        ["1", "홍길동전사", Highlight("상위 8%"), "62.1억", "98건"],
        ["2", "불꽃아크", "상위 34%", "63.8억", "142건"],
        ["3", "바람궁수", "상위 61%", "66.7억", "215건"],
    ]
    return render_table_image(headers, rows, aligns=aligns)


def build_potential() -> bytes:
    """/잠재 비교표 — 등업 컬럼은 색 뱃지(GradeBadges), 없으면 '—'."""
    headers = [
        "순위",
        "대상",
        "잠재 재설정",
        "사용 큐브",
        "사용 메소",
        "잠재 등업",
        "에디 등업",
    ]
    aligns = ["center", "left", "right", "right", "right", "left", "left"]
    # 잠재 재설정 > 사용 큐브(메소 재설정 포함). 사용 메소 = (재설정 - 큐브) × 8000만.
    rows = [
        [
            "1",
            "홍길동전사",
            "480",
            "380",
            Highlight("80억"),  # (480-380)×8000만
            GradeBadges((("레전드리", 1), ("유니크", 2))),
            GradeBadges((("유니크", 1),)),
        ],
        [
            "2",
            "불꽃아크",
            "265",
            "190",
            "60억",  # (265-190)×8000만
            GradeBadges((("유니크", 1),)),
            "—",
        ],
        ["3", "바람궁수", "145", "95", "40억", "—", "—"],  # (145-95)×8000만
    ]
    return render_table_image(headers, rows, aligns=aligns)


def build_item() -> bytes:
    """/아이템 카드 — 같은 부위(모자)를 네 명이 비교하는 카드 스택.

    실제 봇 출력(item.png)을 그대로 재현하되 캐릭터 이름만 데모 캐스트로 치환.
    아이콘은 참조 item.png 의 아이콘 칸을 잘라 그대로 얹는다(site/scripts/icons/).
    """
    cards = [
        ItemCard(
            label="바람궁수 · 모자",
            found=True,
            icon_png=_icon("hat_archer"),
            item_name="에테르넬 아처햇",
            starforce="17",
            potential=CardPotential(
                "레전드리", ("스킬 재사용 대기시간 -3초", "최대 HP +10%")
            ),
            additional=CardPotential("에픽", ("LUK +15", "공격력 +11", "INT +3%")),
            add_option="DEX +107, INT +77, LUK +42, 올스탯 +5%",
            upgrade="주문서 12회",
            upgrade_stats="STR +23, DEX +28, LUK +17, 공격력 +33",
        ),
        ItemCard(
            label="불꽃아크 · 모자",
            found=True,
            icon_png=_icon("hat_warrior_a"),
            item_name="하이네스 워리어헬름",
            starforce="19",
            potential=CardPotential(
                "레전드리", ("스킬 재사용 대기시간 -3초", "최대 HP +9%")
            ),
            additional=CardPotential("에픽", ("공격력 +21", "이동속도 +6")),
            add_option="STR +76, LUK +28, 올스탯 +6%",
            upgrade="주문서 12회",
            upgrade_stats="STR +29, DEX +22, INT +17, 공격력 +25, 마력 +17",
        ),
        ItemCard(
            label="홍길동전사 · 모자",
            found=True,
            icon_png=_icon("hat_warrior_b"),
            item_name="하이네스 워리어헬름",
            starforce="21",
            potential=CardPotential(
                "레전드리", ("스킬 재사용 대기시간 -2초", "STR +12%", "최대 HP +9%")
            ),
            additional=CardPotential("에픽", ("STR +4%", "STR +10", "공격력 +10")),
            add_option="STR +72, INT +24, 올스탯 +5%, 공격력 +5",
            upgrade="주문서 12회",
            upgrade_stats="STR +26, DEX +23, INT +23, LUK +29, 공격력 +26",
        ),
        ItemCard(
            label="이글루법사 · 모자",
            found=True,
            icon_png=_icon("hat_assassin"),
            item_name="하이네스 어새신보닛",
            starforce="16",
            potential=CardPotential("에픽", ("LUK +9%", "최대 HP +3%")),
            additional=CardPotential("레어", ("공격력 +10", "최대 MP +60", "INT +6")),
            add_option="LUK +40, 올스탯 +5%, HP +1800, MP +1350",
        ),
    ]
    return render_item_cards(cards)


def build_scheduler() -> bytes:
    """/스케줄러 숙제 카드 — 홍길동전사(Lv.275) 하루치 숙제를 실제 렌더러로 그린다.

    시안(spike/design_out/scheduler_A_png_card.png) 밀도로 완료/미완이 섞이게 구성해
    진행바·회수형 게이지·완료 흐림·2컬럼 보스가 다 보이도록 한다(현실적 수치).
    """
    hw = Homework(
        character_name="홍길동전사",
        world_name="크로아",
        character_level=275,
        daily=[
            ContentItem(
                "[일일 퀘스트] 몬스터파크", 0, 100, type="quest", quest_state="2"
            ),
            ContentItem(
                "[일일 퀘스트] 유령선 EX", 0, 100, type="quest", quest_state="1"
            ),
            ContentItem(
                "[일일 퀘스트] 스타포스 필드", 0, 100, type="quest", quest_state="1"
            ),
            ContentItem(
                "[일일 퀘스트] 경험치 획득", 0, 100, type="quest", quest_state="1"
            ),
            ContentItem("몬스터파크", 7, 14),  # 회수형 진행중 → 미니 게이지
        ],
        weekly=[
            ContentItem(
                "[주간 퀘스트] 검은 마법사 처치", 0, 100, type="quest", quest_state="2"
            ),
            ContentItem("에픽 던전 : 하이마운틴", 5, 0),  # 이진 완료(now>0)
            ContentItem("에픽 던전 : 데스브링어", 0, 1),  # 이진 미완료
            ContentItem("무릉도장", 0, 1),  # 이진 미완료
            ContentItem("[길드] 지하 수로", 6200, 0),  # 길드(점수제)
        ],
        boss=[
            BossItem("스우", "hard", True, CYCLE_WEEKLY),
            BossItem("데미안", "hard", True, CYCLE_WEEKLY),
            BossItem("루시드", "hard", False, CYCLE_WEEKLY),
            BossItem("윌", "hard", False, CYCLE_WEEKLY),
            BossItem("더스크", "chaos", False, CYCLE_WEEKLY),
            BossItem("듄켈", "hard", False, CYCLE_WEEKLY),
            BossItem("검은 마법사", "hard", False, CYCLE_MONTHLY),
            BossItem("자쿰", "chaos", True, CYCLE_DAILY),
        ],
        weekly_boss_clear_count=8,
        weekly_boss_clear_limit=12,
    )
    return render_scheduler_card(hw, datetime(2026, 7, 3, 9, 0), frozenset())


# --- 픽스처 기반 데모 샷 (site/scripts/fixtures/demo/*.json) --------------------
#
# 위 build_* 7종은 손으로 짠 대표 캐스트 샷(기존 site/public/shots/*.png)이다.
# 아래는 튜토리얼 데모 애니메이션(CommandSequenceDemo)의 결과물 — 시나리오 11런을
# QA 하네스로 실행한 당시의 "렌더러 입력 그대로"(가명화 완료) JSON 픽스처에서 복원해
# demo-<run>.png 로 생성한다. 봇 렌더 코드가 바뀌면 재실행·재커밋하면 드리프트 0.
#
# 픽스처 마커 규약(추출 스크립트 spike/extract_demo_fixtures.py 의 역): dataclass 는
# `{"__type": 이름, ...필드}`, bytes(아이콘 PNG)는 `{"__bytes_b64": base64}`,
# 날짜/시각은 ISO 문자열. 아래 _revive 가 이를 실제 인자로 되돌린다.

# __type 마커 → dataclass 재구성기. 각 람다는 마커 dict(→ 필드 복원 완료)를 받는다.
# 픽스처에 실제로 등장하는 8종만 등록(다른 마커가 나오면 _revive 가 즉시 실패).
_MARKERS = {
    # 표(render_table_image) 셀 데코레이터
    "Highlight": lambda d: Highlight(d["text"]),
    "GradeBadges": lambda d: GradeBadges(tuple(tuple(it) for it in d["items"])),
    # 아이템 카드(render_item_cards)
    "CardPotential": lambda d: CardPotential(d["grade"], tuple(d["options"])),
    "ItemCard": lambda d: ItemCard(
        label=d["label"],
        found=d["found"],
        item_name=d.get("item_name"),
        starforce=d.get("starforce"),
        icon_png=d.get("icon_png"),
        potential=d.get("potential"),
        additional=d.get("additional"),
        add_option=d.get("add_option"),
        upgrade=d.get("upgrade"),
        upgrade_stats=d.get("upgrade_stats"),
    ),
    # 스케줄러 카드(render_scheduler_card)
    "ContentItem": lambda d: ContentItem(
        d["name"],
        d["now_count"],
        d["max_count"],
        type=d["type"],
        quest_state=d["quest_state"],
    ),
    "BossItem": lambda d: BossItem(d["name"], d["difficulty"], d["done"], d["cycle"]),
    "Homework": lambda d: Homework(
        character_name=d["character_name"],
        world_name=d["world_name"],
        character_level=d["character_level"],
        daily=d["daily"],
        weekly=d["weekly"],
        boss=d["boss"],
        weekly_boss_clear_count=d["weekly_boss_clear_count"],
        weekly_boss_clear_limit=d["weekly_boss_clear_limit"],
    ),
}


def _revive(obj: Any) -> Any:
    """픽스처 JSON 값을 렌더러 인자로 되돌린다(상향식 재귀).

    - `{"__bytes_b64": ...}`  → base64 디코드 bytes(아이콘 PNG)
    - `{"__type": 이름, ...}` → 자식 먼저 복원한 뒤 해당 dataclass 로 생성
    - 그 외 dict/list       → 원소를 재귀 복원
    - str                   → 그대로(날짜 변환은 렌더러별 매핑에서 처리)
    """
    if isinstance(obj, dict):
        if "__bytes_b64" in obj:
            return base64.b64decode(obj["__bytes_b64"])
        if "__type" in obj:
            marker = obj["__type"]
            if marker not in _MARKERS:
                raise KeyError(f"알 수 없는 __type 마커: {marker!r}")
            fields = {k: _revive(v) for k, v in obj.items() if k != "__type"}
            return _MARKERS[marker]({"__type": marker, **fields})
        return {k: _revive(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_revive(x) for x in obj]
    return obj


def _load_render(run: str) -> tuple[str, list[Any], dict[str, Any]]:
    """픽스처의 첫 render 를 (렌더러명, args, kwargs) 로 복원한다.

    scheduler 는 캐릭터 3장을 캡처했지만 데모는 첫 캐릭터 카드 1장만 쓰므로
    renders[0] 만 취한다(다른 런은 애초에 render 가 1개뿐).
    """
    fixture = json.loads((_FIXTURES / f"{run}.json").read_text(encoding="utf-8"))
    render = fixture["renders"][0]
    return render["render"], _revive(render["args"]), _revive(render.get("kwargs", {}))


def build_from_fixture(run: str) -> bytes:
    """픽스처 1런 → PNG bytes. 렌더러별로 날짜 문자열만 date/datetime 으로 승격한다."""
    name, args, kwargs = _load_render(run)
    if name == "render_progress_graph":
        # args = [series{nick: [[iso, level], ...]}] 순위순 — 날짜 문자열을 date 로.
        (series_raw,) = args
        series = {
            nick: [(date.fromisoformat(d), lvl) for d, lvl in points]
            for nick, points in series_raw.items()
        }
        return _exp_graph(series)
    if name == "render_spec_card":
        (rows,) = args
        return _spec_card(rows)
    if name == "render_table_image":
        headers, rows = args
        return render_table_image(headers, rows, **kwargs)
    if name == "render_item_cards":
        (cards,) = args
        return render_item_cards(cards)
    if name == "render_scheduler_card":
        # args = [Homework, iso_datetime, excluded_list] — 시각 문자열을 datetime 으로.
        hw, now_iso, excluded = args
        return render_scheduler_card(
            hw, datetime.fromisoformat(now_iso), frozenset(excluded)
        )
    raise ValueError(f"매핑되지 않은 렌더러: {name!r} (run={run})")


# 픽스처 11런 — 파일명 순서는 §3 대본 흐름(경험치→스펙→아이템→유니온→내캐릭터,
# 스타포스→잠재→스케줄러)을 따른다. demo-<run>.png(스펙은 .gif)로 출력.
_FIXTURE_RUNS = [
    "exp_main",
    "exp_challengers",
    "exp_target",
    "spec_three",
    "item_weapon",
    "union_all",
    "mychar_spec",
    "starforce_rand",
    "starforce_target",
    "potential_30d",
    "scheduler",
]


def _write(name: str, data: bytes) -> None:
    path = _OUT / name
    path.write_bytes(data)
    print(f"  ✓ {path.relative_to(_ROOT)}  ({len(data):,} bytes)")


def main() -> None:
    _OUT.mkdir(parents=True, exist_ok=True)
    print(f"데모 스크린샷 생성 → {_OUT.relative_to(_ROOT)}")
    _write("exp.png", build_exp())
    _write("spec.gif", build_spec())
    _write("list.png", build_list())
    _write("registered.png", build_registered())
    _write("union.png", build_union())
    _write("starforce.png", build_starforce())
    _write("potential.png", build_potential())
    _write("item.png", build_item())
    _write("scheduler.png", build_scheduler())
    print("데모 애니 픽스처 복원 →")
    for run in _FIXTURE_RUNS:
        data = build_from_fixture(run)
        suffix = "gif" if data.startswith(b"GIF") else "png"
        _write(f"demo-{run}.{suffix}", data)
    print("완료.")


if __name__ == "__main__":
    main()
