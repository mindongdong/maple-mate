# ruff: noqa  (시안을 그린 코드 그대로다)
"""안내 화면의 마스코트 네 장. site/public/mascot.png 에 작은 덧그림만 얹는다."""

from pathlib import Path
import math
from PIL import Image, ImageDraw, ImageFilter

SRC = Path("site/public/mascot.png")
OUT = Path("docs/mockups/visual-refresh/안내")
K = 2  # 512 원본을 2배로 놓고 그린 뒤 줄인다
INK = (92, 46, 30, 255)
SKIN = (255, 238, 228, 255)
LEFT, RIGHT = (131, 322), (289, 340)  # 두 눈의 가운데 (원본 px)
BLUE = (122, 190, 240, 255)
WHITE = (255, 255, 255, 255)
PINK = (244, 128, 128, 255)
TILT = 11  # 얼굴이 기운 각도: 두 눈을 잇는 선


def load():
    im = Image.open(SRC).convert("RGBA")
    return im.resize((512 * K, 512 * K), Image.LANCZOS)


def line(d, pts, w=8, fill=INK):
    pts = [(x * K, y * K) for x, y in pts]
    w *= K
    d.line(pts, fill, w, joint="curve")
    for x, y in (pts[0], pts[-1]):
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill)


def arc(c, rx, ry, up=True, tilt=TILT, n=24):
    """웃는 눈(up)이나 감은 눈의 곡선"""
    a = math.radians(tilt)
    out = []
    for i in range(n + 1):
        t = math.pi * i / n
        x, y = -rx * math.cos(t), (-1 if up else 1) * ry * math.sin(t)
        out.append(
            (
                c[0] + x * math.cos(a) - y * math.sin(a),
                c[1] + x * math.sin(a) + y * math.cos(a),
            )
        )
    return out


def erase(im, c, r=38):
    """눈을 바로 옆 살색으로 덮는다"""
    m = Image.new("L", im.size)
    ImageDraw.Draw(m).ellipse(
        [v * K for v in (c[0] - r, c[1] - r, c[0] + r, c[1] + r)], 255
    )
    im.paste(
        Image.new("RGBA", im.size, SKIN), (0, 0), m.filter(ImageFilter.GaussianBlur(3))
    )


def z(d, x, y, s, w):
    pts = [(x, y), (x + s, y), (x, y + s), (x + s, y + s)]
    line(d, pts, w + 9, (255, 255, 255, 255))
    line(d, pts, w, (108, 122, 150, 255))


def drop(d, x, y, s):
    def shape(g):
        p = [(x, y - 1.5 * s - g * 1.6)]
        for i in range(0, 25):
            t = math.radians(-35 + 250 * i / 24)
            p.append((x + (s + g) * math.cos(t) * 0.86, y + (s + g) * math.sin(t)))
        return [(a * K, b * K) for a, b in p]

    d.polygon(shape(6), INK)
    d.polygon(shape(0), BLUE)
    d.ellipse(
        [v * K for v in (x - s * 0.5, y - s * 0.1, x - s * 0.12, y + s * 0.45)], WHITE
    )


def make(kind):
    im = load()
    d = ImageDraw.Draw(im)
    if kind == "인사":  # 한쪽 눈 찡긋
        erase(im, RIGHT)
        line(d, arc(RIGHT, 27, 20, True), 9)
    if kind == "잠듦":
        for c in (LEFT, RIGHT):
            erase(im, c)
            line(d, arc((c[0], c[1] - 4), 27, 15, False), 9)
    if kind == "곤란":
        line(d, [(100, 284), (150, 268)], 8)
        line(d, [(268, 290), (314, 316)], 8)
    if kind == "축하":
        for c in (LEFT, RIGHT):
            erase(im, c)
            line(d, arc((c[0], c[1] + 8), 28, 24, True), 9)
        a = math.radians(TILT)  # 입을 벌린다
        m = [
            (
                203 + x * math.cos(a) - y * math.sin(a),
                366 + x * math.sin(a) + y * math.cos(a),
            )
            for x, y in [(-19, 0), (19, 0)]
            + [
                (19 * math.cos(math.pi * i / 16), 30 * math.sin(math.pi * i / 16))
                for i in range(17)
            ]
        ]
        d.polygon([(x * K, y * K) for x, y in m], PINK)
        line(d, m + [m[0]], 7)
    # 네 장 모두 같은 크기와 자리. 왼쪽 아래에 두고 오른쪽 위를 비운다
    S = 512 * K
    s = int(S * 0.9)
    can = Image.new("RGBA", (S, S))
    can.alpha_composite(im.resize((s, s), Image.LANCZOS), (0, S - s + int(S * 0.03)))
    d = ImageDraw.Draw(can)
    if kind == "인사":
        for a, b in (((438, 96), (462, 62)), ((462, 122), (498, 104))):
            line(d, [a, b], 11, (148, 155, 170, 255))
    if kind == "잠듦":
        z(d, 392, 62, 30, 10)
        z(d, 436, 14, 46, 12)
    if kind == "곤란":
        drop(d, 356, 322, 21)
    if kind == "축하":
        for a, b in (
            ((414, 72), (424, 34)),
            ((446, 92), (476, 60)),
            ((468, 122), (504, 108)),
        ):
            line(d, [a, b], 11, (250, 204, 21, 255))
    return can.resize((256, 256), Image.LANCZOS)


if __name__ == "__main__":
    s = Image.new("RGB", (1040 + 4 * 90, 280), (43, 45, 49))
    for i, k in enumerate(("인사", "잠듦", "곤란", "축하")):
        im = make(k)
        p = OUT / f"마스코트-{k}.png"
        im.save(p, optimize=True)
        print(p.name, p.stat().st_size // 1024, "KB", im.size)
        s.paste(im, (i * 260, 10), im)
        t = im.resize((80, 80), Image.LANCZOS)
        s.paste(t, (1040 + i * 88, 100), t)
    s.save("/tmp/m.png")
    Image.open(SRC).convert("RGBA").resize((128, 128), Image.LANCZOS).save(
        OUT / "마스코트-기본.png", optimize=True
    )
    # 내 설정의 대표 캐릭터: 몸만 잘라 정수배, 256×256 투명
    b = (
        Image.open("site/scripts/characters/archer_A00_E02.png")
        .convert("RGBA")
        .crop((108, 0, 192, 300))
    )
    x = b.getbbox()
    b = b.crop((0, x[1], 84, x[3])).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    z_ = min(256 // b.width, 256 // b.height)
    b = b.resize((b.width * z_, b.height * z_), Image.NEAREST)
    t = Image.new("RGBA", (256, 256))
    t.alpha_composite(b, ((256 - b.width) // 2, 256 - b.height))
    t.save(OUT / "대표-핑크빈.png", optimize=True)
    print("대표", b.size)
