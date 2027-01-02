"""공유용 그림 (#366) — 가린 친구의 것은 그리는 데 넘기는 값에도, 글에도 없다."""

from __future__ import annotations

import io
import re
from dataclasses import fields as fields_of
from dataclasses import is_dataclass
from datetime import datetime, timedelta

import pytest
from PIL import Image

from maple_mate.bot import texts
from maple_mate.bot.cooldowns import SPEC_PER
from maple_mate.character.item import choose_worn
from maple_mate.compare import data
from maple_mate.compare.context import Context
from maple_mate.compare.fields import enter
from maple_mate.news.rules import Entry
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm
from maple_mate.share import picture

from .card_helpers import PICTURE, opened
from .compare_helpers import IMAGE_HOST, Click

GAPS = ("−", "+", "차이", "%p", "앞서", "높아요", "더 좋아요", "동률")


@pytest.fixture
def given(monkeypatch) -> list[tuple]:
    """그림을 그리는 함수에 넘긴 것 (이름, 인자, 이름 붙은 인자)."""
    seen = []

    def spy(name):
        original = getattr(picture, name)

        def render(*args, **kwargs):
            seen.append((name, args, kwargs))
            return original(*args, **kwargs)

        monkeypatch.setattr(picture, name, render)

    names = ("render_podium", "render_level", "render_preview")
    for name in (*names, "render_brag", "render_brag_preview"):
        spy(name)
    return seen


def _know(server, kind: str, **values) -> None:
    """u1=값. 전투력은 수, 레벨은 `288.19`, 강화 운은 (상위 N%, 횟수, 성공). None 은 받지 못한 사람."""
    now = datetime.now(KST)
    for who, value in values.items():
        uid = int(who[1:])
        if f"o{uid}" not in {t.ocid for t in server.targets[Realm.MAIN]}:
            server.join(uid, 1)
        url = f"https://{IMAGE_HOST}/static/o{uid}?w=1"
        level = Entry(200, 200.5)
        if value is None:
            whose = uid if kind == "luck" else f"o{uid}"
            why = data.Missing.NEW_CHARACTER
            data._failed[kind, whose] = data.Got(why, now)
            continue
        if kind == "power":
            data._values["power", f"o{uid}"] = data.Got(
                data.Power(value, url, level), now
            )
        if kind == "luck":
            top, tries, wins = value
            data._values["luck", uid] = data.Got(data.Luck(100 - top, tries, wins), now)
        if kind == "level":
            level = Entry(int(value), value)
        data._values["level", f"o{uid}"] = data.Got(data.Level(level, url), now)


async def _context(server, kind: str, me: int = 1) -> Context:
    people = await data.participants(server.deps, server.guild)
    ctx = Context(server.deps, Click(server, me), people, Realm.MAIN)
    return enter(ctx, kind)


async def _share(server, kind: str, *, me: int = 1, shown=()) -> picture.Share | None:
    ctx = await _context(server, kind, me)
    loaded = await data.load(ctx, kind, SPEC_PER)
    return await picture.of_compare(ctx, loaded, shown)


def _words(value) -> list[str]:
    """넘긴 것에 든 모든 글과 수. 그림 파일은 있는지만 본다."""
    if isinstance(value, bytes):
        return ["<그림>"]
    if is_dataclass(value):
        value = {f.name: getattr(value, f.name) for f in fields_of(value)}
    if isinstance(value, dict):
        return [word for pair in value.items() for word in _words(pair)]
    if isinstance(value, list | tuple):
        return [word for part in value for word in _words(part)]
    return [str(value)]


def _all(given, share) -> str:
    written = share.title, share.description, share.alt
    return " | ".join([*_words(given), *written])


def _call(given, name: str) -> tuple:
    [found] = [(args, kwargs) for call, args, kwargs in given if call == name]
    return found


# ── 가린 친구 ───────────────────────────────────────────────────────────────

