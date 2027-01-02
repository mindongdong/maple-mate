"""프리셋별 최고 전투력 계산 — 순수 함수(ADR-0032).

넥슨 API 는 전투력을 '마지막 접속 세팅' 값 하나만 준다. 대신 장비·하이퍼·어빌리티·유니온 프리셋의
재료를 모두 주므로, 같은 식으로 합산한 두 값의 비율로 다른 프리셋의 전투력을 구한다:

    최고 전투력 = 현재 실제 전투력 × (후보 프리셋 계산값 ÷ 현재 프리셋 계산값)

비율이라 식에 빠진 항목(이벤트 버프 등)은 양쪽에서 상쇄된다. 그래서 이벤트·아이템 이름을 나열하지
않고 API 옵션 문구를 읽어 합산한다. 이름으로 관리하는 규칙은 세트(_SETS)와 무기 환산(_BOW_BASE)뿐이고,
매번 현재 프리셋으로 **자가 점검**해 어긋나면 EstimateError 를 낸다(호출자가 7일 최고값으로 대체).
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

STATS = ("STR", "DEX", "INT", "LUK")
_LINE_MAX = 1000  # 옵션 한 줄에서 읽는 글자 수
_TEXT_MAX = 10_000  # 옵션 글 하나에서 읽는 글자 수. 가장 긴 글도 수백 자다
_SUB_STATS = {"STR": ("DEX",), "DEX": ("STR",), "INT": ("LUK",), "LUK": ("DEX",)}
_DOUBLE_SUB_JOBS = {"듀얼블레이더", "섀도어", "카데나"}  # LUK + (DEX·STR)
_KOREAN_STATS = {
    "힘": "STR",
    "민첩": "DEX",
    "민첩성": "DEX",
    "지력": "INT",
    "운": "LUK",
}

# 자가 점검: 실제 전투력 ÷ 계산값. 48개 직업 실측이 직업과 무관하게 중앙값 1.14 주변에 모인다(ADR-0032).
_RATIO_RANGE = (0.95, 1.4)
# 길드 스킬을 포함한 비율이 이보다 낮으면 길드 스킬이 빠진 채 기록된 날로 본다(정상 기록의 실측 최저 1.009).
_GUILD_MISSING_RATIO = 1.0

# HEXA 스탯 메인 레벨(0~10) → 서브 1레벨 대비 배수.
_HEXA_MAIN = (0, 1, 2, 3, 4, 6, 8, 10, 13, 16, 20)

# 무기 공격력은 종류와 무관하게 같은 급의 활로 환산된다 — 활의 기본 공격력과 16성부터의 증가량.
_BOW_BASE = {
    "데스티니": (349, (16, 16, 17, 17, 18, 19, 20, 37, 38, 39)),
    "제네시스": (318, (13, 13, 14, 14, 15, 16, 17, 34, 35, 36)),
    "아케인셰이드": (276, (13, 13, 14, 14, 15, 16, 17, 34, 35, 36)),
    "앱솔랩스": (192, (9, 9, 10, 11, 12, 13, 14, 32, 33, 34)),
    "파프니르": (160, (8, 9, 9, 10, 11, 12, 13, 31, 32, 33)),
}


class EstimateError(Exception):
    """계산값을 믿을 수 없음(자가 점검 실패·해석 불가). 메시지 = 운영 기록용 사유."""


@dataclass(frozen=True)
class PowerMaterials:
    """계산 재료 — 넥슨 응답 원문 묶음."""

    job: str
    level: int
    stat: dict
    equipment: dict
    set_effect: dict
    hyper_stat: dict
    ability: dict
    hexa_stat: dict
    symbol: dict
    pet: dict
    skill: dict  # 0차 스킬(축복·연합의 의지)
    raider: dict
    artifact: dict
    champion: dict
    guild: dict  # 길드 미가입이면 빈 dict


# ── 옵션 합산 ───────────────────────────────────────────────────────────────


@dataclass
class _Total:
    """옵션 합계. flat=%적용 대상, pct=%, fixed=%미적용 고정값. 스탯 키는 STATS + HP."""

    flat: Counter = field(default_factory=Counter)
    pct: Counter = field(default_factory=Counter)
    fixed: Counter = field(default_factory=Counter)
    attack: Counter = field(default_factory=Counter)  # 공격력·마력
    attack_pct: Counter = field(default_factory=Counter)
    damage: float = 0.0  # 데미지 + 보스 데미지
    critical: float = 0.0

    def __add__(self, other: _Total) -> _Total:
        def merged(a: Counter, b: Counter) -> Counter:
            total = Counter(a)
            total.update(b)
            return total

        return _Total(
            merged(self.flat, other.flat),
            merged(self.pct, other.pct),
            merged(self.fixed, other.fixed),
            merged(self.attack, other.attack),
            merged(self.attack_pct, other.attack_pct),
            self.damage + other.damage,
            self.critical + other.critical,
        )

    def add_text(self, text: str | None, level: int, *, fixed: bool = False) -> None:
        """옵션 문구(여러 줄·쉼표 나열 가능)를 읽어 합산. 전투력과 무관한 문구는 무시."""
        text = (text or "")[:_TEXT_MAX].replace("STR, DEX, LUK", "STR/DEX/LUK")
        text = text.replace("공격력과 마력", "공격력/마력")
        for line in re.split(r"[\r\n]+|, (?=[가-힣A-Z])", text):
            self._add_line(line.strip().lstrip("[-※· ")[:_LINE_MAX], level, fixed)

    def _add_line(self, line: str, level: int, fixed: bool) -> None:
        flat = self.fixed if fixed else self.flat
        per = re.search(r"(\d+)레벨 ?당 (STR|DEX|INT|LUK|공격력|마력) ?\+?(\d+)", line)
        if per:
            target = self.attack if per[2] in ("공격력", "마력") else flat
            target[per[2]] += int(per[3]) * (level // int(per[1]))
            return
        number = re.search(r"(\d+(?:\.\d+)?) ?(%?)", line)
        if not number:
            return
        value, percent, head = float(number[1]), number[2], line[: number.start()]
        if "크리티컬 데미지" in head:
            self.critical += value
        elif "보스" in head and "데미지" in head:
            self.damage += value
        elif re.search("일반 몬스터|확률|상태 ?이상|최종 데미지|방어율", line):
            return
        elif head.startswith("데미지"):
            self.damage += value
        elif head.startswith("최대 HP"):
            (self.pct if percent else flat)["HP"] += value
        elif head.startswith(("올스탯", "ALLSTAT")):
            for stat in STATS:
                (self.pct if percent else flat)[stat] += value
        elif head.startswith(("공격력", "마력")):
            for kind in ("공격력", "마력"):
                if kind in head:
                    (self.attack_pct if percent else self.attack)[kind] += value
        else:
            names = [s for s in STATS if s in head]
            names += [_KOREAN_STATS[w] for w in head.split() if w in _KOREAN_STATS]
            for stat in names:
                (self.pct if percent else flat)[stat] += value


def _int(value: object) -> int:
    return int(value or 0)  # type: ignore[call-overload]


# ── 장비·세트 ───────────────────────────────────────────────────────────────

# 세트 이름 → (소속 아이템 이름 정규식, {개수: 효과}). 직업군별 변형은 전투력 효과가 같아 하나로 둔다.
_SETS: dict[str, tuple[str, dict[int, str]]] = {
    "에테르넬 세트": (
        r"^에테르넬",
        {
            2: "최대 HP +2500, 공격력 +40, 마력 +40, 보스 몬스터 데미지 +10%",
            3: "올스탯 +50, 공격력 +40, 마력 +40, 보스 몬스터 데미지 +10%",
            4: "최대 HP +15%, 공격력 +40, 마력 +40, 보스 몬스터 데미지 +10%",
            5: "공격력 +40, 마력 +40",
            6: "공격력 +40, 마력 +40, 보스 몬스터 데미지 +15%",
            7: "올스탯 +50, 최대 HP +2500, 공격력 +40, 마력 +40, 보스 몬스터 데미지 +15%",
            8: "공격력 +40, 마력 +40, 보스 몬스터 데미지 +15%",
        },
    ),
    "아케인셰이드 세트": (
        r"아케인셰이드",
        {
            2: "공격력 +30, 마력 +30, 보스 몬스터 데미지 +10%",
            3: "공격력 +30, 마력 +30",
            4: "올스탯 +50, 공격력 +35, 마력 +35, 보스 몬스터 데미지 +10%",
            5: "최대 HP +2000, 공격력 +40, 마력 +40, 보스 몬스터 데미지 +10%",
            6: "최대 HP +30%, 공격력 +30, 마력 +30",
            7: "공격력 +30, 마력 +30",
        },
    ),
    "앱솔랩스 세트": (
        r"앱솔랩스",
        {
            2: "최대 HP +1500, 공격력 +20, 마력 +20, 보스 몬스터 데미지 +10%",
            3: "올스탯 +30, 공격력 +20, 마력 +20, 보스 몬스터 데미지 +10%",
            4: "공격력 +25, 마력 +25",
            5: "공격력 +30, 마력 +30, 보스 몬스터 데미지 +10%",
            6: "최대 HP +20%, 공격력 +20, 마력 +20",
            7: "공격력 +20, 마력 +20",
        },
    ),
    "도전자의 장비 세트": (
        r"^도전자의",
        {
            2: "올스탯 +20, 최대 HP +1000, 공격력 +20, 마력 +20",
            3: "최대 HP +1500, 공격력 +20, 마력 +20",
            4: "올스탯 +30, 최대 HP +1500, 공격력 +20, 마력 +20, 보스 몬스터 데미지 +10%",
            5: "공격력 +25, 마력 +25, 보스 몬스터 데미지 +10%",
            6: "공격력 +30, 마력 +30",
            7: "공격력 +30, 마력 +30, 보스 몬스터 데미지 +10%",
            8: "공격력 +30, 마력 +30",
        },
    ),
    "루타비스 세트": (  # 원문은 직업군별 주·부스탯만 +20, 공격력/마력 중 하나만 +50
        r"^(하이네스|이글아이|트릭스터|파프니르)",
        {
            2: "올스탯 +20, 최대 HP +1000",
            3: "최대 HP +10%, 공격력 +50, 마력 +50",
            4: "보스 몬스터 데미지 +30%",
        },
    ),
    "마이스터 세트": (
        r"^마이스터(링| 숄더| 이어링)$",
        {
            2: "최대 HP +10%",
            3: "공격력 +40, 마력 +40",
            4: "보스 몬스터 데미지 +20%",
        },
    ),
    "여명의 보스 세트": (
        r"^(트와일라이트 마크|에스텔라 이어링|데이브레이크 펜던트|여명의 가디언)",
        {
            2: "올스탯 +10, 최대 HP +250, 공격력 +10, 마력 +10, 보스 몬스터 데미지 +10%",
            3: "올스탯 +10, 최대 HP +250, 공격력 +10, 마력 +10",
            4: "올스탯 +10, 최대 HP +250, 공격력 +10, 마력 +10",
        },
    ),
    "칠흑의 보스 세트": (
        r"^(루즈 컨트롤|컴플리트 언더컨트롤|마력이 깃든 안대|몽환의 벨트|저주받은|고통의 근원"
        r"|커맨더 포스|거대한 공포|블랙 하트|미트라의 분노|창세의 뱃지)",
        {
            2: "올스탯 +10, 최대 HP +250, 공격력 +10, 마력 +10, 보스 몬스터 데미지 +10%",
            3: "올스탯 +10, 최대 HP +250, 공격력 +10, 마력 +10",
            4: "올스탯 +15, 최대 HP +375, 공격력 +15, 마력 +15, 크리티컬 데미지 +5%",
            5: "올스탯 +15, 최대 HP +375, 공격력 +15, 마력 +15, 보스 몬스터 데미지 +10%",
            6: "올스탯 +15, 최대 HP +375, 공격력 +15, 마력 +15",
            7: "올스탯 +15, 최대 HP +375, 공격력 +15, 마력 +15, 크리티컬 데미지 +5%",
            8: "올스탯 +15, 최대 HP +375, 공격력 +15, 마력 +15, 보스 몬스터 데미지 +10%",
            9: "올스탯 +15, 최대 HP +375, 공격력 +15, 마력 +15, 크리티컬 데미지 +5%",
            10: "올스탯 +20, 최대 HP +500, 공격력 +20, 마력 +20, 보스 몬스터 데미지 +10%",
        },
    ),
    "광휘의 보스 세트": (
        r"^(불멸의 유산|근원의 속삭임|황홀한 악몽|죽음의 맹세|오만의 원죄)",
        {
            2: "올스탯 +20, 최대 HP +500, 공격력 +20, 마력 +20, 보스 몬스터 데미지 +15%",
            3: "올스탯 +20, 최대 HP +500, 공격력 +20, 마력 +20",
            4: "올스탯 +20, 최대 HP +500, 공격력 +20, 마력 +20, 크리티컬 데미지 +5%",
            5: "올스탯 +20, 최대 HP +500, 공격력 +20, 마력 +20, 보스 몬스터 데미지 +15%",
            6: "올스탯 +20, 최대 HP +500, 공격력 +20, 마력 +20, 크리티컬 데미지 +7.5%",
        },
    ),
    "보스 장신구 세트": (
        r"^(응축된 힘|아쿠아틱 레터|블랙빈 마크|파풀라투스 마크|지옥의 불꽃|데아 시두스"
        r"|실버블라썸|고귀한 이피아|가디언 엔젤 링|매커네이터|도미네이터|(카오스 )?혼테일의 목걸이"
        r"|분노한 자쿰의 벨트|골든 클로버|로얄 블랙메탈|영원히 피는|크리스탈 웬투스|영생의 돌|.*(성배|성서)$)",
        {
            3: "올스탯 +10, 최대 HP +5%, 공격력 +5, 마력 +5",
            5: "올스탯 +10, 최대 HP +5%, 공격력 +5, 마력 +5",
            7: "올스탯 +10, 공격력 +10, 마력 +10",
            9: "올스탯 +15, 공격력 +10, 마력 +10, 보스 몬스터 데미지 +10%",
        },
    ),
}
_ARMOR_SETS = (
    "아케인셰이드 세트",
    "앱솔랩스 세트",
    "루타비스 세트",
    "마이스터 세트",
    "도전자의 장비 세트",
)
_LUCKY_HAT = "카오스 벨룸의 헬름"


def _set_label(name: str) -> str:
    """'에테르넬 세트(전사)' → '에테르넬 세트'."""
    return re.sub(r"\(.*\)", "", name[:_LINE_MAX]).strip()


def _is_liberated(items: Iterable[dict]) -> bool:
    """해방 무기 착용 여부 — 럭키 아이템이자 최종 데미지 10%의 조건."""
    return any(
        i["item_equipment_slot"] == "무기"
        and i["item_name"].startswith(("제네시스", "데스티니"))
        for i in items
    )


def count_sets(items: Iterable[dict]) -> Counter:
    """장비 이름으로 센 세트 개수.

    럭키 아이템(해방 무기·카오스 벨룸의 헬름)은 3개 이상 맞춘 세트에 1개로 더해진다(중복 불가).
    해방 무기는 에테르넬 세트의 정식 구성품이기도 하다.
    """
    items = [
        i
        for i in items
        if i["item_equipment_slot"] not in ("예비 특수 반지", "보조무기")
    ]
    counts: Counter = Counter()
    for name in {i["item_name"] for i in items}:
        for label, (pattern, _) in _SETS.items():
            if re.search(pattern, name):
                counts[label] += 1
                break
    liberated = _is_liberated(items)
    counts["에테르넬 세트"] += liberated
    lucky: tuple[str, ...] = _ARMOR_SETS if liberated else ()
    if any(i["item_name"] == _LUCKY_HAT for i in items):
        lucky = (*_ARMOR_SETS, "에테르넬 세트")
    for label in lucky:
        if counts[label] >= 3:
            counts[label] += 1
    return +counts


def _starforce_gain(attack: int, stars: int, upper: tuple[int, ...]) -> int:
    """무기 스타포스 공격력 증가량 — 15성까지 (현재값 // 50 + 1)씩, 이후 고정값."""
    value = attack
    for _ in range(min(stars, 15)):
        value += value // 50 + 1
    return value - attack + sum(upper[: max(0, stars - 15)])


def _weapon_adjustment(weapon: dict, kind: str) -> int:
    """무기 공격력을 같은 급 활로 환산했을 때의 증감. 환산표에 없는 무기는 0."""
    key = "magic_power" if kind == "마력" else "attack_power"
    base, add, etc, total = (
        _int((weapon.get(f"item_{part}_option") or {}).get(key))
        for part in ("base", "add", "etc", "total")
    )
    for family, (bow, upper) in _BOW_BASE.items():
        if family in weapon["item_name"] and base:
            gain = _starforce_gain(bow + etc, _int(weapon["starforce"]), upper)
            return bow + round(add * bow / base) + etc + gain - total
    return 0


def _equipment_total(
    m: PowerMaterials, preset: int, kind: str, other_sets: list[dict]
) -> _Total:
    """장비 프리셋 하나의 합계 — 아이템·잠재·소울·무기 환산·칭호·세트효과."""
    active = m.equipment["preset_no"]
    items = _preset_items(m, preset)
    total = _Total()
    for item in items:
        option = item["item_total_option"]
        for stat in STATS:
            total.flat[stat] += _int(option[stat.lower()])
            total.pct[stat] += _int(option["all_stat"])
        total.flat["HP"] += _int(option["max_hp"])
        total.pct["HP"] += _int(option.get("max_hp_rate"))
        total.attack["공격력"] += _int(option["attack_power"])
        total.attack["마력"] += _int(option["magic_power"])
        total.damage += _int(option["boss_damage"]) + _int(option["damage"])
        total += _exceptional_total(item)
        for prefix in ("potential_option_", "additional_potential_option_"):
            for n in (1, 2, 3):
                total.add_text(item.get(f"{prefix}{n}"), m.level)
        total.add_text(item.get("soul_option"), m.level)
        if item["item_equipment_slot"] == "무기":
            total.attack[kind] += _weapon_adjustment(item, kind)

    # 칭호: 프리셋 칸이 비어 있으면 현재 칭호를 따른다(실측).
    title = m.equipment.get(f"title_preset{preset}") or {}
    if preset == active or not title.get("title_name"):
        title = m.equipment.get("title") or {}
    total.add_text(title.get("title_description"), m.level)

    for label, count in count_sets(items).items():
        for need, option in _SETS[label][1].items():
            if need <= count:
                total.add_text(option, m.level)
    for entry in other_sets:  # 펫·코디 등 장비 프리셋과 무관한 세트는 현재 효과 유지
        total += _set_effect_total(entry, m.level)
    return total


def _exceptional_total(item: dict) -> _Total:
    """익셉셔널 강화 수치. 넥슨은 이 값을 `item_total_option` 에 넣지 않고 따로 준다(실측)."""
    option = item.get("item_exceptional_option") or {}
    total = _Total()
    for stat in STATS:
        total.flat[stat] = _int(option.get(stat.lower()))
    total.flat["HP"] = _int(option.get("max_hp"))
    total.attack["공격력"] = _int(option.get("attack_power"))
    total.attack["마력"] = _int(option.get("magic_power"))
    return total


def _set_effect_total(entry: dict, level: int) -> _Total:
    total = _Total()
    for info in entry["set_effect_info"]:
        total.add_text(info["set_option"], level)
    return total


def _preset_items(m: PowerMaterials, preset: int) -> list[dict]:
    if preset == m.equipment["preset_no"]:
        items = m.equipment["item_equipment"]
    else:
        items = m.equipment.get(f"item_equipment_preset_{preset}")
    if m.job == "제로":
        # 태도(무기 칸)만 전투력에 들어간다. 보조무기 칸의 대검과 아스트라 아워글라스는
        # 들어가지 않는다(실측, ADR-0032).
        return [i for i in items or [] if i["item_equipment_slot"] != "보조무기"]
    return items or []


# ── 프리셋 무관 재료 ────────────────────────────────────────────────────────


def _common_total(m: PowerMaterials, main: str, applied: Mapping[str, int]) -> _Total:
    """프리셋과 무관한 합계 — AP·심볼·HEXA 스탯·유니온 고정분·펫 장비·축복."""
    total = _Total()
    total.flat.update(applied)
    lines = list(m.raider["union_raider_stat"] or [])
    lines += [e["name"] for e in m.artifact["union_artifact_effect"] or []]
    lines += [b["stat"] for b in m.champion.get("champion_badge_total_info") or []]
    for line in lines:
        total.add_text(line, m.level, fixed=True)
    for symbol in m.symbol["symbol"] or []:
        for stat in (*STATS, "HP"):
            total.fixed[stat] += _int(symbol[f"symbol_{stat.lower()}"])
    for prefix in ("", "world_share_", "world_link_"):
        for n in (1, 2, 3):
            gear = m.pet.get(f"{prefix}pet_{n}_equipment") or {}
            for option in gear.get("item_option") or []:
                total.add_text(
                    f"{option['option_type']} +{option['option_value']}", m.level
                )
    _add_hexa(total, m.hexa_stat, m.job, main)

    blessings = [0]
    for skill in m.skill.get("character_skill") or []:
        name, effect = skill["skill_name"], skill["skill_effect"] or ""
        if name in ("정령의 축복", "여제의 축복"):  # 둘 중 높은 쪽만
            found = re.search(r"공격력 (\d+)", effect)
            blessings.append(int(found[1]) if found else 0)
        elif name == "연합의 의지":
            for stat in STATS:
                total.fixed[stat] += 5
            blessings[0] = 5
    bonus = max(blessings[1:], default=0) + blessings[0]
    total.attack.update({"공격력": bonus, "마력": bonus})
    return total


def _add_hexa(total: _Total, hexa_stat: dict, job: str, main: str) -> None:
    for suffix in ("", "_2", "_3", "_4"):
        for core in hexa_stat.get(f"character_hexa_stat_core{suffix}") or []:
            for name, level in (
                (core["main_stat_name"], _HEXA_MAIN[_int(core["main_stat_level"])]),
                (core["sub_stat_name_1"], _int(core["sub_stat_level_1"])),
                (core["sub_stat_name_2"], _int(core["sub_stat_level_2"])),
            ):
                name = name or ""
                if "크리티컬" in name:
                    total.critical += 0.35 * level
                elif "보스" in name:
                    total.damage += level
                elif "주력" in name:
                    if job == "제논":
                        total.fixed.update(
                            dict.fromkeys(("STR", "DEX", "LUK"), 48 * level)
                        )
                    elif job == "데몬어벤져":
                        total.fixed["HP"] += 2100 * level
                    else:
                        total.fixed[main] += 100 * level
                elif "공격력" in name:
                    total.attack["공격력"] += 5 * level
                elif "마력" in name:
                    total.attack["마력"] += 5 * level
                elif "데미지" in name:
                    total.damage += 0.75 * level


def _guild_total(m: PowerMaterials) -> _Total:
    total = _Total()
    for key in ("guild_skill", "guild_noblesse_skill"):
        for skill in m.guild.get(key) or []:
            total.add_text(skill["skill_effect"], m.level, fixed=True)
    return total


def _hyper_total(m: PowerMaterials, preset: int) -> _Total:
    total = _Total()
    for entry in m.hyper_stat.get(f"hyper_stat_preset_{preset}") or []:
        total.add_text(entry["stat_increase"], m.level, fixed=True)
    return total


def _ability_total(
    m: PowerMaterials, preset: int, applied: Mapping[str, int]
) -> _Total:
    if preset == m.ability["preset_no"]:
        info = m.ability["ability_info"]
    else:
        info = (m.ability.get(f"ability_preset_{preset}") or {}).get("ability_info")
    total = _Total()
    for entry in info or []:
        text = entry["ability_value"]
        share = re.match(r"AP를 직접 투자한 (\w+)의 (\d+)% 만큼 (\w+) 증가", text)
        if share:
            total.fixed[share[3]] += applied.get(share[1], 0) * int(share[2]) // 100
        else:
            total.add_text(text, m.level, fixed=True)
    return total


def _union_totals(m: PowerMaterials) -> dict[int, _Total]:
    """유니온 프리셋 번호 → 점령 효과 합계(빈 프리셋 제외, 현재 프리셋은 항상 포함)."""
    active = _int(m.raider["use_preset_no"])
    lines = {
        _int(p["preset_no"]): p["union_state_stat"]
        for p in m.raider.get("union_state_stat_preset") or []
        if p["union_state_stat"]
    }
    lines[active] = (
        m.raider.get("union_state_stat") or m.raider.get("union_occupied_stat") or []
    )
    totals = {}
    for preset, texts in lines.items():
        totals[preset] = _Total()
        for text in texts:
            totals[preset].add_text(text, m.level, fixed=True)
    return totals


# ── 전투력 식 ───────────────────────────────────────────────────────────────


def _sub_stats(job: str, main: str) -> tuple[str, ...]:
    return ("DEX", "STR") if job in _DOUBLE_SUB_JOBS else _SUB_STATS[main]


def _score(t: _Total, job: str, main: str, kind: str, level: int) -> float:
    """전투력 계산값(최종 데미지·직업 고유 배수는 제외)."""

    def stat(name: str) -> float:
        return math.floor(t.flat[name] * (1 + t.pct[name] / 100)) + t.fixed[name]

    if job == "제논":  # 3스탯 합. 지수·배수 = 직업 보정 상수의 실측 근사(ADR-0032)
        power = 4 * (stat("STR") + stat("DEX") + stat("LUK"))
        power = 2.2 * power**0.9
    elif job == "데몬어벤져":  # 순수 HP 는 14당, 추가 HP 는 17.5당 주스탯 1
        pure = 845 + 90 * level
        full = (pure + t.flat["HP"]) * (1 + t.pct["HP"] / 100) + t.fixed["HP"]
        power = 4 * (pure / 14 + (full - pure) / 17.5) + stat("STR")
        power = 0.00133 * power**1.5
    else:
        power = 4 * stat(main) + sum(stat(s) for s in _sub_stats(job, main))
    return (
        power
        / 100
        * math.floor(t.attack[kind] * (1 + t.attack_pct[kind] / 100))
        * (1 + t.damage / 100)
        * (1.35 + t.critical / 100)
    )


@dataclass(frozen=True)
class Rate:
    """교환비: 옵션 1 이 주스탯 몇 %와 같은지(ADR-0037). 키는 옵션 문장의 이름이다."""

    main: tuple[str, ...]  # 1% 가 단위인 주스탯. 제논은 셋, 데몬어벤져는 HP
    level: int
    percent: Mapping[str, float]  # `STR +1%`, `올스탯 +1%`, `최대 HP +1%`
    flat: Mapping[str, float]  # `STR +1`, `올스탯 +1`, `최대 HP +1`, `공격력 +1`


def _rate(t: _Total, job: str, main: str, kind: str, level: int) -> Rate | None:
    """`_score` 를 그 합계에서 미분해 푼 교환비. 단위로 쓸 스탯이 없으면 None."""
    base: dict[str, float] = {name: t.flat[name] for name in (*STATS, "HP")}
    mains, shift, exponent = (main,), 0.0, 1.0
    weights: dict[str, float]
    if job == "제논":
        mains, exponent = ("STR", "DEX", "LUK"), 0.9
        weights = dict.fromkeys(mains, 4)
    elif job == "데몬어벤져":
        pure = 845 + 90 * level
        mains, exponent = ("HP",), 1.5
        weights = {"HP": 4 / 17.5, "STR": 1}
        base["HP"] += pure
        shift = 4 * pure * (1 / 14 - 1 / 17.5)
    else:
        weights = {main: 4} | dict.fromkeys(_sub_stats(job, main), 1)
    unit = sum(weights[name] * base[name] for name in mains)  # 주스탯 1% 의 100배
    if unit <= 0:
        return None

    grown = {name: 1 + t.pct[name] / 100 for name in weights}
    power = shift + sum(
        weight * (base[name] * grown[name] + t.fixed[name])
        for name, weight in weights.items()
    )
    percent = {name: weight * base[name] / unit for name, weight in weights.items()}
    flat = {name: 100 * weight * grown[name] / unit for name, weight in weights.items()}
    for table in (percent, flat):
        table["올스탯"] = sum(table.get(stat, 0) for stat in STATS)
        if "HP" in table:
            table["최대 HP"] = table.pop("HP")
    flat[kind] = 100 * power / (exponent * t.attack[kind] * unit)
    return Rate(mains, level, percent, flat)


@dataclass(frozen=True)
class Estimate:
    power: int
    preset: int  # 그 전투력이 나온 장비 프리셋
    # 그 전투력이 나온 조합의 교환비
    rate: Rate | None = field(default=None, compare=False)


def estimate_best_power(m: PowerMaterials) -> Estimate:
    """장비×하이퍼×어빌리티×유니온 전 조합 중 최고 전투력(현재값보다 낮으면 현재값).

    장비 프리셋끼리 같으면 지금 켜 둔 것, 그것이 동점에 없으면 번호가 작은 것이다.

    자가 점검(현재 프리셋의 세트 개수·실제 전투력과의 비율)에 실패하거나 응답을 해석할 수
    없으면 EstimateError.
    """
    try:
        return _estimate(m)
    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        AttributeError,
        ArithmeticError,
    ) as exc:
        raise EstimateError(f"응답 해석 실패: {exc!r}") from exc


