"""메이플 업적 목록, 판정, 이름 대조 스크립트 (#308)."""

from __future__ import annotations

import json
import re
from collections import Counter

import httpx
import pytest

from maple_mate.news.game_achievements import (
    ACHIEVEMENTS,
    FLOOD,
    Saved,
    aims,
    check,
    compare,
    load,
    names,
)
from maple_mate.nexon.client import NexonClient
from scripts import check_game_achievements as script

_SEREN_FIRST = "빛으로 강타해요!"
_SEREN_SOLO = "대적자! 대적자! 대적자!"
_NONE = {item.id: False for item in ACHIEVEMENTS}


def _id(name: str) -> str:
    [item] = [item for item in ACHIEVEMENTS if item.name == name]
    return item.id


def _response(*accounts: list[str]) -> dict:
    return {
        "account_list": [
            {
                "account_id": f"secret-account-{i}",
                "achievement_achieve": [
                    {"achievement_name": name, "achievement_description": "설명"}
                    for name in listed
                ],
            }
            for i, listed in enumerate(accounts)
        ]
    }


# ── 목록 ────────────────────────────────────────────────────────────────────


def test_list_has_unique_ids_and_groups():
    assert len(ACHIEVEMENTS) == 105
    assert len({item.id for item in ACHIEVEMENTS}) == 105
    groups = [item.group for item in ACHIEVEMENTS]
    changes = [a for a, b in zip(groups, [None, *groups]) if a != b]
    assert len(changes) == len(set(changes))  # 같은 묶음이 두 번 나오지 않는다


def test_only_legendary_goes_out_at_once():
    assert {item.grade for item in ACHIEVEMENTS if item.instant} == {"레전드리"}
    assert sum(item.instant for item in ACHIEVEMENTS) == 62
    by_deed = {(item.what, item.how): item.instant for item in ACHIEVEMENTS}
    assert by_deed["하드 세렌", "첫 격파"]
    assert not by_deed["하드 윌", "1인 격파"]
    assert not by_deed["하드 진 힐라", "1인 격파"]


def test_id_is_the_name_without_spaces_and_punctuation():
    assert _id("이 싸움은... 내가 이겼다!!") == "이싸움은내가이겼다"
    assert _id("[데스티니 무기] 결전, 사도 림보") == "데스티니무기결전사도림보"


def test_boss_sentences_follow_what_and_how():
    """첫 격파는 파티에 얹혀 갔을 수도 있어 성공했다고 쓰지 않는다."""
    for item in ACHIEVEMENTS:
        if item.how == "1인 격파":
            assert item.said == f"{item.what} 1인 격파에 성공했어요"
        elif item.how == "첫 격파":
            closed = (ord(item.what[-1]) - ord("가")) % 28 > 0
            josa = "을" if closed else "를"
            assert item.said == f"{item.what}{josa} 처음 잡았어요"
        else:
            assert item.said.endswith("요")


_STEP = 'name = "가!", what = "나", how = "첫 격파", said = "다"'


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param(f'{{ {_STEP}, grade = "전설" }}', id="모르는 등급"),
        pytest.param(f"{{ {_STEP} }}", id="등급 없음"),
        pytest.param(f'{{ {_STEP}, grade = "레어", rank = 1 }}', id="모르는 칸"),
        pytest.param(f'{{ {_STEP}, grade = "레어", tier = "6" }}', id="수가 아닌 단계"),
        pytest.param(
            f'{{ {_STEP}, grade = "레어" }}, '
            f'{{ {_STEP.replace("가!", "가?")}, grade = "에픽" }}',
            id="겹치는 id",
        ),
        pytest.param(
            f'{{ {_STEP.replace("가!", "...")}, grade = "레어" }}', id="빈 id"
        ),
    ],
)
def test_wrong_file_is_rejected(tmp_path, steps):
    path = tmp_path / "list.toml"
    path.write_text(f'[[group]]\nname = "묶음"\nsteps = [{steps}]\n', encoding="utf-8")
    with pytest.raises(ValueError):
        load(path)


# ── 응답 읽기 ───────────────────────────────────────────────────────────────


def test_names_of_every_account_are_merged():
    assert names(_response(["꿈 깨", "숙적"], ["숙적", "Encore"])) == {
        "꿈 깨",
        "숙적",
        "Encore",
    }


