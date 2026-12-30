"""메이플 업적 확인 (#309) — 유저마다 한 번, 켠 서버에만, 한 사람의 문제가 다른 소식을 막지 않게.

소식으로 보내는 것은 #310 이 만든다. 여기서는 `find_achieved` 가 서버마다 고른 것을 본다. DB·넥슨·디스코드는
가짜이고, 저장하는 SQL 은 `tests/db/test_news_game_achievement.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.news import broadcast, service
from maple_mate.news.broadcast import find_achieved
from maple_mate.news.game_achievements import ACHIEVEMENTS, Saved
from maple_mate.nexon.errors import ErrorClass, NexonAPIError

from .test_news_enhance_job import NIGHT, QUARTER, SECRET, _World

OLD, SEREN, WILL = "숙적", "대적자! 대적자! 대적자!", "꿈 깨"


class _Achievers(_World):
    """서버 9에 민지(1)와 하늘(2)이, 서버 10에 민지가 참여했다. 모두 업적 소식을 켰다."""

    def __init__(self, monkeypatch) -> None:
        _World.__init__(self, monkeypatch)
        self.on = {9: {1, 2}, 10: {1}}
        self.done = {1: [[OLD]], 2: [[OLD]], 3: [[OLD]]}  # 유저 → 메이플 계정마다 업적
        self.saved: dict[int, Saved] = {}
        self.moved: set[int] = set()  # 묻는 사이 키를 바꾼 유저
        self.config = SimpleNamespace(card_motion=True, game_achievements=True)
        self.found: dict = {}
        self.answer: object = None  # 있으면 모두가 받는 응답
        self.nexon.user_achievement = self._achievement

        async def achievement_members(sf, guild_id):
            return set(self.on[guild_id])

        async def load_achievements(sf, user_ids):
            return {u: self.saved[u] for u in user_ids if u in self.saved}

        async def save_achievements(sf, target, saved, now):
            uid = target.discord_user_id
            if uid in self.moved:
                return False
            self.saved[uid] = saved
            return True

        async def prune_achievements(sf, keep):
            self.saved = {u: s for u, s in self.saved.items() if u in keep}

        async def find(*args):
            self.found = await find_achieved(*args)
            return self.found

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(broadcast, "find_achieved", find)

    async def _achievement(self, key: str) -> object:
        uid = int(key.removeprefix(SECRET))
        self.nexon.calls["achievement", uid] += 1
        if uid in self.nexon.stuck:
            await asyncio.sleep(3600)
        if uid in self.nexon.broken:
            raise self.nexon.broken[uid]
        if self.answer is not None:
            return self.answer
        return {
            "account_list": [
                {
                    "account_id": f"{SECRET}-account",
                    "achievement_achieve": [{"achievement_name": n} for n in names],
                }
                for names in self.done[uid]
            ]
        }

    @property
    def deps(self):
        return SimpleNamespace(**{**vars(super().deps), "config": self.config})

    async def look(self, now: datetime) -> dict[int, dict[int, list[str]]]:
        """잡을 한 번 돌리고 서버 → 유저 → 새로 이룬 업적의 이름. 없는 것은 뺀다."""
        self.found = {}
        self.told = await self.run(now)
        return {
            guild_id: {uid: [a.name for a in new] for uid, new in by_user.items()}
            for guild_id, by_user in self.found.items()
            if by_user
        }

    async def started(self) -> datetime:
        """기준을 잡았다. 다음 확인의 시각."""
        assert await self.look(NIGHT) == await self.look(NIGHT + QUARTER) == {}
        self.nexon.calls.clear()
        return NIGHT + 2 * QUARTER


@pytest.fixture
def world(monkeypatch) -> _Achievers:
    return _Achievers(monkeypatch)


async def test_only_what_was_achieved_after_the_baseline_comes_out_once(world):
    now = await world.started()
    world.done[1][0].append(SEREN)
    assert await world.look(now) == {9: {1: [SEREN]}, 10: {1: [SEREN]}}
    assert await world.look(now + QUARTER) == {}


async def test_someone_in_two_servers_is_asked_once(world):
    now = await world.started()
    await world.look(now)
    assert world.nexon.calls["achievement", 1] == 1
    assert world.nexon.calls["achievement", 2] == 1


async def test_a_server_that_turned_it_off_gets_nothing(world):
    now = await world.started()
    world.on[10] = set()
    world.done[1][0].append(SEREN)
    assert await world.look(now) == {9: {1: [SEREN]}}


async def test_nobody_asks_for_someone_who_turned_it_off_everywhere(world):
    now = await world.started()
    world.on = {9: {2}, 10: set()}
    await world.look(now)
    assert world.nexon.calls["achievement", 1] == 0
    assert world.saved.keys() == {2}  # 다시 켜면 첫 확인이다
    world.on[9] = {1, 2}
    world.done[1][0].append(SEREN)
    assert await world.look(now + QUARTER) == {}


async def test_someone_who_left_the_server_is_not_asked(world):
    now = await world.started()
    world.names = {9: {2: "하늘"}, 10: {}}
    await world.look(now)
    assert world.nexon.calls["achievement", 1] == 0 and world.saved.keys() == {2}


async def test_a_server_without_its_member_list_keeps_what_was_saved(world):
    now = await world.started()
    world.unready = {9, 10}
    await world.look(now)
    assert not world.nexon.calls["achievement", 1]
    assert world.saved.keys() == {1, 2}


@pytest.mark.parametrize("how", ["새 메이플 계정", "여섯 묶음", "묻는 사이 키 교체"])
async def test_a_baseline_that_does_not_fit_is_written_again_quietly(world, how):
    now = await world.started()
    groups = {item.group: item.name for item in ACHIEVEMENTS}
    match how:
        case "새 메이플 계정":
            world.done[1].append([SEREN])
        case "여섯 묶음":
            world.done[1][0] += list(groups.values())[:6]
        case "묻는 사이 키 교체":
            world.done[1][0].append(SEREN)
            world.moved = {1}
    assert await world.look(now) == {}


@pytest.mark.parametrize(
    "trouble",
    [
        NexonAPIError("x", SECRET, error_class=ErrorClass.NEXON_API),
        ValueError(SECRET),
        None,
    ],
    ids=["넥슨 오류", "읽을 수 없는 답", "답이 없음"],
)
async def test_one_persons_trouble_stops_nobody_else(
    world, monkeypatch, caplog, trouble
):
    monkeypatch.setattr(service, "_HISTORY_LIMIT", 0.05)
    now = await world.started()
    world.on[9], world.done[2][0] = {1, 2}, [OLD, WILL]
    world.done[1][0].append(SEREN)
    world.star(2, 21, 22, at=now - timedelta(minutes=5))
    if trouble is None:
        world.nexon.stuck = {1}
    else:
        world.nexon.broken = {1: trouble}
    assert await world.look(now) == {9: {2: [WILL]}}
    assert world.told[9] == ["하늘 님이 22성에 성공했어요"]
    world.nexon.broken, world.nexon.stuck = {}, set()  # 돌아오면 그동안의 것이 나온다
    after = await world.look(now + QUARTER)
    assert after == {9: {1: [SEREN]}, 10: {1: [SEREN]}}
    for hidden in (SECRET, SEREN, WILL, "대적자"):
        assert hidden not in caplog.text


@pytest.mark.parametrize("answer", [[], "x", {"account_list": None}, {}])
async def test_an_answer_of_another_shape_changes_nothing(world, answer):
    now = await world.started()
    before, world.answer = dict(world.saved), answer
    assert await world.look(now) == {} and world.saved == before


async def test_trouble_with_the_table_does_not_stop_other_news(
    world, monkeypatch, caplog
):
    now = await world.started()

    async def broken(*args):
        raise OSError("끊김")

    monkeypatch.setattr(service, "prune_achievements", broken)
    world.star(1, 21, 22, at=now - timedelta(minutes=5))
    await world.look(now)
    assert world.told[9] == ["민지 님이 22성에 성공했어요"]
    assert "메이플 업적 확인 실패" in caplog.text


async def test_switched_off_nobody_is_asked_and_nothing_is_kept(world, caplog):
    """`GAME_ACHIEVEMENTS=0`. 다시 켜면 첫 확인부터다."""
    now = await world.started()
    world.config.game_achievements = False
    with caplog.at_level(logging.ERROR):
        assert await world.look(now) == {}
    assert world.saved == {} and caplog.text == ""
    assert not world.nexon.calls["achievement", 1]
    world.config.game_achievements = True
    world.done[1][0].append(SEREN)
    assert await world.look(now + QUARTER) == {}
