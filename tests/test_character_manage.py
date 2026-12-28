"""`/캐릭터목록` 관리 허브(ADR-0023) 단위테스트.

서비스(삭제·대표 자동 복귀·키 삭제)는 가짜 세션으로 발행 SQL·반환값을, View 는 상태 전환·확인 단계·
서비스 호출 인자·결과 문구를, 핸들러는 View 부착 조건을 검증한다(DB·디스코드 없이).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord
import pytest
from cryptography.fernet import Fernet

from maple_mate.bot import command_links
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration import commands as reg_commands
from maple_mate.registration import prompt, service
from maple_mate.registration.service import CharacterInfo
from maple_mate.security.crypto import KeyCipher


def _info(ocid: str, nick: str, level: int, rep: bool = False) -> CharacterInfo:
    return CharacterInfo(ocid=ocid, nickname=nick, level=level, is_representative=rep)


def _char_row(ocid: str, nick: str):
    return SimpleNamespace(
        guild_id=1, discord_user_id=10, ocid=ocid, maple_nickname=nick, level=200
    )


# ── 서비스: 가짜 세션 ────────────────────────────────────────────────────────


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _Session:
    def __init__(self, *, chars=(), reg=None, rowcount=0):
        self.chars = list(chars)
        self.reg = reg
        self.rowcount = rowcount
        self.statements: list = []
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, stmt):
        self.statements.append(stmt)
        if stmt.is_select:
            return _Rows(self.chars)
        return SimpleNamespace(rowcount=self.rowcount)

    async def get(self, model, key):
        return self.reg

    async def commit(self):
        self.committed = True


def _sql(stmt) -> str:
    return str(stmt.compile())


async def test_delete_characters_only_own_and_resets_rep_pointer():
    session = _Session(chars=[_char_row("o1", "본캐"), _char_row("o2", "부캐")])
    removed, unsubscribed = await service.delete_characters(
        lambda: session, 1, 10, ["o2", "남의것"]
    )

    assert (removed, unsubscribed) == (["부캐"], False)  # 1개 남음 → 구독 유지
    _, delete_stmt, update_stmt = session.statements
    assert delete_stmt.is_delete and "character.ocid IN" in _sql(delete_stmt)
    assert list(delete_stmt.compile().params.values())[-1] == ["o2"]  # 본인 것만
    # 지운 캐릭터가 대표였으면 포인터를 NULL(자동)로 — 본인 등록 행 범위로만
    assert update_stmt.is_update and "representative_ocid IN" in _sql(update_stmt)
    params = update_stmt.compile().params
    assert params["guild_id_1"] == 1 and params["discord_user_id_1"] == 10
    assert params["representative_ocid_1"] == ["o2"]
    assert session.committed


async def test_delete_all_characters_clears_scheduler_subscription():
    session = _Session(chars=[_char_row("o1", "본캐")], rowcount=1)
    removed, unsubscribed = await service.delete_characters(
        lambda: session, 1, 10, ["o1"]
    )
    assert (removed, unsubscribed) == (["본캐"], True)
    assert "scheduler_subscription" in _sql(session.statements[-1])


async def test_delete_characters_nothing_matching_is_noop():
    session = _Session(chars=[_char_row("o1", "본캐")])
    assert await service.delete_characters(lambda: session, 1, 10, ["x"]) == (
        [],
        False,
    )
    assert len(session.statements) == 1 and not session.committed  # 조회만
    assert await service.delete_characters(lambda: _Session(), 1, 10, []) == (
        [],
        False,
    )


async def test_reset_representative_sets_null():
    session = _Session()
    await service.reset_representative(lambda: session, 1, 10)
    [stmt] = session.statements
    assert stmt.is_update and stmt.compile().params["representative_ocid"] is None


_CIPHER = KeyCipher(Fernet.generate_key())


async def test_remove_key_clears_key_account_cache_and_subscription():
    enc = _CIPHER.encrypt("my-key")
    session = _Session(reg=SimpleNamespace(api_key_encrypted=enc), rowcount=1)
    had_key, unsubscribed = await service.remove_personal_key(
        lambda: session, _CIPHER, 1, 10
    )
    assert (had_key, unsubscribed) == (True, True)
    cache_stmt, update_stmt, sub_stmt = session.statements
    # 그 계정(키 식별자)의 이력 캐시만 삭제 — ADR-0024
    assert cache_stmt.is_delete and "history_cache" in _sql(cache_stmt)
    assert list(cache_stmt.compile().params.values()) == [_CIPHER.account_key("my-key")]
    assert update_stmt.compile().params["api_key_encrypted"] is None
    assert "scheduler_subscription" in _sql(sub_stmt)


async def test_remove_key_undecryptable_skips_cache_purge():
    other = KeyCipher(Fernet.generate_key()).encrypt("my-key")  # 다른 마스터 키
    session = _Session(reg=SimpleNamespace(api_key_encrypted=other), rowcount=0)
    assert await service.remove_personal_key(lambda: session, _CIPHER, 1, 10) == (
        True,
        False,
    )
    update_stmt, sub_stmt = session.statements  # 캐시 삭제 없이 키 삭제·구독 정리
    assert update_stmt.is_update and sub_stmt.is_delete


async def test_remove_key_without_key_still_clears_stale_subscription():
    session = _Session(reg=SimpleNamespace(api_key_encrypted=None), rowcount=0)
    assert await service.remove_personal_key(lambda: session, _CIPHER, 1, 10) == (
        False,
        False,
    )
    [delete_stmt] = session.statements  # 키 UPDATE·캐시 삭제 없음
    assert delete_stmt.is_delete and "scheduler_subscription" in _sql(delete_stmt)


# ── View ─────────────────────────────────────────────────────────────────────


class _Response:
    def __init__(self) -> None:
        self.edits: list[dict] = []
        self.deferred = False

    async def edit_message(self, **kwargs) -> None:
        # View 는 이후 계속 변하므로 응답 시점의 비활성 상태를 스냅샷으로 남긴다.
        kwargs["disabled_at_response"] = [i.disabled for i in kwargs["view"].children]
        self.edits.append(kwargs)

    async def defer(self, **kwargs) -> None:
        self.deferred = True


def _click(values: list[str] | None = None) -> SimpleNamespace:
    original: list[dict] = []

    async def edit_original_response(**kwargs):
        original.append(kwargs)

    return SimpleNamespace(
        data={"values": values} if values is not None else {},
        response=_Response(),
        edit_original_response=edit_original_response,
        original_edits=original,
    )


def _labels(view) -> list[tuple[str, bool]]:
    return [
        (item.label, item.disabled)
        for item in view.children
        if isinstance(item, discord.ui.Button)
    ]


def _select(view) -> discord.ui.Select:
    [select] = [i for i in view.children if isinstance(i, discord.ui.Select)]
    return select


def _final_note(click) -> str:
    return click.original_edits[-1]["content"]


class _Nexon:
    """캐릭터 조회는 되고 그림은 못 받는 넥슨. basics = 조회한 ocid 기록."""

    def __init__(self, level: int = 281) -> None:
        self.basics: list[str] = []
        self.level = level

    async def character_basic(self, ocid: str) -> dict:
        self.basics.append(ocid)
        return {"character_level": self.level, "world_name": "스카니아"}


def _view(monkeypatch, characters, has_key=True, reload_to=None):
    async def fake_get_characters(sf, scope, uid):
        return reload_to if reload_to is not None else characters

    async def fake_has_key(sf, scope, uid):
        return has_key

    monkeypatch.setattr(reg_commands.service, "get_characters", fake_get_characters)
    monkeypatch.setattr(reg_commands.service, "has_personal_key", fake_has_key)
    deps = SimpleNamespace(session_factory=object(), cipher=object(), nexon=_Nexon())
    return reg_commands.CharacterManageView(
        deps, scope=1, user_id=10, characters=characters, has_key=has_key
    )


HUB = ["🔄 계정 동기화", "🗑️ 캐릭터 삭제", "👑 대표 변경", "🔑 키 삭제"]


async def test_hub_buttons_reflect_state(monkeypatch):
    view = _view(monkeypatch, [], has_key=False)
    assert _labels(view) == [
        ("API 키 등록", False),
        ("🗑️ 캐릭터 삭제", True),
        ("👑 대표 변경", True),
    ]
    assert view.children[0].custom_id == prompt.KEY_BUTTON_ID  # on_interaction 이 처리
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)], has_key=True)
    assert _labels(view) == [(label, False) for label in HUB]


async def test_confirm_text_keeps_the_picture(monkeypatch):
    """안내·확인은 글만 바꾼다 — 첨부를 건드리면 그림이 사라진다."""
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    click = _click(["o1"])
    await view._picked_delete(click)
    [edit] = click.response.edits
    assert "**본캐** 을(를) 삭제할까요?" in edit["content"]
    assert edit["embed"] is None and "attachments" not in edit


def _count_images(monkeypatch, results: list[bytes | None]) -> list[str]:
    """pose_image 를 바꿔 끼운다. results 를 차례로 돌려주고 요청 주소를 기록한다."""
    asked: list[str] = []

    async def fake(nexon, image_url, action, emotion):
        asked.append(image_url)
        return results[len(asked) - 1]

    monkeypatch.setattr(reg_commands, "pose_image", fake)
    return asked


async def test_picture_is_fetched_once_but_failures_are_retried(monkeypatch):
    chars = [_info("o1", "본캐", 280, True), _info("o2", "부캐", 250)]
    view = _view(monkeypatch, chars)
    asked = _count_images(monkeypatch, [b"PNG", None, b"PNG"])
    await view.load_picture()  # o2 는 그림을 못 받음
    await view.load_picture()  # o2 만 다시
    await view.load_picture()  # 모두 있으니 안 받음
    assert len(asked) == 3
    assert view._deps.nexon.basics == ["o1", "o2", "o2"]


@pytest.mark.parametrize(
    "error",
    [
        NexonAPIError("X", "x", http_status=500, error_class=ErrorClass.TIMEOUT),
        ValueError("JSON 이 아닌 점검 페이지"),
        None,  # 응답이 오지 않음
    ],
)
async def test_nexon_trouble_never_blocks_list_or_registration(monkeypatch, error):
    async def down(ocid):
        if error is None:
            await asyncio.sleep(30)
        raise error

    monkeypatch.setattr(reg_commands, "_LOOK_TIMEOUT", 0.01)
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    view._deps.nexon.character_basic = down

    interaction = _command_interaction()
    await reg_commands.handle_character_list(view._deps, interaction)
    [sent] = interaction.followup.sent
    assert [f.filename for f in sent["files"]] == ["characters.png"]
    assert sent["ephemeral"] is True and _labels(sent["view"])

    async def register(**kwargs):
        return service.CharacterRegisterResult(
            ok=True, nickname="본캐", level=280, ocid="o1"
        )

    monkeypatch.setattr(reg_commands.service, "register_character", register)
    interaction = _command_interaction()
    await reg_commands.handle_character_register(view._deps, interaction, "본캐")
    [sent] = interaction.followup.sent
    assert sent["file"].filename == "registered.png" and sent["ephemeral"] is True


async def test_command_links_work_in_message_text(monkeypatch):
    monkeypatch.setitem(command_links._MENTIONS, "캐릭터등록", "</캐릭터등록:1>")
    assert "</캐릭터등록:1>" in _view(monkeypatch, [])._screen(None)["content"]


async def test_list_tiles_show_live_level_and_each_realm_representative(monkeypatch):
    captured: list = []

    def fake_render(tiles, limit):
        captured.extend(tiles)
        return b"PNG"

    monkeypatch.setattr(reg_commands, "render_character_list", fake_render)
    chars = [
        CharacterInfo("c1", "챌캐", 290, True, "챌린저스3"),
        CharacterInfo("m1", "본캐", 280, False, "스카니아"),
        CharacterInfo("m2", "부캐", 270, False, None),
    ]
    looks = {
        "c1": reg_commands._Look(level=291),
        "m1": reg_commands._Look(),  # 조회 실패 → 저장된 레벨
        "m2": reg_commands._Look(level=285),
    }
    await reg_commands.render_list(object(), chars, looks)
    # 본서버 먼저, 보이는 레벨순. 대표는 본서버·챌린저스 각각(명령이 실제로 쓰는 캐릭터).
    assert [(t.name, t.level, t.representative) for t in captured] == [
        ("부캐", 285, False),
        ("본캐", 280, True),
        ("챌캐", 291, True),
    ]


async def test_delete_flow_select_confirm_and_result(monkeypatch):
    chars = [_info("o1", "본캐", 280, rep=True), _info("o2", "부캐", 250)]
    view = _view(monkeypatch, chars, reload_to=[_info("o2", "부캐", 250, True)])
    calls: list = []

    async def fake_delete(sf, scope, uid, ocids):
        calls.append((scope, uid, list(ocids)))
        return ["본캐"], False

    monkeypatch.setattr(reg_commands.service, "delete_characters", fake_delete)

    await view._open_delete(_click())
    assert _select(view).max_values == 2

    await view._picked_delete(_click(["o1"]))  # 인터랙션이 보낸 값 사용
    assert calls == []  # 확인 전엔 삭제 안 함
    assert _labels(view) == [("1개 삭제", False), ("취소", False)]

    done = _click()
    await view._confirm_delete(done)
    # 먼저 전체 비활성으로 응답(3초 기한) → 작업 후 결과로 교체
    [first] = done.response.edits
    assert "embed" not in first and all(first["disabled_at_response"])
    assert calls == [(1, 10, ["o1"])]
    assert _labels(view) == [(label, False) for label in HUB]  # 허브 복귀
    note = _final_note(done)
    assert "본캐** 삭제했어요" in note and "자동 선택" in note
    assert [c.ocid for c in view.characters] == ["o2"]  # 재조회 반영
    [file] = done.original_edits[-1]["attachments"]  # 그림도 새로 바꿔 끼운다
    assert file.filename == "characters.png"


async def test_names_in_messages_are_escaped(monkeypatch):
    rough, escaped = "**<@1>**", r"\*\*\<@1>\*\*"
    view = _view(monkeypatch, [_info("o1", rough, 280, rep=True)])

    async def fake_delete(sf, scope, uid, ocids):
        return [rough], False

    async def fake_set(sf, scope, uid, ocid):
        return rough

    monkeypatch.setattr(reg_commands.service, "delete_characters", fake_delete)
    monkeypatch.setattr(reg_commands.service, "set_representative", fake_set)

    confirm = _click(["o1"])
    await view._picked_delete(confirm)
    assert f"⚠️ **{escaped}** 을(를)" in confirm.response.edits[0]["content"]
    done = _click()
    await view._confirm_delete(done)
    assert f"**{escaped}** 삭제했어요" in _final_note(done)
    picked = _click(["o1"])
    await view._picked_rep(picked)
    assert f"**{escaped}** 으로 지정했어요" in _final_note(picked)
    await view._open_rep(_click())
    assert any(o.label.startswith(rough) for o in _select(view).options)  # 메뉴는 원문

    interaction = _command_interaction()
    await reg_commands.handle_set_representative(
        SimpleNamespace(session_factory=object()), interaction, "o1"
    )
    [sent] = interaction.followup.sent
    assert f"**{escaped}** 으로 지정했어요" in sent["embed"].description


async def test_delete_all_reports_unsubscribe(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)], reload_to=[])

    async def fake_delete(sf, scope, uid, ocids):
        return ["본캐"], True

    monkeypatch.setattr(reg_commands.service, "delete_characters", fake_delete)
    await view._open_delete(_click())
    await view._picked_delete(_click(["o1"]))
    done = _click()
    await view._confirm_delete(done)
    assert "스케줄러알림 구독도 해제" in _final_note(done)
    assert _labels(view)[1] == ("🗑️ 캐릭터 삭제", True)  # 남은 캐릭터 없음
    assert "등록된 캐릭터가 없어요" in _final_note(done)
    assert done.original_edits[-1]["attachments"] == []  # 옛 그림을 남기지 않는다


async def test_double_click_runs_action_once(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    gate = asyncio.Event()
    calls: list = []

    async def slow_delete(sf, scope, uid, ocids):
        calls.append(list(ocids))
        await gate.wait()
        return ["본캐"], False

    monkeypatch.setattr(reg_commands.service, "delete_characters", slow_delete)
    await view._open_delete(_click())
    await view._picked_delete(_click(["o1"]))

    first = asyncio.create_task(view._confirm_delete(_click()))
    await asyncio.sleep(0)
    second = _click()
    await view._confirm_delete(second)  # 진행 중 → 조용히 확인만
    assert second.response.deferred and calls == [["o1"]]
    gate.set()
    await first
    assert calls == [["o1"]] and not view.busy


async def test_action_error_returns_to_hub_with_message(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])

    async def broken(sf, cipher, scope, uid):
        raise RuntimeError("db down")

    monkeypatch.setattr(reg_commands.service, "remove_personal_key", broken)
    await view._open_key(_click())
    done = _click()
    await view._confirm_key(done)
    assert "오류" in _final_note(done)
    assert _labels(view) == [(label, False) for label in HUB] and not view.busy


async def test_reload_failure_after_commit_says_done(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])

    async def ok_remove(sf, cipher, scope, uid):
        return True, False

    async def broken_reload(sf, scope, uid):
        raise RuntimeError("db blip")

    monkeypatch.setattr(reg_commands.service, "remove_personal_key", ok_remove)
    await view._open_key(_click())
    monkeypatch.setattr(reg_commands.service, "get_characters", broken_reload)
    done = _click()
    await view._confirm_key(done)
    assert "처리는 완료됐지만" in _final_note(done)  # 재시도 유도 문구가 아님


async def test_screen_change_ignored_while_busy(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    view.busy = True
    click = _click()
    await view._cancel(click)
    assert click.response.deferred and click.response.edits == []


async def test_cancel_returns_to_hub_without_deleting(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    await view._open_delete(_click())
    await view._picked_delete(_click(["o1"]))
    await view._cancel(_click())
    assert _labels(view) == [(label, False) for label in HUB]
    assert view._pending == []


async def test_rep_auto_and_manual(monkeypatch):
    chars = [_info("o1", "본캐", 280, True), _info("o2", "부캐", 250)]
    view = _view(monkeypatch, chars)
    seen: list = []

    async def fake_reset(sf, scope, uid):
        seen.append("reset")

    async def fake_set(sf, scope, uid, ocid):
        seen.append(ocid)
        return "부캐"

    monkeypatch.setattr(reg_commands.service, "reset_representative", fake_reset)
    monkeypatch.setattr(reg_commands.service, "set_representative", fake_set)

    await view._open_rep(_click())
    assert _select(view).options[0].value == reg_commands._AUTO_REP
    click = _click([reg_commands._AUTO_REP])
    await view._picked_rep(click)
    assert "자동(최고 레벨)" in _final_note(click)

    await view._open_rep(_click())
    click = _click(["o2"])
    await view._picked_rep(click)
    assert seen == ["reset", "o2"]
    assert "**부캐** 으로 지정" in _final_note(click)


async def test_key_delete_confirms_then_reports_unsubscribe(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)], has_key=True)
    calls: list = []

    async def fake_remove(sf, cipher, scope, uid):
        assert cipher is view._deps.cipher  # 계정 캐시 삭제용 cipher 전달
        calls.append((scope, uid))
        return True, True

    monkeypatch.setattr(reg_commands.service, "remove_personal_key", fake_remove)

    await view._open_key(_click())
    assert calls == []
    assert _labels(view) == [("키 삭제", False), ("취소", False)]

    done = _click()
    await view._confirm_key(done)
    assert calls == [(1, 10)]
    note = _final_note(done)
    assert "개인 키와 이 계정의 스타포스·잠재 조회 기록을 삭제" in note
    assert "구독도 해제" in note


async def test_timeout_uses_last_click_token(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    click = _click()
    await view._open_rep(click)
    await view.on_timeout()
    assert click.original_edits == [{"view": None}]


async def test_timeout_without_click_uses_followup_message(monkeypatch):
    view = _view(monkeypatch, [_info("o1", "본캐", 280, True)])
    edits: list = []

    async def edit(**kwargs):
        edits.append(kwargs)

    view.message = SimpleNamespace(edit=edit)
    await view.on_timeout()
    assert edits == [{"view": None}]


# ── 핸들러: View 부착 조건 ───────────────────────────────────────────────────


class _DeferResponse:
    def __init__(self) -> None:
        self._done = False

    def is_done(self) -> bool:
        return self._done

    async def defer(self, **kwargs) -> None:
        self._done = True


class _Followup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=1)


def _command_interaction():
    return SimpleNamespace(
        guild_id=1,
        user=SimpleNamespace(id=10),
        response=_DeferResponse(),
        followup=_Followup(),
    )


async def test_list_without_anything_offers_register_buttons(monkeypatch):
    """관리할 것이 없으면 허브 대신 등록 버튼만 붙는다(ADR-0026)."""
    _view(monkeypatch, [], has_key=False)  # 서비스 패치 재사용
    interaction = _command_interaction()
    await reg_commands.handle_character_list(
        SimpleNamespace(session_factory=object()), interaction
    )
    [sent] = interaction.followup.sent
    assert sent["ephemeral"] is True
    assert not isinstance(sent["view"], reg_commands.CharacterManageView)
    assert [c.label for c in sent["view"].children] == [
        "닉네임으로 등록",
        "API 키로 한 번에",
    ]


async def test_list_with_key_only_offers_key_delete(monkeypatch):
    _view(monkeypatch, [], has_key=True)
    interaction = _command_interaction()
    await reg_commands.handle_character_list(
        SimpleNamespace(session_factory=object()), interaction
    )
    [sent] = interaction.followup.sent
    view = sent["view"]
    assert "등록된 캐릭터가 없어요" in sent["content"] and sent["files"] == []
    assert sent["ephemeral"] is True and sent["wait"] is True
    assert _labels(view)[0] == ("🔄 계정 동기화", False)  # 키 있음 → 동기화 가능
    assert _labels(view)[3] == ("🔑 키 삭제", False)
    assert _labels(view)[1] == ("🗑️ 캐릭터 삭제", True)
