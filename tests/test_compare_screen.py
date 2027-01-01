"""`/비교` 화면과 버튼 (#112, ADR-0034). 넥슨은 가짜 서버, 디스코드는 가짜 클릭이다."""

from __future__ import annotations

import asyncio

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.canvas import ACCENT, BRONZE, GOLD, NAME, SILVER
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import commands, data
from maple_mate.compare.fields import level, luck, power
from maple_mate.registration.realm import Realm

from .card_helpers import texts as drawn_texts
from .card_helpers import tinted
from .compare_helpers import Click, custom_ids, files, labels

CHAL = Realm.CHALLENGERS


async def _run(server, user_id: int, **kwargs) -> Click:
    click = Click(server, user_id, **kwargs)
    await commands.handle_compare(server.deps, click)
    return click


async def _press(server, user_id: int, custom_id: str, **kwargs) -> Click:
    click = Click(server, user_id, custom_id, **kwargs)
    await commands.handle_component(click)
    return click


def _written(monkeypatch) -> list[str]:
    """카드에 그린 글(프레임이 여럿이라 겹친다)."""
    seen = drawn_texts(monkeypatch)

    class Words:
        def __contains__(self, word):
            return any(value == word for value, *_ in seen)

        def all(self):
            return {value for value, *_ in seen}

        def color(self, word):
            return {color for value, *_, color in seen if value == word}

    return Words()


# ── 명령 ────────────────────────────────────────────────────────────────────


def test_command_has_no_options_and_is_for_servers_only():
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    command = bot.tree.get_command("비교")
    assert command.parameters == []
    assert command.allowed_installs.guild and not command.allowed_installs.user
    contexts = command.allowed_contexts
    assert contexts.guild and not contexts.dm_channel and not contexts.private_channel


async def test_bot_routes_compare_buttons(server):
    server.fill(3)
    bot = MapleMateBot(deps=server.deps, dev_guild_id=None)
    click = Click(server, 1, "mm:compare:level:main", opened_by=1)
    await bot.on_interaction(click)
    assert click.steps == ["defer", "edit"]


@pytest.mark.parametrize("count", range(3, 10))
async def test_command_posts_the_podium_with_me(server, monkeypatch, count):
    server.fill(count)
    words = _written(monkeypatch)
    click = await _run(server, count)
    # 불러오는 중은 나만 보고, 결과는 채널에 새로 올라온다.
    assert click.steps == ["send", "followup", "delete"]
    assert click.log[0][1]["ephemeral"] is True
    assert texts.COMPARE_LOADING in click.log[0][1]["embed"].description
    assert not click.log[1][1].get("ephemeral")
    [file] = files(click.result)
    assert file.filename == "compare.webp"
    assert {f"별명{i}" for i in range(1, count + 1)} <= words.all()


async def test_the_card_does_not_depend_on_who_asks(server, monkeypatch):
    """9명까지는 모두가 나오고, 부른 사람을 따로 표시하지 않는다(#277)."""
    server.fill(7)
    drawn = drawn_texts(monkeypatch)
    seen = []
    for me in (1, 4, 7):
        drawn.clear()
        await _run(server, me)
        seen.append([*drawn])
    assert seen[0] == seen[1] == seen[2]
    assert not {"나", " (나)"} & {value for value, *_ in seen[0]}


def _gaps(words) -> set[str]:
    return {word for word in words.all() if word.startswith("−")}


async def test_the_gap_is_what_is_left_after_the_first(server, monkeypatch):
    server.fill(4)
    server.nexon.power |= {"o1": 482_100_000, "o2": 410_500_000, "o3": 324_000_000}
    words = _written(monkeypatch)
    await _run(server, 1)
    assert _gaps(words) == {"−7160만", "−1.6억"}


async def test_shared_first_has_no_gap(server, monkeypatch):
    server.fill(3)
    server.nexon.power["o2"] = server.nexon.power["o1"]
    words = _written(monkeypatch)
    await _run(server, 1)
    assert _gaps(words) == {"−2억"}


