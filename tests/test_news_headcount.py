"""인원별 소식 규칙 (#128) — 1명, 2명, 10명 이상에서 달라지는 발송과 하루 5장을 넘친 소식.

DB·넥슨·디스코드는 `test_news_enhance_job.py` 의 가짜에 일일 소식을 더한 것이다. 저장하는 SQL 과
겹친 실행은 `tests/db/test_news_cap.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from maple_mate.bot.status import Missing
from maple_mate.compare import data as compare_data
from maple_mate.news import broadcast, messages, service
from maple_mate.news.daily import due
from maple_mate.news.rules import CAP_FROM, CARDS_PER_DAY
from maple_mate.news.service import Switches
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm, in_realm
from maple_mate.registration.service import Target

from .news_helpers import news_in
from .test_news_enhance_job import BOTH, DESTROY, ENHANCE, _World

ELEVEN = datetime(2027, 1, 8, 11, 0, tzinfo=KST)
TEN = datetime(2027, 1, 9, 10, 0, tzinfo=KST)  # 다음 일일 소식
QUARTER, DAY = timedelta(minutes=15), timedelta(days=1)
PEOPLE = dict(
    enumerate("민지 하늘 지우 서연 서준 도윤 예린 준서 하은 지호 유나 현우".split(), 1)
)


class _Town(_World):
    """서버 9에 앞에서부터 count 명이 참여했다. `run(시각)` 이 소식 잡을 한 번 돌린다."""

    def __init__(self, monkeypatch, count: int) -> None:
        _World.__init__(self, monkeypatch)  # super() 는 아래 locals() 에 섞인다
        self.names = {9: dict(PEOPLE)}
        self.sent = {9: [], 90: []}
        self.channels = [(9, 9)]
        self.switches = {9: dict.fromkeys(list(PEOPLE)[:count], BOTH)}
        self.characters = {
            uid: [Target(None, uid, f"캐릭{uid}", f"o{uid}", "스카니아")]
            for uid in PEOPLE
        }
        self.nexon.level = {f"o{uid}": 250.5 - uid for uid in PEOPLE}
        self.marked = None
        self.bests: dict = {}
        self.pending: list = []
        self.cards: dict = {}
        self.pruned: list = []

        async def enabled_channels(sf, guild_id=None):
            return self.channels

        async def prune(sf, guild_id, realm, ocids):
            self.pruned.append((realm, set(ocids)))
            kept = self.state.get((guild_id, realm), {})
            self.state[guild_id, realm] = {o: e for o, e in kept.items() if o in ocids}

        async def last_daily(sf):
            return self.marked

        async def load_bests(sf, ocids):
            return {o: dict(self.bests[o]) for o in ocids if o in self.bests}

        async def save_daily(sf, now, values, feats, *, keep):
            for ocid, got in values.items():
                self.bests[ocid] = self.bests.get(ocid, {}) | got
            self.pending += feats.get(9, [])
            self.marked = now.date()

        async def take_pending(sf, guild_id):
            taken, self.pending = self.pending, []
            return taken

        async def add_overflow(sf, guild_id, feats, now):
            self.pending += feats

        async def take_card(sf, guild_id, realm, day, limit):
            used = self.cards.get((realm, day), 0)
            self.cards[realm, day] = min(used + 1, limit)
            return used < limit

        async def owners(sf, user_ids, ocids):
            return {
                t.ocid: uid
                for uid in user_ids
                for t in self.characters[uid]
                if t.ocid in ocids
            }

        async def fetch_unions(deps, targets):
            return {}

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            found = []
            for uid in self.switches[guild_id] if user_ids is None else user_ids:
                own = [t for t in self.characters[uid] if in_realm(t.world, realm)]
                found += own[:1]
            return found

        async def no_power(deps, player, kind):
            return compare_data.Got(Missing.UNAVAILABLE, self.now)

        async def render(draw, *args, **kwargs):
            return b"PNG"  # 카드는 `test_daily_card.py` 가 본다

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(broadcast.compare_data, "refresh", no_power)
        monkeypatch.setattr(broadcast.daily, "due", due)
        monkeypatch.setattr(messages, "_render", render)

    async def news(self, now: datetime) -> list[str]:
        """이번에 온 소식의 첫 줄."""
        before = len(self.sent[9])
        await self.run(now)
        return [title for m in self.sent[9][before:] for title, _ in news_in(m)]

    def success(self, uid: int, now: datetime, star=22, who=None) -> None:
        """직전 확인과 이번 확인(now) 사이의 성공."""
        at = now - timedelta(minutes=5)
        self.star(uid, star - 1, star, at=at, item=f"장비{at}", who=who)

    async def fill(self, now: datetime = ELEVEN, count: int = CARDS_PER_DAY):
        """첫 확인을 마치고 count 장을 보낸다. 다음 확인의 시각을 돌려준다."""
        assert await self.news(now) == []
        for _ in range(count):
            now += QUARTER
            self.success(1, now)
            assert await self.news(now) == ["민지 님이 22성에 성공했어요"]
        return now + QUARTER

    def drawn(self, monkeypatch) -> list:
        """일일 카드에 넘어간 (이름, 한 일)."""
        seen: list = []
        real = broadcast.build_daily

        async def spy(nexon, realm, people, now, **kwargs):
            seen.append([(p.name, [f.kind for f in p.feats]) for p in people])
            return await real(nexon, realm, people, now, **kwargs)

        monkeypatch.setattr(broadcast, "build_daily", spy)
        return seen


@pytest.fixture
def town(monkeypatch):
    return lambda count: _Town(monkeypatch, count)


def _described(town) -> str:
    [(_, text)] = news_in(town.sent[9][-1])
    return text


# ── 1명 ─────────────────────────────────────────────────────────────────────


async def test_one_person_gets_enhance_news_now_and_levels_at_ten(town):
    alone = town(1)
    alone.nexon.level["o1"] = 286.5
    now = await alone.fill(count=1)
    alone.nexon.level["o1"] = 287.1
    assert await alone.news(now) == []
    assert await alone.news(TEN) == ["민지 님 Lv.287 달성!"]
    assert alone.state.get((9, Realm.MAIN), {}) == {}  # 순위는 보지 않는다
    assert alone.cards == {}


async def test_a_second_person_does_not_wake_old_values(town):
    alone = town(1)
    await alone.news(ELEVEN)
    alone.switches[9][2] = BOTH
    alone.nexon.level["o2"] = 260.0  # 처음부터 앞서 있었다
    assert await alone.news(ELEVEN + QUARTER) == []
    alone.nexon.level["o1"] = 261.0
    [title] = await alone.news(ELEVEN + 2 * QUARTER)
    assert title == "민지 님이 하늘 님의 경험치를 앞질렀어요"


# ── 2명부터 ─────────────────────────────────────────────────────────────────


async def test_two_people_get_everything(town):
    pair = town(2)
    pair.nexon.level |= {"o1": 286.5, "o2": 286.2}
    now = await pair.fill()
    pair.nexon.level["o2"] = 287.1
    pair.success(1, now)
    assert await pair.news(now) == [  # 여섯째도 나간다
        "민지 님이 22성에 성공했어요",
        "하늘 님이 민지 님의 경험치를 앞질렀어요",
    ]
    assert await pair.news(TEN) == ["하늘 님 Lv.287 달성!"]
    assert pair.cards == {} and pair.pending == []


# ── 10명 이상 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [CAP_FROM - 1, CAP_FROM, len(PEOPLE)])
async def test_the_sixth_card_waits_from_ten_people(town, count):
    many = town(count)
    now = await many.fill()
    many.success(2, now)
    sixth = await many.news(now)
    assert sixth == (["하늘 님이 22성에 성공했어요"] if count < CAP_FROM else [])
    assert len(many.pending) == int(count >= CAP_FROM)


async def test_a_new_day_starts_at_eight(town):
    many = town(10)
    now = ELEVEN.replace(hour=22)
    now = await many.fill(now)  # 23:15 까지 다 썼다
    midnight = ELEVEN.replace(hour=0, minute=30) + DAY
    many.success(2, midnight)
    assert await many.news(midnight) == []  # 자정은 하루의 끝이 아니다
    morning = midnight.replace(hour=8, minute=0)
    many.success(3, morning)
    assert await many.news(morning) == ["지우 님이 22성에 성공했어요"]
    assert many.sent[9][-1]["silent"] is True  # 밤사이 소식은 소리 없이


async def test_overnight_news_is_one_card_however_many(town):
    """밤사이 소식은 하나씩 소리 없이 올리지만 하루 상한에는 한 장으로 센다."""
    many = town(10)
    morning = ELEVEN.replace(hour=8, minute=0) + DAY
    await many.news(morning - DAY)
    for uid in (1, 2, 3):
        many.success(uid, morning)
    assert len(await many.news(morning)) == 3
    assert all(message["silent"] for message in many.sent[9][-3:])
    now = await many.fill(morning + QUARTER, count=CARDS_PER_DAY - 1)
    many.success(2, now)
    assert await many.news(now) == [] and len(many.pending) == 1


async def test_a_card_is_one_check_no_matter_how_many_channels_or_news(town):
    many = town(10)
    many.channels = [(9, 9), (9, 90)]
    now = await many.fill(count=CARDS_PER_DAY - 1)
    for uid in (2, 3, 4):
        many.success(uid, now)
    assert await many.news(now) == ["하늘 님이 22성에 성공했어요"]
    assert len(many.sent[9]) == len(many.sent[90]) == CARDS_PER_DAY
    many.success(2, now + QUARTER)
    assert await many.news(now + QUARTER) == []


async def test_a_failed_send_still_counts(town):
    many = town(10)
    now = await many.fill(count=CARDS_PER_DAY - 1)
    many.failing = {9}
    many.success(2, now)
    assert await many.news(now) == []
    many.failing = set()
    many.success(3, now + QUARTER)
    assert await many.news(now + QUARTER) == []
    assert [feat.ocid for feat in many.pending] == ["o3"]


async def test_the_limit_holds_while_the_race_waits_for_an_outage(town):
    many = town(10)
    now = await many.fill()
    many.nexon.level = {}  # 순위는 비교하지 못해도 강화 이력은 온다
    many.success(2, now)
    assert await many.news(now) == [] and len(many.pending) == 1


# ── 넘친 소식 ───────────────────────────────────────────────────────────────


async def test_what_spilled_over_is_one_daily_message(town, monkeypatch):
    many = town(10)
    many.nexon.level |= {"o1": 286.5, "o2": 286.2}
    now = await many.fill()
    many.nexon.level["o2"] = 287.1
    many.success(3, now)
    assert await many.news(now) == []
    many.success(2, now + QUARTER)
    assert await many.news(now + QUARTER) == []
    drawn = many.drawn(monkeypatch)
    assert await many.news(TEN) == ["친구 2명의 소식을 모았어요"]
    assert drawn == [[("하늘", ["level", "overtake", "star"]), ("지우", ["star"])]]
    assert many.sent[9][-1]["view"].children[0].custom_id == "mm:compare:level:main"
    assert await many.news(TEN + QUARTER) == []
    assert await many.news(TEN + DAY) == []


async def test_two_successes_of_one_person_are_both_kept(town, monkeypatch):
    many = town(10)
    now = await many.fill()
    for star in (22, 23):
        many.success(2, now, star=star)
        assert await many.news(now) == []
        now += QUARTER
    drawn = many.drawn(monkeypatch)
    await many.news(TEN)
    assert drawn == [[("하늘", ["star", "star"])]]


async def test_what_happens_at_ten_goes_into_that_daily(town):
    many = town(10)
    await many.fill(TEN - (CARDS_PER_DAY + 2) * QUARTER)
    many.marked = None
    many.success(2, TEN)
    assert await many.news(TEN) == ["친구 1명의 소식을 모았어요"]


async def test_another_character_of_mine_stands_in_my_place(town, monkeypatch):
    """대표가 아닌 캐릭터가 한 일도 사라지지 않는다."""
    many = town(10)
    many.characters[2].append(Target(None, 2, "부캐", "alt", "스카니아"))
    now = await many.fill()
    many.success(2, now, who="부캐")
    many.nexon.level["o2"] = 260.0  # 레벨업과 한 자리에
    assert await many.news(now) == []
    assert "alt" in {feat.ocid for feat in many.pending}
    assert many.nexon.calls["basic", "alt"] == 0  # 그림을 받지 않는다
    drawn = many.drawn(monkeypatch)
    await many.news(TEN)
    assert drawn == [[("하늘", ["level", "overtake", "star"])]]


@pytest.mark.parametrize(
    ("change", "left"),
    [
        ("both off", []),
        ("enhance off", ["파괴"]),
        ("destroy off", ["성공"]),
        ("cancel", []),
        ("leave", []),
        ("exclude", []),
        ("still here", ["성공", "파괴"]),
    ],
)
async def test_my_mind_can_change_before_ten(town, monkeypatch, change, left):
    many = town(11)
    many.characters[2].append(Target(None, 2, "부캐", "alt", "스카니아"))
    now = await many.fill()
    many.success(2, now, who="부캐")
    at = now - timedelta(minutes=4)
    many.star(2, 22, 12, "파괴", at=at, item="파프니르 해머", who="부캐")
    assert await many.news(now) == [] and len(many.pending) == 2
    match change:
        case "both off":
            many.switches[9][2] = Switches(False, False)
        case "enhance off":
            many.switches[9][2] = DESTROY
        case "destroy off":
            many.switches[9][2] = ENHANCE
        case "cancel":
            del many.switches[9][2]
        case "leave":
            del many.names[9][2]
        case "exclude":
            many.characters[2].pop()
    drawn = many.drawn(monkeypatch)
    await many.news(TEN)
    kinds = {"성공": "star", "파괴": "destroy"}
    assert drawn == ([[("하늘", [kinds[k] for k in left])]] if left else [])
    assert many.pending == []


async def test_a_friend_who_left_is_not_named_in_someone_elses_news(town, monkeypatch):
    many = town(12)
    now = await many.fill()
    many.nexon.level |= {"o3": 260.0, "o5": 248.0}  # 지우는 둘, 서준은 서연만 앞지른다
    many.nexon.level["o5"] = 247.2
    assert await many.news(now) == []
    [first, second] = many.pending
    assert (first.ocid, set(first.others)) == ("o3", {"o1", "o2"})
    assert (second.ocid, second.others) == ("o5", ("o4",))
    del many.switches[9][1], many.switches[9][4]
    many.bests["o3"] = {"level": 260}  # 업적은 이미 알렸다
    drawn = many.drawn(monkeypatch)
    await many.news(TEN)
    assert drawn == [[("지우", ["overtake"])]]
    assert many.pending == []


# ── 월드마다 따로 ───────────────────────────────────────────────────────────


async def test_each_world_counts_its_own_people_and_cards(town):
    both = town(12)
    for uid in (11, 12):
        both.characters[uid].append(
            Target(None, uid, f"챌캐{uid}", f"c{uid}", "챌린저스3")
        )
        both.nexon.level[f"c{uid}"] = 200.0 + uid
    now = await both.fill()
    both.success(1, now)
    both.success(11, now, who="챌캐11")
    assert await both.news(now) == ["챌린저스 유나 님이 22성에 성공했어요"]
    assert [feat.realm for feat in both.pending] == [Realm.MAIN]


async def test_one_main_and_three_challengers(town):
    both = town(3)
    for uid in (1, 2, 3):
        chal = Target(None, uid, f"챌캐{uid}", f"c{uid}", "챌린저스3")
        both.characters[uid] = [chal] + (both.characters[1] if uid == 1 else [])
        both.nexon.level[f"c{uid}"] = 270.0 - uid
    now = await both.fill(count=1)  # 본서버는 혼자라 강화만
    both.nexon.level["o1"] = 251.0
    both.nexon.level["c2"] = 269.5
    assert await both.news(now) == ["챌린저스 하늘 님이 민지 님의 경험치를 앞질렀어요"]


# ── 인원이 줄 때 ────────────────────────────────────────────────────────────


async def test_going_below_ten_lifts_the_limit_quietly(town):
    many = town(10)
    now = await many.fill()
    del many.switches[9][10]
    assert await many.news(now) == []  # 줄었다고 알리지 않는다
    many.success(2, now + QUARTER)
    assert await many.news(now + QUARTER) == ["하늘 님이 22성에 성공했어요"]


async def test_going_down_to_one_forgets_the_race_quietly(town):
    pair = town(2)
    await pair.news(ELEVEN)
    assert pair.state[9, Realm.MAIN]
    del pair.names[9][2]
    assert await pair.news(ELEVEN + QUARTER) == []
    assert pair.state[9, Realm.MAIN] == {}
    assert pair.pruned[-2:] == [(Realm.MAIN, set()), (Realm.CHALLENGERS, set())]
