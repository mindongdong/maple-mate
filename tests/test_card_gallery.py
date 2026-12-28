"""카드 갤러리 (#97) — 모든 예시가 그려지고 `PRODUCT.md` 의 파일 크기 예산 안이다."""

from __future__ import annotations

import io

import discord
import pytest
from PIL import Image

from scripts.card_gallery import SAMPLES, sheet


@pytest.mark.parametrize("name", SAMPLES)
def test_sample_fits_the_budget(name):
    sample = SAMPLES[name]()
    if isinstance(sample, discord.Embed):
        assert len(sample.description.split("\n")) <= 2
        return
    image = Image.open(io.BytesIO(sample))
    assert image.width == 1560
    assert len(sample) <= {"PNG": 300_000, "GIF": 1_000_000}[image.format]


def test_sheet_grows_with_samples():
    first = list(SAMPLES)[:4]
    three, four = (sheet({n: SAMPLES[n] for n in first[:k]}) for k in (3, 4))
    assert four.width == three.width and four.height > three.height
