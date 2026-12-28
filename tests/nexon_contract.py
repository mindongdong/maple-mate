"""넥슨 응답이 코드가 읽는 모양 그대로인지 보는 계약 (#165).

`ENDPOINTS`는 봇이 부르는 엔드포인트 전부와 코드가 읽는 필드의 목록이다. `run`이 봇의
`NexonClient`로 한 번씩 실제로 부르고 엔드포인트마다 통과·깨짐·확인 못 함을 정한다.

레포가 공개라 결과도 공개된다. 결과에는 이 파일에 적힌 이름과 문구, `OPENAPI`와 숫자 5개 모양의
코드, HTTP 상태 숫자만 담는다. 받은 값, 오류 문구, 주소, 캐릭터 이름, ocid는 담지 않는다.
"""

from __future__ import annotations

import asyncio
import io
import re
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import httpx
from PIL import Image

from maple_mate.character.motion import ACTION, pose_url
from maple_mate.nexon.client import KST, NexonClient
from maple_mate.nexon.errors import NexonAPIError
from maple_mate.registration.realm import CHALLENGERS_PREFIX

PREFIX = "maplestory/v1/"
HISTORY_DAYS = 14

PASSED, BROKEN, UNSEEN = "통과", "깨짐", "확인 못 함"
CONTRACT, KEY = "계약", "키"

# ── 형식 ────────────────────────────────────────────────────────────────────


def text(value: object) -> bool:
    return isinstance(value, str)


def integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def number(value: object) -> bool:
    """정수나 정수로 읽히는 문자열. 코드가 int() 로 읽는다."""
    return integer(value) or _readable(int, value)


def rate(value: object) -> bool:
    return isinstance(value, float) or integer(value) or _readable(float, value)


def moment(value: object) -> bool:
    return _readable(datetime.fromisoformat, value)


def url(value: object) -> bool:
    return isinstance(value, str) and value.startswith("https://")


def _readable(read: Callable[[str], object], value: object) -> bool:
    try:
        return isinstance(value, str) and read(value) is not None
    except ValueError:
        return False


FLAG = {"true", "false"}

# ── 필드 ────────────────────────────────────────────────────────────────────
# 이름 끝의 `?`는 비어도 되는 필드다. 비어도 이름은 있어야 한다. [모양]은 목록, {…}는 아는 값이다.

_ABILITY = [{"ability_value": text}]
_HEXA_STAT = [
    {
        "main_stat_name?": text,
        "main_stat_level": number,
        "sub_stat_name_1?": text,
        "sub_stat_level_1": number,
        "sub_stat_name_2?": text,
        "sub_stat_level_2": number,
    }
]
_TITLE = {"title_name?": text, "title_description?": text}
_PET = {"item_option": [{"option_type": text, "option_value": text}]}
_GUILD_SKILL = [{"skill_effect": text}]


def _numbers(names: str) -> dict:
    return dict.fromkeys(names.split(), number)


_ITEM = {
    "item_equipment_slot": text,
    "item_name": text,
    "item_icon": url,
    "starforce": number,
    "special_ring_level": number,
    "scroll_upgrade": number,
    "scroll_upgradeable_count": number,
    "starforce_scroll_flag": text,
    "golden_hammer_flag": text,
    "soul_option?": text,
    **{
        f"{kind}_option_{part}?": text
        for kind in ("potential", "additional_potential")
        for part in ("grade", "1", "2", "3")
    },
    "item_total_option": {
        **_numbers("str dex int luk max_hp all_stat attack_power magic_power"),
        **_numbers("boss_damage damage"),
        "max_hp_rate?": number,
    },
    "item_base_option": {
        "base_equipment_level": integer,
        **_numbers("attack_power magic_power"),
    },
    "item_add_option": {
        **_numbers("str dex int luk all_stat max_hp max_mp attack_power magic_power"),
        **_numbers("boss_damage damage armor"),
    },
    "item_etc_option": _numbers("str dex int luk attack_power magic_power"),
}
_POTENTIAL = [{"grade": text, "value": text}]
_RESET = {
    "item_upgrade_result": {"성공", "실패"},
    "item_level": number,
    "item_equipment_part": text,
    "target_item": text,
    "character_name": text,
    "date_create": moment,
    "potential_option_grade?": text,
    "additional_potential_option_grade?": text,
    "before_potential_option?": _POTENTIAL,
    "after_potential_option?": _POTENTIAL,
    "before_additional_potential_option?": _POTENTIAL,
    "after_additional_potential_option?": _POTENTIAL,
}
_TODO = [
    {
        "content_name": text,
        "type": {"contents", "quest"},
        "registration_flag": FLAG,
        "now_count": number,
        "max_count": number,
        "quest_state?": {"0", "1", "2"},
    }
]
_NOTICE = {"notice_id": integer, "title": text, "url": url, "date": moment}


