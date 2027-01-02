"""디스코드에 답하는 순서 (ADR-0034).

- 명령: 불러오는 중을 본인에게만 띄우고, 되면 결과를 채널에 새로 올린 뒤 지운다.
- 연 사람의 클릭은 그 메시지를 바꾸고, 남의 클릭과 이제 글을 쓸 수 없는 사람의 클릭은 본인에게만 답한다. `자세히` 와 채널에 글을 올리는 버튼은 늘 본인에게만
  새로 답한다.
- 실패와 내 값이 없는 것은 본인에게만 알린다. 채널의 카드는 그대로 둔다.
- 채널에 너무 자주 올리거나 누른 사람이 글을 쓸 수 없는 채널이면 거절하지 않고 그 카드를 본인에게만 보여 준다(#142, #150).
"""

from __future__ import annotations

import io
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import suppress
from dataclasses import replace
from datetime import datetime

import discord

from ..bot import status, texts
from ..bot.cooldowns import cooldown_embed
from ..bot.embeds import Mate, append_source, format_footer
from ..metrics import service as metrics
from ..nexon.client import KST
from ..share import button as share
from . import data, graph, ids, item, limits, luck_wait, rank, solo
from .context import Context, Notice, Screen
from .fields import FIELDS, level

log = logging.getLogger(__name__)

_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다
_MINE = {"ephemeral": True}
_LINES = 3  # 카드 밑의 글. 넘으면 뒤에서부터 뺀다

Draw = Callable[[], Awaitable[Screen | Notice]]


async def post(interaction: discord.Interaction, draw: Draw) -> None:
    """명령의 답."""
    await _loading(interaction)
    result = await _drawn(interaction, draw)
    public = isinstance(result, Screen) and not result.private
    note = None
    if public and not limits.can_write(interaction):
        note = texts.COMPARE_CLOSED
    elif public and limits.post(interaction) is not None:
        note = texts.COMPARE_ONLY_ME
    if public and note is None:
        message = _message(interaction, result)
        try:
            await interaction.followup.send(files=message.pop("attachments"), **message)
        except discord.HTTPException:
            log.warning("비교 결과를 올리지 못함", exc_info=True)
            result = _broken()
        else:
            with suppress(discord.HTTPException):  # 그 사이 본인이 닫았다
                await interaction.delete_original_response()
            deps = interaction.client.deps  # type: ignore[attr-defined]
            await metrics.count(deps.session_factory, metrics.Item.COMPARE_CARD)
            return
    await interaction.edit_original_response(**_message(interaction, result, note))


async def fill(interaction: discord.Interaction, draw: Draw) -> None:
    """부르는 쪽이 이미 띄운 본인만 보는 `불러오는 중` 을 답으로 바꾼다."""
    result = await _drawn(interaction, draw)
    await interaction.edit_original_response(**_message(interaction, result))


async def click(
    interaction: discord.Interaction,
    draw: Draw,
    *,
    apart: bool = False,
    after: tuple[str, Draw] | None = None,
) -> None:
    """버튼의 답. apart = 누가 연 메시지든 그대로 두고, 본인만 보는 새 메시지로 답한다.

    after = 내 강화 기록을 받는 중이면 다 받은 뒤에 열 화면의 (custom_id, 그리기). 없으면 누른 화면이다.
    """
    # 새 메시지로 답하는 버튼은 보던 화면을 덮지 않는다.
    button = interaction.data["custom_id"] if apart else ""
    with limits.alone(interaction, button) as free:
        if not free:
            await interaction.response.defer()
            return
        private = interaction.message.flags.ephemeral
        # 연 뒤에 글을 쓸 수 없게 된 사람은 채널의 카드를 바꾸지 못한다
        mine = _opened_by_me(interaction) and limits.can_write(interaction)
        opened = not apart and (private or mine)
        if opened:
            await interaction.response.defer()
        else:
            await _loading(interaction)
        pressed = interaction.user.id, interaction.message.id

        async def leave_and_draw() -> Screen | Notice:
            await luck_wait.leave(*pressed)
            return await draw()

        result = await _drawn(interaction, leave_and_draw)
        if luck_wait.follows(*pressed):
            return  # 너무 자주 눌러 그리지 않았다. 강화 운을 기다리는 화면은 그대로 저절로 바뀐다
        wait = result.wait if isinstance(result, Notice) else None
        if wait and after:
            interaction.extras["retry"], draw = after
        message = _message(interaction, result)
        for_me = isinstance(result, Notice) or result.private
        if opened and for_me and not private:
            files = message.pop("attachments")
            sent = await interaction.followup.send(files=files, **message, **_MINE)
        else:
            sent = await interaction.edit_original_response(**message)
        if wait:
            _follow(interaction, sent, wait, draw)
    if result.counted:
        deps = interaction.client.deps  # type: ignore[attr-defined]
        await metrics.count(deps.session_factory, result.counted)


def _follow(
    interaction: discord.Interaction,
    message: discord.WebhookMessage | discord.InteractionMessage,
    wait: luck_wait.Wait,
    draw: Draw,
) -> None:
    """본인만 보는 이 메시지를 저절로 고치다가, 다 받으면 draw 로 바꾼다."""

    async def card() -> dict | None:
        result = await _drawn(interaction, draw)
        if isinstance(result, Notice) and result.wait:
            return None
        return _message(interaction, result)

    interaction.extras[limits.AUTO] = True
    until = interaction.expires_at
    luck_wait.follow(interaction.user.id, message, wait, card, until)


