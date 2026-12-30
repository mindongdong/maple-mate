"""글에 넣는 이름의 안전 처리 단위테스트 (#143)."""

from __future__ import annotations

import re

import pytest

from maple_mate.bot.names import safe_name, with_is, with_object, with_topic


@pytest.mark.parametrize(
    "name", ["손가락", "별사탕12", "길동 (부캐)", "Ab-9", "🍁단풍"]
)
def test_ordinary_names_are_unchanged(name):
    assert safe_name(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "**굵게**",
        "__밑줄__",
        "~~취소~~",
        "||숨김||",
        "`코드`",
        "[글](https://example.com)",
        "[하나](a) [둘](https://example.com)",
        "<@1>",
        "<#1>",
        "</명령:1>",
        "<t:1:R>",
        "https://example.com/a_b",
        "# 제목",
        "> 인용",
        "- 목록",
        "-# 작은 글",
        "discord.gg/abc",
        "1. 목록",
        "\\",
        "**<@1>** [a](https://b_c)",
    ],
)
def test_markup_is_escaped_and_reads_the_same(name):
    out = safe_name(name)
    # 디스코드는 역슬래시 뒤의 기호를 글자로 보여 준다 — 화면의 글은 그대로다
    assert re.sub(r"\\([^0-9A-Za-z\s])", r"\1", out) == name
    # 이스케이프된 글자를 글자로 치면 꾸밈·멘션·링크·주소를 여는 기호가 남지 않는다
    left = re.sub(r"\\[^0-9A-Za-z\s]", "x", out)
    assert not re.search(r"[*_~|`<\[\\]|/|^[#>-]|^\d+\.", left)


@pytest.mark.parametrize("word", ["everyone", "here"])
def test_everyone_is_not_a_mention(word):
    assert f"@{word}" not in safe_name(f"@{word}")


def test_line_breaks_become_spaces():
    assert safe_name("가\n# 나\r\n다\u2028라") == "가 # 나 다 라"


def test_control_and_direction_characters_are_removed():
    assert safe_name("가\x00나\x1b\u202e다\u2066라\u200f") == "가나다라"
    assert safe_name("\u202e # 제목") == "\\# 제목"  # 뺀 뒤에 줄 앞이 되는 기호도


def test_joined_emoji_survives():
    assert safe_name("👨‍👩‍👧") == "👨‍👩‍👧"


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("별사탕", "별사탕은"),
        ("핑크빈이", "핑크빈이는"),
        ("별사탕12", "별사탕12는"),
        ("별사탕7", "별사탕7은"),
        ("별사탕0", "별사탕0은"),
        ("Star", "Star은(는)"),
        ("ㅋㅋ", "ㅋㅋ은(는)"),
        ("별_탕", "별\\_탕은"),
        ("", "은(는)"),
    ],
)
def test_topic_particle_follows_the_sound(name, said):
    assert with_topic(name) == said


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("모자", "모자예요"),
        ("기계 심장", "기계 심장이에요"),
        ("벨트", "벨트예요"),
        ("Star", "Star이에요"),
        ("별_탕", "별\\_탕이에요"),
    ],
)
def test_the_verb_follows_the_sound(name, said):
    assert with_is(name) == said


@pytest.mark.parametrize(
    ("name", "said"),
    [("모자", "모자를"), ("기계 심장", "기계 심장을"), ("Star", "Star을(를)")],
)
def test_the_object_particle_follows_the_sound(name, said):
    assert with_object(name) == said
