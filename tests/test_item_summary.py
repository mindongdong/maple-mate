"""아이템 요약 계산 (#288). 값은 모두 지어낸 것이고 문장만 실제 응답의 모양이다."""

from __future__ import annotations

import logging

import pytest

from maple_mate.character import item_summary
from maple_mate.character.item import parse_item
from maple_mate.character.item_summary import (
    MAIN_STATS,
    Detail,
    ItemSummary,
    Note,
    _flame_value,
    summarize,
)

from .time_limit import within


def _option(**values) -> dict:
    keys = {"atk": "attack_power", "mag": "magic_power", "hp": "max_hp"}
    keys |= {"boss": "boss_damage", "level": "base_equipment_level"}
    return {keys.get(k, k): v if k == "level" else str(v) for k, v in values.items()}


def _scrolled(done: int, level: int | None = 200, *, left=0, failed=0, **values):
    base = {} if level is None else _option(level=level)
    return {
        "item_base_option": base,
        "item_etc_option": _option(**values),
        "scroll_upgrade": str(done),
        "scroll_upgradeable_count": str(left),
        "scroll_resilience_count": str(failed),
        "starforce_scroll_flag": "미사용",
    }


def _weapon(base: int, level: int, *, magic=False, part="두손검", **add) -> dict:
    return {
        "item_equipment_part": part,
        "item_base_option": _option(level=level, **{"mag" if magic else "atk": base}),
        "item_add_option": _option(**add),
    }


def _same(value: int) -> dict:
    return dict.fromkeys(("str", "dex", "int", "luk"), value)


def _potential(options, additional=()) -> dict:
    raw = {"potential_option_grade": "레전드리"}
    if additional:
        raw["additional_potential_option_grade"] = "유니크"
    for n, text in enumerate(options, start=1):
        raw[f"potential_option_{n}"] = text
    for n, text in enumerate(additional, start=1):
        raw[f"additional_potential_option_{n}"] = text
    return raw


# ── 직업 ─────────────────────────────────────────────────────────────────────

JOBS = {
    (
        "STR",
    ): "히어로 팔라딘 다크나이트 소울마스터 미하일 아란 블래스터 데몬슬레이어 카이저 아델 제로"
    " 바이퍼 캐논마스터 스트라이커 은월 아크 렌",
    (
        "DEX",
    ): "보우마스터 신궁 패스파인더 윈드브레이커 메르세데스 와일드헌터 카인 캡틴 메카닉"
    " 엔젤릭버스터",
    (
        "INT",
    ): "아크메이지(불,독) 아크메이지(썬,콜) 비숍 플레임위자드 에반 루미너스 배틀메이지 일리움"
    " 라라 키네시스 레테",
    ("LUK",): "나이트로드 섀도어 듀얼블레이더 나이트워커 팬텀 카데나 칼리 호영",
    ("STR", "DEX", "LUK"): "제논",
    ("HP",): "데몬어벤져",
}


def test_every_job_has_its_main_stat():
    expected = {job: stats for stats, jobs in JOBS.items() for job in jobs.split()}
    assert len(expected) == 48
    nicknames = {"캐논슈터": ("STR",), "듀얼블레이드": ("LUK",)}
    assert expected | nicknames == MAIN_STATS


@pytest.mark.parametrize("job", ["시티즌", "", None])
def test_unknown_job_keeps_only_scroll(job):
    raw = _scrolled(8, atk=1, mag=1, str=80) | _potential(["STR +12%", "올스탯 +9%"])
    raw["item_add_option"] = _option(str=84, all_stat=6, atk=5)
    assert summarize(raw, "모자", job) == ItemSummary(
        knows_job=False,
        scroll="주흔15%",
        detail=Detail(
            potential=("STR 12%", "올스탯 9%"),
            flame=Note("", "STR 84 · 올스탯 6% · 공 5"),
            scroll=Note("8작", "모두 주흔 15%"),
        ),
    )


# ── 무기 추옵 ────────────────────────────────────────────────────────────────

