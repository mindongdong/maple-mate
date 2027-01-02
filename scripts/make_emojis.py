"""봇 전용 이모지 생성 — 사이트 마스코트(site/public/mascot.png)의 움직이는 GIF 와 별 막대의 별 PNG 를 만든다.

결과는 maple_mate/bot/assets/emoji/ 에 커밋하고, 봇이 기동 때 디스코드 앱 이모지로
올린다(bot/emojis.py, ADR-0029). 동작을 바꾸면 이 스크립트를 다시 돌려 재커밋한다 — 이미
올라간 이모지는 이름이 같으면 다시 올리지 않으므로, 개발자 포털에서 지운 뒤 재기동해야 바뀐다.

실행(레포 루트):
    uv run python scripts/make_emojis.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

from maple_mate.bot.canvas import GOLD, NEUTRAL, mix, ramp

_ROOT = Path(__file__).resolve().parents[1]
_MASCOT = _ROOT / "site" / "public" / "mascot.png"
_OUT = _ROOT / "maple_mate" / "bot" / "assets" / "emoji"

SIZE = 128  # 디스코드 이모지 권장 최대 변
_BODY = 100  # 캔버스 안 마스코트 기본 크기(위로 튀고 좌우로 기울 여백 확보)
_FRAME_MS = 60


def _mascot() -> Image.Image:
    image = Image.open(_MASCOT).convert("RGBA")
    return image.resize((_BODY, _BODY), Image.LANCZOS)


def _frame(
    body: Image.Image, *, lift: float = 0.0, squash: float = 0.0, tilt: float = 0.0
) -> Image.Image:
    """마스코트 한 프레임. lift=위로 뜬 높이(px), squash=눌림(0~1, 넓고 낮게), tilt=기울기(도)."""
    width = round(_BODY * (1 + squash * 0.6))
    height = round(_BODY * (1 - squash))
    sprite = body.resize((width, height), Image.LANCZOS)
    if tilt:
        sprite = sprite.rotate(tilt, resample=Image.BICUBIC, expand=True)
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    left = (SIZE - sprite.width) // 2
    top = SIZE - sprite.height - round(lift) - (sprite.height - height) // 2
    canvas.alpha_composite(sprite, (left, max(0, top)))
    return canvas


def loading(body: Image.Image) -> list[Image.Image]:
    """통통 튀기 — 바닥에서 눌렸다가 뛰어오르는 반복."""
    frames = []
    steps = 14
    for i in range(steps):
        height = math.sin(math.pi * i / steps)  # 0(바닥) → 1(정점) → 0
        squash = 0.14 * (1 - height) ** 4  # 바닥 근처에서만 눌림
        frames.append(_frame(body, lift=height * (SIZE - _BODY), squash=squash))
    return frames


def cheer(body: Image.Image) -> list[Image.Image]:
    """축하 — 좌우로 기울며 두 번 폴짝."""
    frames = []
    steps = 16
    for i in range(steps):
        phase = i / steps
        hop = abs(math.sin(2 * math.pi * phase))  # 두 번 뜀
        tilt = 14 * math.sin(2 * math.pi * phase)  # 왼쪽 → 오른쪽
        frames.append(_frame(body, lift=hop * 16, tilt=tilt))
    return frames


def hello(body: Image.Image) -> list[Image.Image]:
    """인사 — 천천히 좌우로 까딱."""
    frames = []
    steps = 20
    for i in range(steps):
        tilt = 8 * math.sin(2 * math.pi * i / steps)
        frames.append(_frame(body, lift=4, tilt=tilt))
    return frames


def _to_gif_frame(frame: Image.Image) -> Image.Image:
    """RGBA → 투명 인덱스가 있는 팔레트 프레임(GIF 투명은 1비트라 알파 절반에서 자른다)."""
    alpha = frame.getchannel("A")
    paletted = frame.convert("RGB").quantize(
        colors=255, method=Image.Quantize.MEDIANCUT
    )
    paletted.paste(255, mask=alpha.point(lambda a: 255 if a < 128 else 0))
    return paletted


def save(name: str, frames: list[Image.Image]) -> Path:
    _OUT.mkdir(parents=True, exist_ok=True)
    path = _OUT / f"{name}.gif"
    first, *rest = [_to_gif_frame(f) for f in frames]
    first.save(
        path,
        save_all=True,
        append_images=rest,
        duration=_FRAME_MS,
        loop=0,
        transparency=255,
        disposal=2,  # 프레임마다 지우고 다시 그림 — 투명 배경에 잔상이 남지 않게
    )
    return path


def star(name: str, colors: tuple, strength: float = 1) -> Path:
    """별 막대의 별 하나(#416). colors 는 위에서 아래로 이어지고, strength 는 진하기다."""
    big = SIZE * 4
    mask = Image.new("L", (big, big))
    points = [
        (
            big / 2 + big * 0.43 * reach * math.sin(i * math.pi / 5),
            big * 0.53 - big * 0.43 * reach * math.cos(i * math.pi / 5),
        )
        for i, reach in enumerate((1, 0.5) * 5)
    ]
    draw = ImageDraw.Draw(mask)
    draw.polygon(points, fill=255)
    draw.line(points + points[:2], fill=255, width=big // 14, joint="curve")
    mask = mask.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    image = ramp(colors, SIZE, SIZE).convert("RGBA")
    image.putalpha(mask.point(lambda a: round(a * strength)))
    path = _OUT / f"{name}.png"
    image.save(path)
    return path


def main() -> None:
    body = _mascot()
    for name, build in (
        ("mate_loading", loading),
        ("mate_cheer", cheer),
        ("mate_hello", hello),
    ):
        path = save(name, build(body))
        print(f"{path.relative_to(_ROOT)}  {path.stat().st_size / 1024:.0f}KB")
    lit = GOLD[0], GOLD[1], mix(GOLD[1], GOLD[2], 0.45)
    star("mate_star_on", lit)
    star("mate_star_off", (NEUTRAL[1],) * 2, 0.38)


if __name__ == "__main__":
    main()
