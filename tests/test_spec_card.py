"""`/스펙` 비교 카드 (ADR-0033) — 순위별 표정·걷기 프레임·GIF 렌더·서버 별명."""

from __future__ import annotations

import io
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from maple_mate.bot import comparison
from maple_mate.bot.canvas import ACCENT, SCALE, Canvas, foot_y, load_character
from maple_mate.bot.spec_card import Climber, render_spec_card
from maple_mate.character import motion
from maple_mate.character.commands import rank_emotions
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.service import Target

_RED = (200, 30, 30)


def _frame(shift: int = 0) -> bytes:
    image = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    image.paste((*_RED, 255), (130 + shift, 140, 170 + shift, 200))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


_WALK = [_frame(i) for i in range(4)]


def _climber(name="닉", power=100, frames=_WALK, owner="별명") -> Climber:
    return Climber(name, owner, power, "1억", frames)


def _open(gif: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(gif))
    assert image.format == "GIF"
    return image


def _near(pixel, color) -> bool:
    return max(abs(a - b) for a, b in zip(pixel, color)) <= 8


def _podium_tops(gif: bytes, count: int, column: int, gap: int, floor: int):
    """단상마다 왼쪽 위 모서리 바로 안쪽 세로줄을 바닥부터 훑어 단상 높이를 잰다."""
    image = _open(gif).convert("RGB")
    left = (780 - count * column - (count - 1) * gap) / 2
    heights = []
    for i in range(count):
        x = int((left + i * (column + gap) + 12) * SCALE)
        y = floor * SCALE - 4
        color = image.getpixel((x, y))
        while _near(image.getpixel((x, y)), color):
            y -= 1
        heights.append(floor - y / SCALE)
    return heights


@pytest.mark.parametrize(
    ("count", "emotions"),
    [
        (1, ["E09"]),
        (2, ["E09", "E02"]),  # 둘이면 진 쪽도 웃는다
        (3, ["E09", "E01", "E02"]),
        (4, ["E09", "E01", "E02", "E02"]),
        (5, ["E09", "E01", "E02", "E07", "E03"]),  # 우는 표정은 5명일 때만
    ],
)
def test_rank_emotions(count, emotions):
    assert rank_emotions(count) == emotions


@pytest.mark.parametrize("count", [1, 3, 5])
def test_card_walks_and_loops(count):
    image = _open(
        render_spec_card([_climber(power=100 - i) for i in range(count)], frame_ms=180)
    )
    assert image.n_frames == 4 and image.info["duration"] == 180
    assert image.info["loop"] == 0


def test_podium_heights_differ_even_with_huge_gap():
    """4억과 920만처럼 차이가 커도 순위마다 높이가 다르고 숫자 자리는 남는다."""
    powers = (1_240_000_000, 410_500_000, 9_200_000)
    gif = render_spec_card([_climber(power=p, frames=()) for p in powers], frame_ms=180)
    first, second, third = _podium_tops(gif, 3, 170, 44, 350)
    assert first > second > third >= 45


def test_only_first_podium_is_accent():
    gif = render_spec_card([_climber(), _climber(power=50)], frame_ms=180)
    image = _open(gif).convert("RGB")
    y = (350 - 6) * SCALE
    assert _near(image.getpixel((190 * SCALE, y)), ACCENT)
    assert not _near(image.getpixel((430 * SCALE, y)), ACCENT)


def test_missing_or_broken_picture_becomes_silhouette():
    mixed = [_climber(), _climber(frames=()), _climber(frames=[b"broken"] * 4)]
    assert _open(render_spec_card(mixed, frame_ms=180)).n_frames == 4
    alone = [_climber(frames=()), _climber(frames=(), power=None)]
    assert _open(render_spec_card(alone, frame_ms=180)).n_frames == 1


def test_unknown_power_and_odd_names_do_not_break():
    people = [
        _climber(power=None, name="LongNickName", owner="아주아주아주 긴 서버 별명🍁"),
        _climber(power=None, owner=""),
    ]
    _open(render_spec_card(people, frame_ms=180))


def test_load_character_rejects_empty_and_broken():
    empty = io.BytesIO()
    Image.new("RGBA", (300, 300)).save(empty, "PNG")
    assert load_character(None) is None
    assert load_character(b"nope") is None
    assert load_character(empty.getvalue()) is None
    assert load_character(_frame()) is not None


def test_ornament_outside_the_kept_width_does_not_lift_the_character():
    low = Image.open(io.BytesIO(_frame()))
    low.paste((0, 0, 0, 255), (20, 220, 40, 250))
    assert foot_y(low, 48) == 200


def test_face_off_center_becomes_silhouette():
    shifted = Image.new("RGBA", (300, 300))
    shifted.paste((*_RED, 255), (10, 140, 50, 200))
    canvas, expected = Canvas(64, 64), Canvas(64, 64)
    canvas.face(shifted, 0, 0, 64)
    expected.face(None, 0, 0, 64)
    assert canvas.image.tobytes() == expected.image.tobytes()


async def test_walk_frames_is_all_or_nothing():
    urls: list[str] = []

    async def fetch_image(url, **kwargs):
        urls.append(url)
        if fail and "A02.2" in url:
            raise NexonAPIError(
                "IMAGE_FETCH", "x", http_status=None, error_class=ErrorClass.TIMEOUT
            )
        return b"PNG"

    nexon = SimpleNamespace(fetch_image=fetch_image)
    fail = False
    assert await motion.walk_frames(nexon, "https://img/a", "E03") == [b"PNG"] * 4
    assert all("emotion=E03" in u and "wmotion=W04" in u for u in urls)
    fail = True
    assert await motion.walk_frames(nexon, "https://img/a", "E03") == []
    assert await motion.walk_frames(nexon, None, "E03") == []


def test_owner_name_uses_server_nickname():
    members = {1: SimpleNamespace(display_name="수찬")}
    guild = SimpleNamespace(get_member=members.get)

    def name(uid, where=guild):
        return comparison.owner_name(
            where, Target(guild_id=1, discord_user_id=uid, nickname="닉", ocid="o")
        )

    assert name(1) == "수찬"
    assert name(2) == ""  # 서버를 나간 유저
    assert name(0) == ""  # 미등록 캐릭터
    assert name(1, None) == ""


def test_image_message_without_targets_has_no_legend():
    embed, _ = comparison.image_message("t", b"GIF", [], filename="spec.gif")
    assert embed.description is None
    assert isinstance(embed, discord.Embed)