BOSS_FLAMES = {
    (295, 200): (182, 142, 108, 78, 54),
    (347, 200): (214, 167, 126, 92, 63),
    (318, 200): (196, 153, 116, 84, 58),
    (205, 160): (106, 82, 63, 46, 31),
    (241, 160): (124, 97, 73, 54, 37),
    (358, 250): (257, 201, 152, 111, 76),
    (439, 250): (315, 246, 186, 136, 93),
}


@pytest.mark.parametrize(
    ("base", "level", "step", "value"),
    [
        (*key, step, value)
        for key, values in BOSS_FLAMES.items()
        for step, value in enumerate(values, start=1)
    ],
)
def test_boss_weapon_flame_is_named_only_when_exact(base, level, step, value):
    def flame(add):
        return summarize(_weapon(base, level, atk=add), "무기", "히어로").flame

    assert flame(value) == f"{step}추"
    assert flame(value + 1) == f"공+{value + 1}"
    assert flame(value - 1) == f"공+{value - 1}"


def test_boss_and_normal_flames_never_meet_from_level_120():
    for multiplier in range(120 // 40, 255 // 40 + 1):
        for base in range(40, 460):
            level = multiplier * 40
            boss = {_flame_value(base, level, 8 - n, 5 - n) for n in range(1, 6)}
            normal = {_flame_value(base, level, 6 - n, 5 - n) for n in range(1, 6)}
            assert not boss & normal, (base, level)


@pytest.mark.parametrize(
    ("job", "raw", "card", "detail"),
    [
        (
            "히어로",
            _weapon(295, 200, atk=182, boss=14, damage=6, all_stat=6),
            "1추 보뎀20%",
            Note("1추", "공 182 · 보공 14% · 데미지 6% · 올스탯 6%"),
        ),
        (
            "비숍",
            _weapon(439, 250, magic=True, mag=246, boss=10),
            "2추 보뎀10%",
            Note("2추", "마 246 · 보공 10%"),
        ),
        (
            "히어로",
            _weapon(295, 200, atk=150, boss=20),
            "공+150 보뎀20%",
            Note("", "공 150 · 보공 20%"),
        ),
        (
            "히어로",
            _weapon(295, 200, atk=0, boss=10),
            "보뎀10%",
            Note("", "보공 10%"),
        ),
        ("히어로", _weapon(171, 150, atk=71), "1추", Note("1추", "공 71")),
        # 일반 무기의 1추는 보스 무기의 1추보다 낮아 카드에는 숫자만 적는다
        (
            "히어로",
            _weapon(342, 200, atk=151, damage=5),
            "공+151 보뎀5%",
            Note("일반 1추", "공 151 · 데미지 5%"),
        ),
        ("히어로", _weapon(342, 200, atk=21), "공+21", Note("일반 5추", "공 21")),
        # 두 식의 값이 겹치는 120레벨 아래에는 이름을 붙이지 않는다
        ("히어로", _weapon(100, 120, atk=41), "1추", Note("1추", "공 41")),
        ("히어로", _weapon(100, 119, atk=31), "공+31", Note("", "공 31")),
        # 자기가 쓰지 않는 마력은 세지 않는다
        ("히어로", _weapon(295, 200, atk=0, mag=182), "", Note()),
        ("히어로", _weapon(295, 200), "", Note()),
        # 제논과 데몬어벤져도 무기는 같은 식이다
        ("제논", _weapon(295, 200, atk=142), "2추", Note("2추", "공 142")),
        ("데몬어벤져", _weapon(295, 200, atk=142), "2추", Note("2추", "공 142")),
    ],
)
def test_weapon_flame(job, raw, card, detail):
    summary = summarize(raw, "무기", job)
    assert (summary.flame, summary.detail.flame) == (card, detail)


def _zero(base: int, level: int, part: str, add: int) -> dict:
    return _weapon(base, level, part=part, atk=add)


@pytest.mark.parametrize(
    ("greatsword", "add", "card", "name"),
    [
        ((375, 250), 270, "1추", "1추"),
        ((342, 200), 151, "공+151", "일반 1추"),  # 2026-12-17 전에 붙인 추옵
    ],
)
def test_zero_blade_flame_follows_the_greatsword(greatsword, add, card, name):
    sub = _zero(*greatsword, "대검", add)
    blade = _zero(greatsword[0] - 5, greatsword[1], "태도", add)
    for raw, slot in ((blade, "무기"), (sub, "보조무기")):
        summary = summarize(raw, slot, "제로", sub)
        assert (summary.flame, summary.detail.flame.name) == (card, name)


def test_zero_blade_without_greatsword_shows_the_number():
    summary = summarize(_zero(370, 250, "태도", 270), "무기", "제로")
    assert (summary.flame, summary.detail.flame) == ("공+270", Note("", "공 270"))


# ── 방어구와 장신구 추옵 ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("job", "add", "card", "detail"),
    [
        (
            "비숍",
            {"int": 96, "all_stat": 6, "mag": 5},
            "176급",
            Note("176급", "INT 96 · 올스탯 6% · 마 5"),
        ),
        (
            "히어로",
            {"int": 96, "str": 12, "all_stat": 6, "atk": 5},
            "92급",
            Note("92급", "STR 12 · 올스탯 6% · 공 5"),
        ),
        (
            "제논",
            {"str": 40, "dex": 77, "luk": 40, "all_stat": 6, "atk": 5},
            "제논 307급",
            Note("제논 307급", "STR 40 · DEX 77 · LUK 40 · 올스탯 6% · 공 5"),
        ),
        (
            "데몬어벤져",
            {"hp": 4200, "atk": 7},
            "HP+4,200 공+7",
            Note("HP 4,200", "공 7"),
        ),
        ("데몬어벤져", {"atk": 7}, "공+7", Note("", "공 7")),
        ("데몬어벤져", {"str": 60}, "", Note("", "STR 60")),
        ("히어로", {"int": 60}, "", Note("", "INT 60")),
        ("히어로", {}, "", Note()),
    ],
)
def test_armor_flame(job, add, card, detail):
    summary = summarize({"item_add_option": _option(**add)}, "모자", job)
    assert (summary.flame, summary.detail.flame) == (card, detail)