@pytest.mark.parametrize(("second", "gap"), [(1, "+1억"), (2, "동률")])
async def test_the_gap_of_two_is_between_them(server, monkeypatch, second, gap):
    server.join(1, 200_000_000)
    server.join(2, second * 100_000_000)
    words = _written(monkeypatch)
    await _run(server, 1)
    assert gap in words and _gaps(words) == set()


async def test_the_first_three_are_gold_silver_and_bronze(server, monkeypatch):
    server.fill(6)
    words = _written(monkeypatch)
    await _run(server, 5)
    for number, metal in (("1", GOLD), ("2", SILVER), ("3", BRONZE)):
        assert all(tinted(color, (*metal, NAME)) for color in words.color(number))
    assert words.color("별명1") == words.color("별명5") == {NAME}
    assert not any(tinted(c, ACCENT) for w in words.all() for c in words.color(w))


async def test_result_tells_the_time_and_the_source(server):
    server.fill(3)
    click = await _run(server, 1)
    footer = click.result["embed"].footer.text
    assert footer.endswith("기준 · NEXON Open API")
    assert not click.result["embed"].description


async def test_first_response_waits_for_nothing(server, monkeypatch):
    """첫 응답은 DB 와 넥슨보다 먼저 나간다(예산 1초)."""
    server.fill(3)
    gate = asyncio.Event()

    async def slow(*args):
        await gate.wait()
        return {realm: server.targets[realm] for realm in Realm}

    monkeypatch.setattr("maple_mate.compare.people.participants", slow)
    click = Click(server, 1)
    task = asyncio.create_task(commands.handle_compare(server.deps, click))
    await asyncio.sleep(0)
    assert click.steps == ["send"] and server.nexon.total == 0
    gate.set()
    await task
    assert click.steps == ["send", "followup", "delete"]


async def test_two_people_and_one_person(server, monkeypatch):
    server.fill(2)
    words = _written(monkeypatch)
    click = await _run(server, 2)
    assert "별명2" in words
    assert labels(click.result, 0) == ["전투력", "레벨", "강화 운", "아이템"]
    server.targets[Realm.MAIN].pop()
    alone = await _run(server, 1)
    assert files(alone.result)[0].filename == "compare.webp"
    assert labels(alone.result) == [texts.INVITE_BUTTON]


# ── 볼 수 있는 사람 ─────────────────────────────────────────────────────────


async def test_people_outside_the_comparison_see_only_a_notice(server):
    server.fill(3)
    server.has_key.add(50)
    for user_id, text in ((99, texts.COMPARE_NO_KEY), (50, texts.COMPARE_NOT_JOINED)):
        click = await _run(server, user_id)
        assert click.steps == ["send", "edit"]
        assert click.result["embed"].description == text
        assert files(click.result) == []
    assert server.nexon.total == 0


async def test_people_who_left_the_server_are_not_shown(server, monkeypatch):
    server.fill(5)
    del server.members[1]
    words = _written(monkeypatch)
    click = await _run(server, 5)
    assert "별명1" not in words and "별명2" in words
    assert not click.result["embed"].description  # 빠졌다는 글에도 없다
    assert server.nexon.calls["o1"] == 0


async def test_member_list_is_completed_first(server):
    server.fill(3)
    calls = []

    async def chunk():
        calls.append("chunk")

    server.guild.chunked, server.guild.chunk = False, chunk
    await _run(server, 1)
    assert calls == ["chunk"]


# ── 분야와 월드 버튼 ────────────────────────────────────────────────────────


async def test_field_buttons(server):
    server.fill(3)
    click = await _run(server, 1)
    assert custom_ids(click.result) == {
        "전투력": "mm:compare:power:main",
        "레벨": "mm:compare:level:main",
        "강화 운": "mm:compare:luck:-",
        "아이템": "mm:item:top:power:main:2.1.3:weapon",
    }
    primary = [
        b.label
        for b in click.result["view"].children
        if b.style is discord.ButtonStyle.primary
    ]
    assert primary == ["전투력"]


async def test_my_settings_are_not_on_the_comparison(server):
    server.fill(12)
    click = await _run(server, 1)
    assert not [i for i in custom_ids(click.result).values() if "mm:me" in i]


