"""내 캐릭터끼리의 화면 단위테스트 — 대상 해석·라벨·상한 (ADR-0018, ADR-0034 결정 13).

DB·넥슨은 monkeypatch(가짜 타깃·outcome 주입)로 막고, 전달 계층의 분기만 검증한다.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from maple_mate.bot import texts
from maple_mate.bot.embeds import make_embed
from maple_mate.character import commands as character
from maple_mate.character.service import BestPower, PowerInfo
from maple_mate.leaderboard import broadcast as leaderboard_broadcast
from maple_mate.mychar import commands as mychar
from maple_mate.mychar.commands import (
    MAX_COMPARE,
    handle_my_exp,
    handle_my_spec,
)
from maple_mate.registration import service as reg
from maple_mate.registration.service import Target, TargetOutcome

pytestmark = pytest.mark.usefixtures("challengers_enabled")


def _target(ocid: str, nickname: str, world: str | None = None) -> Target:
    return Target(
        guild_id=1, discord_user_id=10, nickname=nickname, ocid=ocid, world=world
    )


# ── 가짜 상호작용 ────────────────────────────────────────────────────────────


class _Response:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.deferred = False
        self.private = False
        self._done = False

    def is_done(self) -> bool:
        return self._done

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)
        self._done = True

    async def defer(self, *, ephemeral: bool = False, thinking: bool = False) -> None:
        self.deferred = True
        self.private = ephemeral
        self._done = True


class _Followup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _interaction(guild_id: int | None = 1, user_id: int = 10) -> SimpleNamespace:
    return SimpleNamespace(
        guild_id=guild_id,
        user=SimpleNamespace(id=user_id),
        response=_Response(),
        followup=_Followup(),
    )


def _deps() -> SimpleNamespace:
    config = SimpleNamespace(card_motion=True)
    return SimpleNamespace(session_factory=object(), nexon=object(), config=config)


def _patch_targets(monkeypatch, targets: list[Target]) -> dict:
    captured: dict = {}

    async def fake(session_factory, discord_user_id, ocids=None):
        captured["ocids"] = ocids
        if ocids is None:
            return list(targets)
        by_ocid = {t.ocid: t for t in targets}
        return [by_ocid[o] for o in ocids if o in by_ocid]

    monkeypatch.setattr(reg, "get_my_character_targets", fake)
    return captured


def _patch_spec_fetch(monkeypatch) -> dict:
    captured: dict = {}

    async def fake(deps, targets, *, command):
        captured["targets"] = targets
        data = PowerInfo(date=None, image_url=None, best_power=BestPower(10**8, True))
        return [TargetOutcome(target=t, data=data) for t in targets]

    monkeypatch.setattr(character, "fetch_spec_outcomes", fake)
    return captured


def _patch_spec_build(monkeypatch) -> dict:
    captured: dict = {}

    async def fake(deps, successes, outcomes, *, footer, caption):
        captured.update(
            successes=successes, outcomes=outcomes, footer=footer, caption=caption
        )
        return make_embed(footer=footer), None

    monkeypatch.setattr(character, "build_spec_comparison", fake)
    return captured


async def _nothing_saved(monkeypatch, handler, *args) -> None:
    _patch_targets(monkeypatch, [])
    interaction = _interaction()
    await handler(_deps(), interaction, *args)
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True
    assert sent["embed"].description == texts.ME_CHARACTER_EMPTY
    assert [b.custom_id for b in sent["view"].children] == ["mm:start:open"]
    assert interaction.response.deferred is False and interaction.followup.sent == []


# ── 내 캐릭터 전투력 ─────────────────────────────────────────────────────────


async def test_power_without_characters_leads_to_the_start(monkeypatch):
    await _nothing_saved(monkeypatch, handle_my_spec, [])


async def test_power_compares_all_characters_privately(monkeypatch):
    targets = [_target("o0", "닉0"), _target("o1", "챌캐", "챌린저스3")]
    _patch_targets(monkeypatch, targets)
    fetch = _patch_spec_fetch(monkeypatch)
    build = _patch_spec_build(monkeypatch)
    interaction = _interaction()

    await handle_my_spec(_deps(), interaction, [])

    assert interaction.response.deferred and interaction.response.private
    assert fetch["targets"] == targets
    # 이름 아래 작은 글씨 = 챌린저스 월드만
    assert [build["caption"](t) for t in targets] == ["", "챌린저스3"]
    assert build["footer"] == "최신 기준 · NEXON Open API"


async def test_power_over_the_limit_shows_the_top_five_with_a_note(monkeypatch):
    targets = [_target(f"o{i}", f"닉{i}") for i in range(7)]
    _patch_targets(monkeypatch, targets)
    fetch = _patch_spec_fetch(monkeypatch)
    build = _patch_spec_build(monkeypatch)

    await handle_my_spec(_deps(), _interaction(), [])

    assert fetch["targets"] == targets[:MAX_COMPARE]  # 레벨순 상위 5
    assert build["footer"].startswith("레벨이 높은 5개만 보여 드려요\n")


async def test_power_keeps_the_given_order(monkeypatch):
    targets = [_target("o1", "일"), _target("o2", "이"), _target("o3", "삼")]
    resolver = _patch_targets(monkeypatch, targets)
    fetch = _patch_spec_fetch(monkeypatch)
    _patch_spec_build(monkeypatch)

    await handle_my_spec(_deps(), _interaction(), ["o3", "o1"])

    assert resolver["ocids"] == ["o3", "o1"]
    assert [t.ocid for t in fetch["targets"]] == ["o3", "o1"]


async def test_one_character_is_a_card_too(monkeypatch):
    """한 명 상세(어빌리티·심볼·HEXA)는 없앴다(ADR-0034). 한 명이 선 카드가 나온다."""
    _patch_targets(monkeypatch, [_target("o1", "외길닉")])
    _patch_spec_fetch(monkeypatch)
    interaction = _interaction()

    await handle_my_spec(_deps(), interaction, [])

    [sent] = interaction.followup.sent
    assert sent["file"].filename == "spec.webp"
    # 임베드에 넣은 그림은 PC에서 400×300까지 줄어 첨부로만 보낸다. 글은 기준 시각뿐이다(#354)
    embed = sent["embed"]
    assert embed.image.url is embed.title is embed.description is None
    assert embed.fields == [] and embed.footer.text == "최신 기준 · NEXON Open API"


async def test_power_says_who_is_missing_in_one_line(monkeypatch):
    names = ["일", "별사탕", "삼"]
    _patch_targets(monkeypatch, [_target(name, name) for name in names])

    async def partly(deps, targets, *, command):
        first, *others = targets
        data = PowerInfo(date=None, image_url=None, best_power=BestPower(10**8, True))
        lost = [TargetOutcome(target=t, error=texts.ME_NOT_UPDATED) for t in others]
        return [TargetOutcome(target=first, data=data), *lost]

    monkeypatch.setattr(character, "fetch_spec_outcomes", partly)
    interaction = _interaction()

    await handle_my_spec(_deps(), interaction, [])

    [sent] = interaction.followup.sent
    assert sent["file"].filename == "spec.webp"
    assert sent["embed"].description == "별사탕 외 1개는 지금 불러올 수 없어요"
    assert sent["embed"].title is None and sent["embed"].fields == []


@pytest.mark.parametrize(
    ("errors", "said"),
    [
        ([texts.COMPARE_UNAVAILABLE] * 2, texts.COMPARE_UNAVAILABLE),
        (
            [texts.ME_NOT_UPDATED, texts.ME_NOT_FOUND],
            "일 외 1개는 지금 불러올 수 없어요",
        ),
    ],
)
async def test_power_all_failed_is_one_line_too(monkeypatch, errors, said):
    """까닭이 모두 같으면 그것을, 다르면 누구인지를 적는다."""
    _patch_targets(monkeypatch, [_target("o1", "일"), _target("o2", "이")])

    async def failing(deps, targets, *, command):
        pairs = zip(targets, errors, strict=True)
        return [TargetOutcome(target=t, error=error) for t, error in pairs]

    monkeypatch.setattr(character, "fetch_spec_outcomes", failing)
    interaction = _interaction()

    await handle_my_spec(_deps(), interaction, [])

    [sent] = interaction.followup.sent
    assert (sent["embed"].title, sent["embed"].description) == (None, said)


# ── 내 캐릭터 레벨 (ADR-0018 결정 4·5) ───────────────────────────────────────


def _payload_stub():
    embed = make_embed(footer="오늘(12/30) 현재")
    return SimpleNamespace(embed=embed, to_files=lambda: ["graph.png"])


def _patch_exp_backfill(monkeypatch) -> dict:
    captured: dict = {}

    async def fake(deps, targets, *, pressed):
        captured["targets"] = targets
        return None

    monkeypatch.setattr(mychar.exp_service, "backfill", fake)
    return captured


def _patch_exp_payload(monkeypatch, payload) -> dict:
    captured: dict = {}

    async def fake(
        deps,
        targets,
        *,
        labels,
        period_days=30,
    ):
        captured.update(targets=targets, labels=labels)
        return payload

    monkeypatch.setattr(leaderboard_broadcast, "build_targets_payload", fake)
    return captured


async def test_level_without_characters_leads_to_the_start(monkeypatch):
    await _nothing_saved(monkeypatch, handle_my_exp)


async def test_level_backfills_all_characters_without_truncation(monkeypatch):
    # 전투력과 달리 상위 5개로 자르지 않는다(결정 4).
    targets = [_target(f"o{i}", f"닉{i}") for i in range(10)]
    _patch_targets(monkeypatch, targets)
    backfill = _patch_exp_backfill(monkeypatch)
    build = _patch_exp_payload(monkeypatch, _payload_stub())
    interaction = _interaction()

    await handle_my_exp(_deps(), interaction)

    assert interaction.response.deferred is True
    assert backfill["targets"] == targets  # 10캐릭 전부 멱등 백필(절단 없음)
    assert build["targets"] == targets  # Top10 파이프라인에도 전부 전달


async def test_level_is_private_and_only_a_picture(monkeypatch):
    targets = [_target("o1", "본캐"), _target("o2", "챌캐", "챌린저스3")]
    _patch_targets(monkeypatch, targets)
    _patch_exp_backfill(monkeypatch)
    build = _patch_exp_payload(monkeypatch, _payload_stub())
    interaction = _interaction()

    await handle_my_exp(_deps(), interaction)

    assert build["labels"] == {"o1": "본캐", "o2": "챌캐"}
    assert interaction.response.private  # 본인에게만
    [sent] = interaction.followup.sent
    assert sent["files"] == ["graph.png"]
    assert sent["embed"].description is None  # 순위는 그림에 있다


async def test_level_draws_what_was_filled_in_time(monkeypatch):
    """빈 날을 다 채우지 못해도 받은 데까지로 그린다. 남은 날은 다음에 채운다."""
    _patch_targets(monkeypatch, [_target("o1", "본캐")])

    async def endless(deps, targets, *, pressed):
        await asyncio.sleep(5)

    monkeypatch.setattr(mychar.exp_service, "backfill", endless)
    monkeypatch.setattr(mychar, "_LEVEL_LIMIT", 0.1)
    monkeypatch.setattr(mychar, "_DRAW_LEFT", 0.05)
    _patch_exp_payload(monkeypatch, _payload_stub())
    interaction = _interaction()
    await handle_my_exp(_deps(), interaction)
    [sent] = interaction.followup.sent
    assert sent["files"] == ["graph.png"]

    monkeypatch.setattr(leaderboard_broadcast, "build_targets_payload", _endless)
    interaction = _interaction()
    await handle_my_exp(_deps(), interaction)
    [sent] = interaction.followup.sent
    assert sent["embed"].description == texts.COMPARE_UNAVAILABLE


async def _endless(*args, **kwargs):
    await asyncio.sleep(5)


async def test_power_keeps_who_came_in_time(monkeypatch):
    """한 사람이 기다리는 시간에 끝이 있다. 덜 받은 캐릭터는 잠깐 다시 묻지 않고, 늦은 캐릭터는 이어서 받는다."""
    asked = []

    async def info(nexon, ocid):
        return PowerInfo(date=None, image_url=None)

    async def best(nexon, ocid, today, *, cache):
        asked.append(ocid)
        if ocid == "늦음":
            await asyncio.sleep(5)
        return BestPower(1, estimated=False, complete=ocid == "다 받음")

    monkeypatch.setattr(character.service, "fetch_power_info", info)
    monkeypatch.setattr(character.service, "fetch_best_power", best)
    monkeypatch.setattr(character, "_LIMIT", 0.05)
    deps = SimpleNamespace(
        session_factory=None, cipher=None, nexon=None, combat_power_cache={}
    )
    targets = [_target(ocid, ocid) for ocid in ("다 받음", "덜 받음", "늦음")]
    for _ in range(2):
        got = await character.fetch_spec_outcomes(deps, targets, command="시험")
        assert [o.error for o in got] == [None, None, texts.COMPARE_UNAVAILABLE]
    assert asked == ["다 받음", "덜 받음", "늦음", "다 받음", "늦음"]


async def test_level_without_records_yet(monkeypatch):
    _patch_targets(monkeypatch, [_target("o1", "본캐")])
    _patch_exp_backfill(monkeypatch)
    _patch_exp_payload(monkeypatch, None)  # 등재 0캐릭 → payload None
    interaction = _interaction()

    await handle_my_exp(_deps(), interaction)

    [sent] = interaction.followup.sent
    assert sent["ephemeral"] is True
    assert sent["embed"].description == texts.ME_LEVEL_EMPTY