# 분야 → (세 사람의 값, 가린 1위와 3위의 정확한 값에서 나오는 글, 어림수)
HIDDEN = {
    "power": (
        {"u2": 482_103_456, "u1": 410_507_777, "u3": 324_009_999},
        ("8210", "482", "2400", "324", "7160", "1.6억"),
        ("4억대", "3억대"),
    ),
    "level": (
        {"u2": 288.8123, "u1": 288.1937, "u3": 287.4561},
        ("81", ".812", "45%", "0.456", "0.6레벨", "0.7레벨"),
        ("288", "287"),
    ),
    "luck": (
        {"u2": (8, 4321, 1234), "u1": (21, 42, 16), "u3": (57, 9876, 3456)},
        ("상위 8%", "92", "4,321", "1,234", "57", "43", "9,876", "3,456"),
        ("상위 10% 안", "상위 50%대"),
    ),
}


@pytest.mark.parametrize("kind", HIDDEN)
async def test_nothing_exact_about_a_hidden_friend_is_given(server, given, kind):
    values, secrets, rough = HIDDEN[kind]
    _know(server, kind, **values)
    share = await _share(server, kind)
    shown = _all(given, share)
    for secret in ("별명2", "별명3", "캐릭2", "캐릭3", "o2", "o3", *secrets):
        assert secret not in shown, secret
    for text in ("별명1", "캐릭1", *rough):
        assert text in shown, text
    assert share.hidden and share.friends == ()


@pytest.mark.parametrize("kind", HIDDEN)
async def test_a_hidden_friend_has_no_picture(server, given, kind):
    _know(server, kind, **HIDDEN[kind][0])
    await _share(server, kind)
    (people, *_), _ = _call(given, f"render_{'level' if kind == 'level' else 'podium'}")
    got = [
        bool(getattr(p, "frames", None) or getattr(p, "image", None)) for p in people
    ]
    assert [p.owner for p in people if p.owner == "친구"] == ["친구"] * 2
    assert got == [p.owner == "별명1" for p in people]
    [preview], _ = _call(given, "render_preview")
    assert [image is not None for _, image in preview] == got
    assert server.nexon.pictures == 1  # 가린 친구의 그림은 받지도 않는다


NEAR = {
    "power": ({"u2": 401_000_000}, {"u2": 410_500_000}),
    "level": ({"u2": 288.01}, {"u2": 288.99}),
    "luck": ({"u2": (40, 31, 2)}, {"u2": (49, 999, 777)}),
}


@pytest.mark.parametrize("kind", NEAR)
async def test_the_share_does_not_tell_two_rough_values_apart(server, given, kind):
    """같은 어림수면 정확한 값이 무엇이든 넘기는 것과 글이 한 글자도 다르지 않다."""
    mine = {"power": 777_000_000, "level": 290.19, "luck": (11, 42, 16)}[kind]
    results = []
    for friend in NEAR[kind]:
        given.clear()
        _know(server, kind, u1=mine, **friend)
        share = await _share(server, kind)
        results.append((share, _words(given)))
    assert results[0] == results[1]


async def test_a_hidden_level_has_no_percent_and_no_bar(server, given):
    _know(server, "level", u1=288.19, u2=288.81)
    await _share(server, "level")
    (racers, gaps), _ = _call(given, "render_level")
    assert [(r.level, r.ratio) for r in racers] == [
        (288, pytest.approx(0.19)),
        (288, None),
    ]
    assert list(gaps) == []


# ── 켠 친구 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", HIDDEN)
async def test_a_friend_who_turned_it_on_is_only_the_character(server, given, kind):
    _know(server, kind, **HIDDEN[kind][0])
    share = await _share(server, kind, shown=[3, 99])
    shown = _all(given, share)
    assert "캐릭3" in share.alt and "캐릭3" in shown
    assert not any(name in shown for name in ("별명3", "별명2", "캐릭2"))
    assert share.friends == (3,) and share.hidden
    assert sorted(share.characters) == [(1, "o1"), (3, "o3")]  # 가린 친구는 없다


