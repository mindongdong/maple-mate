"""`/경험치` 디스코드 어댑터 (얇은 전달 계층, 작업지시서 빌드 단위 #6).

defer → build_payload(현재 길드) → 기간(기본 30일) 레벨 추이 그래프 공개 응답(미등록/데이터 없음 안내).
"""

from __future__ import annotations

import discord
from discord import app_commands

from ..bot import cooldowns
from ..bot.embeds import defer, make_embed
from ..bot.modes import MODE_CHOICES, MODE_DESCRIBE, parse_mode
from ..dependencies import Deps
from ..registration.prompt import with_register_prompt
from ..registration.realm import Realm, realm_title
from ..registration.service import get_targets
from . import service
from .broadcast import build_payload, build_specified_payload, ensure_guild_data

# `기간` 옵션(작업지시서 D5·D8) — 기본값(30일)이 맨 위. `/내캐릭터 경험치`도 공유한다.
PERIOD_CHOICES = [
    app_commands.Choice(name=f"{days}일", value=days)
    for days in sorted(service.PERIOD_STEPS, reverse=True)
]
PERIOD_DESCRIBE = "그래프 기간 (미지정 시 30일)"

_MSG_NO_TARGETS = (
    "경험치 리더보드는 **캐릭터를 등록**해야 떠요."
    " `/캐릭터등록` 하면 나와요 — 친구들도 등록하면 같이 순위가 떠요."
)
_MSG_NOT_READY = (
    "아직 표시할 경험치 데이터가 없어요(넥슨 전일 데이터 준비 전)."
    " 잠시 후 다시 시도해 주세요."
)
_MSG_CHAL_NO_TARGETS = (
    "챌린저스 경험치 리더보드는 **챌린저스 캐릭터를 등록**해야 떠요."
    " 챌린저스 캐릭터를 `/캐릭터등록` 하면 나와요."
)
_MSG_CHAL_NOT_READY = (
    "아직 표시할 챌린저스 경험치 데이터가 없어요(넥슨 전일 데이터 준비 전)."
    " 잠시 후 다시 시도해 주세요."
)
_MSG_TARGETS_NONE = (
    "지정한 유저는 모두 미등록이거나 표시할 데이터가 없어요."
    " `/캐릭터등록` 이 필요할 수 있어요."
)


async def handle_leaderboard(
    deps: Deps,
    interaction: discord.Interaction,
    members: list[discord.Member] | None = None,
    realm: Realm = Realm.MAIN,
    period_days: int = service.DEFAULT_PERIOD_DAYS,
) -> None:
    """`/경험치` 본체: defer → 온디맨드 갱신(그 realm D-1 재적재) → payload → 공개 발송.

    매일 기록 잡과 독립으로 명령 시점에 빈 과거일을 백필해 가장 신선한 기준을 보여준다. 무인자면
    서버 리더보드(레벨 Top-10 기조 유지), 대상 지정 시엔 그 유저들의 대표 캐릭터만 비교한다.
    payload 가 None 이면 등록자·지정 유무를 확인해 미등록 vs 데이터 미준비를 구분해 안내한다.
    """
    await defer(interaction)
    title = realm_title("경험치 리더보드", realm)
    if interaction.guild_id is None:
        await interaction.followup.send(
            embed=make_embed(title, "서버(길드) 안에서만 쓸 수 있어요."),
            ephemeral=True,
        )
        return

    # 명령 시점 온디맨드 갱신: 그 realm D-1 을 넥슨에서 새로 받고(주기 잡과 독립) 빈 과거일 백필.
    await ensure_guild_data(deps, interaction.guild_id, realm)

    if members:  # 대상 지정 = 그 유저들의 대표 캐릭터만(Top-10 상한 무의미, ≤5명).
        payload = await build_specified_payload(
            deps, interaction.guild_id, [m.id for m in members], realm, period_days
        )
        if payload is None:
            await interaction.followup.send(
                embed=make_embed(title, _MSG_TARGETS_NONE), ephemeral=True
            )
            return
        await interaction.followup.send(embed=payload.embed, files=payload.to_files())
        return

    payload = await build_payload(
        interaction.client, deps, interaction.guild_id, realm, period_days
    )
    if payload is None:
        # 그 realm 에 등록자가 없는지, 데이터가 아직 미준비인지 구분해 안내한다.
        targets = await get_targets(
            deps.session_factory, interaction.guild_id, realm=realm
        )
        if realm is Realm.CHALLENGERS:
            msg = _MSG_CHAL_NO_TARGETS if not targets else _MSG_CHAL_NOT_READY
        else:
            msg = _MSG_NO_TARGETS if not targets else _MSG_NOT_READY
        await interaction.followup.send(
            embed=make_embed(title, msg), ephemeral=True, **with_register_prompt(msg)
        )
        return

    await interaction.followup.send(
        embed=payload.embed, files=payload.to_files()
    )  # 공개


def setup_leaderboard(bot: discord.Client) -> None:
    """봇 트리에 `/경험치` 등록. bot.deps(Deps) 를 사용한다."""
    deps: Deps = bot.deps  # type: ignore[attr-defined]

    @bot.tree.command(  # type: ignore[attr-defined]
        name="경험치",
        description="등록 캐릭터들의 최근 30일 레벨 추이 그래프를 보여줍니다 (기간 변경·최대 5명 지정 가능).",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @app_commands.rename(
        period="기간",
        member1="유저1",
        member2="유저2",
        member3="유저3",
        member4="유저4",
        member5="유저5",
        mode="모드",
    )
    @app_commands.describe(
        period=PERIOD_DESCRIBE,
        member1="비교할 유저 (미지정 시 서버 레벨 Top 10 리더보드)",
        member2="추가 비교 대상",
        member3="추가 비교 대상",
        member4="추가 비교 대상",
        member5="추가 비교 대상",
        mode=MODE_DESCRIBE,
    )
    @app_commands.choices(period=PERIOD_CHOICES, mode=MODE_CHOICES)
    @cooldowns.spec_cooldown()  # 10초 — 첫 호출은 넥슨 온디맨드 백필 가능; 이후는 DB 조회만
    async def leaderboard_command(
        interaction: discord.Interaction,
        period: app_commands.Choice[int]
        | None = None,  # 유저1~5 앞(D8 — 목록 끝에 묻히지 않게)
        member1: discord.Member | None = None,
        member2: discord.Member | None = None,
        member3: discord.Member | None = None,
        member4: discord.Member | None = None,
        member5: discord.Member | None = None,
        mode: app_commands.Choice[str] | None = None,
    ) -> None:
        members = [
            m for m in (member1, member2, member3, member4, member5) if m is not None
        ]
        period_days = period.value if period else service.DEFAULT_PERIOD_DAYS
        await handle_leaderboard(
            deps, interaction, members, parse_mode(mode), period_days=period_days
        )
