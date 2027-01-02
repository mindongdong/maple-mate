"""내 설정 `mm:me:*` — 캐릭터, 알림, 참여, API 키 (ADR-0034 결정 11·13, #111). 봇 DM 에서는 스케줄러의 설정.

본인만 보는 메시지 한 장이 칸마다 바뀐다. 누른 사람만 다루므로 남의 소식이나 환영 메시지의 버튼을 누르거나
남을 우클릭해도 내 설정이 열린다. 켜고 끄는 버튼은 "이 값으로 바꾼다" 를 담아 두 번 눌러도 결과가 같다.
칸을 만드는 함수(`home`, `characters`, `alerts`, `joining`, `key`)는 메시지를 바꾸는 인자를 돌려준다.
봇 DM 에서는(in_dm) 누른 메시지를 바꾸고 참여, 서버 설정, 대표 바꾸기, 내 캐릭터 레벨·전투력이 없다. 저장하는 값은
서버와 같다(ADR-0036 결정 12·13·15, #184).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from functools import partial

import discord
from discord import app_commands

from ..bot import cooldowns, status, texts
from ..bot.embeds import Mate, make_embed
from ..bot.names import safe_name
from ..bot.scope import in_bot_dm, in_uninvited_guild
from ..compare import data as compare_data
from ..compare import item, limits, luck_fill
from ..compare.fields import FIELDS
from ..dependencies import Deps
from ..metrics import service as metrics
from ..mychar.commands import handle_my_exp, handle_my_spec
from ..news import service as news
from ..news.models import NewsMember
from ..nexon.client import KST
from ..notification import service as notification
from ..notification.dm import (
    RESUME_COOLDOWN,
    RESUME_ID,
    Delivery,
    invite_button,
    is_apart,
    resume,
    resume_answer,
    resume_button,
)
from ..onboarding.key_notice import (
    KEY_ID,
    again_button,
    dead_key,
    dead_key_buttons,
    show_merge_notice,
)
from ..onboarding.start import (
    OPEN_ID,
    SETTINGS_ID,
    Step,
    _button,
    _safely,
    _screen,
    _show,
    _switch,
    _too_soon,
    _wait,
    start_button,
)
from ..onboarding.welcome import TUTORIAL_URL
from ..registration import service
from ..registration.commands import render_list
from ..registration.key_state import KeyState, key_info, key_state
from ..registration.realm import Realm
from ..scheduler import fetch
from ..scheduler import service as scheduler
from ..scheduler.category_filter import (
    BUCKET_BOSS,
    BUCKET_DAILY,
    BUCKET_GUILD,
    BUCKET_WEEKLY,
    is_all_excluded,
)
from ..scheduler.commands import open_button
from ..scheduler.home import HOME_ID as SCHEDULER_ID
from ..scheduler.home import Screen, no_key
from ..share import service as share
from ..share.models import ShareLink
from .server import HOME_ID as SERVER_ID
from .server import PREFIX as SERVER_PREFIX

PREFIX = "mm:me:"
HOME_ID = SETTINGS_ID
CHARACTER_ID, ALERT_ID = "mm:me:char", "mm:me:alert"
JOIN_ID, API_KEY_ID = "mm:me:join", "mm:me:key"
HOUR_ID, BUCKET_ID = "mm:me:alert:hour", "mm:me:alert:show"
SCHEDULER_SHOW_ID = "mm:me:alert:chars"
REPRESENTATIVE_ID, SHOW_ID = "mm:me:char:rep", "mm:me:char:show"
LEVEL_ID, POWER_ID = "mm:me:char:level", "mm:me:char:power"
LEAVE_ID, PICK_ID = "mm:me:join:leave", "mm:me:join:pick"
SHARE_ID, SHARE_PICK_ID = "mm:me:share", "mm:me:share:pick"
SHARE_CLEAR_ID, SHARE_CLEAR_YES_ID = "mm:me:share:clear", "mm:me:share:clear:yes"
DELETE_ID, DELETE_YES_ID = "mm:me:key:delete", "mm:me:key:delete:yes"
# 봇 DM 에 없는 것의 앞부분
_NOT_IN_DM = (JOIN_ID, SHARE_ID, REPRESENTATIVE_ID, LEVEL_ID, POWER_ID)

_AUTO = "auto"  # `대표 캐릭터 바꾸기` 의 자동. 넥슨의 ocid 와 겹치지 않는다
_MENU_LIMIT = 25  # 디스코드 선택 메뉴의 항목 상한
_LOOKS_FOR = 300.0
_HOURS = {str(hour): hour for hour in range(24)}  # 메뉴의 값 → 시각
_BUCKETS = {  # 메뉴의 값 → 묶음
    "daily": BUCKET_DAILY,
    "weekly": BUCKET_WEEKLY,
    "boss": BUCKET_BOSS,
    "guild": BUCKET_GUILD,
}
_COLUMNS = {  # 참여 칸의 메뉴의 값 → `news_member` 의 칼럼
    "luck": "luck_shown",
    "enhance": "enhance_news",
    "destroy": "destroy_news",
    "achievement": "achievement_news",
}

_PICTURE_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER)
_LEVEL_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SPEC_PER)
_POWER_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SPEC_PER)
# 넥슨을 부르는 버튼은 비교 화면과 같은 유저별·서버별 한도를 함께 쓴다(#142).
_MY_LIMIT, *_MORE_LIMITS = limits._ACTIONS

# 유저 → (받기 시작한 시각, 캐릭터 그림). 칸을 오가거나 메뉴를 고를 때 넥슨을 다시 부르지 않는다.
_looks: dict[int, tuple[float, dict]] = {}


# ── 부품 ────────────────────────────────────────────────────────────────────

_grey = partial(_button, primary=False)


def _red(label: str, custom_id: str) -> discord.ui.Button:
    style = discord.ButtonStyle.danger
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def _back(custom_id: str = HOME_ID) -> discord.ui.Button:
    return _grey(texts.BACK, custom_id)


def _rows(*rows: tuple[str, str]) -> str:
    return "\n".join(f"**{label}**　{value}" for label, value in rows)


def _level(character: service.CharacterInfo) -> str:
    return "" if character.level is None else f" Lv.{character.level}"


_KEY_STATES = {
    KeyState.NONE: texts.ME_KEY_NONE,
    KeyState.INVALID: texts.ME_KEY_INVALID,
    KeyState.READY: texts.ME_KEY_OK,
}


def _needs_key(state: KeyState, text: str, back: str = HOME_ID, *, in_dm: bool) -> dict:
    """쓸 수 있는 키가 없어 열 수 없는 칸. text = 키를 등록한 적이 없는 사람에게 하는 말."""
    if state is KeyState.INVALID:
        return _screen(dead_key(), [*dead_key_buttons(), _back(back)])
    start = _button(texts.KEY_REGISTER, KEY_ID) if in_dm else start_button()
    return _screen(status.empty(text, mate=Mate.HELLO), [start, _back(back)])


# ── 내 설정 ─────────────────────────────────────────────────────────────────


async def _alerts_on(deps: Deps, user_id: int) -> dict[str, bool]:
    """알림의 종류(`texts.ME_ALERTS`) → 켜졌는지."""
    kinds = await notification.dm_kinds(deps.session_factory, user_id)
    saved = await scheduler.get_subscription(deps.session_factory, user_id)
    return {
        "sch": saved is not None and saved.enabled,
        "sunday": notification.KIND_SUNDAY in kinds,
        "notice": notification.KIND_NOTICE in kinds,
    }


async def home(deps: Deps, interaction: discord.Interaction) -> dict:
    sf, me, guild_id = deps.session_factory, interaction.user.id, interaction.guild_id
    mine = await service.get_characters(sf, me)
    state = await key_state(sf, me)
    on = await _alerts_on(deps, me)

    character = _rows((texts.ME_CHARACTER, texts.ME_CHARACTER_NONE))
    if mine:
        top = next(c for c in mine if c.is_representative)
        name = f"{safe_name(top.nickname)}{_level(top)}"
        character = texts.ME_CHARACTER_SUMMARY.format(name=name, count=len(mine))
    joined = texts.ME_JOIN_SUMMARY_NONE
    if await news.is_member(sf, guild_id, me):
        ready = state is KeyState.READY
        joined = texts.ME_JOIN_SUMMARY if ready else texts.ME_JOIN_SUMMARY_PAUSED
    alerts_on = [label for kind, label in texts.ME_ALERTS.items() if on[kind]]
    rows = [  # 아래 버튼과 같은 차례
        (texts.ME_ALERT, ", ".join(alerts_on) or texts.ME_OFF),
        (texts.ME_JOIN, joined),
        (texts.ME_KEY, _KEY_STATES[state]),
    ]
    buttons = [
        _grey(texts.ME_CHARACTER, CHARACTER_ID),
        _grey(texts.ME_ALERT, ALERT_ID),
        _grey(texts.ME_JOIN, JOIN_ID),
        _grey(texts.ME_KEY, API_KEY_ID),
    ]
    if (shared := await _shared(deps, guild_id, me)) is not None:
        count = len(shared[1])
        opened = texts.ME_SHARE_SUMMARY.format(count=count)
        rows.append((texts.ME_SHARE, opened if count else texts.ME_SHARE_SUMMARY_NONE))
        links = _grey(texts.ME_SHARE, SHARE_ID)
        links.row = 1
        buttons.append(links)
    text = f"{character}\n\n{_rows(*rows)}"
    if await notification.dm_stopped(sf, me):
        text = f"{text}\n\n{texts.ALERT_STOPPED}"
        again = resume_button()
        again.row = 1
        buttons.append(again)
    if interaction.permissions.manage_guild:
        if await news.needs_channel(sf, guild_id):
            text = f"{text}\n\n{texts.SERVER_PICK_AGAIN}"
        if await news.is_stopped(sf, guild_id):
            text = f"{text}\n\n{texts.NEWS_STOPPED}"
        if await news.channel_unset(sf, guild_id):
            text = f"{text}\n\n{texts.SERVER_NEWS_UNSET}"
        server = _grey(texts.SERVER, SERVER_ID)
        server.row = 1
        buttons.append(server)
    return _screen(make_embed(texts.ME, text), buttons)


async def dm_home(deps: Deps, user_id: int, bot: discord.Client) -> dict:
    """봇 DM 의 `설정`."""
    sf = deps.session_factory
    count = len(await service.get_characters(sf, user_id))
    on = await _alerts_on(deps, user_id)
    names = dict(texts.ME_ALERTS)
    if on["sch"]:
        saved = await scheduler.get_subscription(sf, user_id)
        names["sch"] = texts.ME_ALERT_DAILY.format(
            name=names["sch"], time=_clock(saved.hour)
        )
    alerts_on = [name for kind, name in names.items() if on[kind]]
    character = texts.ME_CHARACTER_COUNT.format(count=count)
    text = _rows(
        (texts.ME_ALERT, ", ".join(alerts_on) or texts.ME_OFF),
        (texts.ME_CHARACTER, character if count else texts.ME_CHARACTER_NONE),
        (texts.ME_KEY, _KEY_STATES[await key_state(sf, user_id)]),
    )
    buttons = [
        _grey(texts.ME_ALERT, ALERT_ID),
        _grey(texts.ME_CHARACTER, CHARACTER_ID),
        _grey(texts.ME_KEY, API_KEY_ID),
        _grey(texts.SCHEDULER_BACK, SCHEDULER_ID),
    ]
    if await notification.dm_stopped(sf, user_id):
        text = f"{text}\n\n{texts.ALERT_STOPPED}"
        again = resume_button()
        again.row = 1
        buttons.append(again)
    elif await is_apart(bot, sf, user_id):
        text = f"{texts.ALERT_APART}\n\n{text}"
        invite = invite_button(bot)
        invite.row = 1
        buttons.append(invite)
    buttons.append(
        discord.ui.Button(label=texts.WELCOME_GUIDE, url=TUTORIAL_URL, row=1)
    )
    return _screen(make_embed(texts.SCHEDULER_SETTINGS, text), buttons)


# ── 캐릭터 ──────────────────────────────────────────────────────────────────


def _option(character: service.CharacterInfo, **kwargs) -> discord.SelectOption:
    """메뉴는 마크다운을 풀지 않아 `safe_name` 을 쓰지 않는다."""
    detail = " · ".join(filter(None, [_level(character).strip(), character.world]))
    return discord.SelectOption(
        label=character.nickname,
        value=character.ocid,
        description=detail or None,
        **kwargs,
    )


def _representative_menu(mine: Sequence[service.CharacterInfo]) -> discord.ui.Select:
    auto = discord.SelectOption(
        label=texts.ME_REPRESENTATIVE_AUTO,
        value=_AUTO,
        description=texts.ME_REPRESENTATIVE_AUTO_NOTE,
    )
    return discord.ui.Select(
        custom_id=REPRESENTATIVE_ID,
        placeholder=texts.ME_REPRESENTATIVE,
        options=[auto, *(_option(c) for c in mine[: _MENU_LIMIT - 1])],
    )


def _show_menu(everyone: Sequence[service.CharacterInfo]) -> discord.ui.Select:
    """뺀 캐릭터를 포함해 레벨이 높은 25개. 지금 보이는 캐릭터가 골라져 있고 하나는 남긴다."""
    options = [_option(c, default=not c.excluded) for c in everyone[:_MENU_LIMIT]]
    return discord.ui.Select(
        custom_id=SHOW_ID,
        placeholder=texts.ME_SHOW,
        min_values=1,
        max_values=len(options),
        options=options,
    )


def _my_looks(user_id: int) -> dict:
    """받아 둔 캐릭터 그림. 오래된 것은 모두 버린다."""
    now = time.monotonic()
    for uid in [u for u, (at, _) in _looks.items() if now - at > _LOOKS_FOR]:
        del _looks[uid]
    return _looks.setdefault(user_id, (now, {}))[1]


async def characters(deps: Deps, user_id: int, *, in_dm: bool = False) -> dict:
    """`불러오는 중` 을 띄운 뒤에 부른다. 그림이 없는 캐릭터만 넥슨에서 받는다."""
    sf = deps.session_factory
    everyone = await service.get_characters(sf, user_id, with_excluded=True)
    if not everyone:
        state = await key_state(sf, user_id)
        if state is not KeyState.READY:
            return _needs_key(state, texts.ME_CHARACTER_NO_KEY, in_dm=in_dm)
        again = start_button(texts.START_RELOAD)
        embed = status.empty(texts.ME_CHARACTER_EMPTY, mate=Mate.HELLO)
        return _screen(embed, [again, _back()])
    mine = [c for c in everyone if not c.excluded]
    items: list[discord.ui.Item] = [_show_menu(everyone), _back()]
    if mine and not in_dm:
        back = _back()
        back.row = 3  # 메뉴 둘과 앞의 두 버튼 다음 줄
        items = [
            _representative_menu(mine),
            _show_menu(everyone),
            _grey(texts.ME_LEVEL, LEVEL_ID),
            _grey(texts.ME_POWER, POWER_ID),
            back,
        ]
    note = texts.ME_CHARACTER_NOTE_DM if in_dm else texts.ME_CHARACTER_NOTE
    return _screen(
        make_embed(description=note),
        items,
        await render_list(deps, mine, _my_looks(user_id)),
    )


async def _loading(interaction: discord.Interaction) -> None:
    await _show(interaction, _screen(status.loading(texts.START_LOADING)))


async def _show_characters(deps: Deps, interaction: discord.Interaction) -> None:
    in_dm = in_bot_dm(interaction)
    await _show(interaction, await characters(deps, interaction.user.id, in_dm=in_dm))


async def _open_characters(deps: Deps, interaction: discord.Interaction) -> None:
    me = interaction.user.id
    mine = await service.get_characters(deps.session_factory, me)
    limit = [cooldowns.DRAWS]
    if any(c.ocid not in _my_looks(me) for c in mine):  # 넥슨에서 받는다
        limit = [_PICTURE_COOLDOWN, _MY_LIMIT, *_MORE_LIMITS]
    if await _too_soon(interaction, limit[0], CHARACTER_ID, *limit[1:]):
        return
    await _loading(interaction)
    await _show_characters(deps, interaction)


async def _picked_too_often(interaction: discord.Interaction) -> bool:
    """고를 때마다 그림이 없는 캐릭터를 넥슨에 다시 묻는다. 너무 잦으면 저장하기 전에 안내하고 True."""
    return await _too_soon(interaction, _MY_LIMIT, CHARACTER_ID, *_MORE_LIMITS)


async def _pick_representative(deps: Deps, interaction: discord.Interaction) -> None:
    if await _picked_too_often(interaction):
        return
    me = interaction.user.id
    values = interaction.data.get("values") or []
    await _loading(interaction)
    if values == [_AUTO]:
        await service.reset_representative(deps.session_factory, me)
    elif len(values) == 1:  # 보이는 내 캐릭터가 아니면 바뀌지 않는다
        await service.set_representative(deps.session_factory, me, values[0])
    await _show_characters(deps, interaction)


def _offered(interaction: discord.Interaction, custom_id: str) -> set[str]:
    """누른 메시지의 메뉴에 있던 값들."""
    return {
        option.value
        for row in interaction.message.components
        for item in row.children
        if item.custom_id == custom_id
        for option in item.options
    }


async def _pick_shown(deps: Deps, interaction: discord.Interaction) -> None:
    """누른 메뉴에 있던 캐릭터만 바꾼다. 메뉴를 띄운 뒤 매일 갱신이 넣은 캐릭터를 빼지 않기 위해서다."""
    if await _picked_too_often(interaction):
        return
    me = interaction.user.id
    offered = _offered(interaction, SHOW_ID)
    chosen = interaction.data.get("values") or []
    await _loading(interaction)
    await service.show_characters(deps.session_factory, me, offered, chosen)
    fetch.forget(me, same_key=True)
    await _show_characters(deps, interaction)


async def _compare_mine(
    cooldown: cooldowns.ComponentCooldown,
    again: str,
    handler,
    deps: Deps,
    interaction: discord.Interaction,
) -> None:
    """내 캐릭터끼리의 그래프나 카드를 본인만 보이는 새 메시지로 연다. 캐릭터 칸은 그대로 둔다."""
    with limits.alone(interaction, again) as free:
        if not free:  # 앞의 것을 아직 만들고 있다
            await interaction.response.defer()
            return
        retry_after = cooldowns.first_wait(
            interaction, cooldown, _MY_LIMIT, *_MORE_LIMITS
        )
        if retry_after is None:
            try:
                await handler(deps, interaction)
                return
            except cooldowns.TooSoon as exc:  # 그림의 줄이 길다
                retry_after = exc.retry_after
    wait = _wait(retry_after, again)
    wait = {"embed": wait["embed"], "view": wait["view"], "ephemeral": True}
    if interaction.response.is_done():
        await interaction.followup.send(**wait)
    else:
        await interaction.response.send_message(**wait)


async def _my_level(deps: Deps, interaction: discord.Interaction) -> None:
    await handle_my_exp(deps, interaction)


async def _my_power(deps: Deps, interaction: discord.Interaction) -> None:
    await handle_my_spec(deps, interaction, [])


# ── 알림 ────────────────────────────────────────────────────────────────────


def _hour_menu(picked: int) -> discord.ui.Select:
    options = [
        discord.SelectOption(label=_clock(hour), value=value, default=hour == picked)
        for value, hour in _HOURS.items()
    ]
    return discord.ui.Select(
        custom_id=HOUR_ID, placeholder=texts.ME_ALERT_HOUR, options=options, row=1
    )


def _bucket_menu(excluded: frozenset[str]) -> discord.ui.Select:
    options = [
        discord.SelectOption(label=name, value=value, default=name not in excluded)
        for value, name in _BUCKETS.items()
    ]
    return discord.ui.Select(
        custom_id=BUCKET_ID,
        placeholder=texts.ME_ALERT_SHOW,
        min_values=1,
        max_values=len(options),
        options=options,
        row=2,
    )


def _scheduler_menu(
    top: Sequence[service.CharacterInfo], shown: Sequence[service.CharacterInfo]
) -> discord.ui.Select:
    """스케줄러에서만 빼는 메뉴. 비교에서도 뺀 캐릭터는 없다."""
    options = [_option(c, default=c in shown) for c in top]
    return discord.ui.Select(
        custom_id=SCHEDULER_SHOW_ID,
        placeholder=texts.ME_ALERT_CHARACTERS,
        min_values=1,
        max_values=len(options),
        options=options,
        row=3,
    )


def _clock(hour: int) -> str:
    return f"{hour:02}:00"


async def alerts(
    deps: Deps, user_id: int, bot: discord.Client, *, in_dm: bool = False
) -> dict:
    on = await _alerts_on(deps, user_id)
    saved = await scheduler.get_subscription(deps.session_factory, user_id)
    hour = saved.hour if saved else scheduler.DEFAULT_HOUR
    excluded = saved.excluded if saved else frozenset()
    switches = [
        _switch(label, f"{ALERT_ID}:{kind}", on[kind])
        for kind, label in texts.ME_ALERTS.items()
    ]
    menus = [_hour_menu(hour), _bucket_menu(excluded)]
    links = [] if in_dm else [open_button(texts.SCHEDULER_OPEN_IN_DM)]
    links.append(_back())
    guide = texts.ME_ALERT_GUIDE
    if await notification.dm_stopped(deps.session_factory, user_id):
        # DM 을 받지 못하는 동안에는 `DM에서 스케줄러 열기` 를 뺀다. 한 줄에 다 들어가지도 않는다
        links = [resume_button(), _back()]
        guide = f"{texts.ALERT_STOPPED}\n\n{guide}"
    elif in_dm and await is_apart(bot, deps.session_factory, user_id):
        links.insert(0, invite_button(bot))
        guide = f"{texts.ALERT_APART}\n\n{guide}"
    for link in links:
        link.row = 4
    # 메뉴에는 제목 자리가 없어 지금 값을 이름과 함께 글로도 적는다
    shown = ", ".join(name for name in _BUCKETS.values() if name not in excluded)
    picked = [(texts.ME_ALERT_HOUR, _clock(hour)), (texts.ME_ALERT_SHOW, shown)]
    note = texts.ME_ALERT_SHOW_NOTE
    top, kept = scheduler.in_scheduler(
        await service.get_characters(deps.session_factory, user_id)
    )
    has_key = await key_state(deps.session_factory, user_id) is not KeyState.NONE
    if has_key and len(top) > 1:
        menus.append(_scheduler_menu(top, kept))
        count = texts.ME_ALERT_CHARACTERS_COUNT.format(total=len(top), count=len(kept))
        picked.append((texts.ME_ALERT_CHARACTERS, count))
        note = texts.ME_ALERT_CHARACTERS_NOTE
    text = f"{guide}\n\n{_rows(*picked)}\n{note}"
    embed = make_embed(texts.ME_ALERT_TITLE, text)
    return _screen(embed, [*switches, *menus, *links])


async def _open_alerts(deps: Deps, interaction: discord.Interaction) -> None:
    me, in_dm = interaction.user.id, in_bot_dm(interaction)
    screen = await alerts(deps, me, interaction.client, in_dm=in_dm)
    await _show(interaction, screen)


async def _set_scheduler(
    on: bool, deps: Deps, interaction: discord.Interaction
) -> None:
    sf, me = deps.session_factory, interaction.user.id
    if on:
        state = await key_state(sf, me)
        if state is not KeyState.READY:
            in_dm = in_bot_dm(interaction)
            text = texts.ME_ALERT_NEEDS_KEY
            screen = _needs_key(state, text, ALERT_ID, in_dm=in_dm)
            await _show(interaction, screen)
            return
        await scheduler.turn_on(sf, me)
    else:
        await scheduler.clear_subscription(sf, discord_user_id=me)
    await _open_alerts(deps, interaction)


async def _pick_hour(deps: Deps, interaction: discord.Interaction) -> None:
    values = interaction.data.get("values") or []
    if len(values) == 1 and values[0] in _HOURS:
        hour = _HOURS[values[0]]
        await scheduler.set_hour(deps.session_factory, interaction.user.id, hour)
    await _open_alerts(deps, interaction)


async def _pick_buckets(deps: Deps, interaction: discord.Interaction) -> None:
    """고르지 않은 묶음을 숨긴다. 모르는 값이 섞였거나 하나도 남지 않으면 바꾸지 않는다."""
    values = interaction.data.get("values") or []
    chosen = {_BUCKETS.get(value) for value in values}
    excluded = frozenset(_BUCKETS.values()) - chosen
    known = None not in chosen and len(chosen) == len(values)
    if known and not is_all_excluded(excluded):
        me = interaction.user.id
        await scheduler.set_excluded(deps.session_factory, me, excluded)
    await _open_alerts(deps, interaction)


async def _pick_in_scheduler(deps: Deps, interaction: discord.Interaction) -> None:
    """누른 메뉴에 있던 캐릭터만 바꾼다. 스케줄러에서만 빠지고 비교와 소식은 그대로다."""
    me = interaction.user.id
    offered = _offered(interaction, SCHEDULER_SHOW_ID)
    chosen = interaction.data.get("values") or []
    await service.show_in_scheduler(deps.session_factory, me, offered, chosen)
    fetch.forget(me, same_key=True)
    await _open_alerts(deps, interaction)


async def _set_alert(
    kind: str, on: bool, deps: Deps, interaction: discord.Interaction
) -> None:
    change = notification.subscribe_dm if on else notification.unsubscribe_dm
    await change(deps.session_factory, interaction.user.id, kind)
    await _open_alerts(deps, interaction)


async def _resume(deps: Deps, interaction: discord.Interaction) -> None:
    if await _too_soon(interaction, RESUME_COOLDOWN, RESUME_ID):
        return
    await _show(interaction, _screen(status.loading(texts.ALERT_RESUMING)))
    delivery = await resume(
        interaction.client, deps.session_factory, interaction.user.id
    )
    buttons = [_grey(texts.SCHEDULER_ALERT_SETTINGS, ALERT_ID)]
    if delivery is not Delivery.SENT:
        buttons.insert(0, _button(texts.RETRY, RESUME_ID))
    await _show(interaction, _screen(resume_answer(delivery), buttons))


# ── 참여 ────────────────────────────────────────────────────────────────────


def _columns(deps: Deps) -> dict[str, str]:
    """참여 칸에서 켜고 끄는 것. 업적 소식을 닫으면(`GAME_ACHIEVEMENTS=0`) 그것만 없다."""
    closed = set() if deps.config.game_achievements else {"achievement"}
    return {kind: column for kind, column in _COLUMNS.items() if kind not in closed}


def _join_menu(on: dict[str, bool]) -> discord.ui.Select:
    """버튼 넷으로 두면 휴대폰에서 글자가 잘린다(#404)."""
    options = [
        discord.SelectOption(
            label=texts.ME_JOIN_SWITCHES[kind],
            value=kind,
            description=texts.ME_JOIN_NOTES[kind],
            default=value,
        )
        for kind, value in on.items()
    ]
    return discord.ui.Select(
        custom_id=PICK_ID,
        placeholder=texts.ME_JOIN_PICK,
        required=False,
        min_values=0,
        max_values=len(options),
        options=options,
    )


async def joining(deps: Deps, guild_id: int, user_id: int) -> dict:
    """참여는 시작하기의 동의 화면에서만 한다. 여기서는 그 화면을 열거나 취소한다."""
    sf = deps.session_factory
    member = await news.get_member(sf, guild_id, user_id)
    if member is None:
        embed = make_embed(description=texts.ME_NOT_JOINED)
        return _screen(embed, [start_button(texts.START_JOIN), _back()])
    on = {kind: getattr(member, column) for kind, column in _columns(deps).items()}
    items = [_grey(texts.ME_LEAVE, LEAVE_ID), _back()]
    text = texts.ME_JOINED
    state = await key_state(sf, user_id)
    if state is not KeyState.READY:
        text = texts.ME_JOIN_PAUSED
        dead = state is KeyState.INVALID
        items.insert(0, again_button() if dead else start_button())
    if deps.config.game_achievements:
        text = f"{text}\n{texts.ME_JOIN_ACHIEVEMENT}"
    # 메뉴에는 제목 자리가 없어 지금 값을 이름과 함께 글로도 적는다
    now = _rows(
        *(
            (texts.ME_JOIN_SWITCHES[kind], texts.ME_ON if value else texts.ME_OFF)
            for kind, value in on.items()
        )
    )
    embed = make_embed(description=f"{text}\n\n{now}")
    return _screen(embed, [_join_menu(on), *items])


async def _open_joining(deps: Deps, interaction: discord.Interaction) -> None:
    screen = await joining(deps, interaction.guild_id, interaction.user.id)
    await _show(interaction, screen)


async def _pick_joining(deps: Deps, interaction: discord.Interaction) -> None:
    """고른 것은 켜고, 그 메뉴에 있었는데 고르지 않은 것은 끈다. 모르는 값이 섞였으면 바꾸지 않는다."""
    chosen = set(interaction.data.get("values") or [])
    offered = _offered(interaction, PICK_ID)
    values = {
        column: kind in chosen
        for kind, column in _columns(deps).items()
        if kind in offered
    }
    if values and chosen <= _COLUMNS.keys():
        await news.set_history_news(
            deps.session_factory, interaction.guild_id, interaction.user.id, **values
        )
        if values.get("luck_shown"):
            luck_fill.start(deps, interaction.user.id)
    await _open_joining(deps, interaction)


async def _set_news(
    column: str, on: bool, deps: Deps, interaction: discord.Interaction
) -> None:
    await news.set_history_news(
        deps.session_factory,
        interaction.guild_id,
        interaction.user.id,
        **{column: on},
    )
    if on and column == "luck_shown":
        luck_fill.start(deps, interaction.user.id)
    await _open_joining(deps, interaction)


async def _set_achievement_news(
    on: bool, deps: Deps, interaction: discord.Interaction
) -> None:
    """업적 소식을 닫은 뒤(`GAME_ACHIEVEMENTS=0`) 앞서 띄운 버튼을 눌렀으면 바꾸지 않는다."""
    if deps.config.game_achievements:
        await _set_news("achievement_news", on, deps, interaction)
    else:
        await _open_joining(deps, interaction)


async def _leave(deps: Deps, interaction: discord.Interaction) -> None:
    await news.leave(deps.session_factory, interaction.guild_id, interaction.user.id)
    await _open_joining(deps, interaction)


# ── 공유 링크 (#370) ────────────────────────────────────────────────────────


async def _shared(
    deps: Deps, guild_id: int, user_id: int
) -> tuple[NewsMember | None, list[ShareLink]] | None:
    """(이 서버의 참여, 내가 만든 열린 링크). 공유 링크가 꺼져 있거나 보여 줄 것이 없으면 None 이고 칸이 없다."""
    if not share.is_on(deps):
        return None
    member = await news.get_member(deps.session_factory, guild_id, user_id)
    links = await share.opened(deps.session_factory, user_id)
    return (member, links) if member or links else None


def _about(link: ShareLink) -> str:
    """`전투력`, `챌린저스 레벨`, `모자 자랑`"""
    if link.field == share.BRAG:
        name = texts.ME_SHARE_BRAG.format(part=item.part(item.SLOTS[link.slot]))
    else:
        name = FIELDS[link.field].LABEL
    other = link.realm == Realm.CHALLENGERS.value and link.field != share.LUCK
    return f"{link.realm} {name}" if other else name


def _link_menu(links: Sequence[ShareLink], ends: Sequence[str]) -> discord.ui.Select:
    """ends = 링크마다 사라지는 날과 `다른 서버`."""
    options = [
        discord.SelectOption(
            label=f"{_about(link)} · {_day(made)} {made:%H:%M}",
            value=link.code,
            description=end,
        )
        for link, end in zip(links, ends, strict=True)
        for made in [link.created_at.astimezone(KST)]
    ]
    return discord.ui.Select(
        custom_id=SHARE_PICK_ID,
        placeholder=texts.ME_SHARE_PICK,
        options=options[:_MENU_LIMIT],
    )


async def sharing(
    deps: Deps, guild_id: int, user_id: int, *, note: str = ""
) -> dict | None:
    """내가 만든 링크와, 친구의 링크에 나올지. 칸이 없으면 None. note = 방금 한 일."""
    shared = await _shared(deps, guild_id, user_id)
    if shared is None:
        return None
    member, links = shared
    ends = []
    for link in links:
        end = texts.ME_SHARE_UNTIL.format(until=_day(link.expires_at))
        away = [] if link.guild_id == guild_id else [texts.ME_SHARE_ELSEWHERE]
        ends.append(" · ".join([end, *away]))
    count = texts.ME_SHARE_COUNT.format(count=len(links))
    lines = [note, count if links else texts.ME_SHARE_NONE]
    lines += [
        f"{_about(link)} · {_day(link.created_at)} · {end}"
        for link, end in zip(links, ends, strict=True)
    ]
    text = "\n".join(filter(None, lines))
    items: list[discord.ui.Item] = [_link_menu(links, ends)] if links else []
    if member is not None:
        on = member.share_shown
        text = f"{text}\n\n{texts.ME_SHARE_GUIDE}"
        items.append(_switch(texts.ME_SHARE_SWITCH, SHARE_ID, bool(on)))
        if on is None:  # 안내 전. 그냥 두면 안내가 올라갈 때 켜진다
            text = f"{text}\n{texts.ME_SHARE_UNTOLD}"
            items.append(_grey(texts.ME_SHARE_KEEP_OFF, f"{SHARE_ID}:off"))
    last = [_red(texts.ME_SHARE_CLEAR, SHARE_CLEAR_ID)] if links else []
    last.append(_back())
    for button in last:
        button.row = 2  # 메뉴와 스위치 다음 줄
    return _screen(make_embed(texts.ME_SHARE, text), [*items, *last])


async def _open_sharing(
    deps: Deps, interaction: discord.Interaction, *, note: str = ""
) -> None:
    me = interaction.user.id
    screen = await sharing(deps, interaction.guild_id, me, note=note)
    if screen is None:
        screen = await home(deps, interaction)
    await _show(interaction, screen)


async def _remove_links(
    deps: Deps, interaction: discord.Interaction, codes: list[str] | None
) -> None:
    """codes 가 없으면 모두. 링크를 꺼 둔 동안에도 지울 수 있다."""
    removed = await share.remove(deps.session_factory, interaction.user.id, codes)
    await _open_sharing(deps, interaction)
    if removed:
        await metrics.count(deps.session_factory, metrics.Item.SHARE_CLOSED, removed)


async def _pick_link(deps: Deps, interaction: discord.Interaction) -> None:
    """남의 코드나 이미 끝난 코드면 지워지는 것 없이 목록만 다시 보인다."""
    codes = interaction.data.get("values") or []
    await _remove_links(deps, interaction, codes)


async def _ask_clear(deps: Deps, interaction: discord.Interaction) -> None:
    embed = status.error(texts.ME_SHARE_CLEAR_GUIDE)
    embed.title = texts.ME_SHARE_CLEAR_TITLE
    items = [
        _red(texts.ME_SHARE_CLEAR, SHARE_CLEAR_YES_ID),
        _grey(texts.ME_DELETE_NO, SHARE_ID),
    ]
    await _show(interaction, _screen(embed, items))


async def _clear_links(deps: Deps, interaction: discord.Interaction) -> None:
    await _remove_links(deps, interaction, None)


async def _set_sharing(on: bool, deps: Deps, interaction: discord.Interaction) -> None:
    """확인 없이 저장한다. 무엇이 나오는지는 스위치 위에 적혀 있다. 링크를 꺼 둔 동안에는 끄기만 된다."""
    sf, guild_id, me = deps.session_factory, interaction.guild_id, interaction.user.id
    note = ""
    if not on or share.is_on(deps):
        member = await news.get_member(sf, guild_id, me)
        await news.set_history_news(sf, guild_id, me, share_shown=on)
        if member and member.share_shown and not on:
            note = texts.ME_SHARE_CLOSED
    await _open_sharing(deps, interaction, note=note)


# ── API 키 ──────────────────────────────────────────────────────────────────


def _day(at: datetime) -> str:
    """등록한 날. 올해가 아니면 연도도 적는다."""
    at = at.astimezone(KST)
    day = f"{at.month}월 {at.day}일"
    return day if at.year == datetime.now(KST).year else f"{at.year}년 {day}"


async def key(deps: Deps, user_id: int, *, in_dm: bool = False) -> dict:
    info = await key_info(deps.session_factory, user_id)
    rows = [(texts.ME_KEY_STATE, _KEY_STATES[info.state])]
    if info.state is KeyState.NONE:
        items = [_button(texts.KEY_REGISTER, KEY_ID if in_dm else OPEN_ID)]
        # 닉네임만 등록했던 유저도 저장된 것을 스스로 지울 수 있다
        if await service.has_saved_data(deps.session_factory, user_id):
            items.append(_red(texts.ME_DATA_DELETE, DELETE_ID))
    else:
        if info.registered_at is not None:
            rows.append((texts.ME_KEY_REGISTERED, _day(info.registered_at)))
        change = _grey(texts.ME_KEY_CHANGE, KEY_ID)
        if info.state is KeyState.INVALID:
            change = again_button()
        items = [change, _red(texts.ME_KEY_DELETE, DELETE_ID)]
    return _screen(make_embed(texts.ME_KEY, _rows(*rows)), [*items, _back()])


async def _open_key(deps: Deps, interaction: discord.Interaction) -> None:
    in_dm = in_bot_dm(interaction)
    await _show(interaction, await key(deps, interaction.user.id, in_dm=in_dm))


async def _ask_delete(deps: Deps, interaction: discord.Interaction) -> None:
    state = await key_state(deps.session_factory, interaction.user.id)
    nothing = state is KeyState.NONE
    embed = status.error(texts.ME_DELETE_GUIDE)
    embed.title = texts.ME_DATA_DELETE_TITLE if nothing else texts.ME_KEY_DELETE_TITLE
    items = [
        _red(texts.ME_DELETE_YES, DELETE_YES_ID),
        _grey(texts.ME_DELETE_NO, API_KEY_ID),
    ]
    await _show(interaction, _screen(embed, items))


async def _delete(deps: Deps, interaction: discord.Interaction) -> None:
    me = interaction.user.id
    await service.delete_user(deps.session_factory, deps.cipher, me)
    fetch.forget(me)
    compare_data.forget(me)
    _looks.pop(me, None)
    screen = _screen(status.empty(texts.ME_DELETED), [start_button()])
    if in_bot_dm(interaction):  # 스케줄러의 시작 화면으로 돌아간다
        screen = replace(await no_key(deps, me), content=texts.ME_DELETED).edit()
    await _show(interaction, screen)


# ── 버튼과 메뉴 받기 ────────────────────────────────────────────────────────


async def _open_home(deps: Deps, interaction: discord.Interaction) -> None:
    if in_bot_dm(interaction):
        screen = await dm_home(deps, interaction.user.id, interaction.client)
    else:
        screen = await home(deps, interaction)
    await _show(interaction, screen)
    await show_merge_notice(deps, interaction)


_STEPS: dict[str, Step] = {
    CHARACTER_ID: _open_characters,
    REPRESENTATIVE_ID: _pick_representative,
    SHOW_ID: _pick_shown,
    LEVEL_ID: partial(_compare_mine, _LEVEL_COOLDOWN, LEVEL_ID, _my_level),
    POWER_ID: partial(_compare_mine, _POWER_COOLDOWN, POWER_ID, _my_power),
    ALERT_ID: _open_alerts,
    HOUR_ID: _pick_hour,
    BUCKET_ID: _pick_buckets,
    SCHEDULER_SHOW_ID: _pick_in_scheduler,
    RESUME_ID: _resume,
    JOIN_ID: _open_joining,
    PICK_ID: _pick_joining,
    LEAVE_ID: _leave,
    SHARE_ID: _open_sharing,
    SHARE_PICK_ID: _pick_link,
    SHARE_CLEAR_ID: _ask_clear,
    SHARE_CLEAR_YES_ID: _clear_links,
    f"{SHARE_ID}:on": partial(_set_sharing, True),
    f"{SHARE_ID}:off": partial(_set_sharing, False),
    API_KEY_ID: _open_key,
    DELETE_ID: _ask_delete,
    DELETE_YES_ID: _delete,
}
# `join` 은 0.2.1 까지의 스위치다. 이미 열어 둔 화면에서 누를 수 있다
for _value, _on in (("on", True), ("off", False)):
    _STEPS |= {
        f"{ALERT_ID}:sch:{_value}": partial(_set_scheduler, _on),
        f"{ALERT_ID}:sunday:{_value}": partial(
            _set_alert, notification.KIND_SUNDAY, _on
        ),
        f"{ALERT_ID}:notice:{_value}": partial(
            _set_alert, notification.KIND_NOTICE, _on
        ),
        f"{JOIN_ID}:luck:{_value}": partial(_set_news, "luck_shown", _on),
        f"{JOIN_ID}:enhance:{_value}": partial(_set_news, "enhance_news", _on),
        f"{JOIN_ID}:destroy:{_value}": partial(_set_news, "destroy_news", _on),
        f"{JOIN_ID}:achievement:{_value}": partial(_set_achievement_news, _on),
    }


async def handle_home(interaction: discord.Interaction) -> None:
    """누른 사람의 내 설정을 연다. 첫 답을 하기 전에 부른다."""
    await _safely(interaction, _open_home, HOME_ID)


async def handle_component(interaction: discord.Interaction) -> None:
    """내 설정의 버튼과 메뉴면 처리한다(그 외는 무시). 표에 없는 값은 첫 화면을 연다. 그룹 DM 에서는 받지 않는다."""
    custom_id = (interaction.data or {}).get("custom_id", "")
    if interaction.guild_id is None:
        await _handle_in_dm(interaction, custom_id)
        return
    if not custom_id.startswith(PREFIX) or in_uninvited_guild(interaction):
        return
    await _safely(interaction, _STEPS.get(custom_id, _open_home), HOME_ID)


async def _handle_in_dm(interaction: discord.Interaction, custom_id: str) -> None:
    """스케줄러의 설정. 누른 메시지를 바꾼다. 서버에만 있는 것은 바꾸지 않고 첫 화면을 연다."""
    if not in_bot_dm(interaction) or not custom_id.startswith((PREFIX, SERVER_PREFIX)):
        return
    if custom_id == RESUME_ID:  # 스케줄러가 받아 홈으로 바꾼다
        return
    step = _STEPS.get(custom_id, _open_home)
    if custom_id.startswith(_NOT_IN_DM):
        step = _open_home
    await interaction.response.defer()  # 뒤의 화면이 모두 누른 메시지를 바꾼다
    await _safely(interaction, step, HOME_ID)


async def open_tab(deps: Deps, user_id: int, tab: str, bot: discord.Client) -> Screen:
    """봇 DM 에 새 메시지로 여는 설정의 한 칸(`scheduler.commands.TABS`)."""
    draw = {"alert": partial(alerts, bot=bot), "character": characters, "key": key}[tab]
    screen = await draw(deps, user_id, in_dm=True)
    picture = next((file.fp.read() for file in screen["attachments"]), None)
    return Screen(screen["embed"], screen["view"].children, picture)


def setup(bot: discord.Client) -> None:
    """유저 우클릭 메뉴 `메이트 설정`. 누구를 골라도 누른 사람의 내 설정을 연다."""

    @bot.tree.context_menu(name=texts.ME_MENU)  # type: ignore[attr-defined]
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    async def settings_menu(interaction: discord.Interaction, _user: discord.User):
        await handle_home(interaction)