def buttons(ctx: Context, screen: Screen | Notice) -> list[discord.ui.Button]:
    """비교 카드의 버튼. 첫째 줄은 분야와 아이템, 둘째 줄은 경험치 그래프, 전체 순위, 월드, 친구 초대, 링크로 공유.

    레벨 카드에는 `경험치 그래프` 가 있어, `링크로 공유하기` 가 서면 `전체 순위` 와 `친구 초대하기` 를 뺀다(#371).
    """

    # 안내에서는 다음 행동(`다시 시도`, `내 설정`)만 파랑이다
    card = isinstance(screen, Screen)
    link = _share(ctx, screen) if card else None
    crowded = link is not None and ctx.field == level.KEY

    def made() -> Iterator[discord.ui.Button | None]:
        if len(ctx.players) + len(ctx.hidden) < 2:
            if card:
                yield solo.button(ctx)
        else:
            for field in FIELDS.values():
                if field.READY:
                    world = ctx.world if field.WORLDS else None
                    yield _button(
                        field.LABEL,
                        ids.compare_id(field.KEY, world),
                        primary=card and field.KEY == ctx.field,
                    )
            yield item.button(ctx, screen)
        if card:
            yield graph.button(ctx)
            if not crowded:
                yield rank.button(ctx)
        [other] = ctx.people.keys() - {ctx.world}
        if FIELDS[ctx.field].WORLDS and ctx.people[other]:
            yield _button(other.value, ids.compare_id(ctx.field, other), row=1)
        if card and not crowded:
            yield solo.more_button(ctx)
        yield link

    return [button for button in made() if button is not None]


def _share(ctx: Context, screen: Screen) -> discord.ui.Button | None:
    """지금 값으로 나와 친구가 함께 선 카드에만 있다."""
    me = any(p.discord_user_id == ctx.me for p in screen.cast)
    if screen.outage or not me or len(screen.cast) < 2:
        return None
    world = ctx.world if FIELDS[ctx.field].WORLDS else None
    return share.button(ctx, ids.share_id(ctx.field, world))


def _button(
    label: str, custom_id: str, *, primary: bool = False, row: int = 0
) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style, row=row)


def _opened_by_me(interaction: discord.Interaction) -> bool:
    """이 메시지를 연 사람이 누른 사람인지. 소식처럼 봇이 올린 메시지에는 연 사람이 없다."""
    opened = interaction.message.interaction_metadata
    return opened is not None and opened.user.id == interaction.user.id


async def _loading(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        embed=status.loading(texts.COMPARE_LOADING), **_MINE
    )


async def _drawn(interaction: discord.Interaction, draw: Draw) -> Screen | Notice:
    """너무 자주 눌렀거나 그리다 실패하면 다시 누를 수 있는 안내로 바꾼다."""
    try:
        limits.act(interaction)
        return await draw()
    except limits.TooSoon as exc:
        return Notice(cooldown_embed(exc.retry_after), retry=True)
    except data.Unavailable as exc:
        return Notice(status.error(exc.text, mate=Mate.SLEEP), retry=True)
    except luck_wait.Waiting as exc:
        return exc.notice
    except data.Nothing as exc:
        notice = exc.notice
        return replace(notice, buttons=[*buttons(exc.ctx, notice), *notice.buttons])
    except Exception:
        log.exception("비교 화면을 그리지 못함")
        return _broken()


def _broken() -> Notice:
    return Notice(status.error(texts.BROKEN), retry=True)


def _retry(
    interaction: discord.Interaction, *, primary: bool, refresh: bool = False
) -> discord.ui.Button:
    """누른 버튼을 다시 누르는 것과 같다. 화면이 `retry` 를 남겼으면 그 버튼을, 명령이나 입력창이었으면 첫 화면을 연다.

    늘 마지막 줄에 혼자 선다. 앞의 줄이 넘치지 않게 하려는 것이다. refresh = 글자가 `새로고침` 이다.
    """
    pressed = interaction.extras.get("retry") or interaction.data.get("custom_id", "")
    if ids.split(pressed) is None:
        pressed = ids.compare_id("power", None)
    label = texts.LUCK_REFRESH if refresh else texts.RETRY
    return _button(label, ids.retry_id(pressed), primary=primary, row=2)


def _message(
    interaction: discord.Interaction, result: Screen | Notice, note: str | None = None
) -> dict:
    """edit 에 넘기는 인자. 새로 보낼 때는 attachments 를 files 로 바꾼다. note = 카드 밑 글의 첫 줄."""
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    for button in result.buttons:
        view.add_item(button)
    if result.retry:
        blue = discord.ButtonStyle.primary  # 한 화면에 하나
        taken = any(getattr(b, "style", None) is blue for b in result.buttons)
        view.add_item(_retry(interaction, primary=not taken))
    if isinstance(result, Notice):
        message = {"embed": result.embed, "attachments": [], "view": view}
        if result.wait:  # 누를 것은 회색 버튼 하나다
            message["attachments"] = [luck_wait.file(result.wait.picture)]
            view.add_item(_retry(interaction, primary=False, refresh=True))
        if result.content:
            message["content"] = result.content
        if result.picture:
            file = discord.File(io.BytesIO(result.picture), "share.png")
            result.embed.set_image(url=f"attachment://{file.filename}")
            message["attachments"] = [file]
        return message
    lines = [line for line in (note, result.outage) if line]
    lines += [*status.missing_lines(result.missing, result.percent), *result.notes]
    embed = status.notice("\n".join(lines[:_LINES]))
    embed.set_footer(text=append_source(format_footer(result.as_of, datetime.now(KST))))
    file = discord.File(io.BytesIO(result.picture), "compare.webp")
    return {"embed": embed, "attachments": [file], "view": view}