# ── 작 ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("job", "slot", "raw", "card", "detail"),
    [
        (
            "히어로",
            "모자",
            _scrolled(8, atk=1, mag=1, str=80),
            "주흔15%",
            Note("8작", "모두 주흔 15%"),
        ),
        ("히어로", "상의", _scrolled(8, **_same(32)), "주흔15%", None),
        # 일반 표를 쓰면 70%가 된다
        ("히어로", "펜던트", _scrolled(6, 160, **_same(18)), "주흔30%", None),
        ("히어로", "하의", _scrolled(8, 100, **_same(24)), "주흔15%", None),
        ("데몬어벤져", "신발", _scrolled(8, hp=5360), "주흔15%", None),
        # 체력 주흔은 120레벨부터다
        ("데몬어벤져", "신발", _scrolled(8, 119, hp=5360), "8작", None),
        (
            "히어로",
            "모자",
            _scrolled(12, 250, atk=72, str=32),
            "공6 STR2.7작",
            Note("12작", "공 72 · STR 32"),
        ),
        ("히어로", "장갑", _scrolled(8, atk=32), "주흔15%", None),
        ("히어로", "장갑", _scrolled(8, atk=32, str=1), "공4 STR0.1작", None),
        ("히어로", "무기", _scrolled(9, atk=81, str=36), "주흔15%", None),
        # 스탯이 둘 이상 붙었으면 다른 주문서다
        ("히어로", "무기", _scrolled(9, atk=81, str=36, dex=1), "공9 STR4작", None),
        ("비숍", "무기", _scrolled(9, mag=92), "마10.2작", None),
        ("히어로", "모자", _scrolled(8, atk=7, str=71), "8작", None),
        (
            "히어로",
            "모자",
            _scrolled(5, 160, left=2, failed=1, str=35),
            "5/8작",
            Note("5/8작", "모두 주흔 30%"),
        ),
        (
            "히어로",
            "모자",
            _scrolled(8, 150, str=80) | {"starforce_scroll_flag": "사용"},
            "8작",
            Note("8작", ""),
        ),
        (
            "히어로",
            "기계 심장",
            _scrolled(10, 100, atk=90, **_same(30)),
            "공9 STR3작",
            None,
        ),
        ("히어로", "기계 심장", _scrolled(10, 130, atk=70), "주흔30%", None),
        # 200레벨을 넘는 장신구의 1회 값은 모른다
        ("히어로", "눈장식", _scrolled(6, 200, str=30), "주흔30%", None),
        ("히어로", "눈장식", _scrolled(6, 201, str=30), "6작", None),
        ("히어로", "눈장식", _scrolled(6, 250, str=30), "6작", None),
        (
            "히어로",
            "펜던트",
            _scrolled(6, 140, atk=18, mag=18, **_same(18)) | {"starforce": "17"},
            "공3 STR3작",
            None,
        ),
        # 붙박이 옵션의 이벤트 반지. 별이 있거나 스탯이 다르면 직접 바른 것이다
        (
            "히어로",
            "반지1",
            _scrolled(3, 120, atk=15, mag=15, **_same(30)) | {"starforce": "0"},
            "",
            Note(),
        ),
        (
            "히어로",
            "반지1",
            _scrolled(3, 120, atk=15, mag=15, **_same(30)) | {"starforce": "1"},
            "공5 STR10작",
            None,
        ),
        ("히어로", "반지1", _scrolled(3, 120, **_same(9)), "주흔30%", None),
        (
            "비숍",
            "보조무기",
            _scrolled(5, mag=50, int=150) | {"item_name": "아스트라 방패"},
            "",
            Note(),
        ),
        (
            "비숍",
            "보조무기",
            _scrolled(3, left=2, mag=30, int=90) | {"item_name": "아스트라 방패"},
            "3/5작",
            Note("3/5작", "마 30 · INT 90"),
        ),
        # 네 번째 성공의 공격력과 마력 1은 주흔이다. 2부터는 아니다
        ("히어로", "모자", _scrolled(8, atk=2, str=80), "8작", None),
        ("히어로", "모자", _scrolled(8, atk=1, str=80, dex=12), "8작", None),
        (
            "듀얼블레이더",
            "보조무기",
            _scrolled(8, 160, atk=72, luk=32),
            "주흔15%",
            None,
        ),
        ("섀도어", "보조무기", _scrolled(8, 160, atk=72, luk=32), "공9 LUK4작", None),
        (
            "듀얼블레이더",
            "보조무기",
            _scrolled(6, left=4, atk=54, luk=90) | {"item_name": "아스트라 블레이드"},
            "6/10작",
            Note("6/10작", "공 54 · LUK 90"),
        ),
        ("히어로", "모자", _scrolled(0, left=8), "", Note("0/8작", "")),
        ("히어로", "엠블렘", _scrolled(0), "", Note()),
        # 레벨을 모르면 주흔이라고 적지 않는다
        ("히어로", "모자", _scrolled(8, None, str=8), "8작", None),
        # 공/마 평균 2가 경계다
        ("히어로", "모자", _scrolled(8, atk=16, str=10), "공2 STR1.3작", None),
        ("히어로", "모자", _scrolled(8, atk=15, str=10), "8작", None),
        # 스탯 하나로 줄일 수 없는 직업은 공/마만 적는다
        (
            "제논",
            "모자",
            _scrolled(12, 250, atk=72, str=32, luk=8),
            "공6작",
            Note("12작", "공 72 · STR 32 · LUK 8"),
        ),
        (
            "데몬어벤져",
            "모자",
            _scrolled(12, 250, atk=72, hp=1200),
            "공6작",
            Note("12작", "공 72 · HP 1,200"),
        ),
        # 공격력과 마력이 같으면 직업의 것, 직업도 모르면 공이다
        ("비숍", "모자", _scrolled(8, atk=40, mag=40), "마5작", None),
        ("시티즌", "모자", _scrolled(8, atk=40, mag=40), "공5작", None),
        ("히어로", "모자", _scrolled(8, atk=24, mag=40), "마5작", None),
        # 체력 주흔은 방어구에만 있다
        ("데몬어벤져", "벨트", _scrolled(8, hp=5360), "8작", None),
        # 혼돈의 주문서로 내려간 주스탯은 카드에 적지 않는다
        (
            "히어로",
            "모자",
            _scrolled(8, atk=40, str=-8),
            "공5작",
            Note("8작", "공 40 · STR -8"),
        ),
    ],
)
def test_scroll(job, slot, raw, card, detail):
    summary = summarize(raw, slot, job)
    assert summary.scroll == card
    if detail is not None:
        assert summary.detail.scroll == detail


