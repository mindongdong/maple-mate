"""스케줄러 화면 (ADR-0036). 캐릭터 상세는 `detail.py`, 설정은 `settings/me.py` 가 만든다."""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime

import discord

from ..bot import drawing, status, texts
from ..bot.embeds import Mate, append_source, format_footer, make_embed
from ..bot.scheduler_done_card import render_scheduler_done
from ..bot.scheduler_home_card import (
    HomePlan,
    home_alt,
    left_text,
    render_scheduler_home,
)
from ..dependencies import Deps
from ..nexon.client import KST
from ..notification.dm import invite_button, is_apart, resume_button
from ..notification.service import dm_stopped
from ..onboarding.key_notice import KEY_ID, dead_key, dead_key_buttons, how_button
from ..onboarding.start import OPEN_ID as RELOAD_ID
from ..plan import card
from ..plan import service as plan
from ..plan.service import Saved
from ..registration.key_state import KeyState, key_state
from ..registration.service import has_personal_key
from . import fetch, service
from .category_filter import ALL_BUCKETS
from .service import HomeRow

HOME_ID = "mm:sch:home"
REFRESH_ID = "mm:sch:refresh"
CHARACTER_ID = "mm:sch:char"
ALERT_ID = "mm:sch:alert"
SETTINGS_ID = "mm:me:home"
VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다

_LEFT_FACE, _DONE_FACE = "E02", "E09"  # 웃음, 환호


@dataclass(frozen=True)
class Screen:
    """메시지 한 장. 새로 보낼 때는 `send`, 있는 메시지를 바꿀 때는 `edit` 의 인자를 쓴다."""

    embed: discord.Embed | None = None  # 카드 밑의 안내나 그림 없는 화면
    buttons: Sequence[discord.ui.Item] = ()
    picture: bytes | None = None
    alt: str | None = None  # 그림을 못 보는 사람을 위한 글
    content: str | None = None  # 카드 위의 글
    plan: str = ""  # 다가오는 내 일정 한 줄. 카드에 적었으면 빈 글
    plan_today: str = ""  # 정시 알림에 적을 오늘 일정 한 줄
    today: int | None = None  # 홈에서 마감이 오늘인 수. 새로 받은 카드가 아니면 None
    later: int = 0  # 그 밖에 남은 수
    weekly_bosses: int = 0  # today 가운데 오늘 밤 초기화되는 주간 보스
    monthly_bosses: int = 0  # today 가운데 오늘 밤 초기화되는 월간 보스
    outage: bool = False  # 넥슨 장애의 두 화면

    def with_line(self, line: str | None) -> Screen:
        """맨 위에 line 을 더한 화면."""
        said = "\n".join(filter(None, [line, self.content]))
        return replace(self, content=said or None)

    @property
    def _said(self) -> str | None:
        return "\n".join(filter(None, [self.content, self.plan])) or None

    def send(self) -> dict:
        embed = {} if self.embed is None else {"embed": self.embed}
        view = {"view": _view(self.buttons)} if self.buttons else {}
        file = {"file": self._file()} if self.picture else {}
        text = {"content": self._said} if self._said else {}
        return {**embed, **text, **file, **view}

    def edit(self) -> dict:
        """앞 화면의 글, 안내, 버튼, 그림은 남기지 않는다."""
        view = _view(self.buttons) if self.buttons else None
        files = [self._file()] if self.picture else []
        return {
            "content": self._said,
            "embed": self.embed,
            "attachments": files,
            "view": view,
        }

    def _file(self) -> discord.File:
        picture = io.BytesIO(self.picture)
        return discord.File(picture, "scheduler.webp", description=self.alt)


def _view(buttons: Sequence[discord.ui.Item]) -> discord.ui.View:
    view = discord.ui.View(timeout=VIEW_TIMEOUT)
    for item in buttons:
        view.add_item(item)
    return view


def button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