@pytest.mark.parametrize(
    "data",
    [
        {},
        None,
        [],
        {"account_list": None},
        {"account_list": []},
        {"account_list": {"account_id": "a"}},
        {"account_list": [None, "a", {}, {"achievement_achieve": None}]},
        {"account_list": [{"achievement_achieve": [None, 3, {}]}]},
        {"account_list": [{"achievement_achieve": [{"achievement_name": None}]}]},
    ],
)
def test_broken_response_has_no_names(data):
    assert names(data) == set()


def test_broken_entries_do_not_hide_the_rest():
    data = _response(["꿈 깨"])
    data["account_list"][0]["achievement_achieve"][:0] = [None, {}]
    data["account_list"].insert(0, None)
    assert names(data) == {"꿈 깨"}


# ── 판정 ────────────────────────────────────────────────────────────────────


def test_first_check_only_records():
    new, states = check({}, {_SEREN_SOLO})
    assert new == []
    assert states == _NONE | {_id(_SEREN_SOLO): True}


def test_new_achievement_is_news_once():
    new, states = check(_NONE, {_SEREN_SOLO})
    assert [item.name for item in new] == [_SEREN_SOLO]
    assert states[_id(_SEREN_SOLO)] is True
    assert check(states, {_SEREN_SOLO}) == ([], states)


def test_achievement_added_to_the_list_later_only_records():
    before = {key: value for key, value in _NONE.items() if key != _id("꿈 깨")}
    new, states = check(before, {"꿈 깨"})
    assert new == []
    assert states[_id("꿈 깨")] is True


def test_achievement_that_vanished_and_came_back_is_not_news():
    done = _NONE | {_id("꿈 깨"): True}
    new, states = check(done, set())
    assert (new, states) == ([], done)
    assert check(states, {"꿈 깨"}) == ([], done)


def test_one_group_gives_only_the_last_step():
    new, states = check(_NONE, {_SEREN_SOLO, _SEREN_FIRST, "숙적"})
    assert [item.name for item in new] == ["숙적", _SEREN_SOLO]  # 목록 순서
    assert states[_id(_SEREN_FIRST)] is True  # 올리지 않은 것도 이룬 것으로 적는다
    assert check(states, {_SEREN_SOLO, _SEREN_FIRST, "숙적"})[0] == []


def test_names_match_without_spaces_and_punctuation():
    new, _ = check(_NONE, {"대적자!대적자! 대적자"})
    assert [item.name for item in new] == [_SEREN_SOLO]


def test_unlisted_achievement_is_ignored():
    assert check(_NONE, {"첫 걸음"}) == ([], _NONE)


def test_states_keep_only_what_is_listed():
    assert check(_NONE | {"목록에서뺀업적": True}, set())[1] == _NONE


# ── 저장한 기준과 견주기 (#309) ─────────────────────────────────────────────

_FIRSTS = [  # 묶음마다 하나
    next(item.name for item in ACHIEVEMENTS if item.group == group)
    for group in dict.fromkeys(item.group for item in ACHIEVEMENTS)
]


def _looks(*answers: dict, saved: Saved | None = None) -> list[list[str]]:
    """응답이 차례로 왔을 때 확인마다 소식이 된 업적의 이름."""
    saved, said = saved or Saved(), []
    for answer in answers:
        if (seen := compare(saved, answer)) is None:
            said.append([])
            continue
        new, saved = seen
        said.append([item.name for item in new])
    return said


def test_news_start_after_the_baseline_was_seen_twice():
    old, more = _response(["숙적"]), _response(["숙적", _SEREN_SOLO])
    assert _looks(old, old, more, more) == [[], [], [_SEREN_SOLO], []]


