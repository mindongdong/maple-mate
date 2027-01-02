"""문의의 답 (#161) — `답 대기` 이슈의 답 라벨을 읽어 정해 둔 문구를 DM 으로 보낸다.

DM 에 나가는 글은 `texts.CS_ANSWERS` 뿐이다. 이슈의 본문과 댓글, 표에 없는 라벨은 쓰지 않는다. 답은 문의
하나에 한 번이다. 보내기 전에 `전달 실패` 로 적어 두고 보낸 뒤 `답함` 으로 바꾸므로, 중간에 멈춰도 두 번 가지
않는다.
"""

from __future__ import annotations

import logging

import discord

from ..bot import texts
from ..bot.embeds import make_embed
from ..config import Cs
from ..dependencies import Deps
from . import github, intake, table

log = logging.getLogger(__name__)

_VIEW_TIMEOUT = 900.0


def _message(names: list[str]) -> dict:
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    for name in names:
        row = len(view.children) // 2  # 셋이 한 줄이면 휴대폰에서 잘린다(#404)
        if name in table.LINKS:
            title, page, anchor = table.LINKS[name]
            url = f"{intake.SITE}/{page}#{anchor}"
            view.add_item(discord.ui.Button(label=title, url=url, row=row))
        elif name == "more":
            view.add_item(intake.open_button())
    lines = "\n".join(texts.CS_ANSWERS[name] for name in names)
    embed = make_embed(texts.CS_ANSWER_TITLE, lines)
    return {"embed": embed} | ({"view": view} if view.children else {})


async def _send(bot: discord.Client, user_id: int, message: dict) -> bool:
    """`bot/dm.py` 는 못 보낸 유저의 ID 를 로그에 적어 쓰지 않는다."""
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await user.send(**message)
    except Exception as exc:  # 한 사람의 오류가 다음 문의를 막지 않는다
        log.warning("문의의 답을 보내지 못함: %s", type(exc).__name__)
        return False
    return True


async def run_answers_job(bot: discord.Client, deps: Deps) -> None:
    """GitHub 이 거절한 문의가 있으면 나머지를 마치고 예외로 끝난다. 이어지면 늦은 잡으로 장애 채널에 알려진다."""
    cs = deps.config.cs
    if cs is None or bot.discord_state() != "ok":
        return
    refused = None
    for issue in await github.find(cs, table.CS, table.WAITING):
        try:
            await _answer(bot, cs, issue)
        except github.Refused as exc:
            refused = exc
    if refused:
        raise refused


async def _answer(bot: discord.Client, cs: Cs, issue: dict) -> None:
    labels = [label["name"] for label in issue["labels"]]
    names = [n for n in texts.CS_ANSWERS if f"{table.ANSWER}{n}" in labels]
    names = names[: table.MAX_ANSWERS] or [table.LATER]
    kept = [label for label in labels if label != table.WAITING]
    number, user_id = issue["number"], table.owner_of(issue["body"])
    await github.change(cs, number, [*kept, table.FAILED])
    if user_id is None or not await _send(bot, user_id, _message(names)):
        return
    # 운영자가 볼 문의는 열어 둔다
    close = table.LATER not in names
    await github.change(cs, number, [*kept, table.DONE], close=close)
