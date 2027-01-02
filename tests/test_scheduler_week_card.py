"""스케줄러 지난 기록 카드 (#191) — 두 덩어리, 놓친 것이 넘칠 때, 그림 없음."""

from __future__ import annotations

from maple_mate.bot.canvas import ACCENT, MUTED, NAME, PAD, TEXT, WIDTH
from maple_mate.bot.scheduler_week_card import Line, render_scheduler_week, week_alt

from .card_helpers import PICTURE, opened, text_boxes, texts, tinted

HEAD = "핑크빈", "Lv.287 · 스카니아"
SPAN = "지난주", "12월 24일 목 ~ 12월 30일 수", "놓친 것"
BLOCKS = [
    Line("주간 보스", 10, 12, ("하드 스우", "카오스 벨룸")),
    Line("주간", said="기록 없음"),
]
DAYS = [
    Line("12/30 수", 15, 17, ("유령선 EX",)),
    Line("12/29 화", 17, 17),
    Line("12/28 월", said="받지 못함"),
]


def _draw(blocks=BLOCKS, days=DAYS, picture=PICTURE, head=HEAD):
    return opened(render_scheduler_week(*head, *SPAN, blocks, days, picture))


def test_what_was_missed_stands_beside_the_count(monkeypatch):
    drawn = texts(monkeypatch)
    _draw()
    at = {value: (x, y) for value, x, y, *_ in drawn}
    look = {value: color for value, *_, color in drawn}
    order = [
        "보스와 주간",
        "주간 보스",
        "주간",
        "일일",
        "12/30 수",
        "12/29 화",
        "12/28 월",
    ]
    tops = [at[word][1] for word in order]
    assert tops == sorted(tops) and len(set(tops)) == len(tops)
    assert at["10/12"][1] == at["하드 스우 · 카오스 벨룸"][1] == at["주간 보스"][1]
    assert (
        at["기록 없음"][1] == at["주간"][1] and at["받지 못함"][1] == at["12/28 월"][1]
    )
    assert look["10/12"] == TEXT and look["17/17"] == MUTED
    assert look["하드 스우 · 카오스 벨룸"] == NAME


def test_there_is_no_accent(monkeypatch):
    drawn = texts(monkeypatch)
    _draw()
    assert not [value for value, *_, color in drawn if tinted(color, ACCENT)]


def test_an_empty_block_has_no_title(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(days=[])
    _draw(blocks=[])
    said = [value for value, *_ in drawn]
    assert said.count("보스와 주간") == said.count("일일") == 1


def test_without_a_miss_nobody_says_missed(monkeypatch):
    """접속하지 않은 주나 다 한 주에는 `놓친 것` 이라는 제목도 없다."""
    drawn = texts(monkeypatch)
    _draw([Line("주간 보스", said="기록 없음")], [Line("12/29 화", 17, 17)])
    said = [value for value, *_ in drawn]
    assert "일일" in said and "놓친 것" not in said


def test_names_that_do_not_fit_are_counted(monkeypatch):
    drawn = text_boxes(monkeypatch)
    many = tuple(f"스타포스 필드{i}" for i in range(17))
    long = ("이름이 아주 길어서 칸 하나에는 도저히 들어가지 않는 일일 퀘스트", "둘")
    _draw(days=[Line("12/30 수", 0, 17, many), Line("12/29 화", 15, 17, long)])
    right = {value: box[2] for value, box, _ in drawn}
    [counted] = [value for value in right if value.startswith("스타포스")]
    [cut] = [value for value in right if value.startswith("이름이")]
    shown = counted.count("스타포스 필드")
    assert shown > 1 and counted.endswith(f" 외 {17 - shown}개")
    assert cut.endswith("… 외 1개")
    assert max(right.values()) <= (WIDTH - PAD + 1) * 2


def test_a_long_name_leaves_room_for_the_week(monkeypatch):
    drawn = text_boxes(monkeypatch)
    _draw(
        head=("가나다라마바사아자차카타파하" * 3, "Lv.300 · 챌린저스4" * 4),
        picture=None,
    )
    boxes = {value: box for value, box, _ in drawn}
    [name] = [value for value in boxes if value.startswith("가나")]
    [info] = [value for value in boxes if value.startswith("Lv.")]
    assert boxes[name][2] < boxes["지난주"][0] and name.endswith("…")
    assert boxes[info][2] < boxes["12월 24일 목 ~ 12월 30일 수"][0]


def test_the_words_for_those_who_cannot_see_it():
    assert week_alt("핑크빈", *SPAN, BLOCKS, DAYS) == (
        "핑크빈 지난주. 12월 24일 목 ~ 12월 30일 수. "
        "주간 보스 10/12, 놓친 것 하드 스우 · 카오스 벨룸. 주간 기록 없음. 일일. "
        "12/30 수 15/17, 놓친 것 유령선 EX. 12/29 화 17/17. 12/28 월 받지 못함"
    )
    many = [
        Line("12/30 수", 0, 40, tuple(f"아주 긴 이름의 보스{i}" * 9 for i in range(40)))
    ]
    said = week_alt("핑크빈", *SPAN, many, many * 7)
    assert "외 37개" in said and len(said) <= 1024