# ── 필드 하나로 볼 수 없는 것 ────────────────────────────────────────────────


def _stat_names(data: dict) -> Iterator[str]:
    stats = {s["stat_name"]: s["stat_value"] for s in data["final_stat"]}
    for need in ("전투력", *(f"AP 배분 {s}" for s in ("STR", "DEX", "INT", "LUK"))):
        if need not in stats:
            yield f"final_stat: `{need}` 없음"
        elif not number(stats[need]):
            yield f"final_stat: `{need}`의 형식이 다름"


def _weapon(data: dict) -> Iterator[str]:
    if not any(i["item_equipment_slot"] == "무기" for i in data["item_equipment"]):
        yield "item_equipment: `무기` 없음"


def _occupied(data: dict) -> Iterator[str]:
    """점령 효과는 둘 중 하나로 온다. 코드도 앞의 것이 비면 뒤의 것을 읽는다."""
    names = "union_state_stat", "union_occupied_stat"
    found = [data[name] for name in names if isinstance(data.get(name), list)]
    if not found:
        yield f"{'·'.join(names)}: 필드 없음"
    elif not all(text(line) for lines in found for line in lines):
        yield f"{'·'.join(names)}: 형식이 다름"


def _characters(data: dict) -> Iterator[str]:
    if not any(account["character_list"] for account in data["account_list"]):
        yield "account_list[].character_list: 비었음"


# ── 목록 ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Endpoint:
    name: str  # `maplestory/v1/` 뒤의 경로. 이미지 2종은 우리말 이름
    used: str  # 쓰는 곳
    fields: dict
    more: Callable[[dict], Iterator[str]] | None = None


MOTION, ICON = "캐릭터 그림", "장비 아이콘"