@pytest.mark.parametrize(
    ("slot", "level", "key", "gains"),
    [
        ("모자", 120, "str", (3, 4, 7, 10)),
        ("모자", 119, "str", (2, 3, 5, 7)),
        ("모자", 75, "str", (2, 3, 5, 7)),
        ("모자", 74, "str", (1, 2, 3, 4)),
        ("신발", 120, "hp", (180, 270, 470, 670)),
        ("벨트", 120, "str", (2, 3, 5, 0)),
        ("벨트", 119, "str", (1, 2, 4, 0)),
        ("벨트", 74, "str", (1, 2, 3, 0)),
        ("장갑", 75, "atk", (1, 2, 3, 4)),
        ("장갑", 74, "atk", (0, 1, 2, 3)),
        ("무기", 120, "atk", (3, 5, 7, 9)),
        ("무기", 119, "atk", (2, 3, 5, 7)),
        ("무기", 80, "atk", (2, 3, 5, 7)),
        ("무기", 79, "atk", (1, 2, 3, 5)),
        ("기계 심장", 130, "mag", (3, 4, 7, 0)),
        ("기계 심장", 129, "mag", (2, 3, 5, 0)),
        ("기계 심장", 99, "mag", (1, 2, 3, 0)),
    ],
)
def test_spell_trace_table(slot, level, key, gains):
    found = {}
    for gain in range(1, 700):
        name = summarize(_scrolled(7, level, **{key: 7 * gain}), slot, "히어로").scroll
        if name.startswith("주흔"):
            found[name] = gain
    names = ("주흔100%", "주흔70%", "주흔30%", "주흔15%")
    assert found == {n: g for n, g in zip(names, gains, strict=True) if g}


