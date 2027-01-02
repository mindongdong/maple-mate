"""강화 운을 처음 누른 사람이 지난 1년을 받는 동안 보는 화면 (#416, ADR-0040).

본인만 보는 메시지 하나가 저절로 바뀌다가, 다 받으면 그 자리가 순위 카드가 된다. 그림은 처음과 멈추거나 다시 받기
시작할 때만 올리고, 그 밖에는 글만 고친다. 한 사람에 하나만 돈다.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

import discord

from ..bot import drawing, emojis, status, texts
from ..bot.waiting_card import render_waiting
from ..character.motion import FRAME_MS, pose_image, walk_frames
from ..history.luck import State
from ..nexon.client import KST
from . import data, luck_fill, people
from .context import Context, Notice, Player

log = logging.getLogger(__name__)

EVERY = 5.0  # 다시 보기까지(초)
# 디스코드는 누른 지 15분이 지난 답을 고치지 못하게 한다. 그보다 이만큼(초) 앞서 멈춘다
SPARE = 60.0

# 상태 → 첫 줄과 셋째 줄
_LINES = {
    State.FILLING: (texts.LUCK_FILLING, texts.LUCK_ONCE),
    State.LIMITED: (texts.LUCK_LIMITED, texts.LUCK_TOMORROW),
    State.RETRYING: (texts.LUCK_STOPPED, texts.LUCK_SOON),
    State.MAINTENANCE: (texts.LUCK_MAINTENANCE, texts.LUCK_SOON),
    State.DONE: (texts.LUCK_ALMOST, None),
}


class Waiting(Exception):
    """누른 사람의 지난 기록을 받는 중이다. 카드 대신 notice 를 본인에게만 보여 준다."""

    def __init__(self, notice: Notice) -> None:
        super().__init__()
        self.notice = notice


class View(NamedTuple):
    """화면에 적는 것. 같으면 메시지를 고치지 않는다."""

    state: State
    percent: int
    friends: int = 0  # 카드에 함께 설 친구가 모두 받는 중이면 그 수

    @property
    def walking(self) -> bool:
        return self.state in (State.FILLING, State.DONE)

    def embed(self, *, over: bool = False) -> discord.Embed:
        """over = 더 고치지 않을 마지막 글."""
        first, last = _LINES[self.state]
        if self.state is State.FILLING and self.friends:
            last = texts.LUCK_TOGETHER.format(count=self.friends)
        if over:
            last = texts.LUCK_STILL
        lit = 10 if self.state is State.DONE else self.percent // 10
        embed = status.notice(f"{first}\n{emojis.stars(lit)} **{self.percent}%**")
        return embed.set_footer(text=last)


@dataclass
class Wait:
    """한 사람이 기다리는 일. view 와 picture 는 처음 보여 줄 것이다."""

    ctx: Context
    me: Player
    friends: Sequence[int]  # 카드에 함께 설 친구들
    view: View
    picture: bytes = b""

    async def look(self) -> View | None:
        """지금의 모습. 강화 운을 껐거나 참여를 취소했거나 키가 없어졌으면 None."""
        sf, user_id = self.ctx.deps.session_factory, self.me.discord_user_id
        guild_id = self.me.guild_id
        if await people.standing(sf, guild_id, user_id) is not people.Standing.READY:
            return None
        if user_id in await people.luck_off(sf, guild_id):
            return None
        return await _look(self.ctx, self.me, self.friends)

    async def draw(self, view: View) -> bytes:
        """내 캐릭터가 불 꺼진 시상대 쪽으로 걷는 그림. 멈췄으면 서 있다."""
        deps = self.ctx.deps
        url = await data.image_url(deps, self.me)
        if view.walking:
            frames = await data.picture(walk_frames(deps.nexon, url, "E01"), [])
        else:
            pose = pose_image(deps.nexon, url, "A00", "E02")
            still = await data.picture(pose, None)
            frames = [still] if still else []
        return await drawing.draw(
            render_waiting,
            self.me.nickname,
            self.me.owner,
            frames,
            title=texts.LUCK,
            note=texts.LUCK_NOTE,
            frame_ms=FRAME_MS,
            motion=deps.config.card_motion,
        )


async def begin(ctx: Context, me: Player) -> Waiting:
    """처음 보여 줄 화면. 받기는 부르는 쪽이 이미 시작했다."""
    friends = [p.discord_user_id for p in ctx.players if p is not me and ctx.shows(p)]
    view = await _look(ctx, me, friends) or View(State.FILLING, 0)
    wait = Wait(ctx, me, friends if view.friends else (), view)
    wait.picture = await wait.draw(view)
    return Waiting(Notice(view.embed(), wait=wait))


async def _look(ctx: Context, me: Player, friends: Sequence[int]) -> View | None:
    user_id = me.discord_user_id
    got = await luck_fill.progress(ctx.deps, [user_id, *friends])
    if user_id not in got:
        return None
    mine = got.pop(user_id)
    if mine.state not in (State.DONE, State.LIMITED):
        # 받다 만 채로 남지 않게. 받는 중이면 그대로이고, 멈췄으면 1분이 지나야 다시 시작한다
        luck_fill.start(ctx.deps, user_id, once=True)
    ended = State.DONE, State.LIMITED
    together = len(got) == len(friends) and all(
        one.state not in ended for one in got.values()
    )
    return View(mine.state, mine.percent, len(friends) if together else 0)


# ── 저절로 바꾸기 ───────────────────────────────────────────────────────────

# 순위 카드를 그려 `edit` 에 넘길 인자로 준다. 아직 그릴 수 없으면 None
Card = Callable[[], Awaitable[dict | None]]


class _Watch(NamedTuple):
    message_id: int
    done: asyncio.Event
    task: asyncio.Task[None]


_watches: dict[int, _Watch] = {}  # 유저 → 지금 고치는 메시지


def follow(
    user_id: int,
    message: discord.PartialMessage,
    wait: Wait,
    card: Card,
    expires_at: datetime,
) -> None:
    """본인만 보는 이 메시지를 다 받을 때까지 고친다. 이 사람이 앞서 열어 둔 것은 그만 고친다.

    expires_at = 디스코드가 이 답을 더 고치지 못하게 하는 때. 누른 지 15분이다.
    """
    if before := _watches.get(user_id):
        before.task.cancel()
    done = asyncio.Event()
    task = asyncio.create_task(_run(message, wait, card, done, expires_at))
    watch = _watches[user_id] = _Watch(message.id, done, task)

    def ended(task: asyncio.Task[None]) -> None:
        if _watches.get(user_id) is watch:
            del _watches[user_id]

    task.add_done_callback(ended)


async def wake(user_id: int) -> None:
    """`luck_fill.on_done`. 다음에 볼 때까지 기다리지 않고 바로 순위를 낸다."""
    if watch := _watches.get(user_id):
        watch.done.set()


def follows(user_id: int, message_id: int) -> bool:
    """이 메시지를 지금 고치고 있는지."""
    watch = _watches.get(user_id)
    return watch is not None and watch.message_id == message_id


async def leave(user_id: int, message_id: int) -> None:
    """이 사람이 이 메시지의 버튼을 눌렀다. 새 화면을 덮지 않게 그만 고친다."""
    if follows(user_id, message_id):
        await _end(_watches[user_id])


async def stop() -> None:
    """봇이 꺼질 때. 고치던 것을 모두 그만둔다."""
    await asyncio.gather(*map(_end, list(_watches.values())))


async def _end(watch: _Watch) -> None:
    watch.task.cancel()
    await asyncio.wait([watch.task])


async def _run(
    message: discord.PartialMessage,
    wait: Wait,
    card: Card,
    done: asyncio.Event,
    expires_at: datetime,
) -> None:
    clock = asyncio.get_running_loop().time
    left = (expires_at - datetime.now(KST)).total_seconds() - SPARE
    until, shown = clock() + left, wait.view
    if shown.state is State.DONE:
        done.set()
    while True:
        try:
            await asyncio.wait_for(done.wait(), EVERY)
        except TimeoutError:
            pass
        done.clear()
        try:
            if clock() >= until:
                if shown.state is State.FILLING:
                    await message.edit(embed=shown.embed(over=True))
                return
            with drawing.patient():  # 다시 누를 사람이 없다
                view = await wait.look()
                if view and view != shown:
                    await message.edit(**await _changed(wait, shown, view))
                    shown = view
                if view and view.state is State.LIMITED:
                    return  # 내일까지 바뀔 것이 없다
                if view is None or await _counted(wait, view):
                    if (edited := await card()) is not None:
                        await message.edit(**edited)
                        return
        except discord.HTTPException as exc:
            # 본인이 닫았거나 15분이 지났다. 너무 잦거나(429) 디스코드가 잠깐 아프면 다음에 다시 고친다
            if exc.status != 429 and exc.status < 500:
                return
        except Exception as exc:  # DB 오류의 원문에는 계정 식별자와 기록이 들어 있다
            log.warning("강화 운을 기다리는 화면을 고치지 못함: %s", type(exc).__name__)


async def _changed(wait: Wait, shown: View, view: View) -> dict:
    """`edit` 에 넘길 인자. 첨부를 넘기지 않으면 앞의 그림이 그대로 남는다."""
    edited = {"embed": view.embed()}
    if view.walking != shown.walking:
        edited["attachments"] = [file(await wait.draw(view))]
    return edited


async def _counted(wait: Wait, view: View) -> bool:
    """다 받았으면 내 운을 계산한다. 값이나 값이 없는 이유가 나왔으면 참."""
    if view.state is not State.DONE:
        return False
    got = await data.refresh(wait.ctx.deps, wait.me, "luck", background=True)
    return got.value is not status.Missing.LOADING


def file(picture: bytes) -> discord.File:
    return discord.File(io.BytesIO(picture), "luck.webp")
