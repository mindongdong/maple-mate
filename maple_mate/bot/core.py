"""Discord 전달 계층 인프라 — 봇 게이트웨이 + 커맨드 트리 동기화 (빌드 단위 #7).

각 도메인의 `commands.py` 가 `setup(bot)` 으로 자기 슬래시 커맨드를 트리에 등록한다.
동기화: 개발=길드 스코프(DEV_GUILD_ID, 즉시 반영) / 운영=글로벌.
"""

from __future__ import annotations

import logging
import time
from functools import partial

import discord
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from discord import app_commands

from ..dependencies import Deps
from ..metrics import service as metrics
from ..notification.scheduler import shutdown as shutdown_scheduler
from ..notification.scheduler import start_scheduler
from ..registration import key_state
from ..registration import prompt as register_prompt
from ..scheduler.commands import OPEN_COMMAND
from . import command_links, emojis, old_buttons, texts
from .comparison import TooManyTargets
from .cooldowns import cooldown_embed
from .embeds import make_embed

log = logging.getLogger(__name__)

# 디스코드가 연결을 끊고 다시 붙는 일은 평소에도 있다. 이보다 길어야 끊긴 것으로 본다.
DISCONNECT_GRACE = 60.0


async def on_app_command_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
) -> None:
    """트리 공통 에러 핸들러 (스케일 튜닝 3-3).

    CommandOnCooldown 은 ephemeral 로 남은 시간 안내(쿨다운은 callback 실행 전이라
    defer 미수행 → response 로 응답). 그 외는 앱로그만 — 명령별 에러 임베드 경로는
    각 핸들러가 이미 처리하므로 여기는 최종 안전망.
    """
    if isinstance(error, app_commands.CommandOnCooldown):
        embed = cooldown_embed(error.retry_after)
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
        return
    # 비교 대상 지정 상한(ADR-0021) — 쿨다운보다 먼저 걸러져 쿨다운 미소모.
    if isinstance(error, TooManyTargets):
        await interaction.response.send_message(
            embed=make_embed("대상 지정", str(error)), ephemeral=True
        )
        return
    # 디스코드 화면에 남아 있는 옛 명령 — 답하지 않으면 '응답하지 않음'으로만 보인다.
    if isinstance(
        error, app_commands.CommandNotFound | app_commands.CommandSignatureMismatch
    ):
        log.warning("없어졌거나 바뀐 명령 실행: %s", error)
        if interaction.type is discord.InteractionType.application_command:
            await interaction.response.send_message(
                embed=make_embed("명령 안내", texts.OLD_COMMAND), ephemeral=True
            )
        return
    command = interaction.command.qualified_name if interaction.command else "?"
    log.error("슬래시 커맨드 오류 (/%s): %s", command, error, exc_info=error)