ENDPOINTS = (
    Endpoint(
        "character/list",
        "캐릭터 가져오기, 자동 갱신",
        {
            "account_list": [
                {
                    "character_list": [
                        {
                            "ocid": text,
                            "character_name": text,
                            "world_name": text,
                            "character_class": text,
                            "character_level": number,
                        }
                    ]
                }
            ]
        },
        _characters,
    ),
    Endpoint("id", "닉네임으로 등록·조회, ocid 다시 찾기", {"ocid": text}),
    Endpoint(
        "character/basic",
        "레벨, 소식, 경험치 기록, 캐릭터 그림, 전투력",
        {
            "character_name": text,
            "world_name": text,
            "character_class": text,
            "character_level": number,
            "character_exp_rate": rate,
            "character_image": url,
            "character_guild_name?": text,
            "access_flag": FLAG,
            "date?": moment,
        },
    ),
    Endpoint(
        "character/stat",
        "전투력",
        {"final_stat": [{"stat_name": text, "stat_value": text}]},
        _stat_names,
    ),
    Endpoint(
        "character/ability",
        "전투력, 스펙",
        {
            "preset_no": number,
            "ability_grade?": text,
            "ability_info": _ABILITY,
            **{f"ability_preset_{n}?": {"ability_info": _ABILITY} for n in (1, 2, 3)},
        },
    ),
    Endpoint(
        "character/symbol-equipment",
        "전투력, 스펙",
        {
            "symbol": [
                {
                    "symbol_name": text,
                    **_numbers("symbol_str symbol_dex symbol_int symbol_luk symbol_hp"),
                }
            ]
        },
    ),
    Endpoint(
        "character/hexamatrix",
        "스펙",
        {
            "character_hexa_core_equipment": [
                {
                    "hexa_core_name": text,
                    "hexa_core_level": number,
                    "hexa_core_type": text,
                }
            ]
        },
    ),
    Endpoint(
        "character/hexamatrix-stat",
        "전투력, 스펙",
        {
            f"character_hexa_stat_core{suffix}": _HEXA_STAT
            for suffix in ("", "_2", "_3", "_4")
        },
    ),
    Endpoint(
        "character/item-equipment",
        "전투력, 아이템 비교, 강화 비용의 장비 레벨",
        {
            "date?": moment,
            "preset_no": number,
            "item_equipment": [_ITEM],
            **{f"item_equipment_preset_{n}": [_ITEM] for n in (1, 2, 3)},
            "title?": _TITLE,
            **{f"title_preset{n}?": _TITLE for n in (1, 2, 3)},
        },
        _weapon,
    ),
    Endpoint(
        "character/hyper-stat",
        "전투력",
        {
            "use_preset_no": number,
            **{f"hyper_stat_preset_{n}": [{"stat_increase?": text}] for n in (1, 2, 3)},
        },
    ),
    Endpoint(
        "character/set-effect",
        "전투력",
        {
            "set_effect": [
                {
                    "set_name": text,
                    "total_set_count": number,
                    "set_effect_info": [{"set_option": text}],
                }
            ]
        },
    ),
    Endpoint(
        "character/pet-equipment",
        "전투력",
        {
            f"{owner}pet_{n}_equipment?": _PET
            for owner in ("", "world_share_", "world_link_")
            for n in (1, 2, 3)
        },
    ),
    Endpoint(
        "character/skill",
        "전투력",
        {"character_skill": [{"skill_name": text, "skill_effect?": text}]},
    ),
    Endpoint(
        "user/union",
        "유니온 화면",
        {
            "union_level": number,
            "union_grade": text,
            "union_artifact_level": number,
            "date?": moment,
        },
    ),
    Endpoint(
        "user/union-raider",
        "전투력",
        {
            "use_preset_no": number,
            "union_raider_stat": [text],
            "union_state_stat_preset": [
                {"preset_no": number, "union_state_stat?": [text]}
            ],
        },
        _occupied,
    ),
    Endpoint(
        "user/union-artifact", "전투력", {"union_artifact_effect": [{"name": text}]}
    ),
    Endpoint(
        "user/union-champion",
        "전투력, 유니온 화면",
        {
            "champion_badge_total_info": [{"stat": text}],
            "union_champion": [{"champion_grade": text}],
        },
    ),
    Endpoint("guild/id", "전투력", {"oguild_id": text}),
    Endpoint(
        "guild/basic",
        "전투력",
        {"guild_skill": _GUILD_SKILL, "guild_noblesse_skill": _GUILD_SKILL},
    ),
    Endpoint(
        "history/starforce",
        "강화 운, 강화·파괴 소식, 키 확인",
        {
            "next_cursor?": text,
            "starforce_history?": [
                {
                    "item_upgrade_result": {"성공", "실패(유지)", "실패(하락)", "파괴"},
                    "before_starforce_count": number,
                    "after_starforce_count": number,
                    "superior_item_flag?": text,
                    "upgrade_item?": text,
                    "target_item": text,
                    "character_name": text,
                    "world_name": text,
                    "date_create": moment,
                    "starforce_event_list?": [
                        {
                            "starforce_event_range?": text,
                            "destroy_decrease_rate?": text,
                            "cost_discount_rate?": text,
                        }
                    ],
                }
            ],
        },
    ),
    Endpoint(
        "history/cube",
        "등업, 레전드리 소식",
        {"next_cursor?": text, "cube_history?": [{"cube_type": text, **_RESET}]},
    ),
    Endpoint(
        "history/potential",
        "등업, 레전드리 소식",
        {
            "next_cursor?": text,
            "potential_history?": [{"potential_type": text, **_RESET}],
        },
    ),
    Endpoint(
        "scheduler/character-state",
        "스케줄러, 정시 알림",
        {
            "character_name": text,
            "world_name": text,
            "character_level": number,
            "weekly_boss_clear_count": number,
            "weekly_boss_clear_limit_count": number,
            "daily_contents": _TODO,
            "weekly_contents": _TODO,
            "boss_contents": [
                {
                    "content_name": text,
                    "difficulty": text,
                    "cycle": {"bossDaily", "bossWeekly", "bossMonthly"},
                    "list_order_no": number,
                    "registration_flag": FLAG,
                    "complete_flag": FLAG,
                }
            ],
        },
    ),
    Endpoint("notice", "공지 알림", {"notice": [_NOTICE]}),
    Endpoint("notice-update", "공지 알림", {"update_notice": [_NOTICE]}),
    Endpoint(
        "notice-event",
        "썬데이 알림",
        {
            "event_notice": [
                {
                    "notice_id": integer,
                    "title": text,
                    "url": url,
                    "thumbnail_url?": text,
                    "date_event_start": moment,
                    "date_event_end": moment,
                }
            ]
        },
    ),
    Endpoint("notice-event/detail", "썬데이 배너", {"contents": text}),
    Endpoint(MOTION, "모든 카드", {}),
    Endpoint(ICON, "아이템 비교", {}),
)
BY_NAME = {e.name: e for e in ENDPOINTS}