async def test_friends_lists_only_people_on_the_card(server, given):
    """카드에 서지 않은 친구가 끄거나 떠나도 그 링크는 닫히지 않는다."""
    _know(
        server, "power", **{f"u{i}": 900_000_000 - i * 10_000_000 for i in range(1, 6)}
    )
    share = await _share(server, "power", shown=[2, 5])
    assert share.friends == (2,)
    assert "캐릭5" not in _all(given, share)


# ── 차이 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", HIDDEN)
@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("everyone", [True, False])
async def test_gaps_are_there_only_when_everyone_is(
    server, given, kind, count, everyone
):
    values = dict(list(HIDDEN[kind][0].items())[:count])
    _know(server, kind, **values)
    others = [int(who[1:]) for who in values if who != "u1"]
    share = await _share(server, kind, shown=others if everyone else others[:-1])
    args, kwargs = _call(given, f"render_{'level' if kind == 'level' else 'podium'}")
    if kind == "level":
        found = bool(args[1])
    else:
        drawn = [stand.sub for stand in args[0]] if kind == "power" else []
        drawn += [kwargs["gap"], kwargs["gap_note"][1]]
        found = any(mark in text for text in drawn for mark in GAPS)
        assert everyone or not any(drawn)
    # 셋이 선 강화 운에는 채널의 카드에도 차이가 없다
    assert found is (everyone and not (kind == "luck" and count == 3))
    assert share.hidden is not everyone


async def test_my_week_stays(server, given):
    _know(server, "level", u1=288.19, u2=288.81)
    server.weekly = 287.79
    share = await _share(server, "level")
    _, kwargs = _call(given, "render_level")
    assert kwargs["week"] == ("별명1", "0.4레벨")
    assert "별명1 님은 7일 동안 0.4레벨 올랐어요" in share.alt


# ── 공동 순위 ───────────────────────────────────────────────────────────────

SAME = {
    "power": (410_500_000, 410_400_000, 100_000_000),
    "level": (288.19, 288.11, 260.5),
    "luck": ((21, 42, 16), (25, 50, 20), (80, 60, 1)),
}


@pytest.mark.parametrize("kind", SAME)
@pytest.mark.parametrize("more", [False, True])
@pytest.mark.parametrize("me", [1, 2])
async def test_a_tie_with_a_hidden_friend_is_not_told(server, given, kind, more, me):
    """동률이라고 적으면 보이는 값이 친구의 값이다. 바로 뒤에 선 친구와 똑같이 나온다."""
    same, near, far = SAME[kind]
    results = []
    for value in (same, near):
        given.clear()
        friend = {f"u{3 - me}": value}
        _know(
            server, kind, **{f"u{me}": same}, **friend, **({"u3": far} if more else {})
        )
        share = await _share(server, kind, me=me)
        assert "공동" not in _all(given, share)
        assert "1위예요" in share.title
        results.append((share, _words(given)))
    assert results[0] == results[1]


@pytest.mark.parametrize("kind", SAME)
async def test_a_tie_of_people_who_are_seen_is_told(server, given, kind):
    same, _, far = SAME[kind]
    _know(server, kind, u1=same, u2=same, u3=far)
    share = await _share(server, kind, shown=[2])
    assert "공동 1위예요" in share.title
    assert share.alt.count("공동 1위") == 2


@pytest.mark.parametrize("kind", SAME)
async def test_a_hidden_friend_never_stands_between_two_equal_people(
    server, given, kind
):
    """같은 값인 두 사람 사이나, 번호가 이어진 두 사람 뒤에 서면 그 값이 친구의 값이다."""
    same, near, _ = SAME[kind]
    results = []
    for value in (same, near):  # 이름 순서로는 2번이 1번과 3번 사이다
        given.clear()
        _know(server, kind, u1=same, u2=value, u3=same)
        share = await _share(server, kind, shown=[3])
        results.append((share, _words(given)))
    assert results[0] == results[1]