async def test_a_field_that_is_not_ready_opens_power(server, monkeypatch):
    monkeypatch.setattr(luck, "READY", False)
    server.fill(3)
    words = _written(monkeypatch)
    click = await _press(server, 1, "mm:compare:luck:-", opened_by=1)
    assert click.steps == ["defer", "edit"] and "전투력" in words
    assert labels(click.result) == ["전투력", "레벨", "아이템"]


async def test_my_button_changes_that_message(server, monkeypatch):
    server.fill(5)
    words = _written(monkeypatch)
    # 메모리에 아무것도 없어도(재시작) 메시지에 적힌 값만으로 그린다.
    click = await _press(server, 3, "mm:compare:level:main", opened_by=3)
    assert click.steps == ["defer", "edit"]
    assert [f.filename for f in files(click.result)] == ["compare.webp"]
    assert {"별명2", "별명3", "별명4"} <= words.all()
    assert not {"별명1", "별명5"} & words.all()
    assert {"288", "  95%"} <= words.all()


@pytest.mark.parametrize("opened_by", [1, None])
async def test_a_button_on_another_message_answers_me_only(
    server, monkeypatch, opened_by
):
    server.fill(6)
    words = _written(monkeypatch)
    click = await _press(server, 5, "mm:compare:power:main", opened_by=opened_by)
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    # 연 사람이 아니라 누른 사람 기준이다.
    assert {"별명4", "별명5", "별명6"} <= words.all()


async def test_my_private_message_changes_in_place(server):
    server.fill(3)
    click = await _press(server, 2, "mm:compare:level:main", ephemeral=True)
    assert click.steps == ["defer", "edit"]


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:compare:power",
        "mm:compare:power:main:3",
        "mm:compare:union:main",
        "mm:rank:power:main:1",
        "mm:pair:power:main",
        "mm:item:compare:power:main:1.2:sword",
        "mm:invite:1",
    ],
)
async def test_a_button_that_is_gone_opens_the_default_for_me(server, custom_id):
    server.fill(3)
    click = await _press(server, 2, custom_id, opened_by=2)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"
    other = await _press(server, 2, custom_id, opened_by=1)
    assert other.steps == ["send", "edit"]


async def test_unrelated_buttons_are_left_alone(server):
    for custom_id in ("mm:news:join", "mm:panel:exp", "x"):
        assert (await _press(server, 1, custom_id)).steps == []


async def test_an_id_in_the_button_does_not_change_who_is_asking(server, monkeypatch):
    server.fill(6)
    words = _written(monkeypatch)
    click = await _press(server, 6, "mm:compare:power:main:1", opened_by=1)
    assert click.steps == ["send", "edit"]
    assert {"별명5", "별명6"} <= words.all()
    outsider = await _press(server, 99, "mm:compare:power:main", opened_by=1)
    assert outsider.result["embed"].description == texts.COMPARE_NO_KEY


async def test_world_button(server, monkeypatch):
    server.fill(3)
    server.join(1, 5_000, 281.0, CHAL)
    server.join(2, 9_000, 282.0, CHAL)
    click = await _run(server, 1)
    assert custom_ids(click.result)["챌린저스"] == "mm:compare:power:chal"
    assert labels(click.result, 1) == ["챌린저스"]
    server.members[99] = "참여하지 않은 친구"
    more = await _press(server, 1, "mm:compare:power:main", opened_by=1)
    assert labels(more.result, 1) == ["챌린저스", "친구 초대하기"]
    del server.members[99]
    words = _written(monkeypatch)
    click = await _press(server, 3, "mm:compare:power:chal", opened_by=3)
    assert custom_ids(click.result) == {
        "전투력": "mm:compare:power:chal",
        "레벨": "mm:compare:level:chal",
        "강화 운": "mm:compare:luck:-",
        "아이템": "mm:item:top:power:chal:1.2:weapon",
        "본서버": "mm:compare:power:main",
    }
    # 내 캐릭터가 없는 쪽은 나 없이 순위만 나오고, 챌린저스 표시가 붙는다.
    assert "챌린저스" in words and "별명3" not in words and "별명1" in words


