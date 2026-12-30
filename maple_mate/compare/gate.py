"""비교를 볼 수 있는 사람인지. 볼 수 없으면 본인에게만 안내한다."""

from __future__ import annotations

from dataclasses import replace

from ..bot import status, texts
from ..bot.embeds import Mate
from ..onboarding.key_notice import dead_key, dead_key_buttons
from ..onboarding.start import start_button
from ..registration.key_state import KeyState, key_state
from . import data, limits, people
from .context import Context, Notice, Player, Screen
from .fields import power


async def check(ctx: Context) -> Screen | Notice | None:
    factory = ctx.deps.session_factory
    standing = await people.standing(factory, ctx.interaction.guild_id, ctx.me)
    if standing is people.Standing.NO_KEY:
        if await key_state(factory, ctx.me) is KeyState.INVALID:
            return Notice(dead_key(), dead_key_buttons())
        embed = status.empty(texts.COMPARE_NO_KEY, mate=Mate.HELLO)
        return Notice(embed, [start_button()])
    if standing is people.Standing.NOT_JOINED:
        return await _before_joining(ctx)
    if not ctx.players:  # 시작하기를 열면 캐릭터를 다시 가져온다
        embed = status.empty(texts.COMPARE_NO_CHARACTER, mate=Mate.HELLO)
        return Notice(embed, [start_button(texts.RETRY)])
    return None


async def _before_joining(ctx: Context) -> Screen | Notice:
    """내 카드와 `참여하기`. 친구는 이름도 나오지 않는다. 내 값을 못 받으면 글만 보여 준다."""
    buttons = [start_button(texts.START_JOIN)]
    if mine := await people.my_character(ctx.deps.session_factory, ctx.me):
        world, target = mine
        me = Player(**vars(target), owner=ctx.interaction.user.display_name)
        alone = replace(ctx, people={world: [me]}, world=world, joined=False)
        try:
            screen = await power.build(alone)
        except (limits.TooSoon, data.Unavailable, data.Nothing):
            pass
        else:
            return replace(screen, buttons=buttons, private=True)
    return Notice(status.empty(texts.COMPARE_NOT_JOINED, mate=Mate.HELLO), buttons)
