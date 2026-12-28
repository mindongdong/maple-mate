"""서버 소식 문구·카드 조립 (ADR-0031). 판정 결과(Event)를 디스코드 임베드로 바꾼다.

앞선 사람은 축하하고 뒤처진 사람은 응원한다. 실력을 평가하거나 놀리는 말은 쓰지 않는다.
"""

from __future__ import annotations

import asyncio
import io
import logging
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import discord

from ..bot.canvas import load_character
from ..bot.embeds import BRAND_COLOR, append_source, format_footer
from ..bot.names import safe_name
from ..bot.news_card import Gap, RaceCard, Runner, render_race_card
from ..character.motion import character_gif, pose_image
from ..nexon.client import NexonClient
from ..registration.realm import Realm, realm_title
from .rules import Entry, Event, Kind, level_place, ranking
from .service import Current

log = logging.getLogger(__name__)

MAX_EVENTS = 5  # 한 메시지에 담는 소식 수. 넘치면 '외 N건'
_EMBED_TITLE_LIMIT = 256

# 장면별 (동작, 표정) — 작업지시서 §5. 앞선 쪽, 뒤처진 쪽.
_WINNER_JUMP = ("A06", "E09")
_POSES: dict[Kind, tuple[tuple[str, str], tuple[str, str]]] = {
    Kind.OVERTAKE: (_WINNER_JUMP, ("A04", "E03")),
    Kind.RECLAIM: (_WINNER_JUMP, ("A07", "E03")),
    Kind.APPROACH: (("A02.1", "E00"), ("A02.1", "E07")),
    Kind.WIDEN: (("A02.1", "E01"), ("A07", "E03")),
}
_POSE_ABOVE, _POSE_ME, _POSE_BELOW = ("A02.1", "E01"), ("A00", "E02"), ("A02.1", "E07")

_LABELS = {
    Kind.OVERTAKE: "역전",
    Kind.RECLAIM: "다시 역전",
    Kind.LEVEL_UP: "레벨업",
    Kind.APPROACH: "추격",
    Kind.WIDEN: "벌리기",
}
# {other} = 뒤처진(또는 쫓기는) 사람. 같은 소식이 반복돼도 지루하지 않게 돌려 쓴다.
_TAILS = {
    Kind.OVERTAKE: (
        "{other} 님, 분발하세요!",
        "{other} 님, 다시 따라잡을 수 있어요!",
        "{other} 님의 반격을 기다릴게요.",
    ),
    Kind.RECLAIM: (
        "이 승부, 아직 끝나지 않았어요.",
        "{other} 님, 다시 한번 가 볼까요?",
        "엎치락뒤치락, 다음은 누구 차례일까요?",
    ),
    Kind.APPROACH: (
        "{other} 님, 뒤를 조심하세요!",
        "{other} 님, 발소리가 들리지 않나요?",
        "{other} 님, 조금만 더 달려 볼까요?",
    ),
    Kind.WIDEN: (
        "{other} 님, 다음 사냥을 응원해요.",
        "{other} 님, 아직 늦지 않았어요.",
        "{other} 님, 천천히 따라가 봐요.",
    ),
}
_DAY_WORDS = {
    1: "하루",
    2: "이틀",
    3: "사흘",
    4: "나흘",
    5: "닷새",
    6: "엿새",
    7: "일주일",
}
_ORDINALS = ("가장 먼저", "두 번째", "세 번째", "네 번째", "다섯 번째")


@dataclass(frozen=True)
class Message:
    """한 realm 의 소식 1개. 채널마다 새 File 이 필요해 바이트로 들고 있는다."""

    embed: discord.Embed
    files: tuple[tuple[str, bytes], ...] = ()

    def to_files(self) -> list[discord.File]:
        return [discord.File(io.BytesIO(data), name) for name, data in self.files]


@dataclass(frozen=True)
class Scene:
    """한 서버·한 realm 의 이번 확인 결과. names = ocid → 서버 별명."""

    realm: Realm
    names: Mapping[str, str]
    current: Mapping[str, Current]
    roster: Mapping[str, Entry]  # 조회에 실패한 사람까지 포함한 순위 기준
    now: datetime
    # 맨 앞 소식에만 쓰는 덧붙임. 자료가 없으면 비운다.
    caption: str = ""  # 카드 막대 아래 한 줄("67일 만에 바뀐 1위")
    forecast: str = ""  # 추격 본문 앞 한 문장("이 속도면 …")


def day_word(days: int) -> str:
    return _DAY_WORDS.get(days, f"{days}일")


def format_gap(gap: float) -> str:
    """격차 표기 — 0.1레벨보다 작으면 소수 둘째 자리까지, 그보다 작으면 말로."""
    if gap < 0.005:
        return "거의 동률"
    text = f"{gap:.1f}" if gap >= 0.1 else f"{gap:.2f}"
    return f"{text.removesuffix('.0')}레벨"


