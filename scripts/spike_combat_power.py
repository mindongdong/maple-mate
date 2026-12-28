"""스파이크 — 프리셋별 최고 전투력 계산식의 직업별 검증 (/스펙 "최고 프리셋 전투력" 구현 선행).

넥슨 API 는 전투력을 '마지막 접속 세팅' 값 하나만 준다. 대신 장비·하이퍼·어빌리티·유니온 프리셋의
재료를 모두 주므로, 공통식으로 합산한 값의 비율로 다른 프리셋의 전투력을 구할 수 있다:

    최고 전투력 = 현재 실제 전투력 × (후보 프리셋 계산값 ÷ 현재 프리셋 계산값)
    계산값 = (주×4+부)/100 × 공 × (1+뎀%+보뎀%) × (1.35+크뎀%) × 최종뎀

이 스크립트는 직업마다 랭킹 캐릭터 1명을 뽑아 `절대비 = 실제 ÷ 계산값` 과 세트 개수 일치를 본다.
2026-12-28 까지 18개 직업: 절대비 1.03~1.25(직업과 무관), 길드 스킬 미반영 상태면 0.79~0.87.

확인된 규칙(실측):
- 무기 공격력은 무기 종류와 무관하게 같은 급의 활로 환산된다(제네시스 1추 832 · 2추 789 등).
- 2026-12-17 부터 길드 패시브 스킬이 전투력에 포함. 단 미적용 상태로 기록되는 날이 있다.
- 링크 스킬·직업 스킬은 제외. 정령/여제의 축복(높은 쪽)·연합의 의지·해방 최종뎀 10%는 포함.
- 해방 무기는 세트 개수 +1(에테르넬은 항상, 루타비스·앱솔랩스·아케인셰이드는 3개 이상일 때).
- 빈 칭호 프리셋은 현재 칭호를 따른다. 제로는 무기 1개만 계산한다(절대비는 ×1.287).
- 미해결: 데몬어벤져(HP식 순HP/14+추가HP/17.5 로 세팅 변경일 예측 -8.6%), 제논(절대비 0.69, 표본 1).

주의: 개발 단계 앱 키는 5회/초·1,000회/일이고 운영 봇과 한도를 나눠 쓴다 — `--max-calls` 로 제한한다.
응답은 --cache 폴더에 저장하고, 상한에 걸리면 멈춘다(다시 실행하면 이어서 진행).

실행: NEXON_APP_KEY=... python -m scripts.spike_combat_power --max-calls 200 [--jobs 히어로,팔라딘]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://open.api.nexon.com/maplestory/v1/"
STATS = ("STR", "DEX", "INT", "LUK")
SUB = {"STR": ("DEX",), "DEX": ("STR",), "INT": ("LUK",), "LUK": ("DEX",)}
DOUBLE_SUB_JOBS = {"듀얼블레이더", "섀도어", "카데나"}  # LUK + (DEX·STR)
DONE_JOBS = set(
    "나이트로드 나이트워커 다크나이트 데몬슬레이어 렌 메르세데스 메카닉 바이퍼 보우마스터 비숍 아델 "
    "아크메이지(불,독) 아크메이지(썬,콜) 윈드브레이커 일리움 제로 키네시스 호영 데몬어벤져 제논".split()
)
KO_STATS = {"힘": "STR", "민첩": "DEX", "민첩성": "DEX", "지력": "INT", "운": "LUK"}
HEXA_MAIN = (0, 1, 2, 3, 4, 6, 8, 10, 13, 16, 20)  # 메인 스탯 레벨 → 배수
GENESIS_ADD = {0.617: 196, 0.48: 153}  # 추옵/기본공 비율 → 활 기준 추옵(1추·2추)


class BudgetExceeded(RuntimeError):
    pass


class Api:
    def __init__(self, cache: Path, max_calls: int) -> None:
        self.cache, self.left, self.calls = cache, max_calls, 0
        cache.mkdir(parents=True, exist_ok=True)
        self.key = os.environ.get("NEXON_APP_KEY") or "proxy-injected"

    def get(self, path: str, **params: object) -> dict:
        raw = path + json.dumps(params, sort_keys=True)
        file = self.cache / f"{hashlib.md5(raw.encode()).hexdigest()}.json"
        if file.exists():
            return json.loads(file.read_text())
        for _ in range(3):
            if self.left <= 0:
                raise BudgetExceeded
            self.left -= 1
            self.calls += 1
            request = urllib.request.Request(
                f"{BASE}{path}?{urllib.parse.urlencode(params)}",
                headers={"x-nxopen-api-key": self.key},
            )
            time.sleep(0.25)
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    data = json.load(response)
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    time.sleep(2)
                    continue
                data = {"error": exc.code}
            file.write_text(json.dumps(data, ensure_ascii=False))
            return data
        raise BudgetExceeded  # 429 반복 = 일일 한도 소진으로 보고 멈춘다


class Total:
    """옵션 합계. flat=%적용 대상, pct=%, fixed=%미적용 고정 스탯."""

    def __init__(self) -> None:
        self.flat = dict.fromkeys(STATS, 0.0)
        self.pct = dict.fromkeys(STATS, 0.0)
        self.fixed = dict.fromkeys(STATS, 0.0)
        self.att, self.att_pct = [0.0, 0.0], [0.0, 0.0]  # [공격력, 마력]
        self.damage = self.crit = 0.0
        self.final = 1.0

    def add(self, line: str, level: int, target: str = "flat") -> None:
        """API 옵션 문구 한 줄을 합산. 전투력과 무관한 문구는 무시."""
        text = line.replace("\r", "").strip().lstrip("[-※· ")
        flat = getattr(self, target)
        per = re.search(r"(\d+)레벨 ?당 (STR|DEX|INT|LUK|공격력|마력) ?\+?(\d+)", text)
        if per:
            value = int(per[3]) * (level // int(per[1]))
            if per[2] in STATS:
                flat[per[2]] += value
            else:
                self.att[per[2] == "마력"] += value
            return
        number = re.search(r"(\d+(?:\.\d+)?) ?(%?)", text)
        if not number:
            return
        value, percent, head = float(number[1]), number[2], text.split(number[1])[0]
        if "크리티컬 데미지" in text:
            self.crit += value
        elif "보스" in text and "데미지" in text:
            self.damage += value
        elif re.search("일반 몬스터|확률로|상태 ?이상|최종 데미지", text):
            return
        elif text.startswith("데미지"):
            self.damage += value
        elif re.search("올스탯|ALLSTAT", text):
            for stat in STATS:
                (self.pct if percent else flat)[stat] += value
        elif text.startswith(("공격력", "마력")):
            for index, word in enumerate(("공격력", "마력")):
                if word in head:
                    (self.att_pct if percent else self.att)[index] += value
        else:
            names = [s for s in STATS if s in head]
            names += [s for ko, s in KO_STATS.items() if text.startswith(ko + " ")]
            for stat in names:
                (self.pct if percent else flat)[stat] += value

    def add_text(self, text: str | None, level: int, target: str = "flat") -> None:
        text = (text or "").replace("STR, DEX, LUK", "STR/DEX/LUK")
        text = text.replace("공격력과 마력", "공격력/마력")
        for line in re.split(r"\n|, (?=[가-힣A-Z])", text):
            self.add(line, level, target)

    def power(self, main: str, subs: tuple[str, ...], magic: int) -> float:
        def stat(name: str) -> float:
            return (
                math.floor(self.flat[name] * (1 + self.pct[name] / 100))
                + self.fixed[name]
            )

        attack = math.floor(self.att[magic] * (1 + self.att_pct[magic] / 100))
        return (
            (4 * stat(main) + sum(map(stat, subs)))
            / 100
            * attack
            * (1 + self.damage / 100)
            * (1.35 + self.crit / 100)
            * self.final
        )


def weapon_delta(weapon: dict, magic: int) -> int | None:
    """무기 공격력을 활 기준으로 환산했을 때의 증감. 모르는 무기는 None."""
    key = "magic_power" if magic else "attack_power"
    base, add, etc, total = (
        int(weapon[f"item_{name}_option"].get(key) or 0)
        for name in ("base", "add", "etc", "total")
    )
    name, ratio = weapon["item_name"], add / base if base else 0
    if name.startswith("제네시스"):
        near = min(GENESIS_ADD, key=lambda x: abs(x - ratio))
        add = GENESIS_ADD[near] if abs(near - ratio) < 0.03 else round(ratio * 318)
        return 318 + add + 72 + 246 - total
    if name.startswith("데스티니"):
        return 949 - total  # 1차 초월 1추 기준(2차 초월은 1072)
    if "아케인셰이드" in name:
        star, value = int(weapon["starforce"]), 276 + etc
        for _ in range(min(star, 15)):
            value += value // 50 + 1
        value += sum((13, 14, 15, 16, 17, 34, 35)[: max(0, star - 15)])
        return value + round(ratio * 276) - total
    return None


def set_counts(items: list[dict]) -> dict[str, int]:
    """장비 이름으로 센 세트 개수(고정 규칙). API set-effect 의 개수와 대조한다."""
    rules = (
        ("에테르넬 세트", r"^에테르넬"),
        ("아케인셰이드 세트", r"아케인셰이드"),
        ("앱솔랩스 세트", r"앱솔랩스"),
        ("루타비스 세트", r"^(하이네스|이글아이|트릭스터|파프니르)"),
        ("마이스터 세트", r"^마이스터(링| 숄더| 이어링)$"),
        ("칠요 세트", r"^칠요의"),
        (
            "여명의 보스 세트",
            r"^(트와일라이트 마크|에스텔라 이어링|데이브레이크 펜던트|여명의 가디언)",
        ),
        (
            "칠흑의 보스 세트",
            r"루즈 컨트롤|컴플리트 언더컨트롤|마력이 깃든 안대|몽환의 벨트|저주받은|고통의 근원|커맨더 포스|거대한 공포|블랙 하트|미트라의 분노|창세의 뱃지",
        ),
        (
            "보스 장신구 세트",
            r"응축된 힘|아쿠아틱 레터|블랙빈 마크|파풀라투스 마크|지옥의 불꽃|데아 시두스|실버블라썸|이피아의 반지|^가디언 엔젤 링|매커네이터|도미네이터|혼테일의 목걸이|자쿰의 벨트|골든 클로버|로얄 블랙메탈|영원히 피는|크리스탈 웬투스|성배|성서",
        ),
    )
    counts: dict[str, int] = {}
    for name in {
        i["item_name"] for i in items if i["item_equipment_slot"] != "예비 특수 반지"
    }:
        for label, pattern in rules:
            if re.search(pattern, name):
                counts[label] = counts.get(label, 0) + 1
                break
    if any(
        i["item_equipment_slot"] == "무기"
        and i["item_name"].startswith(("제네시스", "데스티니"))
        for i in items
    ):
        counts["에테르넬 세트"] = counts.get("에테르넬 세트", 0) + 1
        for label in ("루타비스 세트", "앱솔랩스 세트", "아케인셰이드 세트"):
            if counts.get(label, 0) >= 3:
                counts[label] += 1
    return counts


def measure(api: Api, person: dict) -> str:
    ocid = api.get("id", character_name=person["character_name"]).get("ocid")
    if not ocid:
        return "ocid 없음"
    paths = (
        "character/stat character/item-equipment character/set-effect character/hyper-stat "
        "character/ability character/hexamatrix-stat character/symbol-equipment "
        "character/pet-equipment user/union-raider user/union-artifact user/union-champion"
    ).split()
    d = {p.split("/")[1]: api.get(p, ocid=ocid) for p in paths}
    skills = api.get("character/skill", ocid=ocid, character_skill_grade=0)
    guild: dict = {}
    if person["character_guildname"]:
        guild_id = api.get(
            "guild/id",
            guild_name=person["character_guildname"],
            world_name=person["world_name"],
        ).get("oguild_id")
        guild = api.get("guild/basic", oguild_id=guild_id) if guild_id else {}

    job, level = person["job"], person["character_level"]
    final = {x["stat_name"]: x["stat_value"] for x in d["stat"]["final_stat"]}
    main = max(STATS, key=lambda s: int(final[f"AP 배분 {s}"]))
    subs = ("DEX", "STR") if job in DOUBLE_SUB_JOBS else SUB[main]
    magic = int(main == "INT")

    t = Total()
    items = d["item-equipment"]["item_equipment"]
    if job == "제로":  # 라피스·라즐리 중 하나만 계산
        items = [i for i in items if i["item_equipment_slot"] != "보조무기"]
    for stat in STATS:
        t.flat[stat] += int(final[f"AP 배분 {stat}"])
    for item in items:
        option = item["item_total_option"]
        for stat in STATS:
            t.flat[stat] += int(option[stat.lower()])
            t.pct[stat] += int(option["all_stat"])
        t.att[0] += int(option["attack_power"])
        t.att[1] += int(option["magic_power"])
        t.damage += int(option["boss_damage"]) + int(option["damage"])
        for key in ("potential_option_", "additional_potential_option_"):
            for n in (1, 2, 3):
                t.add_text(item.get(f"{key}{n}"), level)
        t.add_text(item.get("soul_option"), level)
    t.add_text((d["item-equipment"].get("title") or {}).get("title_description"), level)
    for s in d["set-effect"]["set_effect"]:
        for info in s["set_effect_info"]:
            t.add_text(info["set_option"], level)
    for prefix in ("", "world_share_", "world_link_"):
        for n in (1, 2, 3):
            pet = d["pet-equipment"].get(f"{prefix}pet_{n}_equipment") or {}
            for o in pet.get("item_option", []):
                t.add_text(f"{o['option_type']} +{o['option_value']}", level)

    lines = [
        x["stat_increase"]
        for x in d["hyper-stat"][
            f"hyper_stat_preset_{d['hyper-stat']['use_preset_no']}"
        ]
    ]
    for x in d["ability"]["ability_info"]:
        ap = re.match(
            r"AP를 직접 투자한 (\w+)의 (\d+)% 만큼 (\w+) 증가", x["ability_value"]
        )
        if ap:
            t.fixed[ap[3]] += int(final[f"AP 배분 {ap[1]}"]) * int(ap[2]) // 100
        else:
            lines.append(x["ability_value"])
    raider = d["union-raider"]
    lines += raider["union_raider_stat"] or []
    lines += raider.get("union_state_stat") or raider["union_occupied_stat"] or []
    lines += [x["name"] for x in d["union-artifact"]["union_artifact_effect"] or []]
    lines += [
        x["stat"] for x in d["union-champion"].get("champion_badge_total_info") or []
    ]
    for line in lines:
        t.add_text(line, level, "fixed")
    for symbol in d["symbol-equipment"]["symbol"] or []:
        for stat in STATS:
            t.fixed[stat] += int(symbol[f"symbol_{stat.lower()}"])
    for suffix in ("", "_2", "_3", "_4"):
        for c in d["hexamatrix-stat"].get(f"character_hexa_stat_core{suffix}") or []:
            for name, lv in (
                (c["main_stat_name"], HEXA_MAIN[c["main_stat_level"]]),
                (c["sub_stat_name_1"], c["sub_stat_level_1"]),
                (c["sub_stat_name_2"], c["sub_stat_level_2"]),
            ):
                name = name or ""
                if "크리티컬" in name:
                    t.crit += 0.35 * lv
                elif "보스" in name:
                    t.damage += lv
                elif "주력" in name:
                    t.fixed[main] += 100 * lv
                elif "공격력" in name:
                    t.att[0] += 5 * lv
                elif "마력" in name:
                    t.att[1] += 5 * lv
                elif "데미지" in name:
                    t.damage += 0.75 * lv
    bless = 0
    for s in skills.get("character_skill") or []:
        name, effect = s["skill_name"], s["skill_effect"] or ""
        if name in ("정령의 축복", "여제의 축복"):
            bless = max(bless, int(re.search(r"공격력 (\d+)", effect)[1]))
        elif name in ("파괴의 얄다바오트", "초월 : 결전의 의지"):
            t.final = 1.1
        elif name == "연합의 의지":
            for stat in STATS:
                t.fixed[stat] += 5
            t.att = [a + 5 for a in t.att]
    weapon = next((i for i in items if i["item_equipment_slot"] == "무기"), None)
    delta = weapon_delta(weapon, magic) if weapon else None
    t.att = [a + bless + (delta or 0) for a in t.att]

    actual = int(final["전투력"])
    without_guild = actual / t.power(main, subs, magic)
    for key in ("guild_skill", "guild_noblesse_skill"):
        for s in guild.get(key) or []:
            if s["skill_name"].startswith(
                ("길드의 노하우", "보스 킬링", "길드의 이름", "크게 한방")
            ):
                for line in re.split(r"[\r\n]+", s["skill_effect"]):
                    t.add_text(line, level, "fixed")
    with_guild = actual / t.power(main, subs, magic)

    def label(name: str) -> str:
        return re.sub(r"\(.*\)", "", name).strip()

    mine = set_counts(items)
    api_sets = {
        label(s["set_name"]): s["total_set_count"]
        for s in d["set-effect"]["set_effect"]
    }
    known = "에테르넬 아케인셰이드 앱솔랩스 루타비스 마이스터 칠요 여명의보스 칠흑의보스 보스장신구".split()
    diff = {
        k: (mine.get(k, 0), api_sets.get(k, 0))
        for k in set(mine) | set(api_sets)
        if k.replace(" ", "").removesuffix("세트") in known
        and mine.get(k, 0) != api_sets.get(k, 0)
    }
    state = (
        "정상"
        if 0.95 <= with_guild <= 1.3
        else "길드 미반영"
        if 0.95 <= without_guild <= 1.3
        else "확인 필요"
    )
    return (
        f"{state} | 길드O {with_guild:.3f} 길드X {without_guild:.3f} | 주 {main} 부 {'+'.join(subs)} "
        f"| 무기 {weapon['item_name'] if weapon else '-'}{'' if delta is not None else '(환산표 없음)'} "
        f"| 세트 {'일치' if not diff else f'불일치(계산,API) {diff}'} | 전투력 {actual:,}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-calls", type=int, default=200)
    parser.add_argument("--jobs", default="", help="쉼표 구분. 비우면 미조사 직업 전체")
    parser.add_argument("--date", default="2026-12-26", help="랭킹 기준일")
    parser.add_argument("--pages", default="60,400,1500,2500,4000")
    parser.add_argument(
        "--cache", type=Path, default=Path(tempfile.gettempdir()) / "combat-power"
    )
    args = parser.parse_args()
    api = Api(args.cache, args.max_calls)
    wanted = {j for j in args.jobs.split(",") if j}
    people: dict[str, dict] = {}
    try:
        for page in map(int, args.pages.split(",")):
            ranking = api.get("ranking/overall", date=args.date, page=page)
            for p in ranking.get("ranking") or []:
                job = p["sub_class_name"] or p["class_name"]
                if (job in wanted if wanted else job not in DONE_JOBS) and p[
                    "character_guildname"
                ]:
                    people.setdefault(job, p | {"job": job})
        print(f"대상 {len(people)}개 직업")
        for job, person in sorted(people.items()):
            try:
                print(f"{job} Lv.{person['character_level']}: {measure(api, person)}")
            except (KeyError, TypeError, AttributeError) as exc:
                print(f"{job}: 응답 해석 실패 {exc!r}")
    except BudgetExceeded:
        print("호출 상한 도달 — 다시 실행하면 이어서 진행합니다.")
    print(f"이번 실행 호출 {api.calls}회")


if __name__ == "__main__":
    main()