@pytest.mark.parametrize(
    ("slot", "level", "gains"),
    [
        ("모자", 120, (3, 4)),
        ("모자", 119, (2, 3)),
        ("모자", 74, (1, 2)),
        ("귀고리", 120, (3, 0)),
        ("귀고리", 119, (2, 0)),
        ("귀고리", 74, (1, 0)),
    ],
)
def test_all_stat_spell_trace_table(slot, level, gains):
    found = {}
    for gain in range(1, 20):
        raw = _scrolled(7, level, **_same(7 * gain))
        name = summarize(raw, slot, "히어로").scroll
        if name.startswith("주흔"):
            found[name] = gain
    names = ("주흔30%", "주흔15%")
    assert found == {n: g for n, g in zip(names, gains, strict=True) if g}


# ── 잠재 ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("job", "options", "additional", "card"),
    [
        (
            "비숍",
            ["보스 몬스터 데미지 +40%", "마력 +12%", "몬스터 방어율 무시 +40%"],
            ["마력 +12%", "마력 +9%", "보스 몬스터 데미지 +18%"],
            ("보뎀58%", "마33%"),
        ),
        (
            "히어로",
            ["공격력 +12%", "공격력 +9%", "데미지 +9%"],
            ["공격력 +12%", "공격력 +9%", "STR +9%"],
            ("보뎀9%", "공42%", "STR 9%"),
        ),
        (
            "비숍",
            [
                "스킬 재사용 대기시간 -2초",
                "INT +12%",
                "스킬 재사용 대기시간 -2초",
            ],
            ["INT +7%", "마력 +12", "캐릭터 기준 9레벨 당 INT +2"],
            ("쿨감 4초", "INT 19%"),
        ),
        (
            "히어로",
            ["크리티컬 데미지 +8%", "크리티컬 데미지 +8%", "STR +9%"],
            ["STR +7%", "공격력 +11", "올스탯 +4%"],
            ("크뎀 16%", "STR 20%"),
        ),
        # 주스탯 줄이 없으면 올스탯이라고 적는다(#403)
        (
            "히어로",
            ["INT +12%", "DEX +9%", "올스탯 +6%"],
            ["마력 +12"],
            ("올스탯 6%",),
        ),
        ("제논", ["올스탯 +9%", "STR +12%", "LUK +9%"], [], ("올16%",)),
        ("제논", ["STR +10%"], [], ("올3.3%",)),
        (
            "데몬어벤져",
            ["최대 HP +12%", "최대 HP +9%", "올스탯 +9%"],
            ["공격력 +12"],
            ("HP 21%",),
        ),
        (
            "히어로",
            ["공격 시 20% 확률로 240의 HP 회복", "공격력 +11", "공격력 +12"],
            [],
            ("공+23",),
        ),
        (
            "히어로",
            ["메소 획득량 +20%", "아이템 드롭률 +20%", "DEX +9%"],
            ["공격력 +11"],
            ("아획 20%", "메획 20%"),
        ),
        ("히어로", ["STR +12%", "STR +9%", None], [], ("STR 21%",)),
        # 예전 문장
        (
            "히어로",
            [
                "STR : +12%",
                "모든 스킬의 재사용 대기시간 : -2초"
                "(10초 이하는 10%감소, 5초 미만으로 감소 불가)",
            ],
            [],
            ("쿨감 2초", "STR 12%"),
        ),
        # 뜻이 다른 줄은 더하지 않는다: 줄어드는 값, 늘어나는 재사용 시간, 뒤에 설명이 붙은 줄
        ("히어로", ["STR -12%", "STR +3%"], [], ("STR 3%",)),
        ("히어로", ["보스 몬스터에게 받는 데미지 -20%"], [], ()),
        ("히어로", ["모든 스킬의 재사용 대기시간 +2초"], [], ()),
        ("히어로", ["공격력 +12% (10초간)", "STR +3%"], [], ("STR 3%",)),
        # 세지 않는 줄뿐이면 빈칸이다
        ("히어로", ["몬스터 방어율 무시 +40%", "최대 HP +12%", "STR +12"], [], ()),
        ("히어로", ["공격 시 5% 확률로 데미지 +20%", "STR +3%"], [], ("STR 3%",)),
        # 늘 붙는 값이 아니다. 이름에 아는 말이 들어 있어도 세지 않는다
        (
            "히어로",
            ["공격 시 5% 확률로 크리티컬 데미지 +20%", "STR +3%"],
            [],
            ("STR 3%",),
        ),
        # 자기 직업이 쓰는 쪽만 센다
        ("히어로", ["마력 +12%", "공격력 +9%"], ["마력 +9%"], ("공9%",)),
        ("비숍", ["공격력 +12%", "마력 +9%"], ["공격력 +9%"], ("마9%",)),
    ],
)
def test_potential_sum(job, options, additional, card):
    raw = _potential(options, additional)
    assert summarize(raw, "모자", job).potential == card