async def test_opens_the_world_i_play_in(server, monkeypatch):
    server.fill(3)
    server.join(9, 5_000, 281.0, CHAL)
    words = _written(monkeypatch)
    await _run(server, 9)
    assert "별명9" in words and "별명1" not in words


async def test_a_world_that_became_empty_falls_back(server):
    server.fill(3)
    click = await _press(server, 1, "mm:compare:power:chal", opened_by=1)
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"


# ── 레벨 ────────────────────────────────────────────────────────────────────


async def test_level_card_words(server, monkeypatch):
    server.fill(5)
    words = _written(monkeypatch)
    await _press(server, 2, "mm:compare:level:main", opened_by=2)
    assert words.color("별명1") == words.color("별명3") == {NAME}
    assert {"캐릭1", "캐릭2"} <= words.all()


@pytest.mark.parametrize(
    ("me", "line", "poses", "hot"),
    [
        (1, "321", "불꽃 불꽃 나", [False, False]),  # 쫓을 사람이 없어 주황도 없다
        (3, "432", "불꽃 나 윙크", [False, True]),
        (5, "543", "나 윙크 윙크", [True, False]),
    ],
)
async def test_three_stand_on_the_level_card_wherever_i_am(
    server, monkeypatch, me, line, poses, hot
):
    server.fill(5)
    server.weekly = 280.0
    seen, posed = [], {}
    moods = {"E07": "불꽃", "E02": "나", "E01": "윙크"}

    async def pose(nexon, url, action, emotion):
        posed[url.split("/")[-1][1]] = moods[emotion]

    def render(racers, gaps, *, week, **marks):
        seen.append((racers, gaps, week))
        return b"PNG"

    monkeypatch.setattr(level, "pose_image", pose)
    monkeypatch.setattr(level, "render_level", render)
    await _press(server, me, "mm:compare:level:main", opened_by=me)
    [(racers, gaps, week)] = seen
    assert [r.owner for r in racers] == [f"별명{uid}" for uid in line]
    assert [posed[uid] for uid in line] == poses.split()
    assert [on for _, on in gaps] == hot
    assert week[0] == f"별명{me}"


async def test_level_tie_is_said_plainly(server, monkeypatch):
    server.join(1, 1, 280.5)
    server.join(2, 1, 280.5)
    words = _written(monkeypatch)
    await _press(server, 1, "mm:compare:level:main", opened_by=1)
    assert {"동률", "280", "50%"} <= {w.strip() for w in words.all()}


async def test_level_card_tells_my_week(server, monkeypatch):
    server.fill(3)
    server.weekly = server.nexon.level["o1"] - 0.4
    words = _written(monkeypatch)
    await _press(server, 1, "mm:compare:level:main", opened_by=1)
    assert "별명1 님은 7일 동안 0.4레벨 올랐어요" in words


async def test_my_week_calls_me_by_a_name_that_can_be_drawn(server, monkeypatch):
    server.fill(3)
    server.members[1] = "🔥🔥"
    server.weekly = server.nexon.level["o1"] - 0.4
    words = _written(monkeypatch)
    await _press(server, 1, "mm:compare:level:main", opened_by=1)
    assert "캐릭1 님은 7일 동안 0.4레벨 올랐어요" in words


@pytest.mark.parametrize("weekly", [None, 289.65])
async def test_no_week_line_without_a_gain(server, monkeypatch, weekly):
    server.fill(3)
    server.weekly = weekly
    words = _written(monkeypatch)
    await _press(server, 1, "mm:compare:level:main", opened_by=1)
    assert not any("7일" in word for word in words.all())


async def test_level_without_me_shows_the_top_three(server, monkeypatch):
    server.join(9, 1, 285.0)
    for uid in range(1, 6):
        server.join(uid, uid, 280.0 + uid, CHAL)
    server.weekly = 270.0
    words = _written(monkeypatch)
    await _press(server, 9, "mm:compare:level:chal", opened_by=9)
    assert {"별명5", "별명4", "별명3"} <= words.all()
    assert not {"별명2", "별명1"} & words.all()
    assert not any("7일" in word for word in words.all())


