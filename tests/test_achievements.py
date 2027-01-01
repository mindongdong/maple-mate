"""업적 기준값과 판정 (#127)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from maple_mate.news.achievements import RULES, load, reached

_EOK = 100_000_000

_LEVEL = "[level]\nstart = 260\nstep = 1\n"
_UNION = "[union]\nstart = 8000\nstep = 1000\n"
_POWER = "[power]\nvalues = [100, 300]\n"


def _load(tmp_path: Path, text: str):
    path = tmp_path / "achievements.toml"
    path.write_text(text, encoding="utf-8")
    return load(path)


# ── 설정 ────────────────────────────────────────────────────────────────────


def test_settings_match_the_product_table():
    """`PRODUCT.md` 의 기준: 260부터 매 레벨 / 8,000부터 1,000마다 / 1·3·5·10억."""
    assert set(RULES) == {"level", "union", "power"}
    assert (RULES["level"].values, RULES["level"].step) == ((260,), 1)
    assert (RULES["union"].values, RULES["union"].step) == ((8000,), 1000)
    assert RULES["power"].values == (_EOK, 3 * _EOK, 5 * _EOK, 10 * _EOK)
    assert RULES["power"].step is None


def _product_table(heading: str) -> dict[str, str]:
    """`PRODUCT.md` 의 소제목 아래 표. 첫 칸 → 둘째 칸."""
    product = Path(__file__).resolve().parents[1] / "PRODUCT.md"
    text = product.read_text(encoding="utf-8")
    [section] = re.findall(rf"^### {heading}\n(.*?)^#", text, re.M | re.S)
    return dict(re.findall(r"^\| ([^|]+?) \| ([^|]+?) \|$", section, re.M))


def test_product_and_settings_have_the_same_thresholds():
    """한쪽만 고치면 실패한다. 기준은 `achievements.toml`, 설명은 `PRODUCT.md` 의 기록 표다."""
    table = _product_table("기록")
    # 레벨은 기록을 따로 두지 않는다. 매 레벨이 레벨업 소식이다 (#284)
    assert table.keys() == {"기록", "---", "유니온", "전투력"}
    start, step = re.fullmatch(r"([\d,]+)부터 ([\d,]+)마다", table["유니온"]).groups()
    power = re.fullmatch(r"\d+억(?:, \d+억)*", table["전투력"])[0]

    def numbers(text):
        return tuple(int(n) for n in re.findall(r"\d+", text))

    assert numbers(start.replace(",", "")) == RULES["union"].values
    assert numbers(step.replace(",", "")) == (RULES["union"].step,)
    assert tuple(n * _EOK for n in numbers(power)) == RULES["power"].values
    assert RULES["power"].step is None


def test_product_and_settings_start_level_ups_at_the_same_level():
    text = _product_table("보내는 기준")["레벨업"]
    [start] = RULES["level"].values
    assert text == f"{start}부터 오를 때마다. 본서버와 챌린저스가 같다"
    assert RULES["level"].step == 1


def test_changing_the_file_changes_the_result(tmp_path):
    rules = _load(
        tmp_path, "[level]\nvalues = [265]\n[union]\nstart = 500\nstep = 50\n" + _POWER
    )
    assert reached(rules["level"], 264, 265) == 265
    assert reached(rules["level"], 259, 260) is None
    assert reached(rules["union"], 500, 560) == 550


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_LEVEL + _UNION, id="종류 빠짐"),
        pytest.param(
            _LEVEL + _UNION + _POWER + "[dojang]\nvalues = [50]\n", id="모르는 종류"
        ),
        pytest.param("[level]\nvalues = [270, 260]\n" + _UNION + _POWER, id="내림차순"),
        pytest.param("[level]\nvalues = [260, 260]\n" + _UNION + _POWER, id="같은 값"),
        pytest.param("[level]\nvalues = [0, 260]\n" + _UNION + _POWER, id="0 이하"),
        pytest.param("[level]\nvalues = []\n" + _UNION + _POWER, id="빈 값"),
        pytest.param("[level]\nvalues = [260.5]\n" + _UNION + _POWER, id="정수 아님"),
        pytest.param(
            _LEVEL + "[union]\nstart = 8000\nstep = 0\n" + _POWER, id="간격 0"
        ),
        pytest.param(_LEVEL + "[union]\nstart = 8000\n" + _POWER, id="간격 없음"),
        pytest.param("level = 260\n" + _UNION + _POWER, id="표가 아님"),
    ],
)
def test_wrong_file_is_rejected(tmp_path, text):
    with pytest.raises(ValueError):
        _load(tmp_path, text)


# ── 판정 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "best", "now", "expected"),
    [
        pytest.param("union", None, 9500, None, id="첫 확인"),
        pytest.param("union", 7900, 8000, 8000, id="딱 기준값"),
        pytest.param("union", 7999, 7999, None, id="그대로"),
        pytest.param("union", 8000, 8900, None, id="이미 넘은 기준"),
        pytest.param("union", 7900, 10200, 10000, id="여러 기준은 가장 높은 것"),
        pytest.param("union", 11900, 12000, 12000, id="10,000 뒤에도 1,000마다"),
        pytest.param("union", 5000, 7000, None, id="기준 아래"),
        pytest.param("union", 10020, 10010, None, id="내려갔다 다시 오름"),
        pytest.param("power", 290_000_000, 520_000_000, 5 * _EOK, id="전투력"),
        pytest.param("power", 10 * _EOK, 20 * _EOK, None, id="마지막 기준 뒤"),
    ],
)
def test_reached(kind, best, now, expected):
    assert reached(RULES[kind], best, now) == expected
