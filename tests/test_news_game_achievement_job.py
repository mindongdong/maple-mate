"""메이플 업적 (#309, #310) — 유저마다 한 번 묻기, 켠 서버에만, 큰 것은 바로 나머지는 10시에, 한 번만.

앞은 `find_achieved` 가 서버마다 고른 것을, 뒤는 채널에 올라온 소식을 본다. DB·넥슨·디스코드는
가짜이고, 저장하는 SQL 은 `tests/db/test_news_game_achievement.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.bot import texts
from maple_mate.news import broadcast, messages, service
from maple_mate.news.broadcast import find_achieved
from maple_mate.news.game_achievements import ACHIEVEMENTS, Saved
from maple_mate.news.rules import CARDS_PER_DAY
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.onboarding import renewal_notice
from maple_mate.registration.service import Target

from .news_helpers import news_in
from .test_news_enhance_job import NIGHT, NOTHING, QUARTER, SECRET, _World
from .test_news_headcount import DAY, TEN, _Town

OLD, SEREN, WILL = "숙적", "대적자! 대적자! 대적자!", "꿈 깨"


class _Achieving:
    """소식 잡의 가짜 세상에 업적을 더한다.

    on = 서버 → 업적 소식을 켠 사람. noticed = 끈 사람의 업적도 묻는다고 알린 서버.
    """

    noticed: frozenset[int] = frozenset()

    def achieve(self, monkeypatch, on: dict[int, set[int]]) -> None:
        self.on = on
        # 유저 → 메이플 계정마다 업적
        self.done = {uid: [[OLD]] for uid in self.characters}
        self.saved: dict[int, Saved] = {}
        self.moved: set[int] = set()  # 묻는 사이 키를 바꾼 유저
        self.config = SimpleNamespace(card_motion=True, game_achievements=True)
        self.found: dict = {}
        self.answer: object = None  # 있으면 모두가 받는 응답
        self.nexon.user_achievement = self._achievement

        async def achievement_members(sf, guild_id):
            on = self.on.get(guild_id, set())
            return {uid: uid in on for uid in on | {*self.switches.get(guild_id, ())}}

        async def told(bot, sf):
            return self.noticed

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
        monkeypatch.setattr(renewal_notice, "told", told)
        monkeypatch.setattr(broadcast, "find_achieved", find)
        broadcast._achieved_today.clear()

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


class _Achievers(_Achieving, _World):
    """서버 9에 민지(1)와 하늘(2)이, 서버 10에 민지가 참여했다. 모두 업적 소식을 켰다."""

    def __init__(self, monkeypatch) -> None:
        _World.__init__(self, monkeypatch)
        self.achieve(monkeypatch, {9: {1, 2}, 10: {1}})

        async def add_overflow(sf, guild_id, feats, now):
            """일일 소식에 싣는 것은 아래의 `_Party` 가 본다."""

        monkeypatch.setattr(service, "add_overflow", add_overflow)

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


async def test_after_the_notice_whoever_turned_it_off_is_asked_too(world):
    """몇 번째인지 세려고 묻는다. 켠 서버가 없으면 소식은 없고, 다시 켜도 지난 것은 나오지 않는다."""
    now = await world.started()
    world.noticed, world.on = {9, 10}, {9: {2}, 10: set()}
    world.done[1][0].append(SEREN)
    await world.look(now)
    assert world.nexon.calls["achievement", 1] == 1
    assert world.saved.keys() == {1, 2} and world.told == NOTHING
    world.on[9] = {1, 2}
    await world.look(now + QUARTER)
    assert world.told == NOTHING


async def test_only_servers_that_read_the_notice_ask_everyone(world):
    """민지는 두 서버에서 모두 껐고 안내는 하늘만 켠 서버에 올라가지 않았다."""
    now = await world.started()
    world.noticed, world.on = {10}, {9: {1}, 10: set()}
    del world.switches[10]
    await world.look(now)
    assert world.nexon.calls["achievement", 2] == 0 and world.saved.keys() == {1}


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
    assert world.told[9] == ["하늘 님이 22성에 성공했어요"]  # 꿈 깨는 일일 소식이다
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


# ── 채널에 올라오는 소식 (#310) ─────────────────────────────────────────────

LIMBO, KALOS = "느림보 처치 완료", "지나가도 될까요?"  # 노멀 림보, 노멀 칼로스 첫 격파
SWOO, LUCID = "어케했스우?", "루시드는 츤츤"  # 하드 스우 1인 격파, 노멀 루시드 첫 격파
AMONG = "이 서버에서"


class _Party(_Achieving, _Town):
    """서버 9에 앞에서부터 count 명이 참여했고 모두 업적 소식을 켰다."""

    def __init__(self, monkeypatch, count: int) -> None:
        _Town.__init__(self, monkeypatch, count)
        self.achieve(monkeypatch, {9: set(self.switches[9])})
        self.cards_drawn: list[tuple[str, tuple]] = []
        self.moved_cards: list[bool] = []

        async def render(draw, *args, **kwargs):
            self.cards_drawn.append((draw.__name__, args))
            self.moved_cards.append(kwargs.get("motion"))
            return b"PNG"  # 카드는 `test_achievement_card.py` 가 본다

        monkeypatch.setattr(messages, "_render", render)

    async def started(self) -> datetime:
        """기준을 잡았다. 다음 확인의 시각."""
        assert await self.news(NIGHT) == await self.news(NIGHT + QUARTER) == []
        return NIGHT + 2 * QUARTER

    def did(self, uid: int, *names: str) -> None:
        self.done[uid][0] += names

    def text(self) -> str:
        """마지막 소식의 첫 줄 아래."""
        [(_, text)] = news_in(self.sent[9][-1])
        return text

    def lines(self) -> list[tuple[str, str]]:
        """일일 소식을 기다리는 업적. (캐릭터, id)"""
        return [(feat.ocid, feat.id) for feat in self.pending if feat.id]


@pytest.fixture
def party(monkeypatch):
    return lambda count: _Party(monkeypatch, count)


def _change_while_asking(town, change) -> None:
    """넥슨이 답하는 사이에 한 번 바뀐다."""
    real = town.nexon.user_achievement

    async def ask(key):
        change()
        return await real(key)

    town.nexon.user_achievement = ask


async def test_a_legendary_comes_now_and_the_rest_at_ten_once(party):
    town = party(2)
    now = await town.started()
    town.did(1, SEREN, SWOO)
    assert await town.news(now) == ["민지 님이 하드 세렌 1인 격파에 성공했어요"]
    assert town.text() in texts.NEWS_GAME_CHEERS  # 둘뿐이라 몇 번째인지 없다
    [message] = town.sent[9]
    ids = [b.custom_id for b in message["view"].children]
    assert ids == ["mm:compare:power:main", "mm:news:cheer", "mm:me:home"]
    assert len(message["files"]) == 1 and message["silent"] is False
    assert await town.news(now + QUARTER) == []

    assert await town.news(TEN) == ["민지 님이 하드 스우 1인 격파에 성공했어요"]
    assert town.text() in texts.NEWS_GAME_CHEERS
    assert town.sent[9][-1]["view"].children[0].custom_id == "mm:compare:power:main"
    assert await town.news(TEN + QUARTER) == await town.news(TEN + DAY) == []
    assert [name for name, _ in town.cards_drawn] == [
        "render_achievement",
        "render_achievement_day",
    ]


async def test_one_person_alone_gets_it_too(party):
    town = party(1)
    now = await town.started()
    town.did(1, LIMBO)
    assert await town.news(now) == ["민지 님이 노멀 림보를 처음 잡았어요"]


async def test_friends_with_the_same_first_kill_share_one_card(party):
    town = party(4)
    now = await town.started()
    for uid in (3, 1, 2):
        town.did(uid, KALOS)
    assert await town.news(now) == ["민지, 하늘, 지우 님이 노멀 칼로스를 처음 잡았어요"]
    assert "content" in town.sent[9][-1] and town.text() in texts.NEWS_GAME_CHEERS
    [(card, (winners, *_))] = town.cards_drawn
    assert card == "render_achievement_together"
    assert [w.name for w in winners] == ["민지", "하늘", "지우"]


async def test_the_fourth_friend_is_only_in_the_words(party):
    town = party(4)
    now = await town.started()
    for uid in (1, 2, 3, 4):
        town.did(uid, KALOS)
    [title] = await town.news(now)
    assert title == "민지, 하늘, 지우, 서연 님이 노멀 칼로스를 처음 잡았어요"
    assert len(town.cards_drawn[0][1][0]) == 3


async def test_different_achievements_and_solo_kills_do_not_share(party):
    town = party(4)
    now = await town.started()
    town.did(1, SEREN)
    town.did(2, SEREN)
    town.did(3, LIMBO)
    assert await town.news(now) == [
        "지우 님이 노멀 림보를 처음 잡았어요",  # 목록의 뒤가 먼저다
        "민지 님이 하드 세렌 1인 격파에 성공했어요",
        "하늘 님이 하드 세렌 1인 격파에 성공했어요",
    ]
    assert {card for card, _ in town.cards_drawn} == {"render_achievement"}


async def test_many_at_once_from_one_person(party):
    """오래 쉬었다 온 사람. 큰 것은 한 건씩, 나머지는 하나도 빠지지 않고 일일 소식에."""
    town = party(1)
    now = await town.started()
    town.did(1, SEREN, KALOS, LIMBO, SWOO, LUCID)
    assert await town.news(now) == [
        "민지 님이 노멀 림보를 처음 잡았어요",
        "민지 님이 노멀 칼로스를 처음 잡았어요",
        "민지 님이 하드 세렌 1인 격파에 성공했어요",
    ]
    assert town.lines() == [("o1", "루시드는츤츤"), ("o1", "어케했스우")]
    assert await town.news(TEN) == ["민지 님이 새 기록을 2개나 세웠어요"]
    [*_, (card, (_, feats))] = town.cards_drawn
    assert card == "render_achievement_day"
    assert {*feats} == {
        ("노멀 루시드 첫 격파", LUCID),
        ("하드 스우 1인 격파", SWOO),
    }


async def test_more_than_three_lines_a_person_are_counted(party):
    town = party(2)
    now = await town.started()
    town.did(1, SWOO, LUCID)
    await town.news(now)
    town.did(1, "그것.이다.나!", "전투력 측정기", "시간은 금이라구 친구")
    town.did(2, SWOO)
    await town.news(now + QUARTER)
    assert await town.news(TEN) == ["친구 2명이 새 기록을 세웠어요"]
    [first, second] = town.cards_drawn[-1][1][0]
    assert len(first.deeds) == 6 and first.more == 2
    assert [str(d) for d in second.deeds] == ["하드 스우", "1인 격파"]  # 두 줄로 나눈다


# ── 몇 번째인지 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("before", "word"), [(0, "첫 번째"), (1, "두 번째"), (2, "세 번째"), (3, "")]
)
async def test_the_place_counts_the_friends_here(party, before, word):
    town = party(5)
    for uid in range(2, 2 + before):
        town.did(uid, SEREN)
    now = await town.started()
    town.did(1, SEREN)
    await town.news(now)
    if word:
        assert town.text() == f"{AMONG} {word}예요"
    else:
        assert town.text() in texts.NEWS_GAME_CHEERS
    assert "5" not in town.text() and "명" not in town.text()


async def test_whoever_turned_it_off_is_counted_without_a_name(party):
    town = party(4)
    town.noticed = {9}
    town.did(4, SEREN)
    town.on[9].discard(4)
    now = await town.started()
    town.did(1, SEREN)
    assert len(await town.news(now)) == 1
    assert town.text() == f"{AMONG} 두 번째예요"


async def test_together_with_someone_who_turned_it_off_nobody_is_first(party):
    town = party(4)
    town.noticed = {9}
    town.on[9].discard(4)
    now = await town.started()
    town.did(1, SEREN)
    town.did(4, SEREN)
    assert await town.news(now) == ["민지 님이 하드 세렌 1인 격파에 성공했어요"]
    assert town.text() in texts.NEWS_GAME_CHEERS


@pytest.mark.parametrize("why", ["둘뿐이다", "한 명은 기준 전이다", "알리기 전이다"])
async def test_no_place_when_it_could_be_wrong_or_tell_too_much(party, why):
    """둘뿐이면 끈 사람이 누구인지 드러난다. 알리기 전에는 끈 사람의 업적을 모른다."""
    town = party(2 if why == "둘뿐이다" else 4)
    town.noticed = set() if why == "알리기 전이다" else {9}
    town.on[9].discard(2)
    if why == "한 명은 기준 전이다":
        town.nexon.broken = {
            4: NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)
        }
    now = await town.started()
    town.did(1, SEREN)
    await town.news(now)
    assert town.text() in texts.NEWS_GAME_CHEERS


async def test_the_same_night_nobody_is_told_to_be_second(party):
    """같은 파티라도 넥슨에 반영되는 시각이 다르다."""
    town = party(4)
    now = await town.started()
    town.did(1, KALOS)
    await town.news(now)
    assert town.text() == f"{AMONG} 첫 번째예요"
    town.did(2, KALOS)
    await town.news(now + QUARTER)
    assert town.text() in texts.NEWS_GAME_CHEERS
    past_midnight = NIGHT + 14 * QUARTER  # 00:30. 소식 날은 08:00에 바뀐다
    town.did(3, KALOS)
    await town.news(past_midnight)
    assert town.text() in texts.NEWS_GAME_CHEERS
    town.did(4, SEREN)  # 다음 날의 다른 업적
    await town.news(TEN + QUARTER)
    assert town.text() == f"{AMONG} 첫 번째예요"


async def test_the_next_day_the_second_one_is_second(party):
    town = party(4)
    now = await town.started()
    town.did(1, KALOS)
    await town.news(now)
    town.did(2, KALOS)
    await town.news(TEN)
    assert town.text() == f"{AMONG} 두 번째예요"


async def test_together_nobody_is_first(party):
    town = party(4)
    now = await town.started()
    town.did(1, SEREN)
    town.did(2, SEREN)
    assert len(await town.news(now)) == 2
    assert AMONG not in str([news_in(message) for message in town.sent[9]])


# ── 두 월드와 두 서버 ───────────────────────────────────────────────────────


async def test_the_main_world_character_stands_for_both_worlds(party):
    town = party(2)
    town.characters[1].insert(0, Target(None, 1, "챌캐", "chal", "챌린저스3"))
    now = await town.started()
    town.did(1, LIMBO, SWOO)
    assert await town.news(now) == ["민지 님이 노멀 림보를 처음 잡았어요"]
    assert town.lines() == [("o1", "어케했스우")]


async def test_someone_with_only_a_challenger_is_in_that_world(party):
    town = party(2)
    town.characters[1] = [Target(None, 1, "챌캐", "chal", "챌린저스3")]
    now = await town.started()
    town.did(1, LIMBO, SWOO)
    town.did(2, LIMBO)  # 두 월드의 사람은 한 카드에 서지 않는다
    assert await town.news(now) == [
        "하늘 님이 노멀 림보를 처음 잡았어요",
        "챌린저스 민지 님이 노멀 림보를 처음 잡았어요",
    ]
    ids = town.sent[9][-1]["view"].children[0].custom_id
    assert ids == "mm:compare:power:chal"
    # 10시 전에 본서버 캐릭터가 생기면 본서버의 일일 소식에 선다
    town.characters[1].append(Target(None, 1, "새캐", "main", "스카니아"))
    assert await town.news(TEN) == ["민지 님이 하드 스우 1인 격파에 성공했어요"]


async def test_each_server_hears_it_once_and_by_its_own_switch(world):
    """서버 10에서만 끄면 서버 9에만 올라온다. 같은 사람은 서버마다 그 서버의 별명으로."""
    now = await world.started()
    world.done[1][0].append(SEREN)
    await world.look(now)
    assert world.told == {
        9: ["민지 님이 하드 세렌 1인 격파에 성공했어요"],
        10: ["민지이 님이 하드 세렌 1인 격파에 성공했어요"],
    }
    world.on[10] = set()
    world.done[1][0].append(LIMBO)
    await world.look(now + QUARTER)
    assert world.told == {9: ["민지 님이 노멀 림보를 처음 잡았어요"], 10: []}


# ── 그사이 그만둔 사람 ──────────────────────────────────────────────────────


def _off(town) -> None:
    town.on[9].discard(1)


def _cancel(town) -> None:
    town.on[9].discard(1)
    town.switches[9].pop(1, None)


def _leave(town) -> None:
    town.names[9].pop(1, None)


@pytest.mark.parametrize("gone", [_off, _cancel, _leave])
async def test_whoever_stops_while_we_ask_is_in_no_news(party, gone):
    town = party(3)
    now = await town.started()
    town.did(1, SEREN, SWOO)
    town.did(2, LIMBO)
    _change_while_asking(town, lambda: gone(town))
    assert await town.news(now) == ["하늘 님이 노멀 림보를 처음 잡았어요"]
    assert "민지" not in town.text() and town.lines() == []


@pytest.mark.parametrize("gone", [_off, _cancel, _leave])
async def test_whoever_stops_before_ten_is_not_in_the_daily(party, gone):
    town = party(3)
    now = await town.started()
    town.did(1, SWOO)
    town.did(2, LUCID)
    assert await town.news(now) == [] and len(town.lines()) == 2
    gone(town)
    assert await town.news(TEN) == ["하늘 님이 노멀 루시드를 처음 잡았어요"]
    assert town.pending == []
    town.on[9].add(1)  # 다시 켜도 지난 것은 나오지 않는다
    town.names[9][1] = "민지"
    town.switches[9].setdefault(1, town.switches[9][2])
    assert await town.news(TEN + DAY) == await town.news(TEN + 2 * DAY) == []


async def test_lines_left_after_it_is_switched_off_are_thrown_away(party):
    town = party(2)
    now = await town.started()
    town.did(1, SWOO)
    await town.news(now)
    town.config.game_achievements = False
    assert await town.news(TEN) == [] and town.pending == []


async def test_an_achievement_no_longer_listed_is_thrown_away(party, monkeypatch):
    town = party(2)
    now = await town.started()
    town.did(1, SWOO, LUCID)
    await town.news(now)
    listed = {i: a for i, a in broadcast.BY_ID.items() if a.name != SWOO}
    monkeypatch.setattr(broadcast, "BY_ID", listed)
    assert await town.news(TEN) == ["민지 님이 노멀 루시드를 처음 잡았어요"]


async def test_a_new_representative_takes_the_line(party):
    town = party(2)
    town.characters[1].append(Target(None, 1, "부캐", "alt", "스카니아"))
    now = await town.started()
    town.did(1, SWOO)
    await town.news(now)
    town.characters[1].reverse()
    assert await town.news(TEN) == ["민지 님이 하드 스우 1인 격파에 성공했어요"]


async def test_the_same_achievement_twice_in_one_day_is_one_line(party):
    """키를 다른 계정의 것으로 바꾼 날 두 계정이 같은 것을 이뤘다."""
    town = party(2)
    now = await town.started()
    town.did(1, SWOO)
    await town.news(now)
    town.pending *= 2
    assert await town.news(TEN) == ["민지 님이 하드 스우 1인 격파에 성공했어요"]


# ── 하루 상한과 묶음 ────────────────────────────────────────────────────────


async def test_past_the_limit_everyone_waits_for_ten_and_nobody_is_lost(party):
    town = party(10)
    now = await town.started()
    for i in range(CARDS_PER_DAY):
        town.success(5, now)
        assert len(await town.news(now)) == 1
        now += QUARTER
    town.did(1, KALOS, LIMBO)
    town.did(2, KALOS)
    assert await town.news(now) == []
    assert sorted(town.lines()) == [
        ("o1", "느림보처치완료"),
        ("o1", "지나가도될까요"),
        ("o2", "지나가도될까요"),
    ]
    assert await town.news(TEN) == ["친구 2명이 새 기록을 세웠어요"]
    [first, second] = town.cards_drawn[-1][1][0]
    assert [first.name, second.name] == ["민지", "하늘"]
    assert [str(d) for d in second.deeds] == ["노멀 칼로스", "첫 격파"]
    assert await town.news(TEN + QUARTER) == []


async def test_achievements_use_the_same_five_cards(party):
    town = party(10)
    now = await town.started()
    for uid, name in enumerate([SEREN, KALOS, LIMBO, "Encore", "Finale"], 1):
        town.did(uid, name)
        assert len(await town.news(now)) == 1
        now += QUARTER
    town.success(6, now)
    assert await town.news(now) == []


async def test_after_races_when_seen_together(party):
    town = party(2)
    now = await town.started()
    town.nexon.level["o2"] = 251.0
    town.did(1, SEREN)
    town.success(1, now)
    assert await town.news(now) == [
        "민지 님이 22성에 성공했어요",  # 일어난 시각을 안다
        "하늘 님이 민지 님의 경험치를 앞질렀어요",
        "민지 님이 하드 세렌 1인 격파에 성공했어요",
    ]


async def test_the_night_is_quiet(party):
    town = party(2)
    await town.started()
    town.did(1, SEREN)
    town.did(2, LIMBO)
    morning = TEN.replace(hour=8)
    assert await town.news(morning) == [
        "하늘 님이 노멀 림보를 처음 잡았어요",
        "민지 님이 하드 세렌 1인 격파에 성공했어요",
    ]
    assert all(message["silent"] for message in town.sent[9])
    when = "2027년 1월 9일 오전 8:00 확인"
    assert when in town.sent[9][-1]["content"]


async def test_no_card_still_says_the_name_in_the_game(party, monkeypatch):
    town = party(2)
    now = await town.started()

    async def broken(*args, **kwargs):
        return None

    monkeypatch.setattr(messages, "_render", broken)
    town.did(1, SEREN, SWOO)
    await town.news(now)
    first, second = town.text().split("\n")
    assert first == f"업적 ‘{SEREN}’" and second in texts.NEWS_GAME_CHEERS
    await town.news(TEN)
    assert town.text().startswith(f"업적 ‘{SWOO}’\n")


@pytest.mark.parametrize("motion", [True, False])
async def test_moving_cards_can_be_turned_off(party, motion):
    town = party(2)
    town.config.card_motion = motion
    now = await town.started()
    town.did(1, SEREN, SWOO)
    await town.news(now)
    await town.news(TEN)
    assert town.moved_cards == [motion, motion]


async def test_trouble_saving_for_ten_does_not_stop_the_card(
    party, monkeypatch, caplog
):
    town = party(2)
    now = await town.started()

    async def broken(*args):
        raise OSError("끊김")

    monkeypatch.setattr(service, "add_overflow", broken)
    town.did(1, SEREN, SWOO)
    assert len(await town.news(now)) == 1
    assert "메이플 업적 저장 실패 (guild=9)" in caplog.text


async def test_trouble_counting_places_does_not_stop_other_news(
    party, monkeypatch, caplog
):
    town = party(2)
    now = await town.started()

    async def broken(*args):
        raise OSError("끊김")

    monkeypatch.setattr(broadcast, "_seats", broken)
    town.did(1, SEREN)
    town.success(2, now)
    assert await town.news(now) == ["하늘 님이 22성에 성공했어요"]
    assert "메이플 업적 소식 실패 (guild=9)" in caplog.text


async def test_names_are_plain_letters(party):
    town = party(2)
    town.names[9][1] = "**@everyone**"
    now = await town.started()
    town.did(1, LIMBO, SWOO)
    await town.news(now)
    assert "@everyone" not in town.sent[9][-1]["content"]
    assert "\\*" in town.sent[9][-1]["content"]
    await town.news(TEN)
    assert "@everyone" not in town.sent[9][-1]["content"]