# ── 부분 누락과 실패 ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("code", "line"),
    [
        ("OPENAPI00009", "별명2 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요"),
        ("OPENAPI00001", "별명2 님 기록은 지금 불러올 수 없어요"),
    ],
)
@pytest.mark.parametrize("field", ["power", "level"])
async def test_a_missing_friend_is_left_out_with_a_reason(
    server, monkeypatch, code, line, field
):
    server.fill(4)
    server.nexon.fail["o2"] = code
    words = _written(monkeypatch)
    click = await _press(server, 3, f"mm:compare:{field}:main", opened_by=3)
    assert click.steps == ["defer", "edit"]
    assert click.result["embed"].description == line
    assert "별명2" not in words


async def test_reasons_take_two_lines_at_most(server):
    server.fill(8)
    for uid in (2, 3, 4):
        server.nexon.fail[f"o{uid}"] = "OPENAPI00009"
    for uid in (5, 6):
        server.nexon.fail[f"o{uid}"] = "OPENAPI00001"
    click = await _run(server, 1)
    assert click.result["embed"].description.split("\n") == [
        "별명2 님 외 2명은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요",
        "별명5 님 외 1명 기록은 지금 불러올 수 없어요",
    ]


async def test_only_one_person_left_gets_the_solo_card(server, monkeypatch):
    server.fill(3)
    server.nexon.fail |= {"o2": "OPENAPI00001", "o3": "OPENAPI00001"}
    for field in ("power", "level"):
        words = _written(monkeypatch)
        click = await _press(server, 1, f"mm:compare:{field}:main", opened_by=1)
        assert files(click.result)[0].filename == "compare.webp"
        assert "별명1" in words
        assert labels(click.result, 0) == ["전투력", "레벨", "강화 운", "아이템"]
    assert {"Lv.289", "65%"} <= words.all()  # 레벨은 값과 막대로 나뉜다


async def test_nothing_is_posted_when_everyone_fails(server):
    server.fill(3)
    server.nexon.fail |= dict.fromkeys(("o1", "o2", "o3"), "OPENAPI00001")
    click = await _run(server, 1)
    assert click.steps == ["send", "edit"]
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    # 다시 누를 수 있고, 되면 그 자리에서 카드로 바뀐다.
    [(label, custom_id)] = custom_ids(click.result).items()
    assert label == texts.RETRY
    server.nexon.fail.clear()
    data._failed.clear()
    again = await _press(server, 1, custom_id, ephemeral=True, at=60)
    assert again.steps == ["defer", "edit"] and files(again.result)


async def test_failure_leaves_the_public_card_alone(server, monkeypatch):
    server.fill(3)

    async def broken(ctx):
        raise RuntimeError("내부 오류")

    monkeypatch.setattr(level, "build", broken)
    click = await _press(server, 1, "mm:compare:level:main", opened_by=1)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert click.result["embed"].description == texts.BROKEN
    assert custom_ids(click.result) == {texts.RETRY: "mm:retry:compare:level:main"}


async def test_loading_does_not_stay_when_posting_fails(server):
    server.fill(3)
    click = Click(server, 1)

    async def refuse(**kwargs):
        response = type("R", (), {"status": 403, "reason": "Forbidden"})()
        raise discord.Forbidden(response, "no")

    click.followup.send = refuse
    await commands.handle_compare(server.deps, click)
    assert click.steps == ["send", "edit"]
    assert click.result["embed"].description == texts.BROKEN


async def test_slow_pictures_become_silhouettes(server, monkeypatch):
    server.fill(3)
    monkeypatch.setattr(data, "PICTURE_LIMIT", 0.05)
    server.nexon.picture_latency = 1.0
    click = await _run(server, 1)
    assert files(click.result)[0].filename == "compare.webp"


# ── 간격과 겹침 ─────────────────────────────────────────────────────────────