# ── 응답 하나 ───────────────────────────────────────────────────────────────

EMPTY_LIST = "빈 목록"  # 깨진 것은 아니다. 안의 필드를 보지 못했다는 뜻이다


def check(shape: object, value: object, path: str = "") -> Iterator[tuple[str, str]]:
    """모양과 다른 곳을 (필드, 문구)로 돌려준다. 받은 값은 담지 않는다."""
    if value is None or value == "":
        yield path, "비었음"
    elif isinstance(shape, dict):
        if not isinstance(value, dict):
            yield path or "응답", "형식이 다름"
            return
        for key, inner in shape.items():
            name = key.removesuffix("?")
            where = f"{path}.{name}" if path else name
            if name not in value:
                yield where, "필드 없음"
            elif name == key or value[name] not in (None, "", []):
                yield from check(inner, value[name], where)
    elif isinstance(shape, list):
        if not isinstance(value, list):
            yield path, "형식이 다름"
        elif not value:
            yield path, EMPTY_LIST
        for item in value if isinstance(value, list) else ():
            yield from check(shape[0], item, f"{path}[]")
    elif isinstance(shape, set):
        if not isinstance(value, str):
            yield path, "형식이 다름"
        elif value not in shape:
            yield path, "모르는 값"
    elif not shape(value):
        yield path, "형식이 다름"


def check_response(endpoint: Endpoint, data: object) -> tuple[list[str], list[str]]:
    """(다른 곳, 비어서 안을 못 본 목록)."""
    found = list(dict.fromkeys(check(endpoint.fields, data)))
    problems = [f"{path}: {what}" for path, what in found if what != EMPTY_LIST]
    if not problems and endpoint.more:
        problems = list(endpoint.more(data))
    return problems, [path for path, what in found if what == EMPTY_LIST]


# ── 오류 하나 ───────────────────────────────────────────────────────────────

Verdict = tuple[str, str | None, list[str]]  # (판정, 종류, 자세한 것)

_UNSEEN_CODES = {
    "OPENAPI00001": "넥슨 오류",
    "OPENAPI00007": "호출 한도",
    "OPENAPI00009": "데이터 준비 중",
    "OPENAPI00010": "점검 중",
    "OPENAPI00011": "점검 중",
}
_KEY_CODES = ("OPENAPI00002", "OPENAPI00005")


def judge_error(exc: NexonAPIError, name: str) -> Verdict:
    code = str(exc.code or "").strip().upper()
    status = exc.http_status
    if name in (MOTION, ICON):
        cause = exc.__cause__
        if isinstance(cause, httpx.HTTPStatusError):
            status = cause.response.status_code
        elif status == 200:
            return BROKEN, CONTRACT, ["열 수 없는 이미지"]
    if code in _UNSEEN_CODES:
        return UNSEEN, None, [f"{_UNSEEN_CODES[code]} ({code})"]
    if name == "scheduler/character-state" and code == "OPENAPI00003":
        return UNSEEN, None, [f"접속 기록이 없는 캐릭터 ({code})"]
    if name == "character/list" and code in _KEY_CODES:
        return BROKEN, KEY, [f"키를 받지 않음 ({code})"]
    if re.fullmatch(r"OPENAPI[0-9]{5}", code) and (status is None or status < 500):
        return BROKEN, CONTRACT, [f"오류 응답 ({code})"]
    if status is None:
        return UNSEEN, None, ["넥슨에 닿지 않음"]
    if status == 429:
        return UNSEEN, None, ["호출 한도 (HTTP 429)"]
    if status >= 500:
        return UNSEEN, None, [f"넥슨 오류 (HTTP {status})"]
    return BROKEN, CONTRACT, [f"오류 응답 (HTTP {status})"]


