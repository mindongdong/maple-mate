"""업적 소식의 `같이 노릴 업적` (#312) — 인원마다 나오는 글, 볼 수 없을 때의 안내, 얼굴. DB 와 디스코드는 가짜다.

누가 이름에서 빠지는지는 `tests/db/test_news_game_achievement.py` 가 실제 Postgres 에서도 본다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from maple_mate.bot import drawing
from maple_mate.bot.core import MapleMateBot
from maple_mate.news import broadcast, commands, service
from maple_mate.news.game_achievements import ACHIEVEMENTS, Saved
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

from .card_helpers import texts
from .compare_helpers import Click, custom_ids, files

AIM = "mm:news:aim"
AT = datetime(2027, 1, 8, 21, 0, tzinfo=KST)
SHARED = "업적 소식을 켠 친구끼리만 보여요. 지금까지 이룬 업적이 함께 나와요"
COMPARE = {"비교하기": "mm:compare:power:-", "내 설정": "mm:me:home"}
SETTINGS = {"내 설정": "mm:me:home"}


class Press(Click):
    """첫 답인지에 따라 새 메시지나 그 자리를 바꾸는 답이 나간다."""

    def __init__(self, server, user: int, **kwargs) -> None:
        super().__init__(server, user, AIM, **kwargs)
        self.response.is_done = lambda: bool(self.log)
        self.response.edit_message = self._record("turn")

    @property
    def text(self) -> str:
        embed = self.result["embed"]
        return "\n".join(filter(None, [embed.title, embed.description]))


class Club:
    """서버의 업적 소식 참여자."""

    def __init__(self, server) -> None:
        self.server = server
        self.on: dict[int, bool] = {}  # 참여자 → 업적 소식을 켰는지
        self.saved: dict[int, Saved] = {}

    def join(self, user: int, *done: str, on=True, accounts=1, at=AT, hero=True):
        """done = 이룬 일. `모두` 면 전부다."""
        if hero:
            self.server.join(user, 100_000_000)
        states = {i.id: i.feat in done or "모두" in done for i in ACHIEVEMENTS}
        self.on[user], self.saved[user] = on, Saved(accounts, states, at=at)

    async def press(self, user: int = 1, **kwargs) -> Press:
        """새로 뜬 봇이 받는다."""
        press = Press(self.server, user, **kwargs)
        await MapleMateBot(deps=self.server.deps, dev_guild_id=None).on_interaction(
            press
        )
        return press


@pytest.fixture
def club(server, monkeypatch) -> Club:
    club = Club(server)

    async def achievement_members(sf, guild_id):
        return club.on

    async def load_achievements(sf, user_ids):
        return {uid: club.saved[uid] for uid in user_ids if uid in club.saved}

    async def get_targets(sf, guild_id, *, user_ids, realm):
        found = server.targets[realm]
        return [t for t in found if t.discord_user_id in user_ids]

    monkeypatch.setattr(service, "achievement_members", achievement_members)
    monkeypatch.setattr(service, "load_achievements", load_achievements)
    monkeypatch.setattr(broadcast, "get_targets", get_targets)
    return club


def _words(drawn) -> list[str]:
    return [text for text, *_ in drawn if text]


VELLUM = "카오스 벨룸 첫 격파"
MAGNUS = "하드 매그너스 첫 격파"


# ── 인원 ────────────────────────────────────────────────────────────────────


async def test_the_news_stays_and_only_the_one_who_pressed_sees(club):
    club.join(1)
    club.join(2, MAGNUS)
    press = await club.press(2)
    assert press.steps == ["send", "edit"]
    assert press.log[0][1]["ephemeral"] is True
    assert len(files(press.result)) == 1
    assert custom_ids(press.result) == COMPARE
    assert club.server.counted["news_reaction"] == 1


async def test_alone(club, monkeypatch):
    club.join(1)
    drawn = texts(monkeypatch)
    press = await club.press()
    assert press.text == f"친구가 참여하면 먼저 가 본 친구가 함께 나와요\n{SHARED}"
    assert not any("친구" in word or "아무도" in word for word in _words(drawn))


async def test_two(club, monkeypatch):
    club.join(1)
    club.join(2, MAGNUS)
    drawn = texts(monkeypatch)
    press = await club.press()
    assert press.text == SHARED
    assert _words(drawn) == [
        "같이 노릴 업적",
        *("하드 매그너스", "첫 격파", "먼저 가 본 친구", "별명2"),
        *("카오스 벨룸", "첫 격파", "아직 아무도 안 가 봤어요", "같이 가 볼까요?"),
        *("카오스 파풀라투스", "첫 격파"),
        *("아직 아무도 안 가 봤어요", "같이 가 볼까요?"),
    ]
    assert press.result["embed"].footer.text == "2027-01-08 21:00 기준 · NEXON Open API"


async def test_ten(club, monkeypatch):
    club.join(1)
    for user in range(2, 11):
        club.join(user, MAGNUS, *([VELLUM] if user == 10 else []))
    drawn = texts(monkeypatch)
    await club.press()
    [first] = [word for word in _words(drawn) if "외" in word]
    assert first == "별명10 · 별명2 외 7명"  # 별명 순서
    assert "별명10" in _words(drawn)


async def test_the_time_is_the_oldest_one_used(club):
    club.join(1)
    club.join(2, at=AT - timedelta(hours=3))
    press = await club.press()
    assert press.result["embed"].footer.text.startswith("2027-01-08 18:00 기준")


# ── 이름이 나오면 안 되는 친구 ──────────────────────────────────────────────


@pytest.mark.parametrize("why", ["끔", "처음 적는 중", "떠남", "아직"])
async def test_a_hidden_friend_has_no_name_and_no_count(club, monkeypatch, why):
    """누구든 아무도 이루지 않은 것과 똑같이 보인다."""
    club.join(1)
    club.join(3)  # 누가 떠나도 혼자가 아니다
    done = [] if why == "아직" else [MAGNUS]
    club.join(2, *done, on=why != "끔", accounts=int(why != "처음 적는 중"))
    if why == "떠남":
        del club.server.members[2]
    drawn = texts(monkeypatch)
    press = await club.press()
    words = _words(drawn)
    assert words.count("아직 아무도 안 가 봤어요") == 3
    assert "먼저 가 본 친구" not in words and press.text == SHARED
    assert not any("별명" in word or "외 " in word for word in words)


async def test_a_friend_who_is_off_does_not_make_me_look_alone(club):
    """`친구가 참여하면` 이라고 하면 참여 중인 그 친구가 소식을 껐다는 것이 드러난다."""
    club.join(1)
    club.join(2, MAGNUS, on=False)
    assert (await club.press()).text == SHARED


# ── 볼 것이 없거나 볼 수 없을 때 ────────────────────────────────────────────


async def _told(press: Press) -> tuple[str, dict[str, str]]:
    assert files(press.result) == []
    return press.text, custom_ids(press.result)


async def test_everything_done(club):
    club.join(1, "모두")
    club.join(2)
    assert await _told(await club.press()) == (
        "다음 보스를 기다리는 중이에요",
        COMPARE,
    )


async def test_my_news_are_off(club):
    club.join(1, on=False)
    club.join(2, MAGNUS)
    assert await _told(await club.press()) == (
        "업적 소식을 켜면 볼 수 있어요. 켜면 지금까지 이룬 업적도 친구들이 볼 수 있어요",
        SETTINGS,
    )


@pytest.mark.parametrize("saved", [True, False])
async def test_mine_are_not_written_down_yet(club, saved):
    club.join(1, accounts=0)
    club.join(2, MAGNUS)
    if not saved:
        del club.saved[1]
    assert await _told(await club.press()) == (
        "업적을 확인하는 중이에요. 조금 뒤에 다시 눌러 주세요",
        COMPARE,
    )


async def test_someone_who_has_not_joined(club):
    club.join(2, MAGNUS)
    club.server.members[1] = "별명1"
    assert await _told(await club.press()) == (
        "이 서버에 참여한 친구만 볼 수 있어요",
        {"시작하기": "mm:start:open"},
    )


async def test_closed(club):
    """`GAME_ACHIEVEMENTS=0` 으로 닫기 전에 나간 소식의 버튼."""
    club.join(1)
    club.server.deps.config.game_achievements = False
    assert await _told(await club.press()) == ("지금은 볼 수 없어요", COMPARE)


async def test_nothing_outside_the_server(club):
    club.join(1)
    press = Press(club.server, 1)
    press.guild_id = None
    await commands.handle_component(press)
    assert press.log == []


# ── 그림 ────────────────────────────────────────────────────────────────────


async def test_when_it_cannot_be_drawn_the_same_lines_are_words(club, monkeypatch):
    def broken(*_, **__):
        raise OSError("글꼴")

    club.join(1)
    for user in (2, 3, 4):
        club.join(user, MAGNUS)
    club.server.members[2] = "**굵은** <@1>"
    monkeypatch.setattr(commands, "render_aims", broken)
    press = await club.press()
    title, first, second, third, _, note = press.text.split("\n")
    assert files(press.result) == [] and title == "같이 노릴 업적"
    assert first.startswith("**하드 매그너스 첫 격파**　먼저 가 본 친구 ")
    assert r"\<@1>" in first and first.endswith(" · 별명3 외 1명")
    assert second == (
        "**카오스 벨룸 첫 격파**　아직 아무도 안 가 봤어요. 같이 가 볼까요?"
    )
    assert third.startswith("**카오스 파풀라투스 첫 격파**") and note == SHARED


async def test_a_long_line_of_pictures_asks_to_come_back(club, monkeypatch):
    club.join(1)
    monkeypatch.setattr(drawing, "_line", drawing.LINE_MAX)
    press = await club.press()
    assert custom_ids(press.result) == {"다시 시도": AIM}


async def test_a_retry_changes_my_own_message(club):
    club.join(1)
    press = await club.press(ephemeral=True)
    assert press.steps == ["turn", "edit"]


async def test_a_broken_answer_can_be_pressed_again(club, monkeypatch):
    async def down(*_):
        raise OSError("DB")

    club.join(1)
    monkeypatch.setattr(service, "achievement_members", down)
    press = await club.press()
    assert press.text == "잠깐 문제가 생겼어요"
    assert custom_ids(press.result) == {"다시 시도": AIM}


async def test_too_many_presses_wait(club):
    club.join(1)
    for _ in range(10):
        await club.press()
    assert custom_ids((await club.press()).result) == {"다시 시도": AIM}


async def test_faces_are_asked_once_and_at_most_six(club):
    """개인 키는 쓰지 않는다. 얼굴은 비교와 함께 쓰고, 한 줄에 둘까지만 받는다."""
    club.join(1)
    for user in range(2, 12):
        club.join(user, MAGNUS, VELLUM, "카오스 파풀라투스 첫 격파")
    nexon = club.server.nexon
    await club.press()
    assert (nexon.total, nexon.pictures) == (2, 2)  # 세 줄 모두 같은 두 사람
    await club.press()
    assert nexon.total == 2
    assert club.server.asked == [] and nexon.history == []


async def test_a_friend_without_a_character_or_a_picture_is_still_there(
    club, monkeypatch
):
    club.join(1)
    club.join(2, MAGNUS, hero=False)
    club.server.members[2] = "별명2"
    club.server.has_key.add(2)
    club.join(3, MAGNUS)
    club.server.nexon.fail["o3"] = "OPENAPI00001"
    drawn = texts(monkeypatch)
    assert len(files((await club.press()).result)) == 1
    assert "별명2 · 별명3" in _words(drawn)


async def test_a_friend_without_a_character_and_a_name_to_draw(club, monkeypatch):
    """별명이 이모지뿐이면 캐릭터 이름을 쓰는데 그것도 없다. 이름 자리를 비우지 않는다."""
    club.join(1)
    club.join(2, MAGNUS, hero=False)
    club.server.members[2] = "🍀"
    club.server.has_key.add(2)
    club.join(3, MAGNUS)
    drawn = texts(monkeypatch)
    await club.press()
    assert "별명3 · 친구" in _words(drawn)


async def test_a_challengers_friend_has_a_face_too(club):
    club.join(1)
    club.join(2, MAGNUS, hero=False)
    club.server.join(2, 1, world=Realm.CHALLENGERS)
    await club.press()
    assert club.server.nexon.pictures == 1