async def test_the_wait_counts_only_when_nexon_is_called(server):
    server.fill(3)
    await _press(server, 1, "mm:compare:level:main", opened_by=1, at=0)
    # 받아 둔 값으로 그리는 동안은 얼마든지 누른다.
    for at in (1, 2):
        click = await _press(server, 1, "mm:compare:level:main", opened_by=1, at=at)
        assert click.steps == ["defer", "edit"]
    server.join(8, 1, 281.0)
    click = await _press(server, 1, "mm:compare:level:main", opened_by=1, at=3)
    assert click.steps == ["defer", "followup"]
    assert "잠시 뒤에 다시 눌러 주세요" in click.result["embed"].description
    assert custom_ids(click.result) == {texts.RETRY: "mm:retry:compare:level:main"}
    # 분야와 사람마다 따로 센다.
    click = await _press(server, 1, "mm:compare:power:main", opened_by=1, at=3)
    assert click.steps == ["defer", "edit"]
    click = await _press(server, 1, "mm:compare:level:main", opened_by=1, at=14)
    assert click.steps == ["defer", "edit"]


async def test_a_friend_who_keeps_failing_does_not_block_the_card(server):
    server.fill(3)
    server.nexon.fail["o2"] = "OPENAPI00001"
    for at in (0, 1, 2):
        click = await _press(server, 1, "mm:compare:level:main", opened_by=1, at=at)
        assert click.steps == ["defer", "edit"]
    assert server.nexon.calls["o2"] == 1


async def test_clicks_do_not_overlap(server):
    server.fill(3)
    server.nexon.latency = 0.02
    first = Click(server, 1, "mm:compare:power:main", opened_by=1)
    second = Click(server, 1, "mm:compare:level:main", opened_by=1)
    other = Click(server, 1, "mm:compare:level:main", opened_by=1, message_id=78)
    await asyncio.gather(*map(commands.handle_component, (first, second, other)))
    assert first.steps == ["defer", "edit"]
    assert second.steps == ["defer"]  # 받기만 하고 버린다
    assert other.steps == ["defer", "edit"]
    again = await _press(server, 1, "mm:compare:level:main", opened_by=1)
    assert again.steps == ["defer", "edit"]


async def test_a_server_without_the_bot_is_left_alone(server):
    """유저 설치로 부른 서버도 `interaction.guild` 가 있다."""
    server.fill(3)
    click = Click(server, 1, "mm:compare:power:main", opened_by=1)
    click.is_user_integration = lambda: True
    click.is_guild_integration = lambda: False
    await commands.handle_component(click)
    assert click.steps == [] and server.nexon.total == 0


# ── 뒤 이슈가 쓰는 값 ───────────────────────────────────────────────────────


async def test_screen_knows_who_is_on_the_card(server, monkeypatch):
    """`아이템`이 비교할 사람 — 시상대 세 명과 나. 아래 줄의 위아래 친구는 넣지 않는다."""
    server.fill(8)
    screens = []

    def buttons(ctx, screen, original=commands.respond.buttons):
        screens.append(screen)
        return original(ctx, screen)

    monkeypatch.setattr(commands.respond, "buttons", buttons)
    await _run(server, 6)
    await _run(server, 2)
    await _press(server, 6, "mm:compare:level:main", opened_by=6)
    casts = [sorted(p.discord_user_id for p in s.cast) for s in screens]
    assert casts == [[1, 2, 3, 6], [1, 2, 3], [5, 6, 7]]


def test_fields_are_in_order():
    from maple_mate.compare.fields import FIELDS

    assert list(FIELDS.values()) == [power, level, luck]
    assert [f.LABEL for f in FIELDS.values()] == ["전투력", "레벨", "강화 운"]


async def test_the_opener_who_lost_the_channel_is_answered_alone(server):
    """글을 쓸 수 없게 되면 자기가 연 공개 카드도 바꾸지 못한다. 본인만 보던 것은 그대로 바뀐다."""
    server.fill(3)
    level = "mm:compare:level:main"
    lost = await _press(server, 1, level, opened_by=1, writes=False)
    assert lost.steps == ["send", "edit"] and lost.log[0][1]["ephemeral"] is True
    mine = await _press(server, 1, level, ephemeral=True, writes=False)
    assert mine.steps == ["defer", "edit"]
