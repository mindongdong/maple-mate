"""`링크로 공유하기` 버튼 (#371). 놓을지는 그 화면이 정한다. 누르면 `commands.show` 가 답한다.

누구의 것인지 담지 않는다. 언제나 누른 사람의 것이라 남의 이름으로 링크를 만들 길이 없다.
"""

from __future__ import annotations

import discord

from ..bot import texts
from ..compare.context import Context
from . import service


def button(ctx: Context, custom_id: str) -> discord.ui.Button | None:
    """둘째 줄에 서는 회색 버튼. 공유 링크가 꺼져 있으면 없다. custom_id 는 `ids.share_id` 나 `ids.share_brag_id`."""
    if not service.is_on(ctx.deps):
        return None
    return discord.ui.Button(
        label=texts.SHARE_BUTTON,
        custom_id=custom_id,
        style=discord.ButtonStyle.secondary,
        row=1,
    )
