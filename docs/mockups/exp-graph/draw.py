"""경험치 그래프 시안. 레포 폴더에서 `PYTHONPATH=. uv run python docs/mockups/exp-graph/draw.py`

이름과 수치는 지어낸 값이다. scene.py 가 카드, 여기는 표본별 그림과 움직이는 그림을 뽑는다.
"""

import io
from datetime import date
from pathlib import Path

import samples as S
from PIL import Image, ImageDraw
from scene import Scene

from maple_mate.bot.canvas import SCALE

OUT = Path(__file__).resolve().parent


def frames_of(s, n):
    fin, gho = s.frame(1.0), s.frame(0, ghost=True)
    both = Image.new("RGB", (fin.width, fin.height * 2))
    both.paste(fin)
    both.paste(gho, (0, fin.height))
    pal = both.quantize(255, dither=0)
    F, G = (i.quantize(palette=pal, dither=0) for i in (fin, gho))
    r = 9 if not s.cells else 7
    R = r * SCALE
    mask = Image.new("L", (2 * R, 2 * R))
    ImageDraw.Draw(mask).ellipse([0, 0, 2 * R - 1, 2 * R - 1], fill=255)
    out = [G]
    for k in range(1, n):
        u = 1 - (1 - k / n) ** 1.6
        im = G.copy()
        for i in range(s.n):
            seg = s.rows[i][0] if s.rows[i] else []
            if not seg:
                continue
            left, _, rt, _ = s._plot(i)
            y = s._at(i)[1]
            cut = left + (rt - left) * u
            if cut <= seg[0][0]:
                continue
            box = (
                round((left - 12) * SCALE),
                round(y * SCALE),
                round(cut * SCALE),
                round((y + s.row_h) * SCALE),
            )
            im.paste(F.crop(box), box[:2])
            hy = next(
                (
                    a[1] + (b[1] - a[1]) * (cut - a[0]) / (b[0] - a[0])
                    for a, b in zip(seg, seg[1:])
                    if a[0] <= cut <= b[0]
                ),
                seg[-1][1],
            )
            ex, ey = (round(v * SCALE) for v in seg[-1][:2])
            hx, hy = round(cut * SCALE), round(hy * SCALE)
            im.paste(F.crop((ex - R, ey - R, ex + R, ey + R)), (hx - R, hy - R), mask)
        out.append(im)
    return out + [F], fin


def gif(s, name, n=20, ms=80):
    """한 번 그려지고 멈춘다. 반복 정보(loop)를 넣지 않고, 마지막 장의 시간은 GIF 의 최댓값이다."""
    q, _ = frames_of(s, n)
    q[0].save(
        OUT / f"{name}.gif",
        save_all=True,
        append_images=q[1:],
        duration=[600] + [ms] * (n - 1) + [655350],
    )


def png(s, name):
    out = io.BytesIO()
    s.frame().quantize(200).save(out, "PNG", optimize=True)
    (OUT / f"{name}.png").write_bytes(out.getvalue())


def monday(people):
    """주간 그래프의 예. 첫 월요일(1/11)로 날짜만 옮긴다."""
    move = date(2027, 1, 11) - S.TODAY
    return [(*p[:3], [(d + move, v) for d, v in p[3]], p[4]) for p in people]


STALE = "12월 28일 09:40 기준 · 지금 값이 아니에요"

if __name__ == "__main__":
    for key in ("wide5", "close5", "wide10", "close2"):
        png(Scene(S.people(key), period=30), f"{key}-30")
    png(Scene(monday(S.people("close5", 7)), period=7), "weekly-7")
    gif(Scene(monday(S.people("close5", 7)), period=7), "weekly-7")
    gif(Scene(S.people("wide5"), period=30), "wide5-30")
    png(Scene(S.people("close10"), period=30, mine=4), "close10-30")
    gif(Scene(S.people("close10"), period=30, mine=4), "close10-30")
    png(
        Scene(S.tied5(), period=30, tied=(1, 2), chal=(3,)),
        "edge-tied-challengers",
    )
    png(Scene(S.people("close10"), period=30, first=11, mine=7), "edge-page-2")
    png(Scene(S.edge5(), period=30, mine=0, badge=STALE), "edge-long-name-no-face")
    png(Scene(S.edge10(), period=30, mine=0, badge="챌린저스"), "edge-10-challengers")
    png(Scene(S.two_days(), period=7, mine=1), "edge-two-days")
    png(Scene(S.one(), period=30), "edge-one")
    png(Scene(S.outlier5(), period=30), "edge-one-far")