async def test_a_tie_with_a_hidden_friend_off_the_card_is_not_told(server, given):
    powers = {f"u{i}": 900_000_000 - i * 10_000_000 for i in range(1, 7)}
    _know(server, "power", **powers | {"u6": powers["u5"]})
    share = await _share(server, "power", me=5)
    assert "공동" not in _all(given, share) and "5위예요" in share.title


async def test_the_same_percent_as_a_hidden_friend_gets_no_more_digits(
    server, monkeypatch
):
    from .card_helpers import texts as drawn_texts

    written = drawn_texts(monkeypatch)
    _know(server, "level", u1=288.1923, u2=288.1987)
    await _share(server, "level")
    shown = [value.strip() for value, *_ in written if "%" in value]
    assert shown == ["19%"]
    written.clear()
    await _share(server, "level", shown=[2])
    shown = [value.strip() for value, *_ in written if "%" in value]
    assert shown == ["19.23%", "19.87%"]


# ── 나오는 사람 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["power", "level", "luck"])
@pytest.mark.parametrize(
    ("me", "count"), [(1, 2), (2, 2), (1, 3), (3, 3), (1, 10), (3, 10), (6, 10)]
)
async def test_it_is_drawn_for_everyone(server, given, kind, me, count):
    values = {
        f"u{i}": {
            "power": 900_000_000 - i * 31_000_000,
            "level": 290 - i * 0.37,
            "luck": (i * 9, 40, 15),
        }[kind]
        for i in range(1, count + 1)
    }
    _know(server, kind, **values)
    share = await _share(server, kind, me=me)
    assert share.title == f"별명{me} 님은 {_LABELS[kind]} {me}위예요"
    assert share.description == f"메이트 · {count}명 비교"
    assert len(re.findall(r"\d위 ", share.alt)) == min(count, 3) + (
        me == 6 and kind != "level"
    )
    for data_, size in ((share.card, 1560), (share.preview, 800)):
        image = Image.open(io.BytesIO(data_))
        assert image.format == "PNG" and not getattr(image, "is_animated", False)
        assert image.width == size and len(data_) <= 300_000
    assert Image.open(io.BytesIO(share.preview)).size == (800, 400)
    [preview], _ = _call(given, "render_preview")
    if kind == "level":
        assert me in [rank for rank, _ in preview] and len(preview) == min(count, 3)
    else:
        _, kwargs = _call(given, "render_podium")
        assert [c.rank for c in kwargs["cells"]] == ([6] if me == 6 else [])
        left = [2, 1, 3][:count]
        assert [rank for rank, _ in preview] == left + ([6] if me == 6 else [])


_LABELS = {"power": "전투력", "level": "레벨", "luck": "강화 운"}


@pytest.mark.parametrize("kind", ["power", "level", "luck"])
async def test_someone_without_a_value_is_not_mentioned(server, given, kind):
    _know(server, kind, **HIDDEN[kind][0], u4=None)
    share = await _share(server, kind, shown=[4])
    shown = _all(given, share)
    assert "별명4" not in shown and "캐릭4" not in shown
    reason = texts.MISSING_NEW_CHARACTER.format(who="")
    assert reason.strip() not in shown and "빠졌" not in shown
    assert share.description == "메이트 · 3명 비교" and share.friends == ()


async def test_nobody_to_compare_with_is_no_share(server, given):
    _know(server, "power", u1=410_500_000, u2=None)
    assert await _share(server, "power") is None


async def test_challengers_is_written(server):
    server.join(1, 500_000_000, world=Realm.CHALLENGERS)
    server.join(2, 400_000_000, world=Realm.CHALLENGERS)
    ctx = await _context(server, "power")
    ctx = Context(ctx.deps, ctx.interaction, ctx.people, Realm.CHALLENGERS)
    loaded = await data.load(ctx, "power", SPEC_PER)
    share = await picture.of_compare(ctx, loaded, ())
    assert share.alt.startswith("챌린저스 전투력 비교")


