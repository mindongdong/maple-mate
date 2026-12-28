"""`/스펙` · `/아이템` 디스코드 어댑터 (얇은 전달 계층). 로직은 service + 공유 머신.

- `/스펙`: 1명=상세, 2~5명=비교표. 무인자=본인 포함 랜덤 최대 5명(ADR-0008 개정).
- 대상 = 유저 슬롯 + `닉네임`(쉼표 구분, 합쳐 최대 5명 — 미등록 캐릭터는 게스트 대상, ADR-0021).
- `/아이템`: build 5 에서 추가.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime

import discord
from discord import app_commands

from ..bot import comparison, cooldowns, item_card, table_image
from ..bot.comparison_tabs import (
    Builder,
    ComparisonTabsView,
    Reroller,
    Resolver,
    Tab,
)
from ..bot.embeds import defer, make_embed
from ..bot.modes import MODE_CHOICES, MODE_DESCRIBE, parse_mode
from ..dependencies import Deps
from ..error_log import service as error_log
from ..nexon.client import KST, NexonClient
from ..nexon.errors import NexonAPIError
from ..registration import service as reg
from ..registration.prompt import (
    prompt_self_if_missing,
    send_register_prompt,
    with_register_prompt,
)
from ..registration.realm import CHALLENGERS_NO_REGISTRANTS, Realm, realm_title
from . import item, motion, service
from .equipment_slots import SLOT_CHOICES
from .item import ItemResult
from .service import SpecInfo, format_eok

log = logging.getLogger(__name__)

_SPEC_SECTIONS = ("전투력", "어빌리티", "장착 심볼", "HEXA 코어", "HEXA 스탯")


def _render_power(info: SpecInfo) -> str:
    """전투력 줄 + 기준 안내(ADR-0032). 현재 세팅이 최고가 아니면 현재값도 보여 준다."""
    best = info.best_power
    if best is None:
        return f"전투력 **{format_eok(info.combat_power)}**"
    basis = "최고 프리셋 기준(계산값)" if best.estimated else "최근 7일 최고값"
    if info.combat_power and str(best.value) != info.combat_power:
        basis += f" · 현재 세팅 {format_eok(info.combat_power)}"
    return f"전투력 **{format_eok(best.value)}**\n{basis}"


def _render_spec_section(section: str, info: SpecInfo) -> str:
    if section == "전투력":
        return f"Lv.**{info.level if info.level is not None else '—'}** {info.job or ''}\n{_render_power(info)}"
    if section == "어빌리티":
        grade = info.ability_grade or "—"
        lines = "\n".join(f"· {value}" for value in info.abilities) or "—"
        return f"[{grade}]\n{lines}"
    if section == "장착 심볼":
        return (
            " · ".join(f"{name} {count}" for name, count in info.symbols.counts)
            or "없음"
        )
    if section == "HEXA 코어":
        if not info.hexa_cores:
            return "없음"
        return "\n".join(
            f"· {name} Lv.{level} ({core_type})"
            for name, level, core_type in info.hexa_cores
        )
    if section == "HEXA 스탯":
        return "\n".join(f"· {line}" for line in info.hexa_stats) or "없음"
    return "—"


def single_detail_embed(
    target, info: SpecInfo, footer: str, realm: Realm = Realm.MAIN
) -> discord.Embed:
    """단일 대상 스펙 상세 임베드 — `/스펙`(1명)·`/내캐릭터 스펙`(1캐릭) 공유."""
    # 설명에 유저 태그(누구 캐릭인지). 단일이라 표 대신 항목별 상세 필드.
    embed = make_embed(
        realm_title(f"{target.nickname} 스펙", realm),
        description=comparison.mention(target),
        footer=footer,
    )
    for section in _SPEC_SECTIONS:
        embed.add_field(
            name=section, value=_render_spec_section(section, info)[:1024], inline=False
        )
    return embed


async def single_detail_message(
    deps: Deps, target, info: SpecInfo, footer: str, realm: Realm = Realm.MAIN
) -> comparison.ComparisonMessage:
    """단일 상세 임베드 + 캐릭터 걷기 GIF 썸네일(ADR-0030). GIF 를 못 만들면 임베드만."""
    embed = single_detail_embed(target, info, footer, realm)
    gif = await motion.character_gif(deps.nexon, info.image_url)
    if gif is None:
        return comparison.ComparisonMessage(embed)
    embed.set_thumbnail(url=f"attachment://{motion.GIF_FILENAME}")
    return comparison.ComparisonMessage(
        embed, discord.File(io.BytesIO(gif), filename=motion.GIF_FILENAME)
    )


# 코어 타입별 기본 칸 수(직업 무관, handoff §5). 부족분은 NumGrid 가 0으로 채움.
_BASE_CORE_SLOTS = (("스킬", 2), ("마스터리", 4), ("강화", 4), ("공용", 3))


def core_columns(
    by_types: Sequence[dict[str, tuple[int, ...]]],
) -> tuple[tuple[str, int], ...]:
    """비교표 HEXA 코어 컬럼(타입, 칸 수) — 기본 칸 수, 비교 대상 중 더 많이 보유하면 그만큼 넓힌다.

    넥슨 2026-07-23 6차 스킬 코어 추가로 스킬 코어가 3개인 캐릭터가 생겼다(실측) — 고정 2칸이면
    NumGrid 가 3번째 값을 잘라 비교표에서 사라진다. 타입별 최대 보유 수로 넓혀 향후 추가에도 대응.
    """
    return tuple(
        (name, max([base, *(len(bt.get(name, ())) for bt in by_types)]))
        for name, base in _BASE_CORE_SLOTS
    )


def _default_label(target: reg.Target) -> str:
    return comparison.truncate_display(target.nickname, 20)


async def fetch_spec_outcomes(
    deps: Deps, targets: list[reg.Target], *, command: str = "스펙"
) -> list[reg.TargetOutcome]:
    """대상들의 스펙 조회(부분 성공 허용) — `/스펙`·`/내캐릭터 스펙` 공유."""
    today = datetime.now(KST).date()

    async def fetch(ocid: str) -> SpecInfo:
        info = await service.fetch_spec(deps.nexon, ocid)
        best = await service.fetch_best_power(
            deps.nexon, ocid, today, cache=deps.combat_power_cache
        )
        if best.issue:  # 패치로 계산이 어긋나면 운영 요약에 드러난다(ADR-0032)
            await error_log.record(
                deps.session_factory,
                error_type="power_estimate",
                command=command,
                target_ocid=ocid,
                retry_count=0,
                detail=best.issue[:500],
            )
        return replace(info, best_power=best)

    return await reg.fetch_each(
        targets=targets,
        nexon=deps.nexon,
        session_factory=deps.session_factory,
        command=command,
        fetch=fetch,
    )


async def build_spec_comparison(
    deps: Deps,
    successes: list[reg.TargetOutcome],
    outcomes: list[reg.TargetOutcome],
    *,
    title: str,
    footer: str,
    label: Callable[[reg.Target], str] = _default_label,
) -> tuple[discord.Embed, discord.File]:
    """2명+ 스펙 비교표 PNG (임베드, 첨부) — `/스펙`·`/내캐릭터 스펙` 공유. 호출자가 send.

    비교 = 한 장 PNG 표. 대상을 세로(행)로 쌓아 전투력 내림차순 순위가 위→아래로 보이게.
    컬럼: 순위·캐릭터·전투력·HEXA 코어(타입별 묶음)·HEXA 스탯(숫자). 어빌리티·심볼 제외.
    """

    # 전투력 = 최고 프리셋 기준(ADR-0032): 표시·정렬·금색강조 모두 이 값 기준.
    def _power(outcome) -> int:
        best = outcome.data.best_power
        return best.value if best is not None and best.value is not None else -1

    ranked = sorted(successes, key=_power, reverse=True)
    # 단일 수치 컬럼(전투력)만 최고 행 금색 강조. HEXA 코어·스탯은 다중값이라 제외.
    best_power = comparison.highest_indices(
        [p if (p := _power(o)) >= 0 else None for o in ranked]
    )
    core_cols = core_columns([dict(o.data.hexa_core_by_type) for o in ranked])
    # 스탯 코어를 로마숫자로 라벨링해 컬럼별로 분리(각 메인/서브/서브 3칸). IV 는 보유자가 있을 때만.
    stat_count = max(3, *(len(o.data.hexa_stat_triples) for o in ranked))
    stat_cols = ("스탯 코어 I", "스탯 코어 II", "스탯 코어 III", "스탯 코어 IV")[
        :stat_count
    ]
    headers = ["순위", "캐릭터", "전투력", *(name for name, _ in core_cols), *stat_cols]

    # 스탯 코어별로 메인(첫 칸) 값을 유저끼리 비교해 최고 행을 금색 강조(각 코어 독립).
    # 코어 미보유(idx 초과)·메인 0은 후보 제외(0이 최고로 칠해지는 노이즈 방지).
    def _stat_main(o, idx: int) -> int | None:
        triples = o.data.hexa_stat_triples
        return triples[idx][0] if idx < len(triples) and triples[idx][0] > 0 else None

    best_stat_main = [
        comparison.highest_indices([_stat_main(o, idx) for o in ranked])
        for idx in range(len(stat_cols))
    ]

    rows: list[list] = []
    for rank, o in enumerate(ranked, start=1):
        info = o.data
        by_type = dict(info.hexa_core_by_type)
        triples = info.hexa_stat_triples
        power_text = format_eok(p if (p := _power(o)) >= 0 else None)
        if info.best_power is not None and not info.best_power.estimated:
            power_text += "*"
        rows.append(
            [
                str(rank),
                label(o.target),
                table_image.Highlight(power_text)
                if (rank - 1) in best_power
                else power_text,
                # 코어 = 칸 그리드(세로줄·가운데정렬·빈칸 0). 스탯 = 3칸 + 첫 칸(메인) 볼드,
                # 코어별 메인 최고 행은 첫 칸 금색.
                *(
                    table_image.NumGrid(by_type.get(name, ()), slots)
                    for name, slots in core_cols
                ),
                *(
                    table_image.NumGrid(
                        triples[i] if i < len(triples) else (),
                        3,
                        bold_first=True,
                        highlight_first=(rank - 1) in best_stat_main[i],
                    )
                    for i in range(len(stat_cols))
                ),
            ]
        )
    basis = "전투력 = 최고 프리셋 기준(계산값)"
    if any(o.data.best_power and not o.data.best_power.estimated for o in ranked):
        basis += " · * = 최근 7일 최고값"
    footer = f"{basis}\n{footer}"
    # 표 PNG 렌더(CPU)는 워커 스레드로 — 이벤트루프 비차단(D6).
    return await asyncio.to_thread(
        comparison.table_image_message,
        title,
        headers,
        rows,
        [o.target for o in ranked],
        aligns=["center", "left", "left", *(["center"] * (len(headers) - 3))],
        footer=footer,
        outcomes=outcomes,
        filename="spec.png",
    )


# `/스펙` 무인자 상한(ADR-0008 개정) — 1명당 넥슨 ≈16콜(최신 6 + 최고 프리셋 재료 10, ADR-0032)이라
# 아이템·유니온(10)보다 좁게 잡는다. 5명 ≈ 80콜 ≈ 20초(개발 단계 4req/s 기준).
SPEC_UNSPECIFIED_CAP = 5


def select_unspecified(
    targets: list[reg.Target],
    self_id: int,
    realm: Realm | None,
    *,
    cap: int = comparison.MAX_UNSPECIFIED_TARGETS,
) -> tuple[list[reg.Target], list[str]]:
    """무인자 대상 선정 + 푸터 안내 줄(팬아웃 안내 → 본인 미포함) — 3종 명령·`재실행` 공유."""
    targets, total, self_included = comparison.select_with_self(
        targets, self_id, cap=cap
    )
    notes = [comparison.fanout_note(total, cap=cap)]
    if not self_included:
        notes.append(
            "본인은 챌린저스 캐릭터가 없어 포함되지 않았어요."
            if realm is Realm.CHALLENGERS
            else "본인은 미등록이라 포함되지 않았어요. `/캐릭터등록` 부터 해주세요!"
        )
    return targets, notes


async def handle_spec(
    deps: Deps,
    interaction: discord.Interaction,
    members: list[discord.Member],
    realm: Realm = Realm.MAIN,
    *,
    nicknames: Sequence[str] = (),
) -> None:
    nicknames = list(nicknames)
    await defer(interaction)
    if interaction.guild_id is None:
        await interaction.followup.send(
            embed=make_embed("스펙", "서버(길드) 안에서만 쓸 수 있어요.")
        )
        return

    title = realm_title("스펙 비교", realm)
    targets, missing = await comparison.resolve_mixed_targets(
        deps.session_factory,
        deps.nexon,
        interaction.guild_id,
        members,
        nicknames,
        realm,
        command="스펙",
    )
    unspecified = not members and not nicknames
    if not targets:
        if missing:
            await interaction.followup.send(
                embed=comparison.all_failed_embed(title, missing)
            )
            await prompt_self_if_missing(interaction, missing)
        else:
            empty = (
                CHALLENGERS_NO_REGISTRANTS
                if realm is Realm.CHALLENGERS
                else "이 서버에 등록자가 없어요. `/캐릭터등록` 먼저 해주세요."
            )
            await interaction.followup.send(
                embed=make_embed("스펙", empty), **with_register_prompt(empty)
            )
        return

    # 무인자 = 본인 포함 랜덤 5명(ADR-0008 개정). 지정 시엔 지정 상한 5가 이미 경계.
    notes: list[str] = []  # 푸터 안내 줄(위→아래): 팬아웃 안내 → 본인 미포함
    if unspecified:
        targets, notes = select_unspecified(
            targets, interaction.user.id, realm, cap=SPEC_UNSPECIFIED_CAP
        )

    message = await build_spec_message(deps, targets, missing, notes=notes, realm=realm)
    await send_with_tabs(
        deps,
        interaction,
        message,
        targets=targets,
        missing=missing,
        notes=notes,
        current="spec",
        realm=realm,
    )
    # 본인 미등록 안내(마지막 줄)는 등록 버튼과 함께 본인에게만 한 번 더 보낸다(ADR-0026).
    if notes:
        await send_register_prompt(interaction, notes[-1])


async def build_spec_message(
    deps: Deps,
    targets: list[reg.Target],
    missing: list[reg.TargetOutcome],
    *,
    notes: Sequence[str] = (),
    realm: Realm = Realm.MAIN,
) -> comparison.ComparisonMessage:
    """스펙 조회 + 렌더(단일 상세 / 비교표 / 전원 실패) — `/스펙`·탭 전환 공유(ADR-0022)."""
    outcomes = await fetch_spec_outcomes(deps, targets)
    outcomes = outcomes + missing

    successes = [o for o in outcomes if o.ok]
    if not successes:
        return comparison.ComparisonMessage(
            comparison.all_failed_embed("스펙 비교", outcomes)
        )

    footer = comparison.footer_with_notes(successes[0].data.date, notes)

    # 단일 대상(실패/미등록 없이 1명) = 상세 전체 1임베드 + 유저 태그.
    if len(outcomes) == 1:
        return await single_detail_message(
            deps, successes[0].target, successes[0].data, footer, realm
        )

    embed, file = await build_spec_comparison(
        deps,
        successes,
        outcomes,
        title=realm_title("스펙 비교", realm),
        footer=footer,
    )
    return comparison.ComparisonMessage(embed, file)


def _card_potential(p: item.PotentialView | None) -> item_card.CardPotential | None:
    """잠재 뷰 → 카드 잠재(같은 옵션 합산). 없으면 None."""
    if p is None:
        return None
    return item_card.CardPotential(p.grade, item.combine_options(p.options))


def _to_item_card(
    label: str, result: ItemResult, icon_png: bytes | None
) -> item_card.ItemCard:
    """ItemResult(+아이콘 bytes) → 렌더용 ItemCard (순수). 미착용이면 found=False."""
    if not result.found or result.item is None:
        return item_card.ItemCard(label=label, found=False)
    view = result.item
    return item_card.ItemCard(
        label=label,
        found=True,
        item_name=view.item_name,
        starforce=view.starforce,
        icon_png=icon_png,
        potential=_card_potential(view.potential),
        additional=_card_potential(view.additional_potential),
        add_option=view.add_option,
        upgrade=view.upgrade,
        upgrade_stats=view.upgrade_stats,
    )


async def _fetch_icon(nexon: NexonClient, result: ItemResult) -> bytes | None:
    """장비 아이콘 다운로드 — 실패해도 카드는 렌더되도록 None 반환(경고 로그)."""
    if not result.found or result.item is None or not result.item.icon_url:
        return None
    try:
        return await nexon.fetch_image(result.item.icon_url)
    except NexonAPIError as exc:
        log.warning("아이템 아이콘 다운로드 실패(%s): %s", result.item.item_name, exc)
        return None


async def fetch_item_outcomes(
    deps: Deps, targets: list[reg.Target], slot: str, *, command: str = "아이템"
) -> list[reg.TargetOutcome]:
    """대상들의 부위 장비 조회(부분 성공 허용) — `/아이템`·`/내캐릭터 아이템` 공유."""
    return await reg.fetch_each(
        targets=targets,
        nexon=deps.nexon,
        session_factory=deps.session_factory,
        command=command,
        fetch=lambda ocid: item.fetch_item(deps.nexon, ocid, slot),
    )


async def build_item_cards(
    deps: Deps,
    successes: list[reg.TargetOutcome],
    outcomes: list[reg.TargetOutcome],
    slot: str,
    *,
    title: str,
    footer: str,
    label: Callable[[reg.Target], str] = _default_label,
) -> tuple[discord.Embed, discord.File]:
    """게임 툴팁풍 아이템 카드 PNG (임베드, 첨부) — `/아이템`·`/내캐릭터 아이템` 공유.

    아이콘 동시 다운로드(캐시) → 카드 렌더, 여러 명은 한 PNG 세로 스택. 호출자가 send.
    """
    icons = await asyncio.gather(*(_fetch_icon(deps.nexon, o.data) for o in successes))
    cards = [
        _to_item_card(f"{label(o.target)} · {slot}", o.data, icon)
        for o, icon in zip(successes, icons)
    ]
    # 카드 PNG 렌더(CPU)는 워커 스레드로 — 이벤트루프 비차단(D6).
    png = await asyncio.to_thread(item_card.render_item_cards, cards)
    return comparison.image_message(
        title,
        png,
        [o.target for o in successes],
        footer=footer,
        outcomes=outcomes,
        filename="item.png",
    )


def _self_first(
    outcomes: list[reg.TargetOutcome], self_id: int
) -> list[reg.TargetOutcome]:
    """실행 본인 성공 행을 맨 앞으로(있을 때만), 나머지는 기존 순서 유지(무인자=랜덤·지정=입력)."""
    mine = [o for o in outcomes if o.target.discord_user_id == self_id]
    rest = [o for o in outcomes if o.target.discord_user_id != self_id]
    return mine + rest


async def handle_item(
    deps: Deps,
    interaction: discord.Interaction,
    slot: str,
    members: list[discord.Member],
    realm: Realm = Realm.MAIN,
    *,
    nicknames: Sequence[str] = (),
) -> None:
    nicknames = list(nicknames)
    await defer(interaction)
    if interaction.guild_id is None:
        await interaction.followup.send(
            embed=make_embed("아이템", "서버(길드) 안에서만 쓸 수 있어요.")
        )
        return

    title = realm_title(f"아이템 — {slot}", realm)
    targets, missing = await comparison.resolve_mixed_targets(
        deps.session_factory,
        deps.nexon,
        interaction.guild_id,
        members,
        nicknames,
        realm,
        command="아이템",
    )
    if not targets:
        if missing:
            await interaction.followup.send(
                embed=comparison.all_failed_embed(title, missing)
            )
            await prompt_self_if_missing(interaction, missing)
        else:
            empty = (
                CHALLENGERS_NO_REGISTRANTS
                if realm is Realm.CHALLENGERS
                else "이 서버에 등록자가 없어요. `/캐릭터등록` 먼저 해주세요."
            )
            await interaction.followup.send(
                embed=make_embed("아이템", empty), **with_register_prompt(empty)
            )
        return

    # 무인자 = 본인 포함 랜덤 K명 경계(ADR-0008 부분개정). 지정 시엔 파라미터 5개가 이미 상한.
    notes: list[str] = []  # 푸터 안내 줄(위→아래): 팬아웃 안내 → 본인 미포함
    if not members and not nicknames:
        targets, notes = select_unspecified(targets, interaction.user.id, realm)

    message = await build_item_message(
        deps,
        targets,
        missing,
        slot,
        notes=notes,
        self_id=interaction.user.id,
        realm=realm,
    )
    await send_with_tabs(
        deps,
        interaction,
        message,
        targets=targets,
        missing=missing,
        notes=notes,
        current="item",
        slot=slot,
        realm=realm,
    )
    # 본인 미등록 안내(마지막 줄)는 등록 버튼과 함께 본인에게만 한 번 더 보낸다(ADR-0026).
    if notes:
        await send_register_prompt(interaction, notes[-1])


async def build_item_message(
    deps: Deps,
    targets: list[reg.Target],
    missing: list[reg.TargetOutcome],
    slot: str,
    *,
    notes: Sequence[str] = (),
    self_id: int,
    realm: Realm = Realm.MAIN,
) -> comparison.ComparisonMessage:
    """부위 장비 조회 + 카드 렌더(전원 실패 포함) — `/아이템`·탭 전환 공유(ADR-0022)."""
    title = realm_title(f"아이템 — {slot}", realm)
    outcomes = await fetch_item_outcomes(deps, targets, slot)
    outcomes = outcomes + missing

    successes = [o for o in outcomes if o.ok]
    if not successes:
        return comparison.ComparisonMessage(
            comparison.all_failed_embed(title, outcomes)
        )

    # 표시 = 본인 맨 앞(대상에 있을 때만) + 나머지는 선정/입력 순서(무인자=랜덤, 지정=입력).
    successes = _self_first(successes, self_id)

    footer = comparison.footer_with_notes(successes[0].data.date, notes)
    embed, file = await build_item_cards(
        deps, successes, outcomes, slot, title=title, footer=footer
    )
    return comparison.ComparisonMessage(embed, file)


def make_tab_builders(
    deps: Deps, self_id: int, realm: Realm = Realm.MAIN
) -> dict[Tab, Builder]:
    """탭 전환 빌더 3종(스펙·아이템·유니온) — 같은 대상 집합으로 다른 비교를 다시 만든다."""
    # 순환 import 회피: union.commands 가 이 모듈(send_with_tabs)을 import 한다.
    from ..union.commands import build_union_message

    async def spec(targets, missing, notes, _slot):
        return await build_spec_message(
            deps, targets, missing, notes=notes, realm=realm
        )

    async def item_tab(targets, missing, notes, slot):
        return await build_item_message(
            deps, targets, missing, slot, notes=notes, self_id=self_id, realm=realm
        )

    async def union(targets, missing, notes, _slot):
        return await build_union_message(deps, targets, missing, notes=notes)

    return {"spec": spec, "item": item_tab, "union": union}


_COMMAND_OF_TAB: dict[Tab, str] = {"spec": "스펙", "item": "아이템", "union": "유니온"}


def make_retargeters(
    deps: Deps, interaction: discord.Interaction, origin: Tab, realm: Realm
) -> tuple[Resolver, Reroller]:
    """결과 화면 대상 변경용 해석·재선정 함수(ADR-0027) — 최초 명령과 같은 규칙으로 다시 고른다.

    대상 해석 realm 은 최초 명령 그대로다: `/스펙`·`/아이템` = 그 모드, `/유니온` = 무필터.
    """
    guild_id, self_id = interaction.guild_id, interaction.user.id
    target_realm = None if origin == "union" else realm
    command = _COMMAND_OF_TAB[origin]

    async def resolve(members, nicknames):
        return await comparison.resolve_mixed_targets(
            deps.session_factory,
            deps.nexon,
            guild_id,
            members,
            nicknames,
            target_realm,
            command=command,
        )

    async def reroll(tab):
        targets, missing = await resolve([], [])
        cap = (
            SPEC_UNSPECIFIED_CAP
            if tab == "spec"
            else comparison.MAX_UNSPECIFIED_TARGETS
        )
        targets, notes = select_unspecified(targets, self_id, target_realm, cap=cap)
        return targets, missing, notes

    return resolve, reroll


async def send_with_tabs(
    deps: Deps,
    interaction: discord.Interaction,
    message: comparison.ComparisonMessage,
    *,
    targets: list[reg.Target],
    missing: list[reg.TargetOutcome],
    notes: list[str],
    current: Tab,
    slot: str | None = None,
    realm: Realm = Realm.MAIN,
) -> None:
    """비교 결과를 탭 전환 View 와 함께 발송(실행자만 조작) — 3종 핸들러 공유."""
    resolve, reroll = make_retargeters(deps, interaction, current, realm)
    registrants, _ = await resolve([], [])
    guild = interaction.guild
    view = ComparisonTabsView(
        author_id=interaction.user.id,
        targets=targets,
        missing=missing,
        notes=notes,
        current=current,
        slot=slot,
        slots=SLOT_CHOICES,
        builders=make_tab_builders(deps, interaction.user.id, realm),
        resolve=resolve,
        reroll=reroll,
        can_reroll=len(registrants) > SPEC_UNSPECIFIED_CAP,
        # 서버를 나간 등록자는 유저 선택 메뉴 기본값에 넣지 않는다(멤버 캐시 = members 인텐트).
        is_member=lambda uid: guild is not None and guild.get_member(uid) is not None,
    )
    await view.send(interaction, message)
    await prompt_self_if_missing(interaction, missing)


def setup(bot: discord.Client) -> None:
    deps: Deps = bot.deps  # type: ignore[attr-defined]

    @bot.tree.command(  # type: ignore[attr-defined]
        name="스펙",
        description="전투력·어빌리티·심볼·HEXA를 비교합니다 (미지정 시 본인 포함 랜덤 최대 5명).",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @app_commands.rename(
        member1="유저1",
        member2="유저2",
        member3="유저3",
        member4="유저4",
        member5="유저5",
        nicknames="닉네임",
        mode="모드",
    )
    @app_commands.describe(
        member1="조회할 유저 (1명이면 단일 상세 · 미지정 시 등록자 중 본인 포함 랜덤 최대 5명)",
        member2="비교 대상",
        member3="비교 대상",
        member4="비교 대상",
        member5="비교 대상",
        nicknames=comparison.NICKNAMES_DESCRIBE,
        mode=MODE_DESCRIBE,
    )
    @app_commands.choices(mode=MODE_CHOICES)
    @app_commands.autocomplete(nicknames=comparison.nickname_autocomplete(deps))
    @cooldowns.spec_cooldown()
    @comparison.target_limit_check()  # 쿨다운보다 먼저 실행 — 거부가 쿨다운을 소모하지 않음
    async def spec_command(
        interaction: discord.Interaction,
        member1: discord.Member | None = None,
        member2: discord.Member | None = None,
        member3: discord.Member | None = None,
        member4: discord.Member | None = None,
        member5: discord.Member | None = None,
        nicknames: str | None = None,
        mode: app_commands.Choice[str] | None = None,
    ) -> None:
        members = [
            m for m in (member1, member2, member3, member4, member5) if m is not None
        ]
        await handle_spec(
            deps,
            interaction,
            members,
            parse_mode(mode),
            nicknames=comparison.parse_nicknames(nicknames),
        )

    @bot.tree.command(  # type: ignore[attr-defined]
        name="아이템",
        description="부위별 스타포스·잠재·옵션을 비교합니다 (미지정 시 본인 포함 랜덤 최대 10명).",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @app_commands.rename(
        part="부위",
        member1="대상1",
        member2="대상2",
        member3="대상3",
        member4="대상4",
        member5="대상5",
        nicknames="닉네임",
        mode="모드",
    )
    @app_commands.describe(
        part="조회할 장비 부위",
        member1="비교 대상 (미지정 시 이 서버 등록자 중 본인 포함 랜덤 최대 10명)",
        member2="추가 비교 대상",
        member3="추가 비교 대상",
        member4="추가 비교 대상",
        member5="추가 비교 대상",
        nicknames=comparison.NICKNAMES_DESCRIBE,
        mode=MODE_DESCRIBE,
    )
    @app_commands.choices(
        part=[app_commands.Choice(name=slot, value=slot) for slot in SLOT_CHOICES],
        mode=MODE_CHOICES,
    )
    @app_commands.autocomplete(nicknames=comparison.nickname_autocomplete(deps))
    @cooldowns.spec_cooldown()
    @comparison.target_limit_check()  # 쿨다운보다 먼저 실행 — 거부가 쿨다운을 소모하지 않음
    async def item_command(
        interaction: discord.Interaction,
        part: app_commands.Choice[str],
        member1: discord.Member | None = None,
        member2: discord.Member | None = None,
        member3: discord.Member | None = None,
        member4: discord.Member | None = None,
        member5: discord.Member | None = None,
        nicknames: str | None = None,
        mode: app_commands.Choice[str] | None = None,
    ) -> None:
        members = [
            m for m in (member1, member2, member3, member4, member5) if m is not None
        ]
        await handle_item(
            deps,
            interaction,
            part.value,
            members,
            parse_mode(mode),
            nicknames=comparison.parse_nicknames(nicknames),
        )
