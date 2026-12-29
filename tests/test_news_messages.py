"""서버 소식 문구·카드 조립 단위테스트 (ADR-0031)."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import datetime

import pytest
from PIL import Image

from maple_mate.bot.canvas import Canvas
from maple_mate.character.motion import pose_url
from maple_mate.news import messages
from maple_mate.news.messages import Scene, around, build_message, build_position
from maple_mate.news.rules import Entry, Event, Kind
from maple_mate.news.service import Current, to_entry
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.realm import Realm

NOW = datetime(2027, 1, 8, 22, 45, tzinfo=KST)
NAMES = {"a": "동민", "b": "수찬", "c": "진혁"}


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
        self.urls: list[str] = []

    async def fetch_image(self, url, **_):
        self.urls.append(url)
        if self.fail:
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


OVERTAKE = Event(Kind.OVERTAKE, "b", ("a",), gap=0.04)


@pytest.fixture(autouse=True)
def first_cheer(monkeypatch):
    monkeypatch.setattr(messages.random, "choice", lambda options: options[0])


async def test_overtake_card_and_text():
    nexon = _Nexon()
    message = await build_message(
        nexon, [OVERTAKE], _scene(caption="67일 만에 바뀐 1위"), overnight=False
    )
    assert message.embed.title == "수찬 님이 동민 님의 경험치를 앞질렀어요"
    assert message.embed.description == "동민 님, 다시 따라잡을 수 있어요!"
    assert message.embed.footer.text == "22:45 기준 · NEXON Open API"
    assert message.embed.image.url == "attachment://news-main.png"
    assert Image.open(io.BytesIO(message.files[0][1])).size == (1560, 840)
    # 뒤처진 사람은 엎드려 울고 앞선 사람은 점프한다. 무기는 뺀다.
    assert "action=A04&emotion=E03&wmotion=W04" in nexon.urls[0]
    assert "action=A06&emotion=E09&wmotion=W04" in nexon.urls[1]


def test_three_cheers_take_turns_for_each_kind():
    kinds = {Kind.OVERTAKE, Kind.RECLAIM, Kind.APPROACH, Kind.WIDEN}
    assert messages._CHEERS.keys() == kinds
    assert all(len(set(cheers)) == 3 for cheers in messages._CHEERS.values())


async def test_only_time_and_source_are_under_the_news():
    level_up = Event(Kind.LEVEL_UP, "a", level=288)
    results = [
        await build_message(_Nexon(), [event], _scene(), overnight=False)
        for event in (OVERTAKE, level_up)
    ]
    results.append(await build_position(_Nexon(), "a", _scene(), {}))
    for message in results:
        assert message.embed.footer.text == "22:45 기준 · NEXON Open API"
        assert message.embed.fields == []


async def test_image_failure_falls_back_to_text(caplog):
    with caplog.at_level("WARNING"):
        message = await build_message(
            _Nexon(fail=True), [OVERTAKE], _scene(), overnight=False
        )
    # 글로만 나간 까닭을 남긴다. 유저 이름과 그림 주소는 적지 않는다.
    [record] = caplog.records
    assert "글로 보냄" in record.message
    assert not any(word in record.message for word in ("동민", "수찬", "https"))
    assert message.files == () and message.embed.image.url is None
    assert message.embed.description == (
        "동민 님, 다시 따라잡을 수 있어요!\n수찬 Lv.288 (34%) · 동민 Lv.288 (30%)"
    )


async def test_broken_image_falls_back_to_text():
    nexon = _Nexon(image=b"broken")
    message = await build_message(nexon, [OVERTAKE], _scene(), overnight=False)
    assert message.files == () and "수찬 Lv.288 (34%)" in message.embed.description
    position = await build_position(nexon, "a", _scene(), {})
    assert position.files == () and "동민 Lv.288 (30%)" in position.embed.description


async def test_only_first_event_is_a_card_and_rest_are_lines():
    events = [OVERTAKE, Event(Kind.LEVEL_UP, "c", level=287)]
    message = await build_message(_Nexon(), events, _scene(), overnight=False)
    assert message.embed.description.endswith("\n\n**레벨업** 진혁 님 287 달성!")
    assert len(message.files) == 1


async def test_overnight_digest_and_overflow():
    events = [OVERTAKE] + [Event(Kind.LEVEL_UP, "c", level=285 + i) for i in range(6)]
    message = await build_message(_Nexon(), events, _scene(), overnight=True)
    lines = message.embed.description.split("\n")
    assert message.embed.title == "밤사이 소식 7건"
    assert lines[0] == "**역전** 수찬 님이 동민 님의 경험치를 앞질렀어요"
    assert len(lines) == 6 and lines[-1] == "외 2건"


async def test_digest_after_an_outage():
    events = [OVERTAKE, Event(Kind.LEVEL_UP, "c", level=287)]

    async def title(events, *, overnight):
        message = await build_message(
            _Nexon(), events, _scene(), overnight=overnight, recovered=True
        )
        return message.embed.title

    assert await title(events, overnight=False) == "그동안의 소식 2건"
    # 밤과 점검이 이어졌으면 멈춘 동안 전부를 가리킨다.
    assert await title(events, overnight=True) == "그동안의 소식 2건"
    alone = await title([OVERTAKE], overnight=False)
    assert alone == "수찬 님이 동민 님의 경험치를 앞질렀어요"


async def test_attachments_of_both_realms_fit_in_one_message(monkeypatch):
    async def gif(nexon, url):
        return b"GIF"

    monkeypatch.setattr(messages, "character_gif", gif)
    for event in (OVERTAKE, Event(Kind.LEVEL_UP, "a", level=288)):
        names = []
        for realm in Realm:
            message = await build_message(
                _Nexon(), [event], _scene(realm), overnight=False
            )
            [(name, _)] = message.files
            shown = message.embed.image.url or message.embed.thumbnail.url
            assert shown == f"attachment://{name}"
            names.append(name)
        assert len(set(names)) == 2


async def test_challengers_title_prefix():
    message = await build_message(
        _Nexon(), [OVERTAKE], _scene(Realm.CHALLENGERS), overnight=False
    )
    assert message.embed.title.startswith("🏆 챌린저스 수찬 님이")


async def test_level_up_text(monkeypatch):
    async def gif(nexon, url):
        return b"GIF"

    monkeypatch.setattr(messages, "character_gif", gif)
    event = Event(Kind.LEVEL_UP, "a", level=288)
    message = await build_message(_Nexon(), [event], _scene(), overnight=False)
    assert message.embed.title == "동민 님 288 달성!"
    assert message.embed.description == (
        "함께하는 친구 중 두 번째예요\n다음은 진혁 님, 1레벨 남았어요"
    )
    assert message.embed.thumbnail.url == "attachment://news-main.gif"


async def test_level_up_text_for_the_first_and_a_close_friend():
    close = {**_scene().roster, "b": Entry(287, 287.999), "c": Entry(286, 286.0)}
    event = Event(Kind.LEVEL_UP, "a", level=288)
    message = await build_message(
        _Nexon(fail=True), [event], replace(_scene(), roster=close), overnight=False
    )
    assert message.embed.description == (
        "함께하는 친구 중 가장 먼저 도착했어요\n다음은 수찬 님, 곧 도착해요"
    )


@pytest.mark.parametrize(
    ("event", "title"),
    [
        (
            Event(Kind.OVERTAKE, "a", ("b", "c")),
            "동민 님이 수찬 · 진혁 님의 경험치를 앞질렀어요",
        ),
        (
            Event(Kind.RECLAIM, "a", ("b",), days=3),
            "동민 님이 사흘 만에 자리를 되찾았어요",
        ),
        (Event(Kind.APPROACH, "a", ("b",)), "동민 님이 수찬 님을 바짝 따라붙었어요"),
        (Event(Kind.WIDEN, "a", ("b",)), "동민 님이 수찬 님과 경험치 차이를 벌렸어요"),
        (Event(Kind.LEVEL_UP, "a", level=288), "동민 님 288 달성!"),
    ],
)
def test_headlines(event, title):
    assert messages.headline(event, NAMES) == title


async def test_forecast_and_previous_gap_on_approach():
    event = Event(Kind.APPROACH, "a", ("b",), gap=0.79, previous_gap=1.7)
    message = await build_message(
        _Nexon(),
        [event],
        _scene(forecast="이 속도면 10일쯤 뒤에 역전이에요"),
        overnight=False,
    )
    assert message.embed.title == "동민 님이 수찬 님을 바짝 따라붙었어요"
    assert message.embed.description == (
        "이 속도면 10일쯤 뒤에 역전이에요. 수찬 님, 여기까지 앞서 온 것도 멋져요"
    )


async def test_names_cannot_inject_markdown_into_lines():
    scene = _scene()
    scene = Scene(**{**scene.__dict__, "names": {**NAMES, "c": "**굵게**"}})
    events = [OVERTAKE, Event(Kind.LEVEL_UP, "c", level=287)]
    message = await build_message(_Nexon(), events, scene, overnight=False)
    assert r"\*\*굵게\*\* 님" in message.embed.description


async def test_braces_in_names_are_just_letters():
    names = {**NAMES, "a": "{other}", "b": "{0}", "c": "{"}
    scene = replace(_scene(), names=names)
    events = [OVERTAKE, Event(Kind.LEVEL_UP, "c", level=287)]
    message = await build_message(_Nexon(), events, scene, overnight=False)
    assert message.embed.title == "{0} 님이 {other} 님의 경험치를 앞질렀어요"
    assert message.embed.description.startswith("{other} 님, 다시")
    position = await build_position(_Nexon(), "a", scene, {"a": 0.28, "b": 0.84})
    assert "{0} 님은 0.84레벨" in position.embed.description


async def test_top_line_escapes_names_too():
    scene = Scene(
        **{**_scene().__dict__, "names": {**NAMES, "a": "[x](https://e.vil)"}}
    )
    message = await build_message(_Nexon(), [OVERTAKE], scene, overnight=False)
    assert message.embed.description.startswith(r"\[x]")


def test_card_drops_glyphs_the_font_lacks():
    canvas = Canvas(100, 100)
    assert canvas.printable("🔥수찬🔥 K") == "수찬 K"
    assert canvas.printable("🔥🔥") == ""  # 카드에서는 캐릭터 닉네임으로 대신한다


def test_around_shows_neighbors_from_behind_to_ahead():
    roster = _scene().roster
    assert around(roster, "a") == ["c", "a", "b"]
    assert around(roster, "b") == ["a", "b"]  # 1위
    assert around(roster, "c") == ["c", "a"]  # 꼴찌


async def test_position_card():
    message = await build_position(_Nexon(), "a", _scene(), {"a": 0.28, "b": 0.84})
    assert message.embed.title == "동민 님은 지금 경험치 2위"
    assert message.embed.description == (
        "최근 7일 동안 수찬 님은 0.84레벨, 동민 님은 0.28레벨 올랐어요"
    )
    assert len(message.files) == 1


def test_formats():
    assert messages.format_gap(0.04) == "0.04레벨"
    assert messages.format_gap(0.79) == "0.8레벨"
    assert messages.format_gap(1.0) == "1레벨"
    assert messages.format_gap(0.0046) == "거의 동률"
    assert messages.gap_label(0.0046) == "거의 동률"
    assert messages.gap_label(0.79) == "0.8레벨 차"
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


async def test_names_are_escaped_in_title_and_body():
    rough, escaped = "**<@1>**", r"\*\*\<@1>\*\*"
    scene = replace(_scene(), names=dict.fromkeys(NAMES, rough))
    single = await build_message(_Nexon(fail=True), [OVERTAKE], scene, overnight=False)
    night = await build_message(_Nexon(), [OVERTAKE] * 2, scene, overnight=True)
    level_up = await build_message(
        _Nexon(), [Event(Kind.LEVEL_UP, "a", level=288)], scene, overnight=False
    )
    position = await build_position(_Nexon(fail=True), "a", scene, {"a": 0.28})
    for message in (single, night, level_up, position):
        text = f"{message.embed.title}\n{message.embed.description}"
        assert escaped in text and rough not in text.replace(escaped, "")
        assert "<@1>" not in text.replace(r"\<@1>", "")
    assert single.embed.title.startswith(f"{escaped} 님이 {escaped} 님의")
    assert position.embed.title.startswith(f"{escaped} 님은")