async def test_a_nickname_is_plain_text(server):
    """글은 웹과 메신저로 간다. 디스코드의 역슬래시를 붙이지 않고, 글 방향을 바꾸는 문자는 뺀다."""
    _know(server, "power", u1=410_500_000, u2=324_000_000)
    server.members[1] = "*지\u202e우*\n<b>"
    share = await _share(server, "power")
    assert share.title == "*지우* <b> 님은 전투력 1위예요"
    assert "*지우* <b>(캐릭1)" in share.alt


# ── 어림수 ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0, "1천만 아래"),
        (9_990_000, "1천만 아래"),
        (10_000_000, "1천만대"),
        (90_000_000, "9천만대"),
        (99_990_000, "9천만대"),
        (99_999_999, "9천만대"),
        (100_000_000, "1억대"),
        (482_103_456, "4억대"),
        (123_456_780_000, "1234억대"),
    ],
)
def test_rough_power(value, text):
    assert picture.rough_power(value) == text


@pytest.mark.parametrize(
    ("top", "text"),
    [
        (0, "상위 10% 안"),
        (1, "상위 10% 안"),
        (10, "상위 10% 안"),
        (11, "상위 10%대"),
        (19, "상위 10%대"),
        (20, "상위 20%대"),
        (21, "상위 20%대"),
        (99, "상위 90%대"),
        (100, "상위 90%대"),
    ],
)
def test_rough_luck(top, text):
    assert picture.rough_luck(100 - top) == text


# ── 자랑 ────────────────────────────────────────────────────────────────────


async def test_brag_is_mine_alone(server, given):
    server.fill(3)
    hat = {
        "item_name": "앱솔랩스 헬름",
        "item_equipment_slot": "모자",
        "item_icon": f"https://{IMAGE_HOST}/static/hat",
        "starforce": "22",
        "potential_option_grade": "레전드리",
    }
    worn = choose_worn(
        {
            "character_class": "히어로",
            "preset_no": 1,
            "item_equipment": [hat],
            "item_equipment_preset_1": [hat],
        },
        None,
    )
    ctx = await _context(server, "power")
    me = next(p for p in ctx.players if p.discord_user_id == 1)
    share = await picture.of_brag(ctx, me, "hat", worn)
    assert share.title == "별명1 님이 모자를 자랑해요"
    assert share.description == "메이트 · 아이템 자랑"
    for word in ("별명1", "캐릭1", "모자", "앱솔랩스 헬름", "22성", "잠재 레전드리"):
        assert word in share.alt
    assert share.friends == () and not share.hidden
    assert share.characters == ((1, "o1"),)
    for data_, size in ((share.card, (1560, 640)), (share.preview, (800, 400))):
        image = Image.open(io.BytesIO(data_))
        assert (image.format, image.size) == ("PNG", size)
    [image, gear], _ = _call(given, "render_brag_preview")
    assert image == PICTURE and gear.name == "앱솔랩스 헬름"


def test_the_preview_is_still_drawn_without_pictures():
    people = [(2, None), (1, b"broken"), (3, None), (117, PICTURE)]
    assert opened(picture.render_preview(people)).size == (800, 400)


async def test_old_values_say_so(server, given):
    _know(server, "power", u1=410_500_000, u2=324_000_000)
    ctx = await _context(server, "power")
    at = datetime.now(KST) - timedelta(hours=2)
    loaded = data.Loaded(
        {p: data.Power(4 - i, None, None) for i, p in enumerate(ctx.players)},
        [],
        at,
        outage="점검",
    )
    await picture.of_compare(ctx, loaded, ())
    _, kwargs = _call(given, "render_podium")
    assert kwargs["stale"] is True
