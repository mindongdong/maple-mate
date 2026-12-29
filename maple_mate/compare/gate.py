"""비교를 볼 수 있는 사람인지. 볼 수 없으면 본인에게만 안내한다."""

from __future__ import annotations

from ..bot import status, texts
from . import people
from .context import Context, Notice

_TEXTS = {
    people.Standing.NO_KEY: texts.COMPARE_NO_KEY,
    people.Standing.NOT_JOINED: texts.COMPARE_NOT_JOINED,
}


async def check(ctx: Context) -> Notice | None:
    standing = await people.standing(
        ctx.deps.session_factory, ctx.interaction.guild_id, ctx.me
    )
    if standing in _TEXTS:
        return Notice(status.empty(_TEXTS[standing]))
    if not ctx.players:
        return Notice(status.empty(texts.COMPARE_NO_CHARACTER))
    return None
