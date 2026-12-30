"""메이플 업적 목록, 판정, 이름 대조 스크립트 (#308)."""

from __future__ import annotations

import json
from collections import Counter

import httpx
import pytest

from maple_mate.news.game_achievements import ACHIEVEMENTS, check, load, names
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