@pytest.mark.parametrize(
    ("job", "options", "additional", "card", "flat"),
    [
        # 예시 장비(#403): 올스탯뿐인 쿨감 모자와 레벨당 스탯
        (
            "히어로",
            ["올스탯 +10%", "스킬 재사용 대기시간 -2초", "올스탯 +7%"],
            [
                "스킬 재사용 대기시간 -1초",
                "올스탯 +6%",
                "캐릭터 기준 9레벨 당 STR +1",
            ],
            ("쿨감 3초", "올스탯 23%"),
            ("9레벨당 STR 1",),
        ),
        # 공격력, 주스탯, 올스탯, 레벨당 차례. 잠재와 에디셔널을 더한다
        (
            "히어로",
            ["STR +12%", "공격력 +12", "STR +18"],
            ["캐릭터 기준 9레벨 당 STR +1", "올스탯 +5", "공격력 +11"],
            ("STR 12%",),
            ("공 23", "STR 18", "올스탯 5", "9레벨당 STR 1"),
        ),
        # 레벨당 스탯은 띄어쓰기와 뒤의 설명이 달라도 레벨 수가 같으면 더한다
        (
            "나이트로드",
            ["LUK +9%", "캐릭터 기준 9레벨 당 LUK +2 (최대 300레벨)"],
            ["캐릭터 기준 9레벨당 LUK +1", "캐릭터 기준 10레벨 당 LUK +1"],
            ("LUK 9%",),
            ("9레벨당 LUK 3", "10레벨당 LUK 1"),
        ),
        # 자기 직업이 쓰는 값만 센다
        (
            "비숍",
            ["INT +9%", "공격력 +12", "마력 +10"],
            ["STR +18", "INT +16", "캐릭터 기준 9레벨 당 LUK +1"],
            ("INT 9%",),
            ("마 10", "INT 16"),
        ),
        (
            "제논",
            ["올스탯 +9%", "STR +18", "INT +18"],
            ["LUK +16", "공격력 +10", "캐릭터 기준 9레벨 당 DEX +1"],
            ("올9%",),
            ("공 10", "STR 18", "LUK 16", "9레벨당 DEX 1"),
        ),
        (
            "데몬어벤져",
            ["최대 HP +12%", "최대 HP +900", "STR +18"],
            ["공격력 +12", "최대 HP +300", "올스탯 +5"],
            ("HP 12%",),
            ("공 12", "HP 1,200"),
        ),
        # 무기의 묶음 뒤에도, 아획 뒤에도 남는다
        (
            "히어로",
            ["보스 몬스터 데미지 +40%", "공격력 +12%", "올스탯 +6%"],
            ["공격력 +12", "캐릭터 기준 10레벨 당 공격력 +1"],
            ("보뎀40%", "공12%", "올스탯 6%"),
            ("공 12", "10레벨당 공 1"),
        ),
        ("히어로", ["메소 획득량 +20%", "STR +12"], [], ("메획 20%",), ("STR 12",)),
        # 다른 묶음이 없으면 고정 공격력은 전처럼 그 자리에 크게 온다
        ("히어로", ["공격력 +11", "STR +12"], [], ("공+11",), ("STR 12",)),
        ("히어로", ["몬스터 방어율 무시 +40%", "STR +12"], [], (), ("STR 12",)),
        # 늘 붙는 값이 아니거나 낮은 레벨에서 멈추는 줄은 세지 않는다
        (
            "히어로",
            ["STR +3%", "공격 시 5% 확률로 공격력 +12"],
            ["캐릭터 기준 9레벨 당 STR +1 (최대 200레벨)"],
            ("STR 3%",),
            (),
        ),
        ("시티즌", ["STR +12%", "공격력 +12"], [], (), ()),
    ],
)
def test_flat_values_are_kept_beside_the_sum(job, options, additional, card, flat):
    summary = summarize(_potential(options, additional), "모자", job)
    assert (summary.potential, summary.flat) == (card, flat)


