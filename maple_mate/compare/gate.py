"""비교를 볼 수 있는 사람인지. 볼 수 없으면 본인에게만 안내한다."""

from __future__ import annotations

from ..bot import status, texts
from ..onboarding.start import start_button
from . import people
from .context import Context, Notice

# 볼 수 없는 이유 → (글, 시작하기를 여는 버튼의 이름)
_NOTICES = {
    people.Standing.NO_KEY: (texts.COMPARE_NO_KEY, texts.START),
    people.Standing.NOT_JOINED: (texts.COMPARE_NOT_JOINED, texts.START_JOIN),
}


async def check(ctx: Context) -> Notice | None:
    standing = await people.standing(
        ctx.deps.session_factory, ctx.interaction.guild_id, ctx.me
    )
    if standing in _NOTICES:
        text, label = _NOTICES[standing]
        return Notice(status.empty(text), [start_button(label)])
    if not ctx.players:  # 시작하기를 열면 캐릭터를 다시 가져온다
        return Notice(
            status.empty(texts.COMPARE_NO_CHARACTER), [start_button(texts.RETRY)]
        )
    return None
