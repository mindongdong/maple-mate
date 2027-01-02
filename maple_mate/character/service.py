"""전투력 조회 + 변환 (전달-무관). 넥슨 호출은 date 무지정(최신 ready). 장비 파싱은 item.py 로 분리."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, timedelta

from ..bot import texts
from ..nexon.client import NexonClient
from ..nexon.errors import ErrorClass, NexonAPIError
from ..nexon.recent import Recent
from ..registration.realm import is_challengers
from .combat_power import EstimateError, PowerMaterials, Rate, estimate_best_power

log = logging.getLogger(__name__)

# 계산 재료 조회 제한(초) — 넘으면 재시도를 기다리지 않고 7일 최고값으로 대체한다.
POWER_MATERIALS_TIMEOUT = 20.0


@dataclass(frozen=True)
class BestPower:
    """표시용 전투력(ADR-0032)."""

    value: int | None
    estimated: bool  # True=최고 프리셋 계산값, False=7일 최고값(대체)
    issue: str | None = None  # 대체 사유 중 운영자가 봐야 할 것(없으면 None)
    preset: int | None = None  # 계산값이 나온 장비 프리셋. 계산하지 못했으면 None
    complete: bool = False  # 재료를 모두 받았는지. 계산을 포기했어도 참이다
    rate: Rate | None = None  # 계산값이 나온 조합의 교환비(ADR-0037)


@dataclass(frozen=True)
class PowerInfo:
    """비교 카드에 필요한 것만(ADR-0033)."""

    date: str | None
    image_url: str | None
    best_power: BestPower | None = None


def _to_int(value: object) -> int:
    try:
        return int(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return 0


def extract_combat_power(stat: dict) -> str | None:
    """character/stat 의 final_stat 에서 stat_name=='전투력' 의 stat_value(문자열) 추출.

    Spike 0(handoff §3.3): stat_value 는 문자열. 없으면 None.
    """
    for entry in stat.get("final_stat") or []:
        if entry.get("stat_name") == "전투력":
            return entry.get("stat_value")
    return None


def format_eok(value: str | int | None) -> str:
    """전투력 등 큰 수를 '억/만' 한글 표기로(표시 전용 순수함수). None→'—', 비수치→원문."""
    if value is None:
        return "—"
    try:
        n = int(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return str(value)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n)
    eok, rest = divmod(n, 10**8)
    man = rest // 10**4
    parts: list[str] = []
    if eok:
        parts.append(f"{eok}억")
    if man:
        parts.append(f"{man}만")
    if not parts:
        parts.append(str(n))
    return sign + " ".join(parts)


def _shown_gap(ahead: int, behind: int) -> int:
    """카드에 적힌 두 수를 뺀 값과 같게 만 단위에서 뺀다."""
    return (ahead // 10**4 - behind // 10**4) * 10**4 or ahead - behind


def format_power_lead(ahead: int, behind: int) -> str:
    """두 사람 사이에 크게 적는 차이. `+7160만`, 같으면 `동률`."""
    if ahead == behind:
        return texts.COMPARE_TIED
    return f"+{format_eok(_shown_gap(ahead, behind))}"


def format_power_behind(ahead: int, behind: int) -> str:
    """단상에 적는 1위와의 차이. 1억부터는 `−1.1억` 으로 짧게, 그 밑은 `−7160만`."""
    if ahead == behind:
        return texts.COMPARE_TIED
    gap = _shown_gap(ahead, behind)
    if gap < 10**8:
        return f"−{format_eok(gap)}"
    return f"−{gap / 10**8:.1f}".removesuffix(".0") + "억"


# ── 주간(7일) 최고 전투력 (date 별 character/stat + 인메모리 캐시) ────────────────
#
# 최고 프리셋을 계산할 수 없을 때의 대체값(ADR-0032). 지난 7일치 스냅샷의 최댓값을 취하면 그 주에
# 메인(보스) 프리셋을 한 번이라도 켰던 날의 높은 전투력을 잡아낸다. 과거 일자 스냅샷은 불변이라
# (ocid,date) 키로 영구 캐시한다.

CombatPowerCache = dict[tuple[str, str], int]
WEEKLY_DAYS = 7

# 값이 없던 날과 실패한 날은 이 동안(초) 다시 묻지 않는다. 버튼을 누를 때마다 같은 날을 되묻지 않게.
_NOTHING_FOR, _FAILED_FOR = 1800.0, 30.0
_nothing: Recent[bool] = Recent()  # (ocid, date)


async def fetch_combat_power_on(
    nexon: NexonClient,
    ocid: str,
    date_iso: str,
    *,
    cache: CombatPowerCache | None = None,
) -> int | None:
    """특정 일자(KST `YYYY-MM-DD`)의 전투력 정수. 미준비(00009)·전투력 없음 → None.

    (ocid, date) 인메모리 캐시: 과거 일자 스냅샷은 불변이라 무효화 없이 영구 보관한다.
    성공한 정수값만 저장한다. 미준비·값 없음·실패는 잠깐만 기억해 그동안 묻지 않고 None 이다. DATA_NOT_READY 외
    넥슨 에러는 처음 한 번 호출자로 전파한다(상위에서 best-effort 처리).
    """
    key = (ocid, date_iso)
    if cache is None:
        return await _ask_combat_power_on(nexon, ocid, date_iso)
    if key in cache:
        return cache[key]
    if _nothing.get(key):
        return None
    try:
        power = await _ask_combat_power_on(nexon, ocid, date_iso)
    except NexonAPIError:
        _nothing.put(key, True, _FAILED_FOR)
        raise
    if power is None:
        _nothing.put(key, True, _NOTHING_FOR)
    else:
        cache[key] = power
    return power


async def _ask_combat_power_on(
    nexon: NexonClient, ocid: str, date_iso: str
) -> int | None:
    try:
        stat = await nexon.character_stat(ocid, date=date_iso)
    except NexonAPIError as exc:
        if exc.error_class is ErrorClass.DATA_NOT_READY:
            return None
        raise
    raw = extract_combat_power(stat)
    try:
        return int(str(raw).replace(",", ""))
    except ValueError:
        return None


async def fetch_weekly_max_power(
    nexon: NexonClient,
    ocid: str,
    today: date,
    *,
    cache: CombatPowerCache | None = None,
    latest: int | None = None,
    days: int = WEEKLY_DAYS,
) -> int | None:
    """지난 `days`일(D-1~D-`days`, KST) 중 최고 전투력 정수. 후보 없으면 None.

    각 일자는 fetch_combat_power_on(캐시 적용)으로 조회하고 미준비 일자는 건너뛴다. `latest`
    (무지정 최신 호출에서 이미 받은 전투력)를 후보에 포함해 ① 최신값보다 낮게 표기되지 않도록,
    ② 7일치가 모두 실패해도 그레이스풀 폴백되도록 한다. 개별 일자의 하드 에러는 무시(로그만).
    """
    candidates: list[int] = [latest] if latest is not None else []
    for d in range(1, days + 1):
        date_iso = (today - timedelta(days=d)).isoformat()
        try:
            power = await fetch_combat_power_on(nexon, ocid, date_iso, cache=cache)
        except NexonAPIError as exc:
            log.debug("주간 전투력 %s %s 조회 실패(무시): %s", ocid, date_iso, exc)
            continue
        if power is not None:
            candidates.append(power)
    return max(candidates) if candidates else None


async def _fetch_power_materials(
    nexon: NexonClient, ocid: str, basic: dict
) -> PowerMaterials:
    """계산 재료 조회 — 이미 부른 항목은 클라이언트 단기 캐시로 재사용된다. 하나라도 실패하면 나머지는 그만둔다."""

    async def guild() -> dict:
        name = basic.get("character_guild_name")
        return await nexon.guild(name, basic["world_name"]) if name else {}

    calls = (
        nexon.character_stat(ocid),
        nexon.character_item_equipment(ocid),
        nexon.character_set_effect(ocid),
        nexon.character_hyper_stat(ocid),
        nexon.character_ability(ocid),
        nexon.character_hexamatrix_stat(ocid),
        nexon.character_symbol_equipment(ocid),
        nexon.character_pet_equipment(ocid),
        nexon.character_beginner_skill(ocid),
        nexon.union_raider(ocid),
        nexon.union_artifact(ocid),
        nexon.union_champion(ocid),
        guild(),
    )
    asking = [asyncio.create_task(call) for call in calls]
    try:
        responses = await asyncio.gather(*asking)
    finally:  # 끝난 것에는 아무 일도 없다
        for task in asking:
            task.cancel()
    return PowerMaterials(
        basic["character_class"], basic["character_level"], *responses
    )


async def fetch_best_power(
    nexon: NexonClient, ocid: str, today: date, *, cache: CombatPowerCache | None = None
) -> BestPower:
    """최고 프리셋 전투력. 계산할 수 없으면 7일 최고값으로 대체한다(ADR-0032)."""
    basic = await nexon.character_basic(ocid)
    issue: str | None = None
    partial = complete = False  # 재료를 일부만, 모두 받음
    # 챌린저스 월드는 API 에 수치가 없는 시즌 버프가 있어 계산하지 않는다.
    if not is_challengers(basic.get("world_name")):
        try:
            async with asyncio.timeout(POWER_MATERIALS_TIMEOUT):
                materials = await _fetch_power_materials(nexon, ocid, basic)
            complete = True
            best = await asyncio.to_thread(estimate_best_power, materials)
            return BestPower(
                best.power,
                estimated=True,
                preset=best.preset,
                complete=True,
                rate=best.rate,
            )
        except (EstimateError, NexonAPIError, TimeoutError) as exc:
            log.info("최고 프리셋 전투력 계산 불가(%s): %r", ocid, exc)
            partial = not complete
            # 7일 이상 미접속이면 스탯만 옛 기록이라 점검에 걸리는 게 정상 — 운영 기록 제외.
            if basic.get("access_flag") != "false":
                issue = str(exc) or "계산 재료 조회 시간 초과"
    raw = extract_combat_power(await nexon.character_stat(ocid))
    if partial:  # 이미 받은 스탯은 위에서 쓰고, 나머지가 다음 조회와 섞이지 않게 비운다
        nexon.forget(ocid)
    value = await fetch_weekly_max_power(
        nexon, ocid, today, cache=cache, latest=_to_int(raw) if raw else None
    )
    return BestPower(value, estimated=False, issue=issue, complete=complete)


async def fetch_power_info(nexon: NexonClient, ocid: str) -> PowerInfo:
    """비교 카드용 — 날짜·외형만(전투력은 fetch_best_power 가 채운다).

    basic 은 다른 화면이 미리 받아 둔 옛 응답일 수 있다. 어차피 쓸 stat 을 먼저 불러 응답 묶음을
    새로 시작하면, basic 도 전투력 재료와 같은 때의 값이 된다(ADR-0032).
    """
    await nexon.character_stat(ocid)
    basic = await nexon.character_basic(ocid)
    return PowerInfo(date=basic.get("date"), image_url=basic.get("character_image"))