def test_soul_potential_is_not_added():
    raw = _potential(["STR +12%"]) | {
        "soul_option": "공격력 +3%",
        "soul_potential_option_1": "공격력 +5.5%",
    }
    assert summarize(raw, "무기", "히어로").potential == ("STR 12%",)


@pytest.mark.parametrize(
    ("text", "short"),
    [
        ("STR +12%", "STR 12%"),
        ("공격력 +12", "공격력 12"),
        ("보스 몬스터 데미지 +40%", "보공 40%"),
        ("크리티컬 데미지 +8%", "크뎀 8%"),
        ("몬스터 방어율 무시 +40%", "방무 40%"),
        ("스킬 재사용 대기시간 -2초", "쿨감 2초"),
        ("캐릭터 기준 9레벨 당 STR +2", "9레벨당 STR 2"),
        ("캐릭터 기준 9레벨 당 LUK +1 (최대 300레벨)", "9레벨당 LUK 1"),
        # 가장 높은 레벨보다 낮은 데서 멈추면 뜻이 달라 줄이지 않는다
        (
            "캐릭터 기준 9레벨 당 LUK +1 (최대 200레벨)",
            "캐릭터 기준 9레벨 당 LUK +1 (최대 200레벨)",
        ),
        ("메소 획득량 +20%", "메획 20%"),
        ("아이템 드롭률 +20%", "아획 20%"),
        ("올스탯 +9%", "올스탯 9%"),
        ("마력 +12%", "마력 12%"),
        ("데미지 +10%", "데미지 10%"),
        ("최대 HP +12%", "최대 HP 12%"),
        ("STR : +12%", "STR 12%"),
        (
            "모든 스킬의 재사용 대기시간 : -2초"
            "(10초 이하는 10%감소, 5초 미만으로 감소 불가)",
            "쿨감 2초",
        ),
        # 표에 없는 줄은 원문 그대로
        ("공격 시 20% 확률로 240의 HP 회복", "공격 시 20% 확률로 240의 HP 회복"),
        ("모든 스킬의 MP 소모 -15%", "모든 스킬의 MP 소모 -15%"),
        ("피격 후 무적시간 +3초", "피격 후 무적시간 +3초"),
        ("쓸만한 하이퍼 바디 스킬 사용 가능", "쓸만한 하이퍼 바디 스킬 사용 가능"),
    ],
)
def test_detail_shortens_each_option(text, short):
    detail = summarize(_potential([text], [text]), "모자", "히어로").detail
    assert detail.potential == detail.additional == (short,)


