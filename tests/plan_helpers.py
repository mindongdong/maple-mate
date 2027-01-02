"""일정 테스트의 디스코드 — 채널에 올라간 글과 누른 사람이 본 화면을 모은다 (#413)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import discord

from maple_mate.bot.core import MapleMateBot

from .guild_helpers import refusal

GUILD, CHANNEL = 1100000000000000001, 1200000000000000500  # 요즘의 ID 는 19자리다
MATE = 900  # 봇
UNKNOWN_MESSAGE, UNKNOWN_CHANNEL = refusal(404, 10008), refusal(404, 10003)
NO_ACCESS = refusal(403, 50001)


class Server:
    """서버 하나와 그 채널. cards = 글 번호 → 지금 모습, sent = 올린 차례대로."""

    def __init__(self, *members: int) -> None:
        self.members = {
            user: SimpleNamespace(id=user, display_name=f"별명{user}", pending=False)
            for user in members
        }
        self.cards: dict[int, dict] = {}
        self.sent: list[dict] = []
        self.edits = 0
        self.fails: dict[str, Exception] = {}  # `send`, `edit` 가 낼 오류
        self.mate = discord.Permissions.all()  # 채널에서 봇의 권한
        self.may = discord.Permissions.all()  # 채널에서 사람들의 권한
        me = SimpleNamespace(id=MATE)
        self.guild = SimpleNamespace(
            id=GUILD,
            name="단풍마을",
            chunked=True,
            unavailable=False,
            me=me,
            get_member=self.members.get,
            fetch_member=self._fetch_member,
        )
        self.channel = SimpleNamespace(
            id=CHANNEL,
            name="보스-파티",
            type=discord.ChannelType.text,
            guild=self.guild,
            send=self.send,
            permissions_for=lambda who: self.mate if who is me else self.may,
        )
        self.guild.by_category = lambda: [(None, [self.channel])]
        self.guild.get_channel_or_thread = {CHANNEL: self.channel}.get

    async def _fetch_member(self, user: int):
        if user not in self.members:
            raise refusal(404, 10007)
        return self.members[user]

    async def send(
        self, *, content, view=None, files=(), allowed_mentions=None, nonce=None
    ):
        if error := self.fails.get("send"):
            raise error
        message = SimpleNamespace(id=900 + len(self.sent))
        mentions = discord.AllowedMentions.none()  # `bot/core.py` 가 막아 둔 것
        if allowed_mentions is not None:
            mentions = mentions.merge(allowed_mentions)
        self.cards[message.id] = {"content": content, "view": view}
        self.cards[message.id]["attachments"] = list(files)
        self.sent.append(
            {"id": message.id, "content": content, "view": view}
            | {"mentions": mentions.to_dict(), "nonce": nonce}
        )
        return message

    async def edit(self, message_id: int, *, allowed_mentions=None, **changes) -> None:
        if error := self.fails.get("edit"):
            raise error
        if message_id not in self.cards:
            raise UNKNOWN_MESSAGE
        assert allowed_mentions.to_dict() == {"parse": []}
        self.edits += 1
        self.cards[message_id] |= changes

    def partial(self, channel_id: int, *, guild_id: int):
        assert (channel_id, guild_id) == (CHANNEL, GUILD)

        def message(message_id: int):
            async def edit(**changes) -> None:
                await self.edit(message_id, **changes)

            return SimpleNamespace(edit=edit)

        return SimpleNamespace(send=self.send, get_partial_message=message)

    def text(self, message_id: int) -> str:
        return self.cards[message_id]["content"]

    def picture(self, message_id: int) -> discord.File | None:
        """카드에 붙은 그림. 없으면 글로 된 카드다."""
        return next(iter(self.cards[message_id]["attachments"]), None)

    def labels(self, message_id: int) -> list[str]:
        return labels(self.cards[message_id]["view"])


def labels(view: discord.ui.View | None) -> list[str]:
    return (
        [i.label for i in view.children if isinstance(i, discord.ui.Button)]
        if view
        else []
    )


class _Bot(MapleMateBot):
    guilds: list = []  # 봇이 있는 서버


def make_bot(sf, server: Server, **deps) -> MapleMateBot:
    deps = SimpleNamespace(session_factory=sf, **deps)
    bot = _Bot(deps=deps, dev_guild_id=None)
    bot.guilds = [server.guild]
    bot.get_channel = {CHANNEL: server.channel}.get
    bot.get_guild = {GUILD: server.guild}.get
    bot.get_partial_messageable = server.partial
    bot.is_ready = lambda: True
    return bot


class Click:
    """버튼, 메뉴, 입력창 제출이나 명령 하나. card = 누른 채널의 글(없으면 본인만 보는 메시지). dm = 봇 DM 에서."""

    def __init__(
        self,
        bot: MapleMateBot,
        server: Server,
        user: int,
        custom_id: str | None = None,
        *values: str,
        card: int | None = None,
        typed: str | None = None,
        manager: bool = False,
        may_write: bool = True,
        mate: discord.Permissions | None = None,
        dm: bool = False,
        group_dm: bool = False,
        at: datetime | None = None,
    ) -> None:
        self.screens: list[dict] = []  # 본인만 본 것
        self.modal = None
        self.closed = False
        self._server, self._card, self._done = server, card, False
        kinds = discord.InteractionType
        self.type = kinds.component if custom_id else kinds.application_command
        self.data: dict = {"custom_id": custom_id, "values": list(values)}
        if typed is not None:
            self.type = kinds.modal_submit
            text = {"type": 4, "value": typed}
            self.data["components"] = [{"type": 18, "component": text}]
        self.client, self.extras = bot, {}
        self.created_at = at or datetime.now(UTC)  # 누른 때. 디스코드가 정한다
        self.guild, self.guild_id = server.guild, server.guild.id
        self.channel, self.channel_id = server.channel, server.channel.id
        self.user = server.members.get(user) or SimpleNamespace(id=user)
        self.permissions = discord.Permissions(
            send_messages=may_write, manage_guild=manager
        )
        self.app_permissions = mate or discord.Permissions.all()
        if dm or group_dm:
            self.guild = self.guild_id = None
            self.channel, self.channel_id = SimpleNamespace(id=user), user
        self.context = discord.app_commands.AppCommandContext(
            guild=not (dm or group_dm), dm_channel=dm, private_channel=group_dm
        )
        self.message = custom_id and SimpleNamespace(
            id=card or 70_000 + user,
            flags=SimpleNamespace(ephemeral=card is None and not dm),
            components=[],
            interaction_metadata=None,
        )
        self.response = SimpleNamespace(
            is_done=lambda: self._done,
            send_message=self._send_message,
            edit_message=self._edit_message,
            defer=self._defer,
            send_modal=self._send_modal,
        )
        self.followup = SimpleNamespace(send=self._followup)

    def _begin(self) -> None:
        assert not self._done, "첫 답은 한 번뿐이다"
        self._done = True

    async def _send_message(self, *, ephemeral=False, **message) -> None:
        assert ephemeral
        self._begin()
        self.screens.append(message)

    async def _edit_message(self, **message) -> None:
        assert self._card is None
        self._begin()
        self.screens.append(message)

    async def _defer(self) -> None:
        self._begin()

    async def _send_modal(self, modal) -> None:
        self._begin()
        self.modal = modal

    async def _followup(self, *, ephemeral=False, **message) -> None:
        assert ephemeral and self._done
        self.screens.append(message)

    async def edit_original_response(self, **message) -> None:
        assert self._done
        if self._card is None:
            self.screens.append(message)
        else:
            await self._server.edit(self._card, **message)

    async def delete_original_response(self) -> None:
        self.closed = True

    # ── 본 것 ──

    @property
    def said(self) -> str:
        """마지막으로 본 화면의 글."""
        if not self.screens:
            return ""
        screen = self.screens[-1]
        embed = screen.get("embed")
        return "\n".join(
            filter(None, [screen.get("content"), embed and embed.description])
        )

    @property
    def items(self) -> dict[str, discord.ui.Item]:
        """마지막 화면의 버튼과 메뉴. custom_id 의 셋째 마디(`make`, `day`) → 부품."""
        view = self.screens[-1].get("view") if self.screens else None
        found = (
            [i for i in view.children if getattr(i, "custom_id", None)] if view else []
        )
        return {item.custom_id.split(":")[2]: item for item in found}

    @property
    def buttons(self) -> list[str]:
        return labels(self.screens[-1].get("view")) if self.screens else []
