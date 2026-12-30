"""소식에 붙는 버튼 (ADR-0031).

고정 custom_id 라 봇이 재시작해도 동작하고(ADR-0026), 답은 모두 누른 사람만 본다(ADR-0034).
"""

from __future__ import annotations

import discord

from ..bot import texts
from ..onboarding import start

_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다


def _button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def message_view(
    compare_id: str | None = None,
    gear_id: str | None = None,
    graph_id: str | None = None,
) -> discord.ui.View:
    """모든 소식에 붙는 버튼. compare_id = `비교하기`, gear_id = `내 것과 비교`, graph_id = `30일 보기` 가 여는 화면.

    파랑은 앞의 하나다.
    """
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    if gear_id is not None:
        view.add_item(_button(texts.NEWS_GEAR, gear_id, primary=True))
    if compare_id is not None:
        view.add_item(_button(texts.NEWS_COMPARE, compare_id, primary=gear_id is None))
    if graph_id is not None:
        view.add_item(_button(texts.GRAPH_WEEKLY_MONTH, graph_id))
    view.add_item(start.settings_button())
    return view
