"""장비 하나의 추옵·작·잠재를 짧은 글로 줄인다 (순수 함수, #288).

응답에는 숫자만 있고 `1추`, `164급`, `주흔15%` 같은 이름은 없다. **계산이 정확히 맞을 때만 이름을 붙이고,
아니면 숫자를 그대로 적는다.** 점수나 좋고 나쁨은 매기지 않는다.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction

from .combat_power import Rate
from .equipment_slots import RING_SLOTS

log = logging.getLogger(__name__)

STATS = ("STR", "DEX", "INT", "LUK")
XENON, AVENGER = ("STR", "DEX", "LUK"), ("HP",)
# 직업 → 주스탯. INT 만 마력을 쓰고 나머지는 공격력을 쓴다. 장비 응답의 `character_class` 와 통칭 둘이다.
MAIN_STATS: dict[str, tuple[str, ...]] = {
    job: stats
    for stats, jobs in (
        (
            ("STR",),
            "히어로 팔라딘 다크나이트 소울마스터 미하일 아란 블래스터 데몬슬레이어 카이저 아델 제로 "
            "바이퍼 캐논마스터 캐논슈터 스트라이커 은월 아크 렌",
        ),
        (
            ("DEX",),
            "보우마스터 신궁 패스파인더 윈드브레이커 메르세데스 와일드헌터 카인 캡틴 메카닉 엔젤릭버스터",
        ),
        (
            ("INT",),
            "아크메이지(불,독) 아크메이지(썬,콜) 비숍 플레임위자드 에반 루미너스 배틀메이지 일리움 라라 "
            "키네시스 레테",
        ),
        (
            ("LUK",),
            "나이트로드 섀도어 듀얼블레이더 듀얼블레이드 나이트워커 팬텀 카데나 칼리 호영",
        ),
        (XENON, "제논"),
        (AVENGER, "데몬어벤져"),
    )
    for job in jobs.split()
}
_ATTACK_KEY = {"공": "attack_power", "마": "magic_power"}

# 1회 성공에 오르는 값: 종류 → (시작 레벨, (100%, 70%, 30%, 15%)). 0 은 그 확률의 주흔이 없다는 뜻이다.
_TRACE_PERCENTS = (100, 70, 30, 15)
_TRACES: dict[str, tuple[tuple[int, tuple[int, int, int, int]], ...]] = {
    "방어구": ((120, (3, 4, 7, 10)), (75, (2, 3, 5, 7)), (0, (1, 2, 3, 4))),
    "방어구 올스탯": ((120, (0, 0, 3, 4)), (75, (0, 0, 2, 3)), (0, (0, 0, 1, 2))),
    "방어구 체력": ((120, (180, 270, 470, 670)),),
    "장신구": ((120, (2, 3, 5, 0)), (75, (1, 2, 4, 0)), (0, (1, 2, 3, 0))),
    "장신구 올스탯": ((120, (0, 0, 3, 0)), (75, (0, 0, 2, 0)), (0, (0, 0, 1, 0))),
    "장갑": ((75, (1, 2, 3, 4)), (0, (0, 1, 2, 3))),
    "무기": ((120, (3, 5, 7, 9)), (80, (2, 3, 5, 7)), (0, (1, 2, 3, 5))),
    "기계 심장": ((130, (3, 4, 7, 0)), (100, (2, 3, 5, 0)), (0, (1, 2, 3, 0))),
}
_ACCESSORY_MAX_LEVEL = 200  # 이보다 높은 장신구의 1회 값은 모른다
_TRACE_KIND = {
    **dict.fromkeys(("모자", "상의", "하의", "신발", "망토", "어깨장식"), "방어구"),
    **dict.fromkeys(
        ("얼굴장식", "눈장식", "귀고리", "벨트", "펜던트", "펜던트2", *RING_SLOTS),
        "장신구",
    ),
    "장갑": "장갑",
    "기계 심장": "기계 심장",
}

_GRADES = {"레어", "에픽", "유니크", "레전드리"}
# 끝에 `$` 를 붙이지 않는다 — 예전 쿨감 줄은 뒤에 괄호 설명이 붙었다. 콜론도 예전 문장에만 있다.
_OPTION = re.compile(r"^(.+?)\s*:?\s*([+-])\s*(\d+(?:\.\d+)?)\s*(%|초)?")
_PER_LEVEL = re.compile(r"(\d+)레벨 ?당 (STR|DEX|INT|LUK|공격력|마력)")
_OPTION_MAX = 200  # 읽는 글자 수. 가장 긴 옵션도 50자 안쪽이다
_CAP = "(최대 300레벨)"  # 레벨당 오르는 줄의 뒤에 붙는다. 300 이 가장 높은 레벨이라 빼도 뜻이 같다


@dataclass(frozen=True)
class Note:
    """`자세히` 의 한 줄: 이름과 그 이름이 나온 재료. 없는 쪽은 빈 글이다."""

    name: str = ""
    parts: str = ""


@dataclass(frozen=True)
class Detail:
    potential: tuple[str, ...] = ()
    additional: tuple[str, ...] = ()
    flame: Note = Note()
    scroll: Note = Note()


@dataclass(frozen=True)
class ItemSummary:
    """카드에 쓸 짧은 글. 값이 없는 칸은 비어 있다."""

    knows_job: bool
    potential: tuple[str, ...] = ()  # 중요한 순서로 나눈 묶음
    flat: tuple[str, ...] = ()  # % 로 바꾸지 못한 잠재의 고정값과 레벨당 값 (#403)
    flame: str = ""
    scroll: str = ""
    ring_level: int = 0  # 특수 반지의 레벨. 0 이면 특수 반지가 아니다
    detail: Detail = Detail()


def to_int(value: object) -> int:
    try:
        return int(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return 0


def summarize(
    raw: dict,
    slot: str,
    job: str | None,
    sub: dict | None = None,
    rate: Rate | None = None,
) -> ItemSummary:
    """장비 하나의 요약. job 은 `character_class`, sub 는 같은 세팅의 대검(제로만).

    rate = 낀 사람의 교환비. 있으면 올스탯과 고정값까지 `STR 29%급` 으로 더한다(ADR-0037).
    """
    main = MAIN_STATS.get(job or "", ())
    ring_level = to_int(raw.get("special_ring_level")) if slot in RING_SLOTS else 0
    if ring_level > 0:
        return ItemSummary(bool(main), ring_level=ring_level)
    potential = _lines(raw, "potential_option")
    additional = _lines(raw, "additional_potential_option")
    flame, flame_note = _flame(raw, slot, job, main, sub)
    scroll, scroll_note = _scroll(raw, slot, job, main)
    lines = *potential, *additional
    groups, flat = _potential(lines, main, rate) if main else ((), ())
    return ItemSummary(
        knows_job=bool(main),
        potential=groups,
        flat=flat,
        flame=flame,
        scroll=scroll,
        detail=Detail(
            tuple(map(_short, potential)),
            tuple(map(_short, additional)),
            flame_note,
            scroll_note,
        ),
    )


def _attack(main: tuple[str, ...]) -> str:
    return "마" if main == ("INT",) else "공"


def _decimal(value: Fraction | int) -> str:
    """소수 첫째 자리까지. 0.5 는 올린다(`round` 는 짝수로 보낸다)."""
    whole, tenth = divmod(math.floor(value * 10 + Fraction(1, 2)), 10)
    return f"{whole:,}.{tenth}" if tenth else f"{whole:,}"


def _stats(option: Mapping) -> dict[str, int]:
    return {stat: to_int(option.get(stat.lower())) for stat in STATS}


def _join(parts: Iterable[tuple[str, int, str]]) -> str:
    """0 이 아닌 (이름, 값, 단위) → `STR 84 · 올스탯 6%`."""
    return " · ".join(f"{name} {value:,}{unit}" for name, value, unit in parts if value)


# ── 추옵 ─────────────────────────────────────────────────────────────────────


def _is_weapon(raw: dict, slot: str) -> bool:
    """제로의 대검은 `보조무기` 칸에 온다."""
    return slot == "무기" or (
        slot == "보조무기" and raw.get("item_equipment_part") == "대검"
    )


def _flame(
    raw: dict, slot: str, job: str | None, main: tuple[str, ...], sub: dict | None
) -> tuple[str, Note]:
    option = raw.get("item_add_option") or {}
    stats, hp = _stats(option), to_int(option.get("max_hp"))
    all_stat = to_int(option.get("all_stat"))
    attacks = {kind: to_int(option.get(key)) for kind, key in _ATTACK_KEY.items()}
    boss, damage = to_int(option.get("boss_damage")), to_int(option.get("damage"))
    everything = Note(
        parts=_join(
            [
                *((stat, value, "") for stat, value in stats.items()),
                ("HP", hp, ""),
                ("올스탯", all_stat, "%"),
                *((kind, value, "") for kind, value in attacks.items()),
                ("보공", boss, "%"),
                ("데미지", damage, "%"),
            ]
        )
    )
    if not main:
        return "", everything
    kind = _attack(main)
    attack = attacks[kind]

    if _is_weapon(raw, slot):
        # 제로는 태도의 추옵도 대검의 기본 공격력과 레벨로 정해진다.
        is_blade = job == "제로" and raw.get("item_equipment_part") != "대검"
        step, name = _weapon_step(attack, (sub if is_blade else raw) or {}, kind)
        words = [
            step or (f"{kind}+{attack:,}" if attack else ""),
            f"보뎀{boss + damage}%" if boss + damage else "",
        ]
        parts = _join(
            [
                (kind, attack, ""),
                ("보공", boss, "%"),
                ("데미지", damage, "%"),
                ("올스탯", all_stat, "%"),
            ]
        )
        return " ".join(filter(None, words)), Note(name, parts)

    if main == AVENGER:
        words = [f"HP+{hp:,}" if hp else "", f"{kind}+{attack}" if attack else ""]
        if not any(words):
            return "", everything
        return " ".join(filter(None, words)), Note(
            f"HP {hp:,}" if hp else "", _join([(kind, attack, "")])
        )

    total = sum(stats[stat] for stat in main)
    if main == XENON:
        score, prefix = total + all_stat * 20 + attack * 6, "제논 "
    else:
        score, prefix = total + all_stat * 10 + attack * 4, ""
    if not score:
        return "", everything
    name = f"{prefix}{score}급"
    parts = [(stat, stats[stat], "") for stat in main]
    parts += [("올스탯", all_stat, "%"), (kind, attack, "")]
    return name, Note(name, _join(parts))


def _weapon_step(value: int, source: dict, kind: str) -> tuple[str, str]:
    """(카드의 이름, `자세히` 의 이름). 식과 정확히 같지 않으면 둘 다 빈 글이다.

    일반 무기의 1추는 보스 무기의 1추보다 낮아 카드에는 이름을 적지 않는다. 120레벨 아래에서는 두 식의 값이
    겹쳐 가를 수 없다.
    """
    option = source.get("item_base_option") or {}
    base = to_int(option.get(_ATTACK_KEY[kind]))
    level = to_int(option.get("base_equipment_level"))
    if not value or level < 120:
        return "", ""
    for step in range(1, 6):
        if value == _flame_value(base, level, 8 - step, 5 - step):
            return f"{step}추", f"{step}추"
    for step in range(1, 6):
        if value == _flame_value(base, level, 6 - step, 5 - step):
            return "", f"일반 {step}추"
    return "", ""


def _flame_value(base: int, level: int, tier: int, power: int) -> int:
    """올림(base × (level ÷ 40의 몫 + 1) × tier × 1.1^power ÷ 100). 오차가 없게 정수로 센다."""
    return -(-base * (level // 40 + 1) * tier * 11**power // (100 * 10**power))


# ── 작 ───────────────────────────────────────────────────────────────────────


def _scroll(
    raw: dict, slot: str, job: str | None, main: tuple[str, ...]
) -> tuple[str, Note]:
    done = to_int(raw.get("scroll_upgrade"))
    total = done + sum(
        to_int(raw.get(key))
        for key in ("scroll_upgradeable_count", "scroll_resilience_count")
    )
    if not total:
        return "", Note()
    option = raw.get("item_etc_option") or {}
    stats, hp = _stats(option), to_int(option.get("max_hp"))
    attacks = {kind: to_int(option.get(key)) for kind, key in _ATTACK_KEY.items()}
    # 옵션이 처음부터 정해진 이벤트 반지와 아스트라의 작은 유저가 고른 것이 아니다.
    astra = slot == "보조무기" and "아스트라" in (raw.get("item_name") or "")
    if (astra and done == total) or _is_fixed_ring(raw, slot, stats, attacks):
        return "", Note()

    count = f"{done}작" if done == total else f"{done}/{total}작"
    if not done:
        return "", Note(count)
    if raw.get("starforce_scroll_flag") == "사용":  # 별의 수치가 섞여 있다
        return count, Note(count)

    is_blade = slot == "보조무기" and job in ("듀얼블레이더", "듀얼블레이드")
    if _is_weapon(raw, slot) or (is_blade and not astra):
        kind = "무기"
    else:
        kind = _TRACE_KIND.get(slot, "")
    level = (raw.get("item_base_option") or {}).get("base_equipment_level")
    percent = (
        _trace(kind, to_int(level), done, stats, hp, attacks)
        if kind and level is not None
        else 0
    )
    if percent:
        name = f"주흔{percent}%" if done == total else count
        return name, Note(count, f"모두 주흔 {percent}%")

    attack = max(attacks, key=lambda k: (attacks[k], k == _attack(main)))
    known = len(main) == 1 and main != AVENGER
    shown = {stat: stats[stat] for stat in main} if known else {**stats, "HP": hp}
    note = Note(
        count,
        _join(
            [
                (attack, attacks[attack], ""),
                *((stat, value, "") for stat, value in shown.items()),
            ]
        ),
    )
    if done < total or attacks[attack] < 2 * done:
        return count, note
    words = [f"{attack}{_decimal(Fraction(attacks[attack], done))}"]
    if known and (average := _decimal(Fraction(max(stats[main[0]], 0), done))) != "0":
        words.append(f"{main[0]}{average}")
    return " ".join(words) + "작", note


def _is_fixed_ring(
    raw: dict, slot: str, stats: Mapping[str, int], attacks: Mapping[str, int]
) -> bool:
    values, power = set(stats.values()), set(attacks.values())
    return (
        slot in RING_SLOTS
        and not to_int(raw.get("starforce"))
        and len(values) == len(power) == 1
        and min(values | power) > 0
    )


def _trace(
    kind: str,
    level: int,
    done: int,
    stats: Mapping[str, int],
    hp: int,
    attacks: Mapping[str, int],
) -> int:
    """모두 같은 주문의 흔적이면 그 확률, 아니면 0."""
    values = [value for value in stats.values() if value]
    if kind in ("방어구", "장신구"):
        # 공용 방어구는 네 번째 성공에서 공격력과 마력이 1씩 붙는다.
        if max(attacks.values()) > 1:
            return 0
        if kind == "장신구" and level > _ACCESSORY_MAX_LEVEL:
            return 0
        if len(values) == len(STATS) and len(set(values)) == 1:
            kind, value = f"{kind} 올스탯", values[0]
        elif not values and kind == "방어구":
            kind, value = "방어구 체력", hp
        elif len(values) == 1:
            value = values[0]
        else:
            return 0
    else:
        if len(values) > (1 if kind == "무기" else 0):
            return 0
        value = max(attacks.values())
    if value <= 0:
        return 0
    gains = next((gains for low, gains in _TRACES[kind] if level >= low), ())
    for percent, gain in zip(_TRACE_PERCENTS, gains, strict=False):
        if value == done * gain:
            return percent
    return 0


# ── 잠재 ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Option:
    kind: str  # 짧은 이름. 줄일 말이 없으면 원문의 이름이다
    sign: str
    number: str
    unit: str
    whole: bool  # 뒤에 다른 글이 없다

    @property
    def known(self) -> bool:
        """뜻을 아는 줄. 줄어드는 것은 쿨감뿐이고, 뒤에 설명이 붙은 줄은 예전 쿨감 문장뿐이다."""
        if self.kind == "쿨감":
            return self.sign == "-"
        return self.sign == "+" and self.unit != "초" and self.whole


def _read(text: str) -> _Option | None:
    text = " ".join(text.split())[:_OPTION_MAX]
    found = _OPTION.match(text)
    if found is None:
        return None
    name, sign, number, unit = found[1], found[2], found[3], found[4] or ""
    if per := _PER_LEVEL.search(name):
        kind = f"{per[1]}레벨당 {per[2]}"
    elif "재사용" in name and unit == "초":
        kind = "쿨감"
    elif "크리티컬 데미지" in name:
        kind = "크뎀"
    elif "보스" in name and "데미지" in name:
        kind = "보공"
    elif "방어율 무시" in name:
        kind = "방무"
    else:
        kind = {"메소 획득량": "메획", "아이템 드롭률": "아획"}.get(name, name)
    rest = text[found.end() :].strip()
    return _Option(kind, sign, number, unit, not rest or bool(per and rest == _CAP))


def _lines(raw: dict, prefix: str) -> tuple[str, ...]:
    """잠재 세 줄. 확인하지 않은 잠재처럼 모르는 등급이면 비운다."""
    grade = raw.get(f"{prefix}_grade")
    if not grade:
        return ()
    if grade not in _GRADES:
        log.warning("모르는 잠재 등급: %s", grade)
        return ()
    lines = tuple(text.strip() for n in (1, 2, 3) if (text := raw.get(f"{prefix}_{n}")))
    if lines and not any(map(_read, lines)):  # 넥슨이 문장을 바꾸면 여기서 안다
        log.warning("읽지 못한 잠재 문장: %s", " / ".join(lines))
    return lines


def _short(text: str) -> str:
    option = _read(text)
    if option is None or not option.known:
        return text
    return f"{option.kind} {option.number}{option.unit}"


def _potential(
    lines: Iterable[str], main: tuple[str, ...], rate: Rate | None
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(같은 것끼리 더한 묶음, 고정값). 교환비로 바꿔 더했으면 고정값이 없다. 방무는 세지 않는다."""
    total: Counter = Counter()
    for text in lines:
        if "확률" not in text and (option := _read(text)) and option.known:
            total[option.kind + option.unit] += Fraction(option.number)
    attack = _attack(main)
    word = {"공": "공격력", "마": "마력"}[attack]
    if main == AVENGER:
        stat, value = "HP ", total["최대 HP%"]
    elif main == XENON:
        stat = "올"
        value = total["올스탯%"] + Fraction(sum(total[f"{s}%"] for s in main), 3)
    else:
        own = total[f"{main[0]}%"]
        stat, value = f"{main[0]} " if own else "올스탯 ", own + total["올스탯%"]
    flat = _flat(total, main, {word: attack})
    found = _words(
        ("보뎀", total["보공%"] + total["데미지%"], "%"),
        (attack, total[f"{word}%"], "%"),
        ("쿨감 ", total["쿨감초"], "초"),
        ("크뎀 ", total["크뎀%"], "%"),
        (stat, value, "%"),
    ) or _words(("아획 ", total["아획%"], "%"), ("메획 ", total["메획%"], "%"))
    if worth := math.floor(_worth(total, main, rate) + 0.5):
        name = {XENON: "올", AVENGER: "HP"}.get(main, main[0])
        plain = found[:-1] if value else found  # 바꾼 값이 맨 뒤의 스탯 묶음을 대신한다
        return (*plain, f"{name} {worth}%급"), ()
    if not found and total[word]:  # 다른 묶음이 없으면 고정 공격력이 그 자리에 온다
        return (f"{attack}+{_decimal(total[word])}",), flat[1:]
    return found, flat