def test_unknown_grade_is_left_out_and_logged(caplog):
    raw = _potential(["STR +12%"], ["STR +5%"])
    raw["potential_option_grade"] = "미확인"
    with caplog.at_level(logging.WARNING):
        summary = summarize(raw, "모자", "히어로")
    assert summary.potential == ("STR 5%",)
    assert summary.detail.potential == ()
    assert [r.getMessage() for r in caplog.records] == ["모르는 잠재 등급: 미확인"]


def test_changed_option_text_is_logged(caplog):
    with caplog.at_level(logging.WARNING):
        summary = summarize(_potential(["STR 12% 증가"]), "모자", "히어로")
    assert summary.potential == ()
    assert summary.detail.potential == ("STR 12% 증가",)
    assert [r.getMessage() for r in caplog.records] == [
        "읽지 못한 잠재 문장: STR 12% 증가"
    ]


# ── 특수 반지와 빈 응답 ──────────────────────────────────────────────────────


def test_special_ring_has_only_its_level():
    raw = _scrolled(3, str=30) | {"special_ring_level": 6}
    assert summarize(raw, "반지4", "히어로") == ItemSummary(True, ring_level=6)


def test_ring_level_outside_ring_slots_is_ignored():
    raw = _potential(["공격력 +12%"]) | {"special_ring_level": 11}
    summary = summarize(raw, "보조무기", "히어로")
    assert (summary.ring_level, summary.potential) == (0, ("공12%",))


@pytest.mark.parametrize("slot", ["무기", "보조무기", "모자", "반지1", "기계 심장"])
@pytest.mark.parametrize("job", ["히어로", "제로", "제논", "데몬어벤져", "시티즌"])
@pytest.mark.parametrize("empty", [False, True])
def test_empty_response_gives_empty_summary(slot, job, empty):
    raw = {}
    if empty:
        raw = dict.fromkeys(
            (
                "item_name",
                "item_equipment_part",
                "item_base_option",
                "item_add_option",
                "item_etc_option",
                "scroll_upgrade",
                "scroll_upgradeable_count",
                "scroll_resilience_count",
                "special_ring_level",
                "starforce",
                "potential_option_grade",
                "potential_option_1",
            )
        )
    assert summarize(raw, slot, job) == ItemSummary(knows_job=job != "시티즌")


def test_null_options_with_scrolls_do_not_fail():
    raw = {"scroll_upgrade": "8", "item_etc_option": None, "item_base_option": None}
    assert summarize(raw, "모자", "히어로").scroll == "8작"


def test_parse_item_carries_the_summary():
    sub = _zero(375, 250, "대검", 270)
    raw = _zero(370, 250, "태도", 270) | {"item_name": "태도"}
    assert parse_item(raw, "무기", "제로", sub).summary.flame == "1추"


@pytest.mark.parametrize("text", ["a" + " " * 50_000, "a : " * 20_000, "1" * 50_000])
def test_a_long_option_is_read_quickly(text):
    with within(0.5):
        item_summary._read(text)