def _estimate(m: PowerMaterials) -> Estimate:
    final = {e["stat_name"]: e["stat_value"] for e in m.stat["final_stat"]}
    actual = _int(final["전투력"])
    applied = {s: _int(final[f"AP 배분 {s}"]) for s in STATS}
    main = max(STATS, key=lambda s: applied[s])  # AP 를 가장 많이 투자한 스탯
    kind = "마력" if main == "INT" and m.job != "데몬어벤져" else "공격력"

    active = (
        _int(m.equipment["preset_no"]),
        _int(m.hyper_stat["use_preset_no"]),
        _int(m.ability["preset_no"]),
        _int(m.raider["use_preset_no"]),
    )
    known = {
        _set_label(e["set_name"]): _int(e["total_set_count"])
        for e in m.set_effect["set_effect"]
        if _set_label(e["set_name"]) in _SETS
    }
    counted = count_sets(m.equipment["item_equipment"])
    if counted != Counter(known):
        gap = {
            k: (counted[k], known.get(k, 0))
            for k in counted | Counter(known)
            if counted[k] != known.get(k, 0)
        }
        raise EstimateError(f"세트 개수 불일치(계산, 실제): {gap}")
    other_sets = [
        e for e in m.set_effect["set_effect"] if _set_label(e["set_name"]) not in _SETS
    ]
    # 펫·코디 세트는 공격력·스탯만 준다 → 데미지를 주는 모르는 세트는 새 장비 세트로 본다.
    for entry in other_sets:
        effect = _set_effect_total(entry, m.level)
        if effect.damage or effect.critical:
            raise EstimateError(f"규칙표에 없는 장비 세트: {entry['set_name']}")

    equipment = {
        n: _equipment_total(m, n, kind, other_sets)
        for n in (1, 2, 3)
        if _preset_items(m, n)
    }
    hyper = {n: _hyper_total(m, n) for n in (1, 2, 3)}
    ability = {n: _ability_total(m, n, applied) for n in (1, 2, 3)}
    union = _union_totals(m)
    common, guild = _common_total(m, main, applied), _guild_total(m)

    def total(preset: tuple[int, int, int, int], extra: _Total) -> _Total:
        e, h, a, u = preset
        return common + extra + equipment[e] + hyper[h] + ability[a] + union[u]

    def score(preset: tuple[int, int, int, int], extra: _Total) -> float:
        final_damage = 1.1 if _is_liberated(_preset_items(m, preset[0])) else 1.0
        return final_damage * _score(total(preset, extra), m.job, main, kind, m.level)

    zero = 1.287 if m.job == "제로" else 1.0  # 제로 고유 배수(실측)
    ratio = actual / zero / score(active, guild)
    if ratio < _GUILD_MISSING_RATIO:
        without_guild = actual / zero / score(active, _Total())
        if _RATIO_RANGE[0] <= without_guild <= _RATIO_RANGE[1]:
            ratio = without_guild
    if not _RATIO_RANGE[0] <= ratio <= _RATIO_RANGE[1]:
        raise EstimateError(f"전투력 비율 이탈({m.job}): {ratio:.3f}")

    tops = {
        e: max(
            (score((e, *rest), guild), (e, *rest))
            for rest in itertools.product(hyper, ability, union)
        )
        for e in equipment
    }
    powers = {e: round(ratio * zero * value) for e, (value, _) in tops.items()}
    now = active[0]
    powers[now] = max(actual, powers[now])
    best = max(powers.values())
    preset = now if powers[now] == best else min(e for e in powers if powers[e] == best)
    _, combination = tops[preset]
    rate = _rate(total(combination, guild), m.job, main, kind, m.level)
    return Estimate(best, preset, rate)
