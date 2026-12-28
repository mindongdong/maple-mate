"""비교 결과 탭 전환 View (ADR-0022) — `/스펙`·`/아이템`·`/유니온` 결과 메시지에 붙는다.

스펙·유니온 버튼 + 아이템 부위 Select. 실행자만 조작하고 메시지를 제자리에서 교체한다.
최초 실행 때 해석된 대상 집합(targets + 사전 실패 missing)과 무인자 안내 줄(notes)을 그대로
재사용한다(재해석·재랜덤 없음). 빌더는 핸들러가 주입한다 — 도메인(character·union)이 이미
`bot` 을 import 하므로 여기서 도메인을 import 하면 순환이 생긴다.

대상 변경(ADR-0027): 유저 다중 선택 = 그 유저들로 대상 전체 교체, `닉네임 추가` = 지금 화면에
덧붙임, `재실행` = 무인자 랜덤 재선정. 합쳐 최대 5명(ADR-0021 상한)이고, 새 조회가 나가므로
탭 전환과 달리 시간 쿨다운을 건다. 대상 해석·재선정도 빌더처럼 핸들러가 주입한다.

non-persistent(재시작 시 무효 — Bitik·페이지네이터와 같은 감수). discord.py 의 timeout 은
**마지막 클릭부터의 유휴 시간**이라 원 명령 토큰(15분)이 먼저 만료될 수 있다 → on_timeout 은
마지막 클릭 인터랙션(클릭마다 새 15분 토큰)으로 컴포넌트를 지우고, 클릭이 없었을 때만 원 메시지를 쓴다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import discord

from ..registration.service import Target, TargetOutcome
from . import cooldowns
from .comparison import (
    MAX_SPECIFIED_TARGETS,
    ComparisonMessage,
    parse_nicknames,
)
from .embeds import make_embed
from .names import safe_name

log = logging.getLogger(__name__)

Tab = Literal["spec", "item", "union"]
# (대상, 사전 실패, 안내 줄, 부위) → 메시지. 부위는 item 탭만 쓴다.
Builder = Callable[
    [list[Target], list[TargetOutcome], list[str], str | None],
    Awaitable[ComparisonMessage],
]

# (유저, 닉네임) → (대상, 사전 실패). 최초 명령과 같은 해석 규칙·realm.
Resolver = Callable[
    [list[discord.abc.User], list[str]],
    Awaitable[tuple[list[Target], list[TargetOutcome]]],
]
# 현재 탭 → (대상, 사전 실패, 안내 줄). 무인자 랜덤 재선정(탭별 상한).
Reroller = Callable[
    [Tab], Awaitable[tuple[list[Target], list[TargetOutcome], list[str]]]
]


@dataclass(frozen=True)
class Rejected:
    """대상 변경 거부. looked_up=True 면 넥슨 조회가 이미 나갔으므로 쿨다운을 유지한다."""

    reason: str
    looked_up: bool = False


# 대상 변경 결과: 새 (대상, 사전 실패, 안내 줄) 또는 거부.
Retargeted = tuple[list[Target], list[TargetOutcome], list[str]] | Rejected

TABS_TIMEOUT = 600.0  # 유휴 10분 — 마지막 클릭 토큰(15분) 수명 안
# /스펙 1명당 ≈13콜 — 무인자 아이템·유니온(최대 10명)에서 넘어오면 본인 우선 5명만.
SPEC_TAB_CAP = 5
SPEC_TRUNCATED_NOTE = (
    f"스펙은 최대 {SPEC_TAB_CAP}명 — 본인 우선 {SPEC_TAB_CAP}명만 비교했어요"
)
NOT_AUTHOR = "본인만 조작할 수 있어요."
TARGETS_FULL = (
    f"비교 대상은 최대 {MAX_SPECIFIED_TARGETS}명이에요."
    " 아래 선택 메뉴에서 대상을 줄인 뒤 추가해 주세요."
)
NO_NICKNAMES = "추가할 닉네임을 입력해 주세요."
TOO_MANY_NICKNAMES = (
    f"닉네임은 한 번에 최대 {MAX_SPECIFIED_TARGETS}개까지 추가할 수 있어요."
)
NO_NEW_TARGETS = "추가할 수 있는 캐릭터를 찾지 못했어요."
ALREADY_SHOWN = "이미 비교 중인 캐릭터예요."
NO_TARGETS = "비교할 수 있는 등록 캐릭터가 없어요."
_MODAL_TIMEOUT = 600.0

# 대상 변경은 새 넥슨 조회를 만든다 → 슬래시 스펙류와 같은 간격(뷰 전체 공유, per-user).
_RETARGET_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SPEC_PER)


class NicknameAddModal(discord.ui.Modal, title="닉네임으로 대상 추가"):
    nicknames: discord.ui.TextInput = discord.ui.TextInput(
        label="메이플 닉네임 (쉼표로 여러 명)", min_length=1, max_length=100
    )

    def __init__(self, view: ComparisonTabsView) -> None:
        super().__init__(timeout=_MODAL_TIMEOUT)
        self._view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._view.add_nicknames(
            interaction, parse_nicknames(self.nicknames.value)
        )


class ComparisonTabsView(discord.ui.View):
    def __init__(
        self,
        *,
        author_id: int,
        targets: Sequence[Target],
        missing: Sequence[TargetOutcome],
        notes: Sequence[str],
        current: Tab,
        slot: str | None,
        slots: Sequence[str],
        builders: Mapping[Tab, Builder],
        resolve: Resolver,
        reroll: Reroller,
        can_reroll: bool,
        is_member: Callable[[int], bool],
        timeout: float = TABS_TIMEOUT,
    ) -> None:
        super().__init__(timeout=timeout)
        self._author_id = author_id
        self._targets = list(targets)
        self._missing = list(missing)
        self._notes = list(notes)
        self._builders = builders
        self._resolve = resolve
        self._reroll = reroll
        self._is_member = is_member
        self.current: Tab = current
        self.slot = slot
        self.busy = False
        self.message: discord.Message | None = None
        self._last_interaction: discord.Interaction | None = None

        self.spec_button: discord.ui.Button = discord.ui.Button(label="스펙", row=0)
        self.union_button: discord.ui.Button = discord.ui.Button(label="유니온", row=0)
        self.slot_select: discord.ui.Select = discord.ui.Select(
            placeholder="아이템 부위 선택",
            row=1,
            options=[discord.SelectOption(label=s, value=s) for s in slots],
        )
        self.reroll_button: discord.ui.Button = discord.ui.Button(label="재실행", row=0)
        self.add_button: discord.ui.Button = discord.ui.Button(
            label="닉네임 추가", row=0
        )
        self.user_select: discord.ui.UserSelect = discord.ui.UserSelect(
            placeholder=f"비교 대상 바꾸기 (최대 {MAX_SPECIFIED_TARGETS}명)",
            min_values=1,
            max_values=MAX_SPECIFIED_TARGETS,
            row=2,
        )
        self.spec_button.callback = self._on_spec  # type: ignore[method-assign]
        self.union_button.callback = self._on_union  # type: ignore[method-assign]
        self.slot_select.callback = self._on_slot  # type: ignore[method-assign]
        self.reroll_button.callback = self._on_reroll  # type: ignore[method-assign]
        self.add_button.callback = self._on_add  # type: ignore[method-assign]
        self.user_select.callback = self._on_users  # type: ignore[method-assign]
        self._controls = (
            self.spec_button,
            self.union_button,
            # 등록자가 적으면 다시 골라도 같은 전원이라 버튼을 뺀다(ADR-0027).
            *((self.reroll_button,) if can_reroll else ()),
            self.add_button,
            self.slot_select,
            self.user_select,
        )
        for item in self._controls:
            self.add_item(item)
        self.sync_components()

    # ── 상태 → 컴포넌트 ────────────────────────────────────────────────────

    def sync_components(self) -> None:
        """현재 탭 버튼은 primary·disabled, 아이템 탭이면 그 부위를 Select 기본값으로.

        유저 선택 메뉴는 지금 화면에 보이는 대상의 주인들을 기본값으로 보여준다. 게스트와 서버를
        나간 등록자는 뺀다 — 선택 메뉴가 고를 수 없는 유저를 기본값으로 넣을 수 없다.
        """
        for control in self._controls:
            control.disabled = False
        for button, tab in ((self.spec_button, "spec"), (self.union_button, "union")):
            active = self.current == tab
            button.style = (
                discord.ButtonStyle.primary if active else discord.ButtonStyle.secondary
            )
            button.disabled = active
        for option in self.slot_select.options:
            option.default = self.current == "item" and option.value == self.slot
        owners = dict.fromkeys(
            t.discord_user_id
            for t in self._visible(self.current)
            if t.discord_user_id and self._is_member(t.discord_user_id)
        )
        self.user_select.default_values = (
            [
                discord.SelectDefaultValue(
                    id=uid, type=discord.SelectDefaultValueType.user
                )
                for uid in owners
            ]
            if len(owners) <= MAX_SPECIFIED_TARGETS
            else []
        )

    def _visible(self, tab: Tab) -> list[Target]:
        """그 탭 화면에 실제로 나오는 대상. 스펙 탭은 6명 이상이면 본인 우선 5명만 보인다.

        본인 먼저(안정 정렬) — 등록자 ≤10 무인자는 선정 없이 DB 순서라 본인이 뒤에 있을 수 있다.
        스펙 표는 전투력순이라 표시 순서엔 영향 없음.
        """
        if tab == "spec" and len(self._targets) > SPEC_TAB_CAP:
            mine_first = sorted(
                self._targets, key=lambda t: t.discord_user_id != self._author_id
            )
            return mine_first[:SPEC_TAB_CAP]
        return self._targets

    def _disable_all(self) -> None:
        for control in self._controls:
            control.disabled = True

    # ── 상호작용 ───────────────────────────────────────────────────────────

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self._author_id:
            await interaction.response.send_message(NOT_AUTHOR, ephemeral=True)
            return False
        return True

    async def _on_spec(self, interaction: discord.Interaction) -> None:
        await self.switch(interaction, "spec", None)

    async def _on_union(self, interaction: discord.Interaction) -> None:
        await self.switch(interaction, "union", None)

    async def _on_slot(self, interaction: discord.Interaction) -> None:
        await self.switch(interaction, "item", self.slot_select.values[0])

    async def _on_reroll(self, interaction: discord.Interaction) -> None:
        async def compute() -> Retargeted:
            targets, missing, notes = await self._reroll(self.current)
            return (targets, missing, notes) if targets else Rejected(NO_TARGETS)

        await self.retarget(interaction, compute)

    async def _on_add(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(NicknameAddModal(self))

    async def _on_users(self, interaction: discord.Interaction) -> None:
        picked = list(self.user_select.values)

        async def compute() -> Retargeted:
            targets, missing = await self._resolve(picked, [])
            return targets, missing, []

        await self.retarget(interaction, compute)

    async def add_nicknames(
        self, interaction: discord.Interaction, nicknames: list[str]
    ) -> None:
        """입력창 제출: 닉네임으로 해석한 캐릭터를 지금 화면의 대상에 덧붙인다(합쳐 최대 5명).

        조회 전에 걸러낼 수 있는 것(빈 입력·입력 수·이미 꽉 참)은 먼저 거부한다 — 빈 닉네임
        목록은 해석기에서 '서버 전체'를 뜻하고, 닉네임마다 넥슨 조회가 나가기 때문이다.
        """

        async def compute() -> Retargeted:
            shown = self._visible(self.current)
            if not nicknames:
                return Rejected(NO_NICKNAMES)
            if len(nicknames) > MAX_SPECIFIED_TARGETS:
                return Rejected(TOO_MANY_NICKNAMES)
            if len(shown) >= MAX_SPECIFIED_TARGETS:
                return Rejected(TARGETS_FULL)
            added, failed = await self._resolve([], nicknames)
            shown_ocids = {t.ocid for t in shown}
            fresh = [t for t in added if t.ocid not in shown_ocids]
            if not fresh:
                if not failed:
                    return Rejected(ALREADY_SHOWN, looked_up=True)
                reasons = [
                    f"• **{safe_name(o.target.nickname)}** — {o.error}" for o in failed
                ]
                return Rejected("\n".join([NO_NEW_TARGETS, *reasons]), looked_up=True)
            if len(shown) + len(fresh) > MAX_SPECIFIED_TARGETS:
                return Rejected(TARGETS_FULL, looked_up=True)
            return [*shown, *fresh], [*self._missing, *failed], []

        await self.retarget(interaction, compute)

    async def retarget(
        self,
        interaction: discord.Interaction,
        compute: Callable[[], Awaitable[Retargeted]],
    ) -> None:
        """대상 변경 공통: 쿨다운 → 전체 비활성 응답(3초 기한) → 새 대상 → 현재 탭 재조회.

        거부(쿨다운·상한·해석 실패)면 화면은 그대로 두고 사유만 본인에게 보낸다. 선택 메뉴는
        클라이언트가 고른 값을 들고 있으므로, 거부할 때도 메시지를 한 번 고쳐 실제 대상으로 되돌린다.
        결과 교체가 실패하면 대상도 이전으로 되돌린다 — 화면과 뷰 상태가 어긋나면 안 된다.
        """
        if self.busy:
            await interaction.response.defer()
            return
        retry_after = _RETARGET_COOLDOWN.retry_after(interaction)
        if retry_after is not None:
            await interaction.response.edit_message(view=self)
            await interaction.followup.send(
                embed=cooldowns.cooldown_embed(retry_after), ephemeral=True
            )
            return
        self.busy = True
        self._last_interaction = interaction
        previous = (self._targets, self._missing, self._notes)
        try:
            self._disable_all()
            await interaction.response.edit_message(view=self)
            result = await compute()
            if isinstance(result, Rejected):
                if not result.looked_up:  # 조회 없이 끝남 — 바로 다시 시도 가능
                    _RETARGET_COOLDOWN.reset(interaction)
                self.sync_components()
                await interaction.edit_original_response(view=self)
                await interaction.followup.send(
                    embed=make_embed("대상 변경", result.reason), ephemeral=True
                )
                return
            targets, missing, notes = result
            message = await self._builders[self.current](
                list(targets), list(missing), list(notes), self.slot
            )
            self._targets, self._missing, self._notes = targets, missing, notes
            self.sync_components()
            await interaction.edit_original_response(
                embed=message.embed,
                attachments=[message.file] if message.file is not None else [],
                view=self,
            )
        except Exception:
            log.exception("비교 대상 변경 실패")
            # 화면은 이전 대상 그대로 — 뷰 상태도 되돌려 재시도 가능하게
            self._targets, self._missing, self._notes = previous
            self.sync_components()
            try:
                await interaction.edit_original_response(view=self)
            except discord.HTTPException:
                pass
        finally:
            self.busy = False

    async def switch(
        self, interaction: discord.Interaction, tab: Tab, slot: str | None
    ) -> None:
        """탭 교체: 즉시 전체 비활성으로 응답(3초 기한) → 조회·렌더 → 결과·재활성 반영."""
        if self.busy:  # 진행 중 클릭(연타)은 조용히 확인만
            await interaction.response.defer()
            return
        self.busy = True
        self._last_interaction = interaction
        previous = (self.current, self.slot)
        try:
            self._disable_all()
            await interaction.response.edit_message(view=self)
            targets, notes = self._visible(tab), self._notes
            if len(targets) < len(self._targets):
                notes = [*notes, SPEC_TRUNCATED_NOTE]
            message = await self._builders[tab](
                list(targets), list(self._missing), list(notes), slot
            )
            self.current, self.slot = tab, slot
            self.sync_components()
            await interaction.edit_original_response(
                embed=message.embed,
                attachments=[message.file] if message.file is not None else [],
                view=self,
            )
        except Exception:
            log.exception("비교 탭 전환 실패 (%s)", tab)
            self.current, self.slot = (
                previous  # 화면은 이전 탭 그대로 — 재시도 가능하게
            )
            self.sync_components()
            try:
                await interaction.edit_original_response(view=self)
            except discord.HTTPException:
                pass
        finally:
            self.busy = False

    async def on_timeout(self) -> None:
        """컴포넌트 제거 — 마지막 클릭 토큰 우선(원 명령 토큰은 이미 만료됐을 수 있음)."""
        try:
            if self._last_interaction is not None:
                await self._last_interaction.edit_original_response(view=None)
            elif self.message is not None:
                await self.message.edit(view=None)
        except discord.HTTPException:
            pass  # 메시지가 지워졌거나 토큰 만료

    async def send(
        self, interaction: discord.Interaction, message: ComparisonMessage
    ) -> None:
        """최초 결과를 이 View 와 함께 followup 으로 보낸다(타임아웃 정리용 메시지 핸들 보관)."""
        kwargs: dict = {"embed": message.embed, "view": self, "wait": True}
        if message.file is not None:
            kwargs["file"] = message.file
        self.message = await interaction.followup.send(**kwargs)
