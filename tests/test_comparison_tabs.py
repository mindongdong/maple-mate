"""비교 결과 탭 전환 View(ADR-0022) 단위테스트.

컴포넌트 상태 동기화, 실행자 전용, 교체 흐름(즉시 비활성 → 빌드 → 결과·재활성), 스펙 탭 5명 절단,
연타 락, 예외 복구, 타임아웃 정리, 핸들러 배선(가드 실패엔 View 없음)을 검증한다.
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import comparison, comparison_tabs, cooldowns
from maple_mate.bot.comparison import ComparisonMessage
from maple_mate.bot.comparison_tabs import (
    ALREADY_SHOWN,
    NO_NEW_TARGETS,
    NO_NICKNAMES,
    NO_TARGETS,
    NOT_AUTHOR,
    SPEC_TRUNCATED_NOTE,
    TARGETS_FULL,
    TOO_MANY_NICKNAMES,
    ComparisonTabsView,
)
from maple_mate.character import commands as char_commands
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target, TargetOutcome
from maple_mate.union import commands as union_commands

SLOTS = ("모자", "무기", "장갑")


def _target(uid: int) -> Target:
    return Target(guild_id=1, discord_user_id=uid, nickname=f"닉{uid}", ocid=f"o{uid}")


class _Recorder:
    def __init__(self, result=None, error: Exception | None = None, gate=None):
        self.calls: list[tuple] = []
        self.result = result or ComparisonMessage(discord.Embed(title="결과"))
        self.error = error
        self.gate = gate

    async def __call__(self, targets, missing, notes, slot):
        self.calls.append((targets, missing, notes, slot))
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return self.result


async def _no_resolve(members, nicknames):
    raise AssertionError("대상 재해석이 호출되면 안 된다")


async def _no_reroll(tab):
    raise AssertionError("재선정이 호출되면 안 된다")


def _view(
    builders=None,
    *,
    targets=None,
    current="spec",
    slot=None,
    notes=(),
    resolve=_no_resolve,
    reroll=_no_reroll,
    can_reroll=True,
    is_member=lambda uid: True,
):
    rec = _Recorder()
    builders = builders or {"spec": rec, "item": rec, "union": rec}
    view = ComparisonTabsView(
        author_id=1,
        targets=targets if targets is not None else [_target(1), _target(2)],
        missing=[TargetOutcome(target=_target(9), error="미등록")],
        notes=list(notes),
        current=current,
        slot=slot,
        slots=SLOTS,
        builders=builders,
        resolve=resolve,
        reroll=reroll,
        can_reroll=can_reroll,
        is_member=is_member,
    )
    return view, rec


class _Response:
    def __init__(self, view_states: list | None = None) -> None:
        self.edits: list[dict] = []
        self.sent: list[tuple] = []
        self.deferred = False
        self._view_states = view_states

    async def edit_message(self, **kwargs) -> None:
        view = kwargs["view"]
        self.edits.append(
            {
                "spec": view.spec_button.disabled,
                "union": view.union_button.disabled,
                "select": view.slot_select.disabled,
                "users": view.user_select.disabled,
            }
        )

    async def defer(self, **kwargs) -> None:
        self.deferred = True

    async def send_message(self, *args, **kwargs) -> None:
        self.sent.append((args, kwargs))


_BASE = 1_000_000.0  # 0 epoch 은 Cooldown 의 time.time() 폴백에 걸린다(test_cooldowns 와 동일)


def _click(user_id: int = 1, at: float = 0.0) -> SimpleNamespace:
    edits: list[dict] = []

    async def edit_original_response(**kwargs):
        edits.append(kwargs)

    return SimpleNamespace(
        guild_id=1,
        created_at=datetime.fromtimestamp(_BASE + at, tz=timezone.utc),
        user=SimpleNamespace(id=user_id),
        response=_Response(),
        followup=_Followup(),
        edit_original_response=edit_original_response,
        original_edits=edits,
    )


@pytest.fixture(autouse=True)
def fresh_retarget_cooldown(monkeypatch):
    monkeypatch.setattr(
        comparison_tabs,
        "_RETARGET_COOLDOWN",
        cooldowns.ComponentCooldown(cooldowns.SPEC_PER),
    )


# ── 컴포넌트 상태 ────────────────────────────────────────────────────────────


async def test_sync_marks_current_tab():
    view, _ = _view(current="spec")
    assert view.spec_button.disabled and not view.union_button.disabled
    assert view.spec_button.style is discord.ButtonStyle.primary
    assert view.union_button.style is discord.ButtonStyle.secondary
    assert not any(o.default for o in view.slot_select.options)


async def test_sync_item_tab_selects_slot():
    view, _ = _view(current="item", slot="무기")
    assert not view.spec_button.disabled and not view.union_button.disabled
    assert [o.value for o in view.slot_select.options if o.default] == ["무기"]


# ── 실행자 전용 ──────────────────────────────────────────────────────────────


async def test_other_user_is_rejected_ephemerally():
    view, rec = _view()
    click = _click(user_id=2)
    assert await view.interaction_check(click) is False
    [(args, kwargs)] = click.response.sent
    assert args == (NOT_AUTHOR,) and kwargs["ephemeral"] is True
    assert rec.calls == []


# ── 교체 흐름 ────────────────────────────────────────────────────────────────


async def test_switch_disables_then_replaces_with_same_targets():
    file = discord.File(__file__, filename="x.png")
    union = _Recorder(result=ComparisonMessage(discord.Embed(title="유니온"), file))
    view, rec = _view({"spec": _Recorder(), "item": _Recorder(), "union": union})
    click = _click()

    await view.switch(click, "union", None)

    # 1) 즉시 응답 = 전체 비활성
    assert click.response.edits == [
        {"spec": True, "union": True, "select": True, "users": True}
    ]
    # 2) 같은 대상·사전 실패 그대로 전달(재해석 없음)
    [(targets, missing, notes, slot)] = union.calls
    assert [t.ocid for t in targets] == ["o1", "o2"]
    assert [o.target.ocid for o in missing] == ["o9"]
    # 3) 결과 교체 + 재활성(현재 탭만 비활성)
    [edit] = click.original_edits
    assert edit["embed"].title == "유니온" and edit["attachments"] == [file]
    assert view.current == "union" and view.union_button.disabled
    assert not view.spec_button.disabled and not view.busy


async def test_switch_to_embed_only_result_clears_attachments():
    view, rec = _view(current="union")
    click = _click()
    await view.switch(click, "item", "모자")
    [(_, _, _, slot)] = rec.calls
    assert slot == "모자"
    assert click.original_edits[0]["attachments"] == []  # 단일 상세 등 첨부 없음 → 제거
    assert view.current == "item" and view.slot == "모자"


async def test_spec_tab_truncates_to_five_with_note():
    targets = [_target(uid) for uid in range(1, 11)]  # 무인자 아이템 10명
    view, rec = _view(targets=targets, current="item", slot="무기", notes=["팬아웃"])
    await view.switch(_click(), "spec", None)
    [(spec_targets, _, notes, _)] = rec.calls
    assert [t.discord_user_id for t in spec_targets] == [
        1,
        2,
        3,
        4,
        5,
    ]  # 본인(맨 앞) 보존
    assert notes == ["팬아웃", SPEC_TRUNCATED_NOTE]


async def test_non_spec_tab_keeps_all_targets():
    targets = [_target(uid) for uid in range(1, 11)]
    view, rec = _view(targets=targets, current="item", slot="무기")
    await view.switch(_click(), "union", None)
    assert len(rec.calls[0][0]) == 10


async def test_concurrent_click_is_ignored_while_busy():
    gate = asyncio.Event()
    slow = _Recorder(gate=gate)
    view, _ = _view({"spec": slow, "item": slow, "union": slow}, current="spec")
    first = asyncio.create_task(view.switch(_click(), "union", None))
    await asyncio.sleep(0)
    second = _click()
    await view.switch(second, "item", "모자")
    assert second.response.deferred and len(slow.calls) == 1
    gate.set()
    await first
    assert len(slow.calls) == 1 and not view.busy


async def test_builder_error_reenables_components():
    broken = _Recorder(error=RuntimeError("boom"))
    view, _ = _view({"spec": broken, "item": broken, "union": broken})
    click = _click()
    await view.switch(click, "union", None)
    assert view.current == "spec"  # 실패 시 탭 유지
    assert not view.union_button.disabled and not view.slot_select.disabled
    assert click.original_edits == [{"view": view}] and not view.busy


# ── 타임아웃 ─────────────────────────────────────────────────────────────────


async def test_timeout_removes_components():
    view, _ = _view()
    edits: list[dict] = []

    async def edit(**kwargs):
        edits.append(kwargs)

    view.message = SimpleNamespace(edit=edit)
    await view.on_timeout()
    assert edits == [{"view": None}]


async def test_timeout_swallows_http_error_and_missing_message():
    view, _ = _view()
    await view.on_timeout()  # message None → no-op

    async def gone(**kwargs):
        raise discord.HTTPException(SimpleNamespace(status=404, reason="x"), "gone")

    view.message = SimpleNamespace(edit=gone)
    await view.on_timeout()


# ── 핸들러 배선 ──────────────────────────────────────────────────────────────


class _Followup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=123)


class _DeferResponse:
    def __init__(self) -> None:
        self._done = False

    def is_done(self) -> bool:
        return self._done

    async def defer(self, **kwargs) -> None:
        self._done = True


def _command_interaction(user_id: int = 1, left: frozenset[int] = frozenset()):
    """left = 서버를 나간 유저 id — 멤버 캐시에 없다(get_member → None)."""
    guild = SimpleNamespace(
        get_member=lambda uid: None if uid in left else SimpleNamespace(id=uid)
    )
    return SimpleNamespace(
        guild_id=1,
        guild=guild,
        user=SimpleNamespace(id=user_id),
        response=_DeferResponse(),
        followup=_Followup(),
    )


def _union_info():
    return SimpleNamespace(
        date="2026-10-11",
        union_level=9000,
        union_grade="그랜드 마스터 유니온",
        artifact_level=60,
        champion_grades=[],
    )


async def test_union_result_carries_tabs_view(monkeypatch):
    async def fake_mixed(sf, nexon, guild_id, members, nicknames, realm=None, **kw):
        return [_target(1)], []

    async def fake_fetch_each(*, targets, nexon, session_factory, command, fetch):
        return [TargetOutcome(target=t, data=_union_info()) for t in targets]

    monkeypatch.setattr(comparison, "resolve_mixed_targets", fake_mixed)
    monkeypatch.setattr(union_commands.reg, "fetch_each", fake_fetch_each)

    interaction = _command_interaction()
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    await union_commands.handle_union(deps, interaction, [union_commands_member()])

    [sent] = interaction.followup.sent
    view = sent["view"]
    assert isinstance(view, ComparisonTabsView)
    assert view.current == "union" and sent["wait"] is True
    assert view.message.id == 123  # 타임아웃 정리용 핸들 보관
    assert "file" not in sent  # 단일 카드 = 첨부 없음


def union_commands_member():
    return SimpleNamespace(id=1, display_name="유저1")


async def test_guard_failure_has_no_view(monkeypatch):
    async def fake_mixed(sf, nexon, guild_id, members, nicknames, realm=None, **kw):
        return [], []  # 등록자 0명

    monkeypatch.setattr(comparison, "resolve_mixed_targets", fake_mixed)
    interaction = _command_interaction()
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    await char_commands.handle_item(deps, interaction, "무기", [])
    [sent] = interaction.followup.sent
    # 탭 뷰는 없고, 등록자 0명 안내에는 등록 버튼만 붙는다(ADR-0026).
    assert not isinstance(sent["view"], ComparisonTabsView)
    assert [c.label for c in sent["view"].children] == [
        "닉네임으로 등록",
        "API 키로 한 번에",
    ]


async def test_tab_builders_route_to_domain_builders(monkeypatch):
    seen: dict = {}

    async def fake_spec(deps, targets, missing, *, notes=(), realm=None, guild=None):
        seen["spec"] = (targets, notes, realm, guild)
        return "spec"

    async def fake_item(deps, targets, missing, slot, *, notes=(), self_id, realm=None):
        seen["item"] = (slot, self_id, realm)
        return "item"

    async def fake_union(deps, targets, missing, *, notes=()):
        seen["union"] = notes
        return "union"

    monkeypatch.setattr(char_commands, "build_spec_message", fake_spec)
    monkeypatch.setattr(char_commands, "build_item_message", fake_item)
    monkeypatch.setattr(union_commands, "build_union_message", fake_union)

    builders = char_commands.make_tab_builders(object(), 7, Realm.CHALLENGERS, "GUILD")
    assert await builders["spec"]([_target(1)], [], ["n"], None) == "spec"
    assert await builders["item"]([], [], [], "장갑") == "item"
    assert await builders["union"]([], [], ["u"], None) == "union"
    assert seen == {
        "spec": ([_target(1)], ["n"], Realm.CHALLENGERS, "GUILD"),
        "item": ("장갑", 7, Realm.CHALLENGERS),
        "union": ["u"],
    }


# ── 리뷰 반영: 본인 우선 절단 · 실패 시 탭 복원 · 마지막 클릭 토큰 ─────────


async def test_spec_tab_keeps_author_when_not_first():
    # 등록자 ≤10 무인자는 선정 없이 DB 순서 — 본인(uid 1)이 맨 뒤여도 스펙 탭에 들어가야 한다.
    targets = [_target(uid) for uid in (2, 3, 4, 5, 6, 7, 8, 1)]
    view, rec = _view(targets=targets, current="item", slot="무기")
    await view.switch(_click(), "spec", None)
    [(spec_targets, _, _, _)] = rec.calls
    assert [t.discord_user_id for t in spec_targets] == [1, 2, 3, 4, 5]


async def test_failed_final_edit_restores_previous_tab():
    view, _ = _view(current="spec")
    click = _click()
    attempts: list[dict] = []

    async def edit_original_response(**kwargs):
        attempts.append(kwargs)
        if "embed" in kwargs:  # 결과 교체(첨부 413 등) 실패
            raise discord.HTTPException(SimpleNamespace(status=413, reason="x"), "big")

    click.edit_original_response = edit_original_response
    await view.switch(click, "union", None)
    assert view.current == "spec"  # 화면은 이전 탭 그대로
    assert not view.union_button.disabled  # 원하던 탭을 다시 누를 수 있다
    assert attempts[-1] == {"view": view} and not view.busy


async def test_timeout_uses_last_click_token():
    view, _ = _view()
    message_edits: list[dict] = []

    async def message_edit(**kwargs):
        message_edits.append(kwargs)

    view.message = SimpleNamespace(edit=message_edit)
    click = _click()
    await view.switch(click, "union", None)
    await view.on_timeout()
    assert click.original_edits[-1] == {"view": None}  # 클릭 토큰으로 정리
    assert message_edits == []  # 원 명령 토큰(만료 가능)은 쓰지 않음


# ── 빌더: 전원 실패 = 첨부 없는 실패 임베드 ──────────────────────────────────


async def test_union_builder_all_failed_has_no_file(monkeypatch):
    async def fake_fetch_each(*, targets, nexon, session_factory, command, fetch):
        return [TargetOutcome(target=t, error="조회 실패") for t in targets]

    monkeypatch.setattr(union_commands.reg, "fetch_each", fake_fetch_each)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    message = await union_commands.build_union_message(deps, [_target(1)], [])
    assert message.file is None and message.embed.title == "유니온 비교"


async def test_spec_builder_all_failed_has_no_file(monkeypatch):
    async def fake_fetch(deps, targets, *, detail, command="스펙"):
        return [TargetOutcome(target=t, error="조회 실패") for t in targets]

    monkeypatch.setattr(char_commands, "fetch_spec_outcomes", fake_fetch)
    message = await char_commands.build_spec_message(object(), [_target(1)], [])
    assert message.file is None and message.embed.title == "스펙 비교"


# ── 핸들러 배선: /스펙 · /아이템 ─────────────────────────────────────────────


async def test_spec_handler_attaches_view_with_selected_targets(monkeypatch):
    registrants = [_target(uid) for uid in range(1, 8)]  # 7명 → 무인자 5명 선정
    captured: dict = {}

    async def fake_resolve(session_factory, guild_id, members, realm=None):
        return list(registrants), []

    async def fake_build(deps, targets, missing, *, notes=(), realm=None, guild=None):
        captured["targets"] = list(targets)
        captured["guild"] = guild
        return ComparisonMessage(discord.Embed(title="스펙"))

    monkeypatch.setattr(comparison, "resolve_targets", fake_resolve)
    monkeypatch.setattr(comparison, "random", random.Random(0))
    monkeypatch.setattr(char_commands, "build_spec_message", fake_build)

    interaction = _command_interaction(user_id=1)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    await char_commands.handle_spec(deps, interaction, [])

    [sent] = interaction.followup.sent
    view = sent["view"]
    assert view.current == "spec"
    assert view._targets == captured["targets"] and len(view._targets) == 5
    assert captured["guild"] is interaction.guild  # 이름 아래 서버 별명에 쓴다
    assert view._notes[0] == "등록자 7명 중 5명"  # 탭 전환에도 같은 안내 재사용


async def test_item_handler_attaches_view_with_slot(monkeypatch):
    async def fake_mixed(sf, nexon, guild_id, members, nicknames, realm=None, **kw):
        return [_target(1), _target(2)], []

    async def fake_build(
        deps, targets, missing, slot, *, notes=(), self_id, realm=None
    ):
        return ComparisonMessage(discord.Embed(title=slot), discord.File(__file__))

    monkeypatch.setattr(comparison, "resolve_mixed_targets", fake_mixed)
    monkeypatch.setattr(char_commands, "build_item_message", fake_build)

    interaction = _command_interaction(user_id=1)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    await char_commands.handle_item(deps, interaction, "무기", [object()])

    [sent] = interaction.followup.sent
    view = sent["view"]
    assert (view.current, view.slot) == ("item", "무기")
    assert [o.value for o in view.slot_select.options if o.default] == ["무기"]
    assert "file" in sent


# ── 대상 변경 (ADR-0027) ─────────────────────────────────────────────────────


def _resolver(result_targets, failed=()):
    calls: list[tuple] = []

    async def resolve(members, nicknames):
        calls.append((members, nicknames))
        return list(result_targets), list(failed)

    return resolve, calls


async def test_user_select_defaults_to_shown_owners():
    guest = Target(guild_id=1, discord_user_id=0, nickname="게스트", ocid="g")
    view, _ = _view(targets=[_target(1), _target(2), guest, _target(2)])
    assert [d.id for d in view.user_select.default_values] == [1, 2]  # 게스트·중복 제외
    assert view.user_select.max_values == 5

    crowded, _ = _view(targets=[_target(i) for i in range(1, 8)], current="item")
    assert crowded.user_select.default_values == []  # 선택 상한(5) 초과면 비움


async def test_user_pick_replaces_all_targets_and_rebuilds_current_tab():
    resolve, calls = _resolver(
        [_target(3)], [TargetOutcome(_target(4), error="미등록")]
    )
    view, rec = _view(current="item", slot="무기", notes=["랜덤 안내"], resolve=resolve)
    picked = [SimpleNamespace(id=3), SimpleNamespace(id=4)]
    view.user_select._values = picked
    click = _click()
    await view._on_users(click)

    assert calls == [(picked, [])]
    [(targets, missing, notes, slot)] = rec.calls
    assert [t.ocid for t in targets] == ["o3"] and slot == "무기"
    assert [o.error for o in missing] == ["미등록"] and notes == []  # 랜덤 안내는 버림
    assert click.response.edits[0]["users"] is True  # 조회 동안 전체 비활성
    assert not view.user_select.disabled and not view.busy
    assert [d.id for d in view.user_select.default_values] == [3]
    assert click.original_edits[-1]["view"] is view


async def test_add_nicknames_appends_to_shown_targets():
    extra = Target(guild_id=1, discord_user_id=0, nickname="랭커", ocid="r")
    resolve, calls = _resolver([extra, _target(1)])  # 닉1 은 이미 화면에 있음
    view, rec = _view(resolve=resolve)
    await view.add_nicknames(_click(), ["랭커", "닉1"])

    assert calls == [([], ["랭커", "닉1"])]
    [(targets, missing, notes, _slot)] = rec.calls
    assert [t.ocid for t in targets] == ["o1", "o2", "r"]
    assert [o.error for o in missing] == ["미등록"]  # 기존 실패 줄 유지


async def test_add_beyond_five_is_rejected_without_changing_anything():
    extra = Target(guild_id=1, discord_user_id=0, nickname="랭커", ocid="r")
    resolve, calls = _resolver([extra])
    view, rec = _view(targets=[_target(i) for i in range(1, 6)], resolve=resolve)
    click = _click()
    await view.add_nicknames(click, ["랭커"])

    assert rec.calls == [] and len(view._targets) == 5
    assert calls == []  # 이미 꽉 찼으면 닉네임 조회조차 하지 않는다
    [sent] = click.followup.sent
    assert sent["ephemeral"] is True and sent["embed"].description == TARGETS_FULL
    assert not view.user_select.disabled and not view.busy
    # 조회 없이 끝난 거부는 쿨다운을 쓰지 않는다 → 바로 다시 시도 가능.
    retry = _click(at=1.0)
    await view.add_nicknames(retry, ["랭커"])
    assert retry.followup.sent[0]["embed"].description == TARGETS_FULL


async def test_add_reports_duplicates_and_unresolved_names():
    resolve, _ = _resolver([_target(1)])
    view, rec = _view(resolve=resolve)
    click = _click()
    await view.add_nicknames(click, ["닉1"])
    assert click.followup.sent[0]["embed"].description == ALREADY_SHOWN

    ghost = Target(guild_id=1, discord_user_id=0, nickname="없는닉", ocid="")
    resolve, _ = _resolver([], [TargetOutcome(ghost, error="캐릭터를 찾지 못했어요.")])
    view, rec = _view(resolve=resolve)
    click = _click(at=cooldowns.SPEC_PER + 1)  # 앞 시도의 쿨다운이 지난 뒤
    await view.add_nicknames(click, ["없는닉"])
    description = click.followup.sent[0]["embed"].description
    assert description.startswith(NO_NEW_TARGETS)
    assert "**없는닉** — 캐릭터를 찾지 못했어요." in description
    assert rec.calls == []


async def test_failed_nickname_is_escaped_in_the_reason():
    ghost = Target(guild_id=1, discord_user_id=0, nickname="**<@1>**", ocid="")
    resolve, _ = _resolver([], [TargetOutcome(ghost, error="없어요.")])
    view, _ = _view(resolve=resolve)
    click = _click()
    await view.add_nicknames(click, ["**<@1>**"])
    description = click.followup.sent[0]["embed"].description
    assert r"• **\*\*\<@1>\*\*** — 없어요." in description


async def test_blank_or_too_many_nicknames_are_rejected_before_any_lookup():
    """빈 닉네임 목록은 해석기에서 '서버 전체'를 뜻한다 — 해석기까지 가면 안 된다."""
    resolve, calls = _resolver([_target(7), _target(8)])
    view, rec = _view(resolve=resolve)

    blank = _click()
    await view.add_nicknames(blank, [])  # 입력창에 공백·쉼표만 넣은 경우
    assert blank.followup.sent[0]["embed"].description == NO_NICKNAMES

    many = _click(at=1.0)  # 조회 전 거부라 쿨다운 없음
    await view.add_nicknames(many, [f"닉{i}" for i in range(6)])
    assert many.followup.sent[0]["embed"].description == TOO_MANY_NICKNAMES

    assert calls == [] and rec.calls == []
    assert [t.ocid for t in view._targets] == ["o1", "o2"]


async def test_rejection_after_lookup_keeps_cooldown():
    """닉네임 조회(넥슨 콜)가 나간 뒤의 거부는 쿨다운을 되돌리지 않는다."""
    ghost = Target(guild_id=1, discord_user_id=0, nickname="없는닉", ocid="")
    resolve, calls = _resolver([], [TargetOutcome(ghost, error="못 찾음")])
    view, _ = _view(resolve=resolve)
    await view.add_nicknames(_click(at=0.0), ["없는닉"])

    again = _click(at=2.0)
    await view.add_nicknames(again, ["없는닉"])
    assert len(calls) == 1  # 두 번째는 조회 없이 쿨다운 안내
    assert "<t:" in again.followup.sent[0]["embed"].description


async def test_spec_tab_cap_is_what_select_and_add_see():
    """10명 집합의 스펙 탭은 5명만 보인다 — 선택 메뉴 기본값·추가 상한도 그 5명 기준."""
    targets = [_target(i) for i in range(2, 12)] + [_target(1)]  # 본인(1)은 맨 뒤
    resolve, calls = _resolver([_target(99)])
    view, rec = _view(targets=targets, current="spec", resolve=resolve)
    assert [d.id for d in view.user_select.default_values] == [1, 2, 3, 4, 5]

    click = _click()
    await view.add_nicknames(click, ["랭커"])
    assert click.followup.sent[0]["embed"].description == TARGETS_FULL
    assert calls == [] and rec.calls == []

    item_view, _ = _view(targets=targets, current="item", slot="무기")
    assert item_view.user_select.default_values == []  # 11명 화면은 기본값 비움


async def test_members_who_left_are_not_select_defaults():
    view, _ = _view(
        targets=[_target(1), _target(2), _target(3)], is_member=lambda uid: uid != 2
    )
    assert [d.id for d in view.user_select.default_values] == [1, 3]


async def test_handler_wires_guild_membership_into_select_defaults(monkeypatch):
    async def fake_mixed(sf, nexon, guild_id, members, nicknames, realm=None, **kw):
        return [_target(1), _target(2)], []

    async def fake_fetch_each(*, targets, nexon, session_factory, command, fetch):
        return [TargetOutcome(target=t, data=_union_info()) for t in targets]

    monkeypatch.setattr(comparison, "resolve_mixed_targets", fake_mixed)
    monkeypatch.setattr(union_commands.reg, "fetch_each", fake_fetch_each)
    interaction = _command_interaction(left=frozenset({2}))
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    await union_commands.handle_union(deps, interaction, [union_commands_member()])

    view = interaction.followup.sent[0]["view"]
    assert [d.id for d in view.user_select.default_values] == [1]  # 나간 2번 제외


async def test_failed_result_edit_restores_previous_targets():
    """결과 교체가 실패하면 화면은 이전 대상 — 뷰의 대상·선택 기본값도 이전으로."""
    resolve, _ = _resolver([_target(3)])
    view, rec = _view(notes=["랜덤 안내"], resolve=resolve)
    view.user_select._values = [SimpleNamespace(id=3)]
    click = _click()
    attempts: list[dict] = []

    async def edit_original_response(**kwargs):
        attempts.append(kwargs)
        if "embed" in kwargs:
            raise discord.HTTPException(SimpleNamespace(status=413, reason="x"), "big")

    click.edit_original_response = edit_original_response
    await view._on_users(click)

    assert len(rec.calls) == 1  # 조회·렌더까지는 됐다
    assert [t.ocid for t in view._targets] == ["o1", "o2"]
    assert view._notes == ["랜덤 안내"] and len(view._missing) == 1
    assert [d.id for d in view.user_select.default_values] == [1, 2]
    assert attempts[-1] == {"view": view} and not view.busy


async def test_reroll_uses_current_tab_and_replaces_notes():
    seen: list[str] = []

    async def reroll(tab):
        seen.append(tab)
        return [_target(5), _target(6)], [], ["등록자 12명 중 랜덤 10명"]

    view, rec = _view(current="union", reroll=reroll)
    await view._on_reroll(_click())
    assert seen == ["union"]
    [(targets, missing, notes, _slot)] = rec.calls
    assert [t.ocid for t in targets] == ["o5", "o6"] and missing == []
    assert notes == ["등록자 12명 중 랜덤 10명"]


@pytest.mark.parametrize(("registered", "shown"), [(5, False), (6, True)])
async def test_reroll_button_is_hidden_when_everyone_fits(
    monkeypatch, registered, shown
):
    async def fake_resolve(session_factory, guild_id, members, realm=None):
        everyone = [_target(uid) for uid in range(1, registered + 1)]
        return [t for t in everyone if not members or t.discord_user_id == 1], []

    async def fake_build(deps, targets, missing, *, notes=(), realm=None, guild=None):
        return ComparisonMessage(discord.Embed(title="스펙"))

    monkeypatch.setattr(comparison, "resolve_targets", fake_resolve)
    monkeypatch.setattr(char_commands, "build_spec_message", fake_build)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    for members in ([], [union_commands_member()]):  # 무인자·지정 모두 등록자 수 기준
        interaction = _command_interaction()
        await char_commands.handle_spec(deps, interaction, members)
        view = interaction.followup.sent[0]["view"]
        assert (view.reroll_button in view.children) is shown
        assert view.add_button in view.children


async def test_reroll_with_no_registrants_is_rejected():
    async def reroll(tab):
        return [], [], []

    view, rec = _view(reroll=reroll)
    click = _click()
    await view._on_reroll(click)
    assert rec.calls == []
    assert click.followup.sent[0]["embed"].description == NO_TARGETS


async def test_retarget_cooldown_blocks_second_change_and_restores_select():
    resolve, calls = _resolver([_target(3)])
    view, rec = _view(resolve=resolve)
    view.user_select._values = [SimpleNamespace(id=3)]
    await view._on_users(_click(at=0.0))

    blocked = _click(at=3.0)
    await view._on_users(blocked)
    assert len(calls) == 1 and len(rec.calls) == 1  # 두 번째는 조회 없음
    assert (
        blocked.response.edits
        == [{"spec": True, "union": False, "select": False, "users": False}]
    )  # 화면 그대로 다시 그려 선택 메뉴를 실제 대상으로 되돌림(스펙 탭 버튼만 원래 비활성)
    [sent] = blocked.followup.sent
    assert sent["ephemeral"] is True and "<t:" in sent["embed"].description

    await view._on_users(_click(at=cooldowns.SPEC_PER + 0.1))
    assert len(calls) == 2


async def test_retarget_is_ignored_while_busy_and_recovers_from_errors():
    async def boom(members, nicknames):
        raise RuntimeError("넥슨 장애")

    view, rec = _view(resolve=boom)
    view.busy = True
    click = _click()
    await view.add_nicknames(click, ["랭커"])
    assert click.response.deferred and not click.response.edits

    view.busy = False
    click = _click()
    await view.add_nicknames(click, ["랭커"])
    assert rec.calls == [] and not view.busy
    assert [t.ocid for t in view._targets] == ["o1", "o2"]  # 대상은 이전 그대로
    assert not view.add_button.disabled


async def test_add_button_opens_modal_that_feeds_parsed_nicknames():
    view, _ = _view()
    modals: list = []

    async def send_modal(modal):
        modals.append(modal)

    click = _click()
    click.response.send_modal = send_modal
    await view._on_add(click)
    [modal] = modals

    received: list = []

    async def fake_add(interaction, nicknames):
        received.append(nicknames)

    view.add_nicknames = fake_add
    modal.nicknames._value = "랭커, 부캐 ,랭커"
    await modal.on_submit(_click())
    assert received == [["랭커", "부캐"]]


async def test_retargeters_follow_origin_command_rules(monkeypatch):
    calls: list[tuple] = []

    async def fake_mixed(sf, nexon, guild_id, members, nicknames, realm=None, **kw):
        calls.append((members, nicknames, realm, kw["command"]))
        return [_target(i) for i in range(1, 13)], []

    monkeypatch.setattr(comparison, "resolve_mixed_targets", fake_mixed)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    interaction = SimpleNamespace(guild_id=1, user=SimpleNamespace(id=1))

    resolve, reroll = char_commands.make_retargeters(
        deps, interaction, "item", Realm.CHALLENGERS
    )
    await resolve(["m"], ["n"])
    assert calls[-1] == (["m"], ["n"], Realm.CHALLENGERS, "아이템")
    targets, _missing, notes = await reroll("spec")
    assert len(targets) == 5 and 1 in [t.discord_user_id for t in targets]
    assert notes[0] == "등록자 12명 중 5명"
    targets, _missing, _notes = await reroll("item")
    assert len(targets) == 10

    resolve, _ = char_commands.make_retargeters(deps, interaction, "union", Realm.MAIN)
    await resolve([], [])
    assert calls[-1] == ([], [], None, "유니온")  # /유니온 은 realm 무필터