@pytest.mark.parametrize("came", [2, 3, FLOOD - 1, 15])
def test_a_first_answer_that_came_in_part_does_not_pour_out_the_past(came):
    """빠졌던 것이 다음 확인에서 다 와도, 조금씩 나눠 와도 옛 업적은 소식이 아니다."""
    everything = _FIRSTS[: came + 5]
    part, whole = _response(everything[:5]), _response(everything)
    new = _response([*everything, _FIRSTS[-1]])
    assert _looks(part, whole, whole, new) == [[], [], [], [_FIRSTS[-1]]]
    half = _response(everything[: 5 + came // 2])
    assert _looks(part, half, whole, whole, new)[-1] == [_FIRSTS[-1]]
    assert _looks(part, half, whole, whole) == [[]] * 4


def test_an_account_without_a_list_does_not_count_until_it_has_one():
    """업적이 `null` 로 온 계정을 세면 나중에 그 계정의 옛 업적이 소식이 된다."""
    both = _response(["숙적"], ["꿈 깨"])
    one = _response(["숙적"], ["꿈 깨"])
    one["account_list"][1]["achievement_achieve"] = None
    assert compare(Saved(), one)[1].accounts == 0
    assert _looks(one, one, both, both) == [[]] * 4
    # 기준이 잡힌 뒤에 한 계정이 하루 빠졌다 와도 그사이 이룬 것은 소식이다
    more = _response(["숙적", _SEREN_SOLO], ["꿈 깨"])
    assert _looks(both, both, one, more) == [[], [], [], [_SEREN_SOLO]]


def test_too_many_at_once_are_not_news():
    base = compare(Saved(), _response(["첫 걸음"]))[1]
    base = Saved(1, base.states)
    five, six = _FIRSTS[: FLOOD - 1], _FIRSTS[:FLOOD]
    assert _looks(_response(five), saved=base) == [five]
    after = _response([*six, _FIRSTS[-1]])
    assert _looks(_response(six), _response(six), after, saved=base) == [
        [],
        [],
        [_FIRSTS[-1]],
    ]


@pytest.mark.parametrize("data", [None, {}, _response(), _response([])])
def test_an_answer_without_achievements_is_not_a_baseline(data):
    assert compare(Saved(), data) is None
    done = Saved(1, _NONE | {_id("숙적"): True})
    assert compare(done, data) is None


# ── 같이 노릴 업적 (#312) ───────────────────────────────────────────────────


def _aims(*done: str) -> list[str]:
    """done = 이룬 일("노멀 세렌 첫 격파"). 묶음 이름만 적으면 그 묶음을 모두 이룬 것이다."""
    states = {i.id: i.feat in done or i.group in done for i in ACHIEVEMENTS}
    return [item.feat for item in aims(states)]


_BOSSES = list(dict.fromkeys(i.group for i in ACHIEVEMENTS if i.how == "첫 격파"))


def test_aims_are_the_first_kills_from_the_easiest():
    assert _aims() == [
        "하드 매그너스 첫 격파",
        "카오스 벨룸 첫 격파",
        "카오스 파풀라투스 첫 격파",
    ]
    early = _BOSSES[: _BOSSES.index("검은 마법사")]
    assert _aims(*early, "이지 칼로스 첫 격파") == [
        "노멀 세렌 첫 격파",
        "하드 검은 마법사 첫 격파",
        "이지 최초의 대적자 첫 격파",
    ]


_KILLS = [item for item in ACHIEVEMENTS if item.tier]


def test_hard_lotus_is_not_followed_by_extreme_lotus():
    """목록에서는 익스트림 스우가 앞이지만 하드 루시드, 하드 윌보다 훨씬 어렵다."""
    low = [item.feat for item in _KILLS if item.tier < 6]
    assert _aims(*low, "하드 스우 첫 격파") == [
        "하드 데미안 첫 격파",
        "하드 루시드 첫 격파",
        "하드 윌 첫 격파",
    ]


@pytest.mark.parametrize("top", range(max(item.tier for item in _KILLS)))
def test_no_aim_is_far_above_what_was_done(top):
    """잡은 것 중 가장 어려운 것이 어느 단계여도 셋은 바로 위의 세 단계 안에 있다."""
    done = [item.feat for item in _KILLS if item.tier <= top]
    tiers = {item.feat: item.tier for item in _KILLS}
    found = [tiers[feat] for feat in _aims(*done)]
    assert found == sorted(found) and found
    assert all(top < tier <= top + 3 for tier in found)


def test_each_boss_has_one_aim_and_it_is_the_next_step():
    """혼자 잡는 것은 건너뛴다. 낮은 난도를 건너뛰고 잡은 사람에게 그 난도를 권하지 않는다."""
    rest = [boss for boss in _BOSSES if boss != "세렌"]
    assert _aims(*rest) == ["노멀 세렌 첫 격파"]
    assert _aims(*rest, "노멀 세렌 첫 격파") == ["하드 세렌 첫 격파"]
    assert _aims(*rest, "하드 세렌 첫 격파") == ["익스트림 세렌 첫 격파"]
    assert _aims(*rest, "하드 세렌 1인 격파") == ["익스트림 세렌 첫 격파"]


def test_every_first_kill_has_a_tier_except_the_ones_not_seen_in_the_game():
    """게임에 있는지 확인하지 못한 보스는 단계가 없고, 단계가 없으면 권하지 않는다."""
    without = [i.what for i in ACHIEVEMENTS if i.how == "첫 격파" and not i.tier]
    assert without == ["익스트림 림보", "익스트림 발드릭스"]
    assert {item.how for item in _KILLS} == {"첫 격파"}
    rest = [boss for boss in _BOSSES if boss not in ("림보", "발드릭스")]
    assert _aims(*rest, "하드 림보 첫 격파", "하드 발드릭스 첫 격파") == []


def test_a_harder_step_of_the_same_boss_is_a_higher_tier():
    for boss in _BOSSES:
        tiers = [item.tier for item in _KILLS if item.group == boss]
        assert tiers == sorted(set(tiers))


def test_someone_who_did_everything_has_no_aims():
    """해방과 수집, 1인 격파가 남았어도 고르지 않는다."""
    firsts = [item.feat for item in ACHIEVEMENTS if item.how == "첫 격파"]
    assert _aims(*firsts) == _aims(*_BOSSES) == []


def test_an_achievement_not_written_down_yet_is_not_an_aim():
    """목록에 막 더한 업적은 이미 이뤘는지 아직 모른다."""
    states = {item.id: item.group != "세렌" for item in ACHIEVEMENTS}
    del states[_id("세렌, 개인적인 감정은 없어.")]
    assert [item.feat for item in aims(states)] == ["하드 세렌 첫 격파"]
    assert aims({}) == []


# ── 이름 대조 스크립트 ──────────────────────────────────────────────────────


async def _run(monkeypatch, capsys, handler) -> str:
    monkeypatch.setenv("NEXON_PERSONAL_KEY", "secret-key")
    monkeypatch.setattr(
        script,
        "NexonClient",
        lambda key: NexonClient(
            key, throttle=0, max_retry=0, transport=httpx.MockTransport(handler)
        ),
    )
    try:
        await script.main()
    except SystemExit as exc:
        print(exc.code)
    return capsys.readouterr().out


async def test_script_prints_counts_and_only_listed_or_similar_names(
    monkeypatch, capsys
):
    everything = [item.name for item in ACHIEVEMENTS]
    everything.remove("숙적")
    everything.remove("전투력 측정기")
    data = _response(
        [*everything, "전투력 측정계", "꿈깨", "아무도 모르는 이야기"], ["꿈 깨"]
    )
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=data)

    out = await _run(monkeypatch, capsys, answer)

    [request] = requests
    assert request.url.path == "/maplestory/v1/user/achievement"
    assert request.headers["x-nxopen-api-key"] == "secret-key"
    assert "목록 105개: 응답에 있음 103개, 없음 2개" in out
    assert "글자가 조금 다른 이름 1개" in out
    assert "한 계정에 두 번 오는 이름 1개" in out
    assert re.search(r"^응답 \d+KB, \d\.\d초$", out, re.M)
    assert "숙적" in out and "전투력 측정계" in out and "꿈 깨" in out
    assert "secret" not in out
    assert "아무도 모르는 이야기" not in out and "설명" not in out
    assert _SEREN_SOLO not in out  # 맞은 이름은 세기만 한다


async def test_script_stops_when_nothing_matches(monkeypatch, capsys):
    out = await _run(
        monkeypatch,
        capsys,
        lambda _: httpx.Response(200, json=_response(["첫 걸음"])),
    )
    assert "이름이 하나도 맞지 않아요" in out
    assert "첫 걸음" not in out


async def test_script_does_not_print_the_error_message(monkeypatch, capsys):
    body = {"error": {"name": "OPENAPI00005", "message": "secret-account"}}
    out = await _run(
        monkeypatch,
        capsys,
        lambda _: httpx.Response(400, content=json.dumps(body)),
    )
    assert "OPENAPI00005" in out
    assert "secret" not in out


def test_every_listed_name_is_a_single_deed():
    """한 일(무엇을 어떻게)이 겹치면 이름을 잘못 옮긴 것이다."""
    deeds = Counter((item.what, item.how) for item in ACHIEVEMENTS)
    assert max(deeds.values()) == 1