class MapleMateBot(discord.Client):
    def __init__(self, *, deps: Deps, dev_guild_id: int | None):
        # 쓰는 것만 요청한다(docs/STATE.md).
        # guilds: 서버와 채널 캐시 — 소식을 올릴 곳을 찾고 서버에서 나간 것을 안다.
        # members(특권, ADR-0015): 서버 별명과 서버를 떠났는지 — 소식의 guild.chunk,
        # /비교와 패널의 get_member. ⚠️ 개발자 포털의 Server Members Intent 가
        # 꺼져 있으면 디스코드가 연결을 끊어(4014) 봇이 뜨지 않는다.
        intents = discord.Intents(guilds=True, members=True)
        # 비교 임베드의 유저 태그(@닉)는 '누가 어떤 캐릭 주인'인지 표시용 — 핑(알림)은 울리지
        # 않도록 전역 차단. (임베드 본문 멘션은 기본적으로 핑 안 하지만 명시적으로 무력화)
        super().__init__(
            intents=intents, allowed_mentions=discord.AllowedMentions.none()
        )
        self.deps = deps
        self._dev_guild_id = dev_guild_id
        self.tree = app_commands.CommandTree(self)
        self.tree.error(on_app_command_error)  # 쿨다운 ephemeral 안내 + 최종 안전망
        self.scheduler: AsyncIOScheduler | None = (
            None  # 봇이 소유(setup_hook 시작 / close 종료)
        )
        self._disconnected_at: float | None = None

    async def setup_hook(self) -> None:
        from ..onboarding.key_notice import send_dead_key

        key_state.on_dead = partial(send_dead_key, self)
        self._register_commands()
        if self._dev_guild_id:
            guild = discord.Object(id=self._dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            # 길드 명령은 봇 DM 에 나오지 않아 봇 DM 의 명령만 글로벌로 올린다(ADR-0036).
            # 글로벌 sync 는 목록을 통째로 바꿔 그 봇의 다른 명령을 지우므로 하나만 등록한다.
            dm_command = self.tree.remove_command(OPEN_COMMAND, guild=guild)
            synced = await self.tree.sync(guild=guild)
            data = await self.http.upsert_global_command(
                self.application_id, dm_command.to_dict(self.tree)
            )
            synced.append(app_commands.AppCommand(data=data, state=self._connection))
            log.info(
                "슬래시 커맨드 길드 동기화(dev guild=%s, 봇 DM 명령 포함): %d개",
                self._dev_guild_id,
                len(synced),
            )
        else:
            synced = await self.tree.sync()
            log.info(
                "슬래시 커맨드 글로벌 동기화: %d개 (반영까지 최대 1시간)", len(synced)
            )
        command_links.register(synced)  # 안내 문구의 `/명령` → 누르는 링크(ADR-0026)
        await emojis.sync(self)  # 움직이는 이모지 — 없는 것만 올림(ADR-0029)
        # 알림 스케줄러를 1회 시작(setup_hook 은 재연결과 무관하게 한 번만 호출됨, Q7).
        if self.scheduler is None:
            self.scheduler = start_scheduler(self, self.deps)

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        """고정 custom_id 버튼·입력창 라우팅 — 뷰 수명·봇 재시작과 무관하게 동작해야 한다(ADR-0026)."""
        if interaction.type is discord.InteractionType.component:
            from ..compare.commands import handle_component as handle_compare
            from ..news.commands import handle_component as handle_news
            from ..onboarding.start import handle_component as handle_start
            from ..panel.commands import handle_component as handle_panel
            from ..scheduler.commands import handle_component as handle_scheduler
            from ..settings.me import handle_component as handle_me
            from ..settings.server import handle_component as handle_server

            pressed = interaction.data.get("custom_id")
            old_buttons.reroute(interaction)
            await register_prompt.handle_component(interaction)
            await handle_panel(interaction)
            await handle_news(interaction)
            await handle_compare(interaction)
            await handle_start(interaction)
            await handle_me(interaction)
            await handle_server(interaction)
            await handle_scheduler(interaction)
            await metrics.pressed(self.deps, interaction, pressed)
        elif interaction.type is discord.InteractionType.modal_submit:
            from ..onboarding.start import handle_component as handle_start

            await handle_start(interaction)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        """서버에 초대됐다. 켜질 때 이미 있던 서버나 장애에서 돌아온 서버에는 오지 않는다."""
        from ..guilds.cleanup import joined
        from ..onboarding.welcome import post

        await joined(self, self.deps, guild.id)
        await post(self.deps, guild)
        await metrics.count(self.deps.session_factory, metrics.Item.GUILD_JOIN)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        """서버에서 나갔다. 디스코드 장애로 잠깐 안 보이는 서버에는 오지 않는다."""
        from ..guilds.cleanup import left

        # 정리는 디스코드의 답을 기다리므로 먼저 센다
        await metrics.count(self.deps.session_factory, metrics.Item.GUILD_LEAVE)
        await left(self, self.deps, guild.id)

    async def close(self) -> None:
        if self.scheduler is not None:
            shutdown_scheduler(self.scheduler)
            self.scheduler = None
        await super().close()

    def _register_commands(self) -> None:
        """도메인별 commands.setup 을 모아 트리에 등록. 새 명령은 도메인 commands.py 에 추가."""
        from ..character.commands import setup as setup_character
        from ..compare.commands import setup as setup_compare
        from ..guide.commands import setup as setup_guide
        from ..leaderboard.commands import setup_leaderboard
        from ..mychar.commands import setup as setup_mychar
        from ..news.commands import setup as setup_news
        from ..notification.commands import setup as setup_notification
        from ..panel.commands import setup as setup_panel
        from ..registration.commands import setup as setup_registration
        from ..scheduler.commands import setup as setup_scheduler
        from ..settings.me import setup as setup_me
        from ..union.commands import setup as setup_union

        setup_compare(self)  # /비교
        setup_registration(self)
        setup_union(self)
        setup_character(self)  # /스펙
        setup_mychar(self)  # /내캐릭터 (본인 캐릭터끼리 비교 — 솔로 모드)
        # /비틱은 효용 낮아 봇에서 숨김(ADR-0017 작업지시서 #1). bitik/ 코드·테스트는 보존 —
        # 부활 시 setup_bitik import + 호출 두 줄만 되돌리면 됨.
        setup_leaderboard(self)  # /경험치
        setup_scheduler(self)  # /스케줄러 (봇 DM)
        setup_notification(self)  # /썬데이
        setup_news(self)  # /소식알림 · /소식설정
        setup_guide(self)  # /가이드 (봇 기능 안내 · /핑 흡수)
        setup_panel(self)  # /패널 · 유저 우클릭 메뉴 (명령 입력 없는 진입점)
        setup_me(self)  # 유저 우클릭 `메이트 설정`

    async def on_ready(self) -> None:
        from ..guilds.cleanup import sync

        user = self.user
        log.info("봇 온라인: %s (id=%s)", user, getattr(user, "id", "?"))
        await sync(self, self.deps)  # 꺼져 있던 동안 나간 서버

    async def on_disconnect(self) -> None:
        # 다시 붙기에 실패할 때마다 또 온다. 처음 끊긴 때만 적는다.
        if self._disconnected_at is None:
            self._disconnected_at = time.monotonic()

    async def on_connect(self) -> None:
        self._disconnected_at = None

    async def on_resumed(self) -> None:
        self._disconnected_at = None

    def discord_state(self) -> str:
        """`/health`용 연결 상태. `is_ready()`는 한 번 준비되면 끊겨도 참이라 끊긴 시각을 함께 본다."""
        if not self.is_ready():
            return "starting"
        since = self._disconnected_at
        if since is not None and time.monotonic() - since > DISCONNECT_GRACE:
            return "disconnected"
        return "ok"