def _words(*groups: tuple[str, Fraction, str]) -> tuple[str, ...]:
    return tuple(
        f"{name}{_decimal(value)}{unit}" for name, value, unit in groups if value
    )


def _worth(total: Counter, main: tuple[str, ...], rate: Rate | None) -> float:
    """스탯과 공격력의 줄을 모두 주스탯 %로 바꿔 더한 값. 바꿀 줄이 없거나 바꿀 수 없으면 0."""
    if rate is None or rate.main != main:
        return 0
    unit = {XENON: "올스탯%", AVENGER: "최대 HP%"}.get(main, f"{main[0]}%")
    worth = {}
    for kind, value in total.items():
        levels, per, name = kind.rpartition("레벨당 ")
        if per and not (levels.isdecimal() and int(levels)):  # 확인하지 못한 문장
            continue
        table = rate.percent if name.endswith("%") else rate.flat
        times = rate.level // int(levels) if per else 1
        worth[kind] = value * times * table.get(name.removesuffix("%"), 0)
    return sum(worth.values()) if any(worth[k] for k in worth if k != unit) else 0


def _flat(
    total: Counter, main: tuple[str, ...], attack: dict[str, str]
) -> tuple[str, ...]:
    """`공 12`, `STR 18`, `올스탯 5`, `9레벨당 STR 1` 의 차례."""
    if main == AVENGER:
        names = attack | {"최대 HP": "HP"}
    else:
        names = attack | {stat: stat for stat in main} | {"올스탯": "올스탯"}
    found = [(name, total[word]) for word, name in names.items()]
    for kind, value in total.items():
        levels, _, word = kind.partition("레벨당 ")
        if word in names:
            found.append((f"{levels}레벨당 {names[word]}", value))
    return tuple(f"{name} {_decimal(value)}" for name, value in found if value)