def gap_label(gap: float) -> str:
    """'0.8레벨 차' — 사실상 같으면 '거의 동률'."""
    text = format_gap(gap)
    return f"{text} 차" if text.endswith("레벨") else text


def level_label(entry: Entry) -> str:
    percent = min(int((entry.progress - entry.level) * 100 + 1e-6), 99)
    return f"Lv.{entry.level} ({percent}%)"


def headline(event: Event, names: Mapping[str, str]) -> str:
    actor = f"{names[event.actor]} 님"
    if event.kind is Kind.LEVEL_UP:
        return f"{actor} {event.level} 달성!"
    others = " · ".join(names[o] for o in event.others) + " 님"
    if event.kind is Kind.OVERTAKE:
        return f"{actor}이 {others}의 경험치를 앞질렀어요"
    if event.kind is Kind.RECLAIM:
        return f"{actor}이 {day_word(event.days)} 만에 자리를 되찾았어요"
    if event.kind is Kind.APPROACH:
        return f"{actor}이 {others}을 바짝 따라붙었어요"
    return f"{actor}이 {others}과 경험치 차이를 벌렸어요"


def _level_up_text(event: Event, scene: Scene) -> str:
    place = level_place(scene.roster.values(), event.level)
    ordinal = _ORDINALS[place - 1] if place <= len(_ORDINALS) else f"{place}번째"
    lines = [f"함께하는 친구 중 {ordinal}{'예요' if place > 1 else ' 도착했어요'}."]
    behind = [
        o for o in ranking(scene.roster) if scene.roster[o].progress < event.level
    ]
    if behind:
        name = safe_name(scene.names[behind[0]])
        left = format_gap(event.level - scene.roster[behind[0]].progress)
        left = f"{left} 남았어요" if left.endswith("레벨") else "곧 도착해요"
        lines.append(f"다음은 {name} 님, {left}.")
    return "\n".join(lines)


def _body(event: Event, scene: Scene) -> str:
    """맨 앞 소식 아래에 덧붙이는 말."""
    if event.kind is Kind.LEVEL_UP:
        return _level_up_text(event, scene)
    other = safe_name(scene.names[event.others[0]])
    tail = random.choice(_TAILS[event.kind]).format(other=other)
    return f"{scene.forecast} {tail}" if scene.forecast else tail


def _detail(ocid: str, scene: Scene) -> str:
    place = ranking(scene.roster).index(ocid) + 1
    return f"{level_label(scene.roster[ocid])} · {place}위"


async def _runners(
    nexon: NexonClient,
    scene: Scene,
    cast: Sequence[tuple[str, tuple[str, str]]],
    *,
    dot: str,
    name: str | None = None,
) -> list[Runner] | None:
    """(ocid, 자세) 목록 → 카드에 설 사람들. 그림을 하나라도 못 받거나 깨졌으면 None.

    dot·name = 막대 점과 이름을 주황으로 칠할 사람의 ocid.
    """
    images = await asyncio.gather(
        *(pose_image(nexon, scene.current[o].image_url, *pose) for o, pose in cast)
    )
    if any(load_character(image) is None for image in images):
        return None
    return [
        Runner(
            name=scene.names[ocid],
            detail=_detail(ocid, scene),
            value=scene.roster[ocid].progress,
            image=image,
            alt_name=scene.current[ocid].nickname,
            accent_name=ocid == name,
            accent_dot=ocid == dot,
        )
        for (ocid, _), image in zip(cast, images, strict=True)
    ]


async def _render(card: RaceCard) -> bytes | None:
    try:
        return await asyncio.to_thread(render_race_card, card)
    except Exception:  # 그림 때문에 소식을 버리지 않는다
        log.warning("소식 카드 렌더 실패 — 글로 보냄", exc_info=True)
        return None


def _badge(realm: Realm) -> str | None:
    return realm.value if realm is Realm.CHALLENGERS else None


async def _event_card(nexon: NexonClient, event: Event, scene: Scene) -> bytes | None:
    ahead, behind = (
        (event.others[0], event.actor)
        if event.kind is Kind.APPROACH
        else (event.actor, event.others[0])
    )
    ahead_pose, behind_pose = _POSES[event.kind]
    cast = [(behind, behind_pose), (ahead, ahead_pose)]
    runners = await _runners(nexon, scene, cast, dot=ahead)
    if runners is None:
        return None
    if event.kind in (Kind.OVERTAKE, Kind.RECLAIM):
        gap = "역전!" if event.kind is Kind.OVERTAKE else "다시 역전!"
        caption = scene.caption
    else:
        gap = gap_label(event.gap)
        caption = f"전에는 {gap_label(event.previous_gap)}"
    return await _render(
        RaceCard(runners, [Gap(gap, True)], caption=caption, badge=_badge(scene.realm))
    )


def _file_name(realm: Realm, ext: str) -> str:
    """첨부 이름. 두 월드의 소식이 한 메시지에 실려도 그림이 섞이지 않게 월드마다 다르다."""
    return f"news-{realm.name.lower()}.{ext}"


