"""서버 소식 문구·카드 조립 단위테스트 (ADR-0031, #298)."""

from __future__ import annotations

import io
import random
from dataclasses import replace
from datetime import datetime
from itertools import pairwise

import pytest
from PIL import Image

from maple_mate.bot import texts
from maple_mate.bot.canvas import Canvas
from maple_mate.bot.daily_card import Deed
from maple_mate.bot.names import safe_name
from maple_mate.character.motion import pose_url
from maple_mate.compare.ids import gear_key
from maple_mate.news import broadcast, enhance, messages
from maple_mate.news.daily import Feat
from maple_mate.news.enhance import FeatKind, Rolls
from maple_mate.news.game_achievements import ACHIEVEMENTS
from maple_mate.news.messages import (
    Enhanced,
    Message,
    Person,
    Scene,
    build_daily,
    build_message,
)
from maple_mate.news.rules import Entry, Event, Kind
from maple_mate.news.service import Current, to_entry
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.realm import Realm

NOW = datetime(2027, 1, 8, 22, 45, tzinfo=KST)
PICK = messages.pick_title  # `conftest` 가 바꾸기 전의 것
NAMES = {"a": "예린", "b": "서준", "c": "지훈"}


def _png(width: int = 60) -> bytes:
    image = Image.new("RGBA", (300, 300))
    image.paste((200, 80, 80, 255), (150 - width // 2, 130, 150 + width // 2, 200))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class _Nexon:
    def __init__(self, fail: bool = False, image: bytes | None = None) -> None:
        self.fail = fail
        self.image = image or _png()
        self.lost = ""  # 이 동작의 그림만 받지 못한다
        self.urls: list[str] = []

    async def fetch_image(self, url, **_):
        self.urls.append(url)
        if self.fail or (self.lost and self.lost in url):
            raise NexonAPIError(
                "IMAGE_FETCH", "x", http_status=None, error_class=ErrorClass.TIMEOUT
            )
        return self.image


def _scene(realm=Realm.MAIN, **kwargs) -> Scene:
    progress = {"a": 288.30, "b": 288.34, "c": 287.0}
    roster = {o: Entry(int(p), p) for o, p in progress.items()}
    return Scene(
        realm=realm,
        names=NAMES,
        current={
            o: Current(e, f"https://img/{o}?wmotion=W01") for o, e in roster.items()
        },
        roster=roster,
        now=NOW,
        **kwargs,
    )


def _person(name="민지", *feats, url="https://img/a", **kwargs) -> Person:
    feats = feats or (("level", 288),)
    given = {"nickname": "단풍이", "image_url": url} | kwargs
    done = [Feat(Realm.MAIN, name, kind, value) for kind, value in feats]
    return Person(name=name, feats=done, **given)


def _broken(*args, **kwargs):
    raise RuntimeError("그리지 못함")


AS_OF = "-# 2027년 1월 8일 오후 10:45 확인 · NEXON Open API"
HAPPENED = AS_OF.replace(" 확인", "")  # 일어난 시각을 아는 강화 소식


def _sent(message: Message) -> str:
    """한 건짜리 소식이 채널에 보이는 본문 글. 임베드는 없다."""
    sent = broadcast.payload([message])
    assert "embeds" not in sent
    return sent["content"]


def _frames(message: Message) -> int:
    """카드의 장 수. 1 이면 움직이지 않는다."""
    [(_, card)] = message.files
    return Image.open(io.BytesIO(card)).n_frames


def _body(message: Message) -> str:
    return "\n".join(message.lines)


OVERTAKE = Event(Kind.OVERTAKE, "b", ("a",), gap=0.04)
WIDEN = Event(Kind.WIDEN, "c", ("a",), gap=1.3, previous_gap=0.8)


@pytest.fixture(autouse=True)
def first_cheer(monkeypatch):
    monkeypatch.setattr(messages.random, "choice", lambda options: options[0])


async def test_overtake_card_and_text():
    nexon = _Nexon()
    message = await build_message(nexon, OVERTAKE, _scene(caption="67일 만에"))
    assert _sent(message) == (
        "**서준 님이 예린 님의 경험치를 앞질렀어요**\n"
        f"예린 님, 다시 따라잡을 수 있어요!\n{AS_OF}"
    )
    [(name, card)] = message.files
    assert name == "news-main.webp"
    assert Image.open(io.BytesIO(card)).size == (1560, 872)
    # 뒤처진 사람은 웃다가 엎드려 울고, 앞선 사람은 걷고 뛰고 선다. 무기는 뺀다.
    assert _poses(nexon) == {
        "a": {"A00&emotion=E02", "A04&emotion=E03"},
        "b": {"A00&emotion=E09", "A06&emotion=E09"}
        | {f"A02.{i}&emotion=E09" for i in range(4)},
    }
    assert len(nexon.urls) == 8 and all("wmotion=W04" in url for url in nexon.urls)


def _poses(nexon: _Nexon) -> dict[str, set[str]]:
    """그림을 받은 사람 → 자세와 표정."""
    poses: dict[str, set[str]] = {}
    for url in nexon.urls:
        ocid, _, query = url.removeprefix("https://img/").partition("?")
        pose = query.removeprefix("action=").partition("&wmotion")[0]
        poses.setdefault(ocid, set()).add(pose)
    return poses


@pytest.fixture
def cards(monkeypatch) -> list[tuple]:
    """그린 순위 소식 카드의 (함수, 값들, 이름 붙은 값들)."""
    made: list[tuple] = []
    for name in ("render_overtake", "render_gap"):

        def draw(*args, kind=name, **kwargs):
            made.append((kind, args, kwargs))
            return b"PNG"

        monkeypatch.setattr(messages, name, draw)
    return made


@pytest.mark.parametrize("realm", Realm)
@pytest.mark.parametrize(
    ("kind", "again", "pose"),
    [(Kind.OVERTAKE, False, "A04"), (Kind.RECLAIM, True, "A07")],
)
async def test_the_card_of_an_overtake(cards, kind, again, pose, realm):
    nexon = _Nexon()
    event = Event(kind, "b", ("a",), gap=0.04, days=3)
    scene = _scene(realm, caption="사흘 만에")
    await build_message(nexon, event, scene)
    [(name, (behind, ahead, passing), given)] = cards
    assert name == "render_overtake" and len(passing.walk) == 4
    assert given == {
        "again": again,
        "note": "사흘 만에",
        "motion": True,
        "challengers": realm is Realm.CHALLENGERS,
    }
    # 서버 별명, 레벨과 순위
    assert (behind.owner, behind.level, behind.rank) == ("예린", 288, 2)
    assert (ahead.owner, ahead.level, ahead.rank) == ("서준", 288, 1)
    assert ahead.ratio == pytest.approx(0.34)
    assert f"{pose}&emotion=E03" in _poses(nexon)["a"]


@pytest.mark.parametrize(
    ("event", "title", "people", "poses"),
    [
        (
            Event(Kind.APPROACH, "a", ("b",), gap=0.31, previous_gap=0.8),
            "추격",
            ("예린", "서준"),
            {"a": {"A02.1&emotion=E07"}, "b": {"A02.1&emotion=E00"}},
        ),
        (
            Event(Kind.WIDEN, "b", ("a",), gap=0.31, previous_gap=0.8),
            "벌리기",
            ("예린", "서준"),
            {"a": {"A07&emotion=E03"}, "b": {"A02.1&emotion=E01"}},
        ),
    ],
)
async def test_the_card_of_a_gap_has_before_and_now(cards, event, title, people, poses):
    nexon = _Nexon()
    await build_message(nexon, event, _scene())
    [(name, (behind, ahead, *words), given)] = cards
    assert name == "render_gap" and given == {"challengers": False}
    assert (behind.owner, ahead.owner) == people
    assert words == [title, "0.8레벨", "0.3레벨"]
    assert _poses(nexon) == poses  # 움직이지 않으니 한 장씩만 받는다


async def test_without_motion_only_two_pictures_are_asked():
    nexon = _Nexon()
    message = await build_message(nexon, OVERTAKE, _scene(), motion=False)
    assert _frames(message) == 1 and len(nexon.urls) == 2


@pytest.mark.parametrize("lost", ["A02.3", "A06", "E02"])
async def test_a_lost_moving_picture_stops_the_card(lost):
    nexon = _Nexon()
    nexon.lost = lost
    message = await build_message(nexon, OVERTAKE, _scene())
    assert _frames(message) == 1


@pytest.mark.parametrize("lost", ["A04", "action=A00&emotion=E09"])
async def test_a_lost_standing_picture_leaves_words(lost):
    nexon = _Nexon()
    nexon.lost = lost
    message = await build_message(nexon, OVERTAKE, _scene())
    assert message.files == () and "서준 Lv.288 (34%)" in _body(message)


def test_three_cheers_take_turns_for_each_kind():
    kinds = {Kind.OVERTAKE, Kind.RECLAIM, Kind.APPROACH, Kind.WIDEN}
    assert messages._CHEERS.keys() == kinds
    assert all(len(set(cheers)) == 3 for cheers in messages._CHEERS.values())


async def test_only_time_and_source_are_under_the_news():
    results = [
        await build_message(_Nexon(), event, _scene()) for event in (OVERTAKE, WIDEN)
    ]
    results.append(await build_daily(_Nexon(), Realm.MAIN, [_person()], NOW))
    for message in results:
        text = _sent(message)
        assert text.endswith(f"\n{AS_OF}") and text.count("-# ") == 1


async def test_image_failure_falls_back_to_text(caplog):
    with caplog.at_level("WARNING"):
        message = await build_message(_Nexon(fail=True), OVERTAKE, _scene())
    # 글로만 나간 까닭을 남긴다. 유저 이름과 그림 주소는 적지 않는다.
    [record] = caplog.records
    assert "글로 보냄" in record.message
    assert not any(word in record.message for word in ("예린", "서준", "https"))
    assert message.files == ()
    assert _body(message) == (
        "예린 님, 다시 따라잡을 수 있어요!\n서준 Lv.288 (34%) · 예린 Lv.288 (30%)"
    )


async def test_broken_image_falls_back_to_text():
    nexon = _Nexon(image=b"broken")
    message = await build_message(nexon, OVERTAKE, _scene())
    assert message.files == () and "서준 Lv.288 (34%)" in _sent(message)


async def test_attachments_of_both_realms_fit_in_one_message():
    names = []
    for realm in Realm:
        message = await build_daily(_Nexon(), realm, [_person()], NOW)
        [(name, _)] = message.files
        assert message.to_embed().image.url == f"attachment://{name}"
        names.append(name)
    assert len(set(names)) == 2


async def test_challengers_title_prefix():
    message = await build_message(_Nexon(), OVERTAKE, _scene(Realm.CHALLENGERS))
    assert _sent(message).startswith("**챌린저스 서준 님이")


@pytest.mark.parametrize(
    ("event", "title"),
    [
        (
            Event(Kind.OVERTAKE, "a", ("b", "c")),
            "예린 님이 서준 · 지훈 님의 경험치를 앞질렀어요",
        ),
        (
            Event(Kind.RECLAIM, "a", ("b",), days=3),
            "예린 님이 사흘 만에 자리를 되찾았어요",
        ),
        (Event(Kind.APPROACH, "a", ("b",)), "예린 님이 서준 님을 바짝 따라붙었어요"),
        (Event(Kind.WIDEN, "a", ("b",)), "예린 님이 서준 님과 경험치 차이를 벌렸어요"),
    ],
)
def test_headlines(event, title):
    assert messages.headline(event, _scene()) == title


def test_titles_take_turns_and_never_repeat(monkeypatch):
    """종류마다 셋이고, 그 서버에서 바로 앞에 쓴 것은 고르지 않는다."""
    monkeypatch.setattr(messages, "_last_titles", {})
    monkeypatch.setattr(messages, "random", random.Random(7))
    for titles in (*messages._HEADLINES.values(), *messages._ENHANCE_TITLES.values()):
        assert len(set(titles)) == 3
    picked = [PICK(9, "star", texts.NEWS_STAR) for _ in range(60)]
    assert set(picked) == set(texts.NEWS_STAR)
    assert all(one != other for one, other in pairwise(picked))
    # 다른 서버와 다른 종류는 서로 막지 않는다
    monkeypatch.setattr(messages.random, "choice", lambda options: options[0])
    first = [PICK(g, k, texts.NEWS_STAR) for g, k in ((1, "a"), (2, "a"), (1, "b"))]
    assert first == [texts.NEWS_STAR[0]] * 3


@pytest.fixture
def titles(monkeypatch):
    """제목마다 셋을 모두 본다."""

    def use(turn: int) -> None:
        monkeypatch.setattr(messages, "pick_title", lambda g, k, titles: titles[turn])

    return use


@pytest.mark.parametrize(
    ("event", "second", "third"),
    [
        (
            Event(Kind.OVERTAKE, "b", ("a",)),
            "서준 님이 예린 님을 제치고 1위에 올랐어요",
            "경험치 역전! 서준 님이 예린 님 앞에 섰어요",
        ),
        (
            Event(Kind.RECLAIM, "a", ("b",), days=3),
            "예린 님, 사흘 만에 다시 앞으로!",
            "사흘 만의 재역전, 이번에는 예린 님이에요",
        ),
        (
            Event(Kind.APPROACH, "a", ("b",)),
            "예린 님이 서준 님 바로 뒤까지 왔어요",
            "서준 님, 예린 님이 코앞이에요",
        ),
        (
            Event(Kind.WIDEN, "a", ("c",), gap=1.3),
            "예린 님이 더 멀리 앞서가요. 지훈 님과 1.3레벨 차이예요",
            "예린 님, 지훈 님과 한 걸음 더 멀어졌어요",
        ),
    ],
)
def test_the_other_headlines(titles, event, second, third):
    for turn, title in ((1, second), (2, third)):
        titles(turn)
        assert messages.headline(event, _scene()) == title


async def test_the_other_titles(titles):
    power = _busy("민지", ("power", 500_000_000))
    achieved = _achiever("민지", "하드 세렌 1인 격파")
    found = {}
    for turn in (1, 2):
        titles(turn)
        made = [await _enhance(news) for news in (_enhanced(), LEGEND, DESTROYED)]
        made += [
            await _daily(*people)
            for people in (
                [_person()],
                [power],
                [_passed("s")],
                [achieved],
                [_person(), _person("하늘")],
            )
        ]
        found[turn] = [message.title for message in made]
    assert found[1] == [
        "민지 님의 장비에 22번째 별이 붙었어요",
        "하늘 님에게 레전드리가 찾아왔어요",
        "아쉬워요. 도윤 님의 21성이 파괴됐어요",
        "민지 님이 Lv.288에 도착했어요",
        "민지 님이 전투력 5억에 도착했어요",
        "민지 님의 전투력이 서준 님을 넘었어요",
        "민지 님, 하드 세렌 1인 격파!",
        "오늘의 주인공은 2명이에요",
    ]
    assert found[2] == [
        "22성 성공! 민지 님이 해냈어요",
        "레전드리 등장! 주인공은 하늘 님이에요",
        "21성에서 멈췄어요. 도윤 님의 장비가 파괴됐어요",
        "축하해요! 민지 님이 이제 Lv.288이에요",
        "축하해요! 민지 님이 이제 전투력 5억이에요",
        "전투력 역전! 민지 님이 서준 님 앞에 섰어요",
        "해냈어요! 민지 님의 하드 세렌 1인 격파예요",
        "2명이 한 걸음 더 나아갔어요",
    ]


async def test_forecast_and_previous_gap_on_approach():
    event = Event(Kind.APPROACH, "a", ("b",), gap=0.79, previous_gap=1.7)
    message = await build_message(
        _Nexon(),
        event,
        _scene(forecast="이 속도면 10일쯤 뒤에 역전이에요"),
    )
    assert message.title == "예린 님이 서준 님을 바짝 따라붙었어요"
    assert _body(message) == (
        "이 속도면 10일쯤 뒤에 역전이에요. 서준 님, 여기까지 앞서 온 것도 멋져요"
    )


async def test_names_cannot_inject_markdown_into_titles():
    scene = _scene()
    scene = Scene(**{**scene.__dict__, "names": {**NAMES, "c": "**굵게**"}})
    message = await build_message(_Nexon(), WIDEN, scene)
    assert r"\*\*굵게\*\* 님" in message.title


async def test_braces_in_names_are_just_letters():
    names = {**NAMES, "a": "{other}", "b": "{0}", "c": "{"}
    scene = replace(_scene(), names=names)
    message = await build_message(_Nexon(), OVERTAKE, scene)
    assert message.title == "{0} 님이 {other} 님의 경험치를 앞질렀어요"
    assert _body(message).startswith("{other} 님, 다시")


async def test_top_line_escapes_names_too():
    scene = Scene(
        **{**_scene().__dict__, "names": {**NAMES, "a": "[x](https://e.vil)"}}
    )
    message = await build_message(_Nexon(), OVERTAKE, scene)
    assert _body(message).startswith(r"\[x]")


def test_card_drops_glyphs_the_font_lacks():
    canvas = Canvas(100, 100)
    assert canvas.printable("🔥서준🔥 K") == "서준 K"
    assert canvas.printable("🔥🔥") == ""  # 카드에서는 캐릭터 닉네임으로 대신한다


def test_formats():
    assert messages.format_gap(0.04) == "0.04레벨"
    assert messages.format_gap(0.79) == "0.8레벨"
    assert messages.format_gap(1.0) == "1레벨"
    assert messages.format_gap(0.0046) == "거의 동률"
    assert messages.format_gap(288.95 - 288.85) == "0.1레벨"  # 0.0999…
    assert messages.format_gap(288.54 - 288.19) == "0.4레벨"
    assert messages.format_gap(288.19 - 287.84) == "0.4레벨"  # 0.3499…
    assert messages.format_gap(0.096) == "0.1레벨"
    assert messages.format_gap(0.094) == "0.09레벨"
    assert messages.format_gap(0.446) == "0.4레벨"  # 두 번 반올림하지 않는다
    assert messages.day_word(3) == "사흘" and messages.day_word(10) == "10일"


def test_pose_url_keeps_other_query():
    url = pose_url("https://img/x?wmotion=W01&v=2", "A06", "E09")
    assert url == "https://img/x?v=2&action=A06&emotion=E09&wmotion=W04"


def test_to_entry_handles_missing_values():
    assert to_entry({"character_level": 288, "character_exp_rate": "34.120"}) == Entry(
        288, 288.3412
    )
    # 경험치가 비면 0% 가 아니라 조회 실패 — 0% 로 보면 다음 확인에서 가짜 역전이 난다.
    assert to_entry({"character_level": 288, "character_exp_rate": None}) is None
    assert to_entry({"character_level": None}) is None


async def test_names_are_escaped_in_title_and_body(monkeypatch):
    rough, escaped = "**<@1>**", r"\*\*\<@1>\*\*"
    scene = replace(_scene(), names=dict.fromkeys(NAMES, rough))
    single = await build_message(_Nexon(fail=True), OVERTAKE, scene)
    people = [_person(rough)] * 11
    one = await build_daily(_Nexon(), Realm.MAIN, people[:1], NOW)
    many = await build_daily(_Nexon(), Realm.MAIN, people, NOW)
    monkeypatch.setattr(messages, "render_daily", _broken)
    lines = await build_daily(_Nexon(), Realm.MAIN, people, NOW)
    for message in (single, one, many, lines):
        text = f"{message.title}\n{_body(message)}"
        assert escaped in text and rough not in text.replace(escaped, "")
        assert "<@1>" not in text.replace(r"\<@1>", "")
    assert single.title.startswith(f"{escaped} 님이 {escaped} 님의")


def test_shape_of_the_content():
    message = Message("제목", ("하나", "둘"), NOW)
    assert message.to_content() == f"**제목**\n하나\n둘\n{AS_OF}"
    assert Message("제목", ("하나",)).to_content() == "**제목**\n하나"


@pytest.mark.parametrize(
    "name",
    [
        "@everyone",
        "@here",
        "<@123456789012345678>",
        "<@&123456789012345678>",
        "<#123456789012345678>",
        "</비교:123456789012345678>",
        "**굵게**",
        "끝**",
        "\\",
        "[글](https://e.vil)",
        "https://e.vil",
        "discord.gg/abc",
        "# 제목",
        "-# 작게",
        "> 인용",
        "- 목록",
        "1. 목록",
    ],
)
async def test_names_in_the_content_are_only_letters(name):
    """본문은 임베드와 달리 멘션이 울리고 초대가 펼쳐진다."""
    escaped = safe_name(name)
    scene = replace(_scene(), names=dict.fromkeys(NAMES, name))
    race = await build_message(_Nexon(fail=True), OVERTAKE, scene)
    star = await _enhance(_enhanced(item=name, name=name))
    people = [_person(name), _person(name)]
    for message, title, second in (
        (race, f"{escaped} 님이 {escaped} 님의 경험치를 앞질렀어요", f"{escaped} 님, "),
        (star, f"{escaped} 님이 22성에 성공했어요", f"{escaped}\n"),
        (await _daily(people[0]), f"{escaped} 님 Lv.288 달성!", ""),
        (await _daily(*people), "친구 2명이", f"{escaped}, {escaped} 님을"),
    ):
        sent = broadcast.payload([message])
        text = sent["content"]
        assert text.startswith(f"**{title}")
        assert text.split("\n", 1)[1].startswith(second)
        assert escaped == name or name not in text.replace(escaped, "")
        allowed = sent["allowed_mentions"]
        assert (allowed.everyone, allowed.users, allowed.roles) == (False, False, False)
        assert sent["suppress_embeds"] is True


async def test_content_fits_and_keeps_the_last_line():
    long = Message("*" * 300, ("가" * 3000,), NOW)
    text = long.to_content()
    assert len(text) == 2000 and text.endswith(f"…\n{AS_OF}")
    assert text.split("\n")[0].endswith("…**")
    # 32자 별명이 모두 이스케이프돼도 잘리지 않는다
    many = await _daily(*[_person("*" * 32)] * 20)
    assert "…" not in _sent(many)


# ── 일일 소식 (#126) ────────────────────────────────────────────────────────

_MANY = (("level", 280), ("power", 500_000_000), ("union", 9000))


async def _daily(*people, nexon=None, **kwargs):
    return await build_daily(nexon or _Nexon(), Realm.MAIN, people, NOW, **kwargs)


@pytest.mark.parametrize(
    ("people", "place", "expected"),
    [
        (1, None, "**민지 님 Lv.288 달성!**\n함께 축하해 주세요!"),
        (1, 1, "**민지 님 Lv.288 달성!**\n함께하는 친구 중 가장 먼저 도착했어요"),
        (1, 2, "**민지 님 Lv.288 달성!**\n함께하는 친구 중 두 번째예요"),
        (1, 3, "**민지 님 Lv.288 달성!**\n함께하는 친구 중 세 번째예요"),
        (1, 4, "**민지 님 Lv.288 달성!**\n함께 축하해 주세요!"),
        (
            2,
            None,
            "**친구 2명이 새 기록을 세웠어요**\n민지, 친구1 님을 함께 축하해 주세요!",
        ),
        (
            5,
            None,
            "**친구 5명이 새 기록을 세웠어요**\n"
            "민지, 친구1, 친구2, 친구3, 친구4 님을 함께 축하해 주세요!",
        ),
        (
            6,
            None,
            "**친구 6명이 새 기록을 세웠어요**\n"
            "민지, 친구1, 친구2, 친구3, 친구4 님 외 1명을 함께 축하해 주세요!",
        ),
        (  # 카드에 못 들어간 열 명도 센다
            20,
            None,
            "**친구 20명이 새 기록을 세웠어요**\n"
            "민지, 친구1, 친구2, 친구3, 친구4 님 외 15명을 함께 축하해 주세요!",
        ),
    ],
)
async def test_daily_text(people, place, expected):
    named = [_person("민지")] + [_person(f"친구{i}") for i in range(1, people)]
    message = await _daily(*named, place=place)
    assert _sent(message) == f"{expected}\n{AS_OF}"
    # 세 명까지는 한 번 움직인다
    assert (_frames(message) > 1) is (people < 4)


async def test_daily_text_of_many_feats():
    message = await _daily(_person("민지", *_MANY))
    assert message.title == "민지 님이 새 기록을 3개나 세웠어요"
    assert message.lines == ("함께 축하해 주세요!",)


async def test_daily_card_gets_the_feats_and_the_pose(monkeypatch):
    drawn = []

    def render(stars, *, total, badge, rows, motion):
        assert rows is False and motion is True  # 인원수로 모양을 고른다
        drawn.append((stars, total, badge))
        return b"PNG"

    monkeypatch.setattr(messages, "render_daily", render)
    nexon = _Nexon()
    people = [_person("🔥", *_MANY)] + [_person(f"친구{i}") for i in range(11)]
    await build_daily(nexon, Realm.CHALLENGERS, people[:1], NOW)
    await build_daily(nexon, Realm.MAIN, people, NOW)
    (alone, one, badge), (many, twelve, none) = drawn
    assert (badge, none) == ("챌린저스", None)
    [star] = alone
    assert star.deeds == [
        Deed("Lv.280", reached=True, level=280),
        Deed("전투력 5억", reached=True),
        Deed("유니온 9,000", reached=True),
    ]
    assert (star.name, star.character) == ("🔥", "단풍이")
    assert (len(many), one, twelve) == (10, 1, 12)
    # 혼자면 서 있는 그림과 뛰는 그림, 얼굴 줄이면 서 있는 그림만. 카드에 없는 사람의 그림은 받지 않는다.
    assert len(nexon.urls) == 12
    assert "action=A06&emotion=E09&wmotion=W04" in nexon.urls[1]
    assert all(
        "action=A00&emotion=E09&wmotion=W04" in url
        for url in nexon.urls[:1] + nexon.urls[2:]
    )


@pytest.mark.parametrize("people", [1, 3])
async def test_daily_card_without_motion_is_a_still_picture(people):
    nexon = _Nexon()
    named = [_person(f"친구{i}") for i in range(people)]
    message = await _daily(*named, nexon=nexon, motion=False)
    assert _frames(message) == 1
    assert len(nexon.urls) == people and all("A00" in url for url in nexon.urls)


async def test_each_of_three_gets_their_own_two_pictures(monkeypatch):
    drawn = []

    def render(stars, **kwargs):
        drawn.extend((star.image, star.jump) for star in stars)
        return b"PNG"

    monkeypatch.setattr(messages, "render_daily", render)
    nexon = _Nexon()

    async def fetch_image(url, **_):
        return url.encode()

    nexon.fetch_image = fetch_image
    people = [_person(f"친구{i}", url=f"https://img/{i}") for i in range(3)]
    await _daily(*people, nexon=nexon)
    for i, (still, jump) in enumerate(drawn):
        assert still.startswith(b"https://img/%d?action=A00" % i)
        assert jump.startswith(b"https://img/%d?action=A06" % i)


async def test_daily_card_without_pictures_is_still_a_card():
    message = await _daily(_person(url=None), _person("하늘"), nexon=_Nexon(fail=True))
    assert len(message.files) == 1


async def test_daily_card_failure_falls_back_to_text(monkeypatch):
    monkeypatch.setattr(messages, "render_daily", _broken)
    people = [_person("민지", *_MANY)] + [_person(f"친구{i}") for i in range(1, 7)]

    async def text(*people, **kwargs):
        message = await _daily(*people, **kwargs)
        assert message.files == ()
        return [message.title, *message.lines]

    assert await text(*people) == [
        "친구 7명이 새 기록을 세웠어요",
        "민지 님 Lv.280 · 전투력 5억 · 유니온 9,000",
        *(f"친구{i} 님 Lv.288" for i in range(1, 5)),
        "외 2명",
    ]
    assert len(await text(*people[:5])) == 6  # 다 적었으면 '외 N명'이 없다
    assert await text(people[1], place=1) == [
        "친구1 님 Lv.288 달성!",
        "함께하는 친구 중 가장 먼저 도착했어요",
    ]
    assert await text(people[0]) == [
        "민지 님이 새 기록을 3개나 세웠어요",
        "Lv.280 · 전투력 5억 · 유니온 9,000",
        "함께 축하해 주세요!",
    ]


def test_three_daily_cheers_take_turns():
    words = messages.texts
    for cheers in (
        words.DAILY_CHEERS,
        words.DAILY_SPILLED_CHEERS,
        words.DAILY_POWER_CHEERS,
    ):
        assert len(set(cheers)) == 3


# ── 하루 상한을 넘친 소식 (#128) ────────────────────────────────────────────

FRIENDS = {"s": ("서준", "캐릭s"), "d": ("예린", "캐릭d"), "z": ("🔥🔥", "예티")}


def _busy(name="민지", *feats, **kwargs) -> Person:
    """feats = (종류, 값) 또는 (종류, 상대들)."""
    done = [
        Feat(Realm.MAIN, name, kind, 0, what)
        if isinstance(what, tuple)
        else Feat(Realm.MAIN, name, kind, what)
        for kind, what in feats
    ]
    given = {"nickname": "단풍이", "image_url": None, "friends": FRIENDS} | kwargs
    return Person(name=name, feats=done, **given)


@pytest.mark.parametrize(
    ("feats", "expected"),
    [
        ([("overtake", ("s",))], "서준 님을 역전"),
        ([("overtake", ("s", "d"))], "서준 님 외 1명을 역전"),
        ([("reclaim", ("s",))], "서준 님을 다시 역전"),
        ([("approach", ("s",))], "서준 님을 추격"),
        ([("widen", ("s",))], "서준 님과 차이 벌림"),
        ([("star", 22)], "22성 성공"),
        ([("legend", 0)], "레전드리"),
        ([("destroy", 21)], "21성에서 파괴"),
        ([("star", 22), ("star", 22)], "22성 성공 2번"),
        ([("star", 23), ("star", 22)], "23성 성공 · 22성 성공"),
        (
            [("level", 288), ("star", 22), ("legend", 0), ("destroy", 21)],
            "Lv.288 · 22성 성공 · 레전드리 · 외 1건",
        ),
        (
            [
                ("overtake", ("s",)),
                ("star", 22),
                ("star", 22),
                ("legend", 0),
                ("approach", ("d",)),
                *[("destroy", 21)] * 2,
            ],
            "서준 님을 역전 · 22성 성공 2번 · 레전드리 · 외 3건",
        ),
    ],
)
def test_spilled_labels(feats, expected):
    person = _busy("민지", *feats)
    assert person.line() == expected
    drawn, more = person.deeds(drawn=True)
    rest = [f"외 {more}건"] if more else []
    assert " · ".join([*map(str, drawn), *rest]) == expected
    assert sum(deed.count for deed in drawn) + more == len(feats)


def test_spilled_friend_names_on_the_card_and_in_text():
    ghost = _busy("민지", ("overtake", ("z",)))
    [deed], more = ghost.deeds(drawn=True)
    assert (str(deed), more) == ("예티 님을 역전", 0)
    assert ghost.line() == "🔥🔥 님을 역전"
    friends = {"s": ("**<@1>**" + "가" * 24, "캐릭s")}
    rough = _busy("민지", ("overtake", ("s",)), friends=friends)
    text, ([card], _) = rough.line(), rough.deeds(drawn=True)
    assert text.startswith(r"\*\*\<@1>\*\*")
    # 줄이는 것은 카드가 한다
    assert str(card) == "**<@1>**" + "가" * 24 + " 님을 역전"


@pytest.mark.parametrize(
    ("people", "second"),
    [
        (1, "모두의 모험을 응원할게요"),
        (2, "민지, 친구1 님의 소식이에요"),
        (13, "민지, 친구1, 친구2, 친구3, 친구4 님 외 8명의 소식이에요"),
    ],
)
async def test_spilled_text(people, second):
    named = [_busy("민지", ("star", 22))]
    named += [_person(f"친구{i}") for i in range(1, people)]
    message = await _daily(*named)
    first = f"친구 {people}명의 소식을 모았어요"
    assert _sent(message) == f"**{first}**\n{second}\n{AS_OF}"


async def test_spilled_card_is_always_rows(monkeypatch):
    drawn = []

    def render(stars, *, rows, **kwargs):
        drawn.append((stars, rows))
        return b"PNG"

    monkeypatch.setattr(messages, "render_daily", render)
    nexon = _Nexon()
    person = _busy("민지", ("level", 288), ("destroy", 21), image_url="https://img/a")
    await _daily(person, nexon=nexon)
    [([star], rows)] = drawn
    assert rows and list(map(str, star.deeds)) == ["Lv.288", "21성에서 파괴"]
    [url] = nexon.urls
    assert "action=A00" in url  # 얼굴이 칸 가운데에 오게 서 있다


async def test_spilled_card_failure_falls_back_to_text(monkeypatch):
    monkeypatch.setattr(messages, "render_daily", _broken)
    message = await _daily(_busy("민지", ("overtake", ("s",)), ("star", 22)))
    assert [message.title, *message.lines] == [
        "친구 1명의 소식을 모았어요",
        "민지 님: 서준 님을 역전 · 22성 성공",
    ]


# ── 전투력 역전 (#285) ──────────────────────────────────────────────────────


def _passed(*others, name="민지", more=(), **kwargs) -> Person:
    return _busy(name, ("power_overtake", others), *more, **kwargs)


@pytest.mark.parametrize(
    ("others", "title"),
    [
        (("s",), "민지 님이 서준 님의 전투력을 앞질렀어요"),
        (("s", "d"), "민지 님이 서준 님 외 1명의 전투력을 앞질렀어요"),
    ],
)
async def test_power_overtake_text(others, title):
    message = await _daily(_passed(*others))
    assert _sent(message) == f"**{title}**\n서준 님, 다시 따라잡을 수 있어요!\n{AS_OF}"
    assert message.compare == "mm:compare:power:main" and message.silent


async def test_power_overtake_with_other_records():
    alone = await _daily(_passed("s", more=[("power", 500_000_000)]))
    assert alone.title == "민지 님이 새 기록을 2개나 세웠어요"
    assert alone.lines == ("함께 축하해 주세요!",)
    two = await _daily(_passed("s"), _person("하늘"))
    assert two.title == "친구 2명이 새 기록을 세웠어요"
    assert two.lines == (
        "민지, 하늘 님을 함께 축하해 주세요!",
        "민지 님 전투력으로 서준 님을 역전",
    )
    # 비교하기는 전투력 역전이 든 날에만 전투력 화면을 연다
    assert alone.compare == two.compare == "mm:compare:power:main"
    assert (await _daily(_person("하늘"))).compare == "mm:compare:level:main"
    spilled = await _daily(_passed("s", more=[("star", 22)]))
    assert spilled.title == "친구 1명의 소식을 모았어요"


async def test_power_overtake_card_is_chosen_by_people(monkeypatch):
    """긴 글은 카드가 줄이므로 다른 기록처럼 전신 카드다(#301)."""
    drawn = []

    def render(stars, *, rows, **kwargs):
        drawn.append((stars, rows))
        return b"PNG"

    monkeypatch.setattr(messages, "render_daily", render)
    await _daily(_passed("s"))
    await _daily(_passed("s", "d"), _person("하늘"))
    [([alone], one), ([first, second], two)] = drawn
    assert not one and not two
    assert alone.deeds == [
        Deed("전투력으로 {name} 님을 역전", "서준", brief="전투력 {name} 님을 역전")
    ]
    assert list(map(str, first.deeds)) == ["전투력으로 서준 님 외 1명을 역전"]
    assert list(map(str, second.deeds)) == ["Lv.288"]


async def test_power_overtake_without_a_card(monkeypatch):
    monkeypatch.setattr(messages, "render_daily", _broken)
    alone = await _daily(_passed("s"))
    assert [alone.title, *alone.lines] == [
        "민지 님이 서준 님의 전투력을 앞질렀어요",
        "서준 님, 다시 따라잡을 수 있어요!",
    ]
    two = await _daily(_passed("s"), _person("하늘"))
    assert list(two.lines) == [
        "민지 님 전투력으로 서준 님을 역전",
        "하늘 님 Lv.288",
    ]


async def test_power_overtake_names_are_only_letters():
    friends = {"s": ("**{name}** <@1>", "캐릭s")}
    message = await _daily(_passed("s", name="{who} @everyone", friends=friends))
    assert "{who}" in message.title and "@everyone" not in message.title
    for text in (message.title, message.lines[0]):
        assert r"\*\*{name}\*\* \<@1>" in text


# ── 여러 명인 날의 업적과 역전 (#348) ───────────────────────────────────────

SLIME, FIRST = "카오스 가디언 엔젤 슬라임 1인 격파", "익스트림 최초의 대적자 1인 격파"


def _achiever(name="민지", *feats: str, more=()) -> Person:
    """feats = 카드에 적는 업적. more = 그 밖의 (종류, 값)."""
    ids = {item.feat: item.id for item in ACHIEVEMENTS}
    others = _busy(name, *more).feats
    games = [Feat(Realm.MAIN, name, "game", id=ids[feat]) for feat in feats]
    return replace(_busy(name), feats=[*others, *games])


@pytest.mark.parametrize("people", [3, 6, 10])
async def test_the_words_say_what_the_card_may_cut(people):
    friends = {"s": ("아주아주긴별명을가진서준", "캐릭s"), "d": ("예린", "캐릭d")}
    named = [
        _achiever("민지", SLIME),
        _achiever("하늘", FIRST, more=[("level", 288)]),
        _passed("s", "d", name="지우", more=[("level", 285)], friends=friends),
        *(_person(f"친구{i}") for i in range(people - 3)),
    ]
    message = await _daily(*named)
    assert len(message.files) == 1
    assert message.lines[0].startswith("민지, 하늘, 지우")
    assert message.lines[1:] == (  # 레벨과 기록은 카드에만 있다
        f"민지 님 {SLIME}",
        f"하늘 님 {FIRST}",
        "지우 님 전투력으로 아주아주긴별명을가진서준 님 외 1명을 역전",
    )


@pytest.mark.parametrize(
    ("achieved", "told", "total"),
    [(3, 3, ()), (4, 2, (4,)), (6, 2, (6,)), (20, 2, (20,))],
)
async def test_what_they_did_is_told_in_three_lines(achieved, told, total):
    """세 명까지 한 줄씩, 넘치면 두 명과 그런 사람 모두의 수(#354, #357)."""
    named = [_person("먼저")] + [_achiever(f"친구{i}", SLIME) for i in range(achieved)]
    message = await _daily(*named)
    assert message.lines[1:] == (
        *(f"친구{i} 님 {SLIME}" for i in range(told)),
        *(f"역전이나 업적은 모두 {count}명이에요" for count in total),
    )


async def test_a_day_of_seven_counts_the_others_once():
    """7명 중 6명이 역전이나 업적인 날. 기준 줄을 빼고 다섯 줄이고 `외 N명` 은 한 번이다(#354)."""
    did = [_passed("s", name=name) for name in ("민지", "지우", "하늘")]
    did += [_achiever(name, SLIME) for name in ("도윤", "서연", "준호")]
    *lines, as_of = _sent(await _daily(_person("예린"), *did)).split("\n")
    assert lines == [
        "**친구 7명이 새 기록을 세웠어요**",
        "예린, 민지, 지우, 하늘, 도윤 님 외 2명을 함께 축하해 주세요!",
        "민지 님 전투력으로 서준 님을 역전",
        "지우 님 전투력으로 서준 님을 역전",
        "역전이나 업적은 모두 6명이에요",
    ]
    assert as_of == AS_OF


async def test_records_do_not_push_an_achievement_out_of_the_words():
    """카드에는 세 가지까지라 `외 1건` 이 된 업적도 글에는 있다."""
    named = _achiever("민지", SLIME, more=_MANY), _person("하늘")
    assert (await _daily(*named)).lines[1:] == (f"민지 님 {SLIME}",)


async def test_the_words_of_a_day_with_spilled_news():
    """상한을 넘친 소식이 든 날에는 이름 뒤를 콜론으로 가른다. 한 사람이면 카드가 한 줄 전부를 쓴다."""
    busy = _achiever("민지", SLIME, more=[("star", 22)])
    two = await _daily(busy, _busy("하늘", ("star", 22)))
    assert two.lines == ("민지, 하늘 님의 소식이에요", f"민지 님: {SLIME}")
    assert (await _daily(busy)).lines == ("모두의 모험을 응원할게요",)


async def test_names_in_those_words_are_only_letters():
    friends = {"s": ("**서준** <@1>", "캐릭s")}
    rough = _passed("s", name="{feats} @everyone", friends=friends)
    line = (await _daily(rough, _person("하늘"))).lines[1]
    assert "@everyone" not in line and "{feats}" in line
    assert r"\*\*서준\*\* \<@1> 님을 역전" in line


# ── 강화 소식 (#125) ────────────────────────────────────────────────────────

CAPE, WAND = "앱솔랩스 케이프", "아케인셰이드 완드"


def _enhanced(kind=FeatKind.STAR, item=CAPE, name="민지", **feat) -> Enhanced:
    made = enhance.Feat(kind, "단풍이", item, NOW, **({"star": 22} | feat))
    return Enhanced(name, "단풍이", "x", Realm.MAIN, made, "https://img/x?wmotion=W01")


LEGEND = _enhanced(FeatKind.LEGEND, WAND, "하늘", star=0)
DESTROYED = _enhanced(FeatKind.DESTROY, "파프니르 해머", "도윤", star=21)


def _quiet(realm=Realm.MAIN) -> Scene:
    """순위를 비교하지 않는 회차."""
    return Scene(realm, {}, {}, {}, NOW)


@pytest.mark.parametrize(
    ("news", "did"),
    [
        (_enhanced(), "s22"),
        (LEGEND, "p"),
        (_enhanced(FeatKind.LEGEND, WAND, star=0, additional=True), "a"),
        (DESTROYED, None),
    ],
)
async def test_the_button_for_my_own_gear(news, did):
    """파랑은 맨 앞의 하나다."""
    news = replace(news, compared=True, user_id=36)
    message = await _enhance(news)
    buttons = broadcast.payload([message])["view"].children
    named = {button.label: button.custom_id for button in buttons}
    cheer = {"축하하기": "mm:news:cheer"} if did else {}
    want = {"비교하기": "mm:compare:luck:-", **cheer, "내 설정": "mm:me:home"}
    if did:
        key = gear_key("x", news.feat.item)
        want = {"내 것과 비교": f"mm:gear:main:10:{did}:{key}"} | want
    assert list(named.items()) == list(want.items())
    assert [b.style.value for b in buttons] == [1, *[2] * (len(buttons) - 1)]
    lone = await _enhance(replace(news, compared=False))
    assert lone.item is None


async def _enhance(news, nexon=None, **kwargs):
    return await build_message(nexon or _Nexon(), news, _quiet(), **kwargs)


@pytest.mark.parametrize(
    ("news", "title", "body", "poses"),
    [
        (
            _enhanced(),
            "민지 님이 22성에 성공했어요",
            "앱솔랩스 케이프\n별이 하나 더 반짝여요. 축하해요!",
            ["action=A10&emotion=E22", "action=A06&emotion=E22"],
        ),
        (
            LEGEND,
            "하늘 님이 레전드리를 띄웠어요",
            "아케인셰이드 완드\u00a0·\u00a0잠재\n초록빛이 반짝반짝해요. 축하해요!",
            ["action=A10&emotion=E22", "action=A06&emotion=E22"],
        ),
        (
            DESTROYED,
            "도윤 님의 21성이 파괴됐어요",
            "파프니르 해머\n아이템이 별을 보러 먼저 떠났어요. 다음에는 꼭 붙을 거예요!",
            ["action=A33&emotion=E23"],
        ),
    ],
)
async def test_enhance_title_item_and_cheer(news, title, body, poses):
    nexon = _Nexon()
    message = await _enhance(news, nexon=nexon)
    assert _sent(message) == f"**{title}**\n{body}\n{HAPPENED}"
    assert Image.open(io.BytesIO(message.files[0][1])).size == (1560, 640)
    assert message.compare == "mm:compare:luck:-"
    assert len(nexon.urls) == len(poses)
    assert all(pose in url for pose, url in zip(poses, nexon.urls, strict=True))


async def test_each_enhance_news_has_its_own_card(monkeypatch):
    """파괴를 성공의 카드로 보내지 않는다."""
    drawn = []
    for name in ("render_success", "render_legend", "render_destroy"):

        def draw(*_, kind=name, **__):
            drawn.append(kind)
            return b"PNG"

        monkeypatch.setattr(messages, name, draw)
    for news in (_enhanced(), LEGEND, DESTROYED):
        await _enhance(news)
    assert drawn == ["render_success", "render_legend", "render_destroy"]


async def test_only_good_news_moves():
    """파괴와 움직임을 끈 카드는 한 장이다."""
    for news, moves in ((_enhanced(), True), (LEGEND, True), (DESTROYED, False)):
        assert (_frames(await _enhance(news)) > 1) is moves
    assert _frames(await _enhance(_enhanced(), motion=False)) == 1
    # 뛰는 그림만 못 받았으면 멈춘 카드로 보낸다
    nexon = _Nexon()
    nexon.lost = "A06"
    assert _frames(await _enhance(_enhanced(), nexon=nexon)) == 1


# ── 레전드리가 몇 번 만인지 (#306) ─────────────────────────────────────────

CHEER = "초록빛이 반짝반짝해요. 축하해요!"


@pytest.mark.parametrize(
    ("rolls", "second", "tries"),
    [
        (Rolls(43, True), "유니크에서 43번 만에 올렸어요", "43번 만에"),
        (Rolls(1, True), "유니크에서 한 번에 올렸어요", "한 번에"),
        (Rolls(1234, True), "유니크에서 1,234번 만에 올렸어요", "1,234번 만에"),
        # 시작을 모르면 `만에` 라고 하지 않는다. 카드의 자리도 비운다
        (Rolls(43, False), "최근 7일 기록에서 43번 돌린 끝에 올렸어요", ""),
        (Rolls(1, False), CHEER, ""),
        (None, CHEER, ""),
    ],
)
async def test_how_many_rolls_it_took(monkeypatch, rolls, second, tries):
    drawn = []
    render = messages.render_legend

    def legend(*args, **kwargs):
        drawn.append(kwargs["tries"])
        return render(*args, **kwargs)

    monkeypatch.setattr(messages, "render_legend", legend)
    news = replace(LEGEND, feat=replace(LEGEND.feat, rolls=rolls))
    item = "아케인셰이드 완드\u00a0·\u00a0잠재"
    message = await _enhance(news)
    assert message.title == "하늘 님이 레전드리를 띄웠어요"
    assert message.lines == (item, second)
    assert drawn == [tries]


async def test_the_only_one_takes_the_place_of_the_cheer():
    """하나뿐이라는 말(#294)."""
    only = texts.NEWS_ONLY_ONE.format(count=5, part="모자", star=22)
    assert only == "참여한 친구 5명이 낀 모자 중 22성 이상은 이것뿐이에요"
    news = replace(_enhanced(), only=only)
    assert (await _enhance(news)).lines == (CAPE, only)


def test_three_cheers_take_turns_for_each_enhance_kind():
    assert messages._ENHANCE_CHEERS.keys() == set(FeatKind)
    assert all(len(set(c)) == 3 for c in messages._ENHANCE_CHEERS.values())


async def test_enhance_without_a_picture_is_still_a_card():
    message = await _enhance(_enhanced(), nexon=_Nexon(fail=True))
    assert len(message.files) == 1


async def test_enhance_card_failure_loses_no_words(monkeypatch):
    monkeypatch.setattr(messages, "render_success", _broken)
    message = await _enhance(_enhanced())
    assert message.files == ()
    assert _sent(message).split("\n")[1] == "앱솔랩스 케이프"
    assert message.compare == "mm:compare:luck:-"


async def test_enhance_names_cannot_inject_markdown():
    news = _enhanced(item="[링크](https://x)", name="**굵게** @everyone")
    message = await _enhance(news)
    assert "@everyone" not in message.title and "\\*\\*굵게" in message.title
    assert _body(message).startswith("\\[링크]")


# ── 같이 노릴 업적 (#312) ───────────────────────────────────────────────────

AIM = "mm:news:aim"


def _buttons(*sent: Message) -> list[tuple[str, int]]:
    """(글자, 줄). 폭은 `conftest.py` 가 본다."""
    rows = broadcast.payload(sent)["view"].to_components()
    return [(b["label"], n) for n, row in enumerate(rows) for b in row["components"]]


def _achieved(feat: str) -> messages.Achieved:
    item = next(item for item in ACHIEVEMENTS if item.feat == feat)
    people = (messages.Achiever("민지", "단풍이", "a"),)
    return messages.Achieved(item, Realm.MAIN, people)


@pytest.mark.parametrize("feat", ["하드 세렌 첫 격파", "제네시스 무기 해방"])
async def test_an_achievement_card_leads_to_the_next_goal(feat):
    message = await build_message(_Nexon(), _achieved(feat), _scene())
    assert _buttons(message) == [
        ("비교하기", 0),
        ("같이 노릴 업적", 0),
        ("축하하기", 0),
        ("내 설정", 1),
    ]
    assert broadcast.payload([message])["view"].children[1].custom_id == AIM


async def test_a_solo_kill_does_not():
    message = await build_message(_Nexon(), _achieved("하드 세렌 1인 격파"), _scene())
    assert _buttons(message) == [("비교하기", 0), ("축하하기", 0), ("내 설정", 0)]


@pytest.mark.parametrize(
    ("feats", "aims"),
    [
        (["노멀 루시드 첫 격파"], True),
        ([SLIME], False),
        ([SLIME, "노멀 루시드 첫 격파"], True),
        ([], False),
    ],
)
async def test_the_daily_news_with_an_achievement_leads_to_it_too(feats, aims):
    people = [_achiever("민지", *feats, more=[("level", 288)]), _person("하늘")]
    daily = await build_daily(_Nexon(), Realm.MAIN, people, NOW)
    assert (("같이 노릴 업적", 0) in _buttons(daily)) is aims


async def test_two_worlds_in_one_message_keep_the_button():
    """축하는 누구에게 하는지 몰라 빠지지만 이 버튼은 누른 사람의 것이다."""
    plain = await build_daily(_Nexon(), Realm.MAIN, [_person("하늘")], NOW)
    person = _achiever("민지", "노멀 루시드 첫 격파")
    other = await build_daily(_Nexon(), Realm.CHALLENGERS, [person], NOW)
    assert _buttons(plain, other) == [
        ("비교하기", 0),
        ("같이 노릴 업적", 0),
        ("내 설정", 1),
    ]