# ── 전부 부르기 ─────────────────────────────────────────────────────────────


class Recorder(NexonClient):
    """봇의 클라이언트 그대로 부르고 원본 응답만 옆에 담는다."""

    def __init__(self, key: str, **options):
        super().__init__(key, max_retry=1, **options)
        self.seen: dict[str, list[object]] = {}
        self.asked: str | None = None  # 마지막으로 부른 경로
        self.answered = True

    async def _await_throttle(self, api_key: str | None) -> None:
        # 앱 키와 개인 키가 같은 값이라 간격도 하나로 센다
        await super()._await_throttle(None)

    async def _send(self, path: str, api_key: str | None, params: dict) -> dict:
        self.asked = name = path.removeprefix(PREFIX)
        self.answered = False
        data = await super()._send(path, api_key, params)
        self.answered = True
        self.seen.setdefault(name, []).append(data)
        return data


class _Calls:
    def __init__(self, client: Recorder):
        self.client = client
        self.verdicts: dict[str, Verdict] = {}

    async def call(self, names: tuple[str, ...], make: Callable[[], Awaitable]):
        """메서드 하나를 부르고 그 메서드가 쓰는 엔드포인트마다 판정한다. 못 읽었으면 None."""
        client = self.client
        client.asked, client.answered = None, True
        value = failure = None
        try:
            value = await make()
        except NexonAPIError as exc:
            failure = judge_error(exc, client.asked or names[-1])
        except Exception as exc:  # 메시지에 받은 값이 있을 수 있어 종류만 남긴다
            if not client.answered and isinstance(exc, ValueError):
                failure = UNSEEN, None, ["넥슨 오류 (JSON이 아님)"]
            else:
                failure = BROKEN, CONTRACT, [f"읽는 중 오류 ({type(exc).__name__})"]
        failed_at = client.asked or names[-1]
        for name in names:
            problems, empty = [], []
            for data in client.seen.get(name, []):
                more, blank = check_response(BY_NAME[name], data)
                problems += more
                empty += blank
            if problems:
                self.verdicts[name] = BROKEN, CONTRACT, list(dict.fromkeys(problems))
            elif failure and name == failed_at:
                self.verdicts[name] = failure
            elif name not in client.seen and name not in (MOTION, ICON):
                self.skip("앞 호출이 되지 않음", name)
            else:
                notes = [f"{path}: {EMPTY_LIST}" for path in dict.fromkeys(empty)]
                self.verdicts[name] = PASSED, None, notes
        return value

    def skip(self, why: str, *names: str) -> None:
        for name in names:
            self.verdicts[name] = UNSEEN, None, [why]

    def passed(self, name: str) -> bool:
        return self.verdicts[name][0] == PASSED

    def broke(self, name: str, what: str) -> None:
        self.verdicts[name] = BROKEN, CONTRACT, [what]


