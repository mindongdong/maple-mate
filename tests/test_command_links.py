"""누르는 명령 링크 단위테스트 (ADR-0026) — `/명령` → 명령 멘션 치환."""

from __future__ import annotations

import pytest
from discord import app_commands

from maple_mate.bot import command_links
from maple_mate.bot.embeds import make_embed


def _command(
    name: str, command_id: int, subs: tuple[str, ...] = ()
) -> app_commands.AppCommand:
    """디스코드 동기화 응답 모양의 페이로드로 실제 AppCommand 를 만든다(게이트웨이 불필요)."""
    data = {
        "id": str(command_id),
        "application_id": "1",
        "type": 1,
        "name": name,
        "description": "-",
        "version": "1",
        "options": [{"type": 1, "name": sub, "description": "-"} for sub in subs],
    }
    return app_commands.AppCommand(data=data, state=None)


@pytest.fixture
def registered():
    command_links.register(
        [
            _command("캐릭터등록", 111),
            _command("키등록", 222),
            _command("내캐릭터", 333, subs=("스펙", "아이템")),
        ]
    )
    yield
    command_links.register([])  # 전역 표 원복 — 다른 테스트는 원문 유지를 전제한다


def test_unregistered_text_stays_as_is():
    text = "`/캐릭터등록` 먼저 해주세요."
    assert command_links.link_commands(text) == text


def test_backticked_command_becomes_mention(registered):
    assert (
        command_links.link_commands("`/캐릭터등록` 후 `/키등록` 하세요.")
        == "</캐릭터등록:111> 후 </키등록:222> 하세요."
    )


def test_subcommand_links_and_bare_group_does_not(registered):
    assert command_links.link_commands("`/내캐릭터 스펙`") == "</내캐릭터 스펙:333>"
    # 그룹 자체는 실행할 수 없어 멘션이 없다 → 원문 유지.
    assert command_links.link_commands("`/내캐릭터`") == "`/내캐릭터`"


def test_unknown_command_and_other_backticks_stay(registered):
    text = "`/비틱` 은 숨김이고 날짜는 `YYYY-MM-DD` 형식이에요."
    assert command_links.link_commands(text) == text


def test_make_embed_links_description(registered):
    embed = make_embed("유니온", "등록자가 없어요. `/캐릭터등록` 먼저 해주세요.")
    assert embed.description == "등록자가 없어요. </캐릭터등록:111> 먼저 해주세요."