async def home(
    deps: Deps,
    user_id: int,
    *,
    fresh: bool = False,
    bot: discord.Client | None = None,
) -> Screen:
    """전 캐릭터의 남은 것 한 장. 캐릭터가 하나면 그 캐릭터의 할 일이다. 저장된 묶음 끄기를 적용한다.

    fresh = 넥슨에서 다시 받는다. bot = 본인이 연 화면이면 넘긴다. 알림을 보내지 못했으면 그 까닭이 나온다.
    """
    from .week import LAST_ID  # 순환 import 회피

    if not await has_personal_key(deps.session_factory, user_id):
        return await no_key(deps, user_id)
    got = await fetch.load(deps, user_id, fresh=fresh)
    if got.failed and not await has_personal_key(deps.session_factory, user_id):
        return await no_key(deps, user_id)  # 받다가 죽은 키로 드러났다
    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    rows = _rows(got, got.characters, excluded)
    to_settings = button(texts.SCHEDULER_SETTINGS, SETTINGS_ID)
    to_plan = card.new_button()
    now = datetime.now(KST)
    plans = await plan.upcoming(deps.session_factory, user_id, now)
    if not rows and got.failed:
        retry = button(texts.RETRY, REFRESH_ID, primary=True)
        buttons = [retry, to_settings, to_plan]
        return await _outage(deps, got, excluded, buttons, plans)
    refresh = button(texts.SCHEDULER_REFRESH, REFRESH_ID)
    if not rows:
        _key, wanted = got.source
        if not wanted:
            return _no_characters()
        embed = status.empty(texts.SCHEDULER_EMPTY, mate=Mate.HELLO)
        buttons = [refresh, to_settings, to_plan]
        return Screen(embed, buttons, plan=card.coming(plans, now))

    drawn = await _card(deps, got, got.characters, rows, excluded, plans)
    notes, items, apart = [], [], ""
    if len(rows) > 1 and any(row.left for row in rows):
        items.append(menu(rows))
    stopped = await dm_stopped(deps.session_factory, user_id)
    if stopped:
        notes.append(texts.ALERT_STOPPED)
        items.append(resume_button())
    elif saved is None or not saved.enabled:
        notes.append(texts.SCHEDULER_ALERT_OFF)
        items.append(button(texts.SCHEDULER_TURN_ON_ALERT, ALERT_ID, primary=True))
    if not stopped and bot and await is_apart(bot, deps.session_factory, user_id):
        apart = texts.ALERT_APART
        items.append(invite_button(bot))
    if stopped or apart:  # 메뉴와 앞의 버튼 다음 줄
        refresh.row = to_settings.row = to_plan.row = 2
    last_week = []
    if len(rows) == 1:  # 상세가 없어 그 둘째 줄이 여기에 온다
        last = f"{LAST_ID}{rows[0].ocid}"
        last_week = [card.button(texts.SCHEDULER_LAST_WEEK, last, row=2)]
        to_plan.row = 2
    notes.append(hidden(excluded))
    if got.hidden:
        notes.append(texts.SCHEDULER_HIDDEN_CHARACTERS.format(count=got.hidden))
    lines = [
        status.missing_characters(got.failed),
        apart,
        " · ".join(filter(None, notes)),
    ]
    homeworks = [c.homework for c in got.characters]
    weekly, monthly = service.bosses_due(homeworks, excluded, got.at.date())
    return Screen(
        **under("\n".join(filter(None, lines)), got.at),
        buttons=[*items, refresh, to_settings, *last_week, to_plan],
        **drawn,
        plan_today=card.coming(plans, now, today=True),
        today=sum(row.today for row in rows),
        later=sum(row.later for row in rows),
        weekly_bosses=weekly,
        monthly_bosses=monthly,
    )


def _rows(
    got: fetch.Loaded, characters: Sequence[fetch.Fetched], excluded: frozenset[str]
) -> list[HomeRow]:
    given = ((c.ocid, c.homework) for c in characters)
    return service.home_rows(given, excluded, got.at.date())


async def _card(
    deps: Deps,
    got: fetch.Loaded,
    characters: Sequence[fetch.Fetched],
    rows: Sequence[HomeRow],
    excluded: frozenset[str],
    plans: Sequence[Saved],
    *,
    badge: str | None = None,
) -> dict:
    """rows 의 카드(`Screen` 의 인자). 다 끝낸 날, 캐릭터가 하나일 때, 그 밖의 셋이 다르다.

    일정은 마지막 카드에만 자리가 있다. 나머지는 글 한 줄이다. badge = 마지막 값의 표시.
    """
    from . import detail  # 순환 import 회피

    day, done = got.at.date(), not any(row.left for row in rows)
    line = card.coming(plans, datetime.now(KST))
    if len(rows) == 1 and not done:
        [hw] = [c.homework for c in characters if c.ocid == rows[0].ocid]
        drawn = await detail.picture(deps, got, rows[0], hw, excluded, badge=badge)
        return {"picture": drawn, "plan": line}
    faces = await fetch.faces(deps, got, {row.ocid: emotion(row) for row in rows})
    if done:
        # 마지막 값으로는 축하하지 않는다
        motion = deps.config.card_motion and not badge
        drawn = await drawing.draw(
            render_scheduler_done, rows, faces, day, badge=badge, motion=motion
        )
        return {"picture": drawn, "plan": line}
    shown = [_plan(saved) for saved in plans]
    drawn = await drawing.draw(
        render_scheduler_home, rows, faces, day, badge=badge, plans=shown
    )
    return {"picture": drawn, "alt": home_alt(rows, day, shown)}