def _embed(title: str, description: str, scene: Scene) -> discord.Embed:
    title = realm_title(title, scene.realm)
    if len(title) > _EMBED_TITLE_LIMIT:
        title = title[: _EMBED_TITLE_LIMIT - 1] + "…"
    embed = discord.Embed(title=title, description=description, color=BRAND_COLOR)
    embed.set_footer(text=append_source(format_footer(scene.now, scene.now)))
    return embed


async def build_message(
    nexon: NexonClient,
    events: Sequence[Event],
    scene: Scene,
    *,
    overnight: bool,
    recovered: bool = False,  # 넥슨 장애가 끝난 뒤의 첫 소식
) -> Message:
    """소식 1건 이상 → 메시지 1개. 맨 앞 소식만 카드로 그리고 나머지는 한 줄씩 쓴다."""
    escaped = {o: safe_name(n) for o, n in scene.names.items()}
    top = events[0]

    def line(event: Event) -> str:
        return f"**{_LABELS[event.kind]}** {headline(event, escaped)}"

    shown = events[:MAX_EVENTS]
    if (overnight or recovered) and len(events) > 1:
        title = f"{'그동안의' if recovered else '밤사이'} 소식 {len(events)}건"
        lines = [line(e) for e in shown]
    else:
        title = headline(top, escaped)
        lines = [_body(top, scene)]
        if len(shown) > 1:
            lines += ["", *(line(e) for e in shown[1:])]
    if len(events) > MAX_EVENTS:
        lines.append(f"외 {len(events) - MAX_EVENTS}건")

    if top.kind is Kind.LEVEL_UP:
        embed = _embed(title, "\n".join(lines), scene)
        gif = await character_gif(nexon, scene.current[top.actor].image_url)
        if gif is None:
            return Message(embed)
        name = _file_name(scene.realm, "gif")
        embed.set_thumbnail(url=f"attachment://{name}")
        return Message(embed, ((name, gif),))

    card = await _event_card(nexon, top, scene)
    if card is None:  # 그림 없이도 두 사람의 수치는 보여 준다
        pair = (top.actor, top.others[0])
        lines.insert(
            1, " · ".join(f"{escaped[o]} {level_label(scene.roster[o])}" for o in pair)
        )
        return Message(_embed(title, "\n".join(lines), scene))
    embed = _embed(title, "\n".join(lines), scene)
    name = _file_name(scene.realm, "png")
    embed.set_image(url=f"attachment://{name}")
    return Message(embed, ((name, card),))


def around(roster: Mapping[str, Entry], me: str) -> list[str]:
    """내 위치에 보여 줄 사람 — 바로 아래, 나, 바로 위(뒤 → 앞)."""
    order = ranking(roster)
    i = order.index(me)
    return list(reversed(order[max(i - 1, 0) : i + 2]))


async def build_position(
    nexon: NexonClient, me: str, scene: Scene, weekly: Mapping[str, float]
) -> Message:
    """`내 위치` — 나와 바로 위·아래 친구가 나란히 선 카드. weekly = ocid → 7일 상승폭."""
    cast = around(scene.roster, me)
    mine = cast.index(me)
    place = ranking(scene.roster).index(me) + 1
    lines = []
    if weekly:
        gains = ", ".join(
            f"{safe_name(scene.names[o])} 님은 {weekly[o]:.2f}레벨"
            for o in reversed(cast)
            if o in weekly
        )
        lines.append(f"최근 7일 동안 {gains} 올랐어요.")
    title = f"{safe_name(scene.names[me])} 님은 지금 경험치 {place}위"

    poses = {-1: _POSE_BELOW, 0: _POSE_ME, 1: _POSE_ABOVE}
    runners = (
        await _runners(
            nexon,
            scene,
            [(o, poses[i - mine]) for i, o in enumerate(cast)],
            dot=me,
            name=me,
        )
        if all(o in scene.current for o in cast)
        else None
    )
    gaps = [
        round(abs(scene.roster[a].progress - scene.roster[b].progress), 4)
        for a, b in zip(cast, cast[1:], strict=False)
    ]
    card = (
        await _render(
            RaceCard(
                runners,
                # 바로 위와의 격차만 강조한다. 둘뿐이면 격차가 하나다.
                [
                    Gap(format_gap(g), len(gaps) == 1 or i == mine)
                    for i, g in enumerate(gaps)
                ],
                badge=_badge(scene.realm),
            )
        )
        if runners
        else None
    )
    if card is None:
        lines += [
            f"{safe_name(scene.names[o])} {_detail(o, scene)}" for o in reversed(cast)
        ]
        return Message(_embed(title, "\n".join(lines), scene))
    embed = _embed(title, "\n".join(lines), scene)
    name = _file_name(scene.realm, "png")
    embed.set_image(url=f"attachment://{name}")
    return Message(embed, ((name, card),))
