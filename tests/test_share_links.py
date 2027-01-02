"""공유 링크의 페이지에 나가는 글과 봇에 거는 일 (#367). 저장과 지우기는 `tests/db/test_share_links.py` 가 본다."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from maple_mate.bot import core
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare.fields import power
from maple_mate.registration import key_state
from maple_mate.share import service

from .test_share_picture import _share

ME, NAMED, UNNAMED = (1900000000000000000 + n for n in (101, 102, 103))


async def test_the_page_gets_no_ids_and_no_server_names(server):
    """링크를 아는 사람은 누구나 `info.json` 을 읽을 수 있다."""
    for user, score in (
        (NAMED, 410_507_777),
        (ME, 324_009_999),
        (UNNAMED, 482_103_456),
    ):
        server.join(user, score)
    server.members = {ME: "지우", NAMED: "하늘별명", UNNAMED: "바다별명"}
    share = await _share(server, power.KEY, me=ME, shown=[NAMED])
    assert share.friends == (NAMED,) and share.hidden
    now = datetime.now(UTC)
    info = service._info(share, now, now + timedelta(days=30)).decode()
    assert json.loads(info)["title"] == f"캐릭{ME} 님은 전투력 3위예요"
    assert f"캐릭{NAMED}" in info
    for user in (ME, NAMED):  # 테스트의 메이플 닉네임에는 유저 ID 가 들어 있다
        info = info.replace(f"캐릭{user}", "")
    names = server.members.values()
    for secret in (str(ME), str(NAMED), str(UNNAMED), *names, "48210", "7859", "1.5"):
        assert secret not in info


async def test_the_bot_clears_closed_links(monkeypatch):
    """봇이 켜질 때 닫은 링크를 지우는 일을 건다."""

    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(service, "on_closed", None)
    monkeypatch.setattr(key_state, "on_dead", None)
    monkeypatch.setattr(core.emojis, "sync", nothing)
    monkeypatch.setattr(core, "start_scheduler", lambda *args: None)
    cleared = []

    async def clear(deps):
        cleared.append(deps)

    monkeypatch.setattr(service, "clear", clear)
    deps = SimpleNamespace()
    bot = MapleMateBot(deps=deps, dev_guild_id=None)
    monkeypatch.setattr(bot.tree, "sync", nothing)
    service.clear_soon()  # 켜지기 전에는 아무 일도 없다
    await bot.setup_hook()
    service.clear_soon()
    [clearing] = service._clearing
    await clearing
    assert cleared == [deps]