def _plan(saved: Saved) -> HomePlan:
    """홈 카드의 일정 줄에 넘기는 값."""
    people, capacity = len(saved.people), saved.plan.capacity or 0
    return HomePlan(saved.what.name, saved.plan.start_at, people, capacity, saved.alone)


async def _outage(
    deps: Deps,
    got: fetch.Loaded,
    excluded: frozenset[str],
    buttons: Sequence[discord.ui.Item],
    plans: Sequence[Saved],
) -> Screen:
    """새로 받은 것으로 그릴 캐릭터가 없다. 오늘 받아 둔 값이 있으면 그 값의 카드, 없으면 오류."""
    rows = _rows(got, got.last, excluded)  # 모두 got.at 과 같은 날의 값이다
    if not rows:
        embed = status.error(texts.SCHEDULER_UNAVAILABLE, mate=Mate.SLEEP)
        line = card.coming(plans, datetime.now(KST))
        return Screen(embed, buttons, outage=True, plan=line)
    shown = {row.ocid for row in rows}
    oldest = min(c.at for c in got.last if c.ocid in shown)
    badge = texts.SCHEDULER_STALE.format(time=f"{oldest:%H:%M}")
    drawn = await _card(deps, got, got.last, rows, excluded, plans, badge=badge)
    embed = status.notice(texts.SCHEDULER_MAINTENANCE)
    embed.set_footer(text=append_source(None))  # 기준 시각은 카드의 알약에 있다
    return Screen(embed, buttons, outage=True, **drawn)


async def turn_on_alert(deps: Deps, user_id: int, bot: discord.Client) -> Screen:
    if await has_personal_key(deps.session_factory, user_id):
        await service.turn_on(deps.session_factory, user_id)
    return await home(deps, user_id, bot=bot)


def emotion(row: HomeRow) -> str:
    return _LEFT_FACE if row.today else _DONE_FACE


def hidden(excluded: frozenset[str]) -> str:
    """끈 묶음을 알리는 글. 없으면 빈 글."""
    if not excluded:
        return ""
    kept = "·".join(bucket for bucket in ALL_BUCKETS if bucket in excluded)
    return texts.SCHEDULER_HIDDEN.format(buckets=kept)


def menu(rows: Sequence[HomeRow], *, picked: str | None = None) -> discord.ui.Select:
    """캐릭터 고르기. picked = 지금 보고 있는 캐릭터의 ocid.

    메뉴는 마크다운을 풀지 않아 이름을 그대로 넣는다(`bot/names.py`).
    """
    options = [
        discord.SelectOption(
            label=f"{row.name} · {left_text(row.today, row.later)}",
            value=row.ocid,
            default=row.ocid == picked,
        )
        for row in rows
    ]
    return discord.ui.Select(
        custom_id=CHARACTER_ID, placeholder=texts.SCHEDULER_PICK, options=options
    )


def under(text: str, at: datetime) -> dict:
    """카드에 붙는 안내와 기준 시각. 안내가 없으면 임베드 대신 카드 위의 작은 글 한 줄이다."""
    as_of = append_source(format_footer(at, datetime.now(KST)))
    if not text:
        return {"content": f"-# {as_of}"}
    embed = status.notice(text)
    embed.set_footer(text=as_of)
    return {"embed": embed}


async def no_key(deps: Deps, user_id: int) -> Screen:
    """쓸 수 있는 키가 없는 사람. 무효가 된 키면 다시 등록하는 길을, 키가 없으면 시작 화면을 보여 준다."""
    if await key_state(deps.session_factory, user_id) is KeyState.INVALID:
        return Screen(dead_key(), dead_key_buttons())
    return start()


def start() -> Screen:
    """키가 없는 사람의 첫 화면. 입력창과 그 뒤는 `onboarding/start.py` 가 잇는다."""
    embed = make_embed(
        texts.SCHEDULER_START_TITLE, texts.SCHEDULER_START, mate=Mate.HELLO
    )
    key = button(texts.KEY_REGISTER, KEY_ID, primary=True)
    return Screen(embed, [key, how_button()])


def _no_characters() -> Screen:
    """키는 있는데 저장된 캐릭터가 없다. 시작하기의 `캐릭터 없음` 과 같다."""
    reload = button(texts.START_RELOAD, RELOAD_ID, primary=True)
    other = button(texts.START_OTHER_KEY, KEY_ID)
    embed = status.empty(texts.START_NO_CHARACTER, mate=Mate.HELLO)
    return Screen(embed, [reload, other])