def _pick(characters: list[dict] | None) -> tuple[str, str] | None:
    """본서버의 레벨이 가장 높은 캐릭터의 (ocid, 이름). 본서버에 없으면 챌린저스에서 고른다."""
    try:
        best = max(
            characters or [],
            key=lambda c: (
                not c["world_name"].startswith(CHALLENGERS_PREFIX),
                int(c["character_level"]),
            ),
        )
        ocid, name = best["ocid"], best["character_name"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return None  # 목록이 비었거나 깨졌다. character/list 의 판정에 남는다
    return (ocid, name) if text(ocid) and text(name) and ocid and name else None


async def _recent(method: Callable, key: str, today: date) -> list[dict]:
    """기록이 있는 가장 가까운 날의 기록. 없으면 빈 목록."""
    for back in range(HISTORY_DAYS):
        if rows := await method(key, (today - timedelta(days=back)).isoformat()):
            return rows
    return []


async def call_all(client: Recorder, key: str) -> dict[str, Verdict]:
    calls = _Calls(client)
    today = datetime.now(KST).date()
    # 전날 기록은 아직 준비되지 않았을 수 있다
    ready = (today - timedelta(days=2)).isoformat()

    characters = await calls.call(
        ("character/list",), lambda: client.character_list(key)
    )
    if calls.verdicts["character/list"][1] == KEY:
        rest = [e.name for e in ENDPOINTS if e.name != "character/list"]
        calls.skip("키가 맞지 않아 부르지 않음", *rest)
        return calls.verdicts

    character = _pick(characters)
    if character:
        await _call_character(calls, client, key, *character, ready)
    for name, method in (
        ("history/starforce", client.starforce_history),
        ("history/cube", client.cube_history),
        ("history/potential", client.potential_history),
    ):
        rows = await calls.call(
            (name,), lambda method=method: _recent(method, key, today)
        )
        if calls.passed(name) and not rows:
            calls.skip(f"최근 {HISTORY_DAYS}일에 기록이 없음", name)

    await calls.call(("notice",), client.notice)
    await calls.call(("notice-update",), client.notice_update)
    events = await calls.call(("notice-event",), client.notice_event)
    if calls.passed("notice-event") and events:
        await calls.call(
            ("notice-event/detail",),
            lambda: client.notice_event_detail(events[0]["notice_id"]),
        )
    for endpoint in ENDPOINTS:
        if endpoint.name not in calls.verdicts:
            calls.skip("앞 응답에 볼 것이 없음", endpoint.name)
    return calls.verdicts


async def _call_character(
    calls: _Calls, client: Recorder, key: str, ocid: str, nickname: str, ready: str
) -> None:
    found = await calls.call(("id",), lambda: client.get_ocid(nickname))
    if calls.passed("id") and found != ocid:
        calls.broke("id", "ocid: character/list 의 값과 다름")

    basic = await calls.call(("character/basic",), lambda: client.character_basic(ocid))

    async def stat():
        await client.character_stat(ocid)
        await client.character_stat(ocid, ready)

    await calls.call(("character/stat",), stat)
    for name, method in (
        ("character/ability", client.character_ability),
        ("character/symbol-equipment", client.character_symbol_equipment),
        ("character/hexamatrix", client.character_hexamatrix),
        ("character/hexamatrix-stat", client.character_hexamatrix_stat),
        ("character/hyper-stat", client.character_hyper_stat),
        ("character/set-effect", client.character_set_effect),
        ("character/pet-equipment", client.character_pet_equipment),
        ("character/skill", client.character_beginner_skill),
        ("user/union-raider", client.union_raider),
        ("user/union-artifact", client.union_artifact),
        ("user/union-champion", client.union_champion),
    ):
        await calls.call((name,), lambda method=method: method(ocid))
    # 날짜 없이 부르면 비어 오는 캐릭터가 있어 봇도 날짜를 붙인다(docs/api/union.md)
    await calls.call(("user/union",), lambda: client.union(ocid, ready))
    await calls.call(
        ("scheduler/character-state",),
        lambda: client.scheduler_character_state(key, ocid),
    )
    equipment = await calls.call(
        ("character/item-equipment",), lambda: client.character_item_equipment(ocid)
    )

    if calls.passed("character/item-equipment"):
        icon = equipment["item_equipment"][0]["item_icon"]
        await calls.call((ICON,), lambda: client.fetch_image(icon))
    if not calls.passed("character/basic"):
        return
    guild, world = basic["character_guild_name"], basic["world_name"]
    if guild:
        await calls.call(
            ("guild/id", "guild/basic"), lambda: client.guild(guild, world)
        )
    else:
        calls.skip("길드가 없는 캐릭터", "guild/id", "guild/basic")
    walking = pose_url(basic["character_image"], f"{ACTION}.0", "E01")
    image = await calls.call((MOTION,), lambda: client.fetch_image(walking))
    if image and Image.open(io.BytesIO(image)).size != (300, 300):
        calls.broke(MOTION, "300×300 이 아님")


async def run(key: str, *, wait: float, **options) -> list[dict]:
    """전부 부른 결과. 깨진 것이 있으면 `wait`초 뒤 처음부터 한 번 더 부르고 둘째 것만 쓴다.

    점검이 시작되거나 끝나는 순간의 반쪽 응답을 거른다.
    """
    for last in (False, True):
        async with Recorder(key, **options) as client:
            verdicts = await call_all(client, key)
        if last or all(status != BROKEN for status, _, _ in verdicts.values()):
            break
        await asyncio.sleep(wait)
    return [
        {
            "name": e.name,
            "used": e.used,
            "status": verdicts[e.name][0],
            "kind": verdicts[e.name][1],
            "detail": verdicts[e.name][2],
        }
        for e in ENDPOINTS
    ]
