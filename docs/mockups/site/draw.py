"""사이트 시안의 카드와 PNG (#134). 이름과 수치는 지어낸 값이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/site/draw.py

시안의 원본은 HTML 과 site.css 다. 이 폴더를 만든 환경에는 브라우저가 없어, 두 파일을 읽어 Pillow 로
그린다. site.css 가 쓰는 규칙만 안다. 글꼴은 Pretendard 대신 나눔바른고딕이라 줄바꿈이 조금 다를 수 있다.
그리면서 글자의 대비와 가로 넘침도 확인하고, 어긋나면 멈춘다.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field, replace
from functools import cache
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont

from scripts.card_gallery import SAMPLES, _podium, _stand

HERE = Path(__file__).parent
FONTS = Path("/usr/share/fonts/truetype/nanum")
PAGES = {
    "home": "index",
    "getting-started": "getting-started",
    "commands": "commands",
    "privacy": "privacy",
}
DESKTOP, MOBILE = 1280, 360
CARDS = {
    "level": "레벨, 1위 있음",
    "item": "아이템, 두 명",
    "news": "소식, 역전",
    "characters": "캐릭터 목록, 3명",
    "scheduler": "스케줄러 홈, 3명",
}


def cards() -> None:
    folder = HERE / "cards"
    folder.mkdir(exist_ok=True)
    first = replace(_stand(1), owner="민지")  # 1위의 별명만 바꾼다
    gif = _podium(_stand(2, mine=True), first, _stand(3))
    (folder / "compare.gif").write_bytes(gif)
    still = Image.open(io.BytesIO(gif)).convert("RGB")
    still.save(folder / "compare.png", optimize=True)
    for name, sample in CARDS.items():
        (folder / f"{name}.png").write_bytes(SAMPLES[sample]())


# ── HTML 과 CSS 읽기 ─────────────────────────────────────────────────────────

INLINE = {"a", "code", "strong", "small", "b", "span", "br"}
INHERITED = ("color", "font-size", "font-weight", "line-height", "text-align")
VOID = {"meta", "link", "img", "source", "br"}
SKIP = {"head", "script", "source"}


@dataclass(eq=False)
class Node:
    tag: str
    attrs: dict
    parent: Node | None = None
    kids: list = field(default_factory=list)
    css: dict = field(default_factory=dict)

    @property
    def classes(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    def find(self, wanted):
        for kid in self.kids:
            if isinstance(kid, Node):
                if wanted(kid):
                    yield kid
                yield from kid.find(wanted)


class Reader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = self.at = Node("root", {})

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.at)
        self.at.kids.append(node)
        if tag not in VOID:
            self.at = node

    def handle_endtag(self, tag):
        self.at = self.at.parent

    def handle_data(self, data):
        if data.strip() or (data == " " and self.at.kids):
            self.at.kids.append(re.sub(r"\s+", " ", data))


def rules(width: int, dark: bool) -> list[tuple[str, dict]]:
    """이 폭과 밝기에서 살아 있는 규칙. 누름과 초점 같은 상태는 뺀다."""
    text = ""
    for path in (Path("site/app/tokens.css"), HERE / "site.css"):
        text += re.sub(r"/\*.*?\*/|@import[^;]+;", "", path.read_text(), flags=re.S)

    def media(m):
        return m[2] if width <= int(m[1]) else ""

    pattern = r"@media \(max-width: (\d+)px\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}"
    found = []
    for selectors, body in re.findall(
        r"([^{}]+)\{([^{}]*)\}", re.sub(pattern, media, text)
    ):
        pairs = dict(re.findall(r"([\w-]+)\s*:\s*([^;]+);", body + ";"))
        for one in (s.strip() for s in selectors.split(",")):
            if dark or not one.startswith(".dark"):
                found.append((one, pairs))
    return found


def hits(node: Node, selector: str) -> bool:
    def simple(n: Node, part: str) -> bool:
        first = part.endswith(":first-child")
        part = part.removesuffix(":first-child")
        if ":" in part or first and n.parent.kids[0] is not n:
            return False
        tag, *classes = part.split(".")
        return (tag in ("", "*", n.tag)) and all(c in n.classes for c in classes)

    *above, last = selector.split()
    if not simple(node, last):
        return False
    up = node.parent
    for part in reversed(above):
        while up and not simple(up, part):
            up = up.parent
        if not up:
            return False
        up = up.parent
    return True


def weight(selector: str) -> tuple[int, int]:
    return selector.count(".") + selector.count(":"), len(
        re.findall(r"(^|\s)\w", selector)
    )


SIDES = ("top", "right", "bottom", "left")


def cascade(node: Node, sheet, tokens) -> None:
    css: dict[str, str] = {}
    for selector, pairs in sorted(
        ((s, p) for s, p in sheet if hits(node, s)), key=lambda r: weight(r[0])
    ):
        for name, value in pairs.items():
            if name in ("padding", "margin"):
                parts = value.split()
                parts += parts[len(parts) - 2 :] if len(parts) in (2, 3) else []
                parts = (parts * 4)[:4] if len(parts) < 4 else parts[:4]
                if len(value.split()) == 3:
                    a, b, c = value.split()
                    parts = [a, b, c, b]
                css |= {f"{name}-{s}": v for s, v in zip(SIDES, parts, strict=True)}
            elif name == "border":
                css |= {f"border-{s}": value for s in SIDES}
            elif name == "border-color":
                for side in SIDES:
                    css[f"border-{side}"] = f"1px solid {value}"
            else:
                css[name] = value
    parent = node.parent.css if node.parent else {}
    scope = parent.get("vars", tokens) | {k: v for k, v in css.items() if k[:2] == "--"}

    def solve(value: str) -> str:
        while "var(" in value:
            value = re.sub(r"var\((--[\w-]+)\)", lambda m: scope[m[1]], value)
        return value

    css = {k: solve(v) for k, v in css.items()}
    size = css.get("font-size", "")
    if size.endswith("em"):
        css["font-size"] = str(float(size[:-2]) * num(parent["font-size"]))
    for name in INHERITED:
        if name not in css and name in parent:
            css[name] = parent[name]
    css["vars"] = scope
    css["ground"] = css.get("background", parent.get("ground", "white"))
    node.css = css
    for kid in node.kids:
        if isinstance(kid, Node) and kid.tag not in SKIP:
            cascade(kid, sheet, tokens)


def num(value, whole: float = 0) -> float:
    value = str(value)
    if value.endswith("%"):
        return float(value[:-1]) * whole / 100
    return float(value.removesuffix("px"))


# ── 배치. 그릴 것은 (종류, x, y, 폭, 높이, 값)이고 좌표는 부른 쪽 기준이다 ──────


@cache
def font(size: float, bold: bool, scale: int):
    name = "NanumBarunGothicBold.ttf" if bold else "NanumBarunGothic.ttf"
    return ImageFont.truetype(str(FONTS / name), round(size * scale))


def is_bold(css) -> bool:
    return css.get("font-weight", "400") in ("700", "bold")


def wide(text: str, css) -> float:
    return font(num(css["font-size"]), is_bold(css), 4).getlength(text) / 4


def move(ops, dx, dy):
    return [(kind, x + dx, y + dy, *rest) for kind, x, y, *rest in ops]


def edges(css, name: str, whole: float) -> list[float]:
    found = []
    for side in SIDES:
        value = css.get(f"{name}-{side}", "0")
        found.append(0 if value == "auto" else num(value.split()[0], whole))
    return found


def words(node: Node, css=None, box=None):
    """글을 띄어쓰기 단위로 나눈다. 한글은 띄어쓰기에서만 줄을 바꾼다(keep-all)."""
    css = css or node.css
    for kid in node.kids:
        if isinstance(kid, str):
            for part in re.split(r"( )", kid):
                if part:
                    yield part, css, box
        elif kid.tag == "br":
            yield "\n", css, None
        elif kid.css.get("display") != "none":
            chip = kid if kid.tag == "code" else box
            if chip:
                yield "".join(kid.kids), kid.css, chip
            else:
                yield from words(kid, kid.css, box)


def lines(node: Node, width: float):
    """한 줄 = [(x, 글, css, 칩)]. 칩과 붙은 조사는 함께 넘어간다."""
    rows, row, x = [], [], 0.0
    glued: list = []

    def flush():
        nonlocal row, x, glued
        size = sum(w for *_, w in glued)
        if row and x + size > width + 0.5:
            rows.append(row)
            row, x = [], 0.0
        for text, css, chip, w in glued:
            if w > width:  # 주소처럼 한 줄보다 긴 말은 글자에서 나눈다
                for letter in text:
                    step = wide(letter, css)
                    if x + step > width:
                        rows.append(row)
                        row, x = [], 0.0
                    row.append((x, letter, css, None))
                    x += step
                continue
            row.append((x, text, css, chip))
            x += w
        glued = []

    for text, css, chip in words(node):
        if text == "\n":
            flush()
            rows.append(row)
            row, x = [], 0.0
        elif text == " " and not chip:
            flush()
            if row:
                x += wide(" ", css)
        else:
            glued.append((text, css, chip, wide(text, css) + (16 if chip else 0)))
    flush()
    return [*rows, row] if row else rows


def write(node: Node, width: float):
    css, ops, y, used = node.css, [], 0.0, 0.0
    size = num(css["font-size"])
    height = size * num(css["line-height"])
    for row in lines(node, width):
        right = max(
            (x + wide(t, c) + (16 if b else 0) for x, t, c, b in row), default=0
        )
        used = max(used, right)
        for x, text, own, chip in row:
            if chip:
                tall = num(own["font-size"]) * 1.22 + 4
                shape = (x, y + (height - tall) / 2, wide(text, own) + 16, tall)
                ops.append(("box", *shape, own))
                x += 8
            ops.append(
                ("text", x, y + height / 2, wide(text, own), height, (text, own))
            )
        y += height
    return used, y, ops


def kids_of(node: Node) -> list[Node]:
    """보이는 자식. 글이 섞인 자리는 이름 없는 상자로 감싼다."""
    found: list[Node] = []
    for kid in node.kids:
        if isinstance(kid, Node):
            if kid.tag not in SKIP and kid.css.get("display") != "none":
                found.append(kid)
        elif kid.strip():
            css = {
                k: node.css[k] for k in (*INHERITED, "ground", "vars") if k in node.css
            }
            found.append(Node("text", {}, node, [kid.strip()], css))
    return found


def columns(template: str, width: float, gap: float) -> list[float]:
    template = re.sub(
        r"repeat\((\d+), ([^)]+)\)", lambda m: f"{m[2]} " * int(m[1]), template
    )
    parts = template.split()
    left = width - gap * (len(parts) - 1)
    left -= sum(num(p) for p in parts if p.endswith("px"))
    total = sum(float(p[:-2]) for p in parts if p.endswith("fr"))
    return [num(p) if p.endswith("px") else left * float(p[:-2]) / total for p in parts]


def lay(node: Node, avail: float, fit: bool = False):
    """(폭, 높이, 그릴 것). 바깥 여백까지 센다. fit 이면 내용만큼만 넓다."""
    css = node.css
    mt, mr, mb, ml = edges(css, "margin", avail)
    pt, pr, pb, pl = edges(css, "padding", avail)
    bt, br, bb, bl = edges(css, "border", avail)
    width = avail - ml - mr
    cell = node.tag in ("td", "th")  # 폭과 아래 선은 줄(tr)이 정한다
    if cell:
        bb = 0
    elif "width" in css and css["width"] != "100%":
        width, fit = num(css["width"], avail), False
    if "max-width" in css and css["max-width"] != "100%":
        width = min(width, num(css["max-width"]))
    if css.get("margin-left") == "auto":
        ml = (avail - width) / 2
    inner = width - pl - pr - bl - br
    display = css.get("display", "block")
    gap = num(css.get("gap", "0"))
    ops: list = []

    if node.tag == "img":
        w, h = num(node.attrs["width"]), num(node.attrs["height"])
        width = width if "width" in css else min(w, width)
        used, high = width, width * h / w
        ops = [("image", 0, 0, used, high, (node.attrs["src"], css))]
    elif node.tag == "tr":
        first = num(css["vars"]["--first"], inner)
        cells = [
            lay(k, w)
            for k, w in zip(kids_of(node), (first, inner - first), strict=True)
        ]
        used, high = inner, max(h for _, h, _ in cells)
        for x, (_, _, own) in zip((0, first), cells, strict=True):
            ops += move(own, x, 0)
        ops.append(
            ("box", 0, high - 1, inner, 1, {"background": css["vars"]["--border"]})
        )
    elif display == "grid":
        widths = columns(css["grid-template-columns"], inner, gap)
        used, high, kids = inner, 0.0, kids_of(node)
        for start in range(0, len(kids), len(widths)):
            row = [lay(k, w) for k, w in zip(kids[start:], widths, strict=False)]
            tall, x = max(h for _, h, _ in row), 0.0
            high += gap if start else 0
            for (_, h, own), w in zip(row, widths, strict=False):
                down = (tall - h) / 2 if css.get("align-items") == "center" else 0
                ops += move(own, x, high + down)
                x += w + gap
            high += tall
    elif display == "flex" and css.get("flex-direction") != "column":
        rows, row, x = [], [], 0.0
        for kid in kids_of(node):
            if kid.css.get("width") == "100%":
                part = lay(kid, inner)
            else:
                natural = lay(kid, 9999, True)[0]
                room = inner - x if css.get("flex-wrap") != "wrap" else inner
                part = lay(kid, min(natural + 0.1, room), True)
            if row and css.get("flex-wrap") == "wrap" and x + part[0] > inner + 0.5:
                rows, row, x = [*rows, row], [], 0.0
            row.append(part)
            x += part[0] + gap
        rows.append(row)
        used = max(sum(w for w, *_ in r) + gap * (len(r) - 1) for r in rows)
        high = 0.0
        if "min-height" in css:
            pad = num(css["min-height"]) - pt - pb - bt - bb
            tallest = max(h for r in rows for _, h, _ in r)
            high = max(0.0, (pad - tallest) / 2) if len(rows) == 1 else 0.0
        spare = 0 if fit else inner - used
        for i, row in enumerate(rows):
            tall, start = max(h for _, h, _ in row), 0.0
            high += gap if i else 0
            place = css.get("justify-content")
            step = (
                spare / (len(row) - 1)
                if place == "space-between" and len(row) > 1
                else 0
            )
            start = spare / 2 if place == "center" else 0.0
            for w, h, own in row:
                ops += move(own, start, high + (tall - h) / 2)
                start += w + gap + step
            high += tall
    elif (
        all(isinstance(k, str) or k.tag in INLINE for k in node.kids)
        and display != "flex"
    ):
        used, high, ops = write(node, inner)
    else:
        used = high = 0.0
        for i, kid in enumerate(kids_of(node)):
            narrow = css.get("align-items") == "start"
            w, h, own = lay(kid, inner, fit or narrow)
            high += gap if i and display == "flex" else 0
            if kid.tag == "li" and "none" not in css.get("list-style", ""):
                sign = f"{i + 1}." if node.tag == "ol" else "•"
                line = num(kid.css["font-size"]) * num(kid.css["line-height"])
                at = -wide(sign, kid.css) - 7
                ops.append(("text", at, high + line / 2, 0, line, (sign, kid.css)))
            ops += move(own, 0, high)
            used, high = max(used, w), high + h

    if fit and node.tag != "img":
        width = min(width, used + pl + pr + bl + br)
    height = max(high + pt + pb + bt + bb, num(css.get("min-height", "0")))
    ops = move(ops, pl + bl, pt + bt)
    if not cell and ("background" in css or any((bt, br, bb, bl))):
        ops.insert(0, ("box", 0, 0, width, height, css))
    if "data-focus" in node.attrs:
        ops.append(("focus", 0, 0, width, height, css))
    return width + ml + mr, height + mt + mb, move(ops, ml, mt)


# ── 그리기와 확인 ────────────────────────────────────────────────────────────


def light(color: str) -> float:
    parts = [c / 255 for c in ImageColor.getrgb(color)[:3]]
    r, g, b = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one: str, two: str) -> float:
    low, high = sorted((light(one), light(two)))
    return (high + 0.05) / (low + 0.05)


@cache
def picture(src: str) -> Image.Image:
    return Image.open(HERE / src.replace("compare.gif", "compare.png")).convert("RGBA")


def paint(
    page: str, width: int, dark: bool, scale: int, focus: str = ""
) -> Image.Image:
    reader = Reader()
    reader.feed((HERE / f"{PAGES[page]}.html").read_text())
    html = next(reader.root.find(lambda n: n.tag == "html"))
    html.parent = None
    body = next(html.find(lambda n: n.tag == "body"))
    body.kids = [k for k in body.kids if "skip" not in getattr(k, "classes", [])]
    for node in html.find(lambda n: focus and focus in n.classes):
        node.attrs["data-focus"] = ""
    sheet = rules(width, dark)
    tokens: dict[str, str] = {}
    for selector, pairs in sheet:
        if selector in (":root", ".dark"):
            tokens |= {k: v for k, v in pairs.items() if k[:2] == "--"}
    cascade(body, sheet, tokens)
    _, height, ops = lay(body, width)

    image = Image.new("RGB", (width * scale, round(height * scale)))
    draw = ImageDraw.Draw(image)
    where = f"{page} {width} {'어두운' if dark else '밝은'} 화면"
    for kind, x, y, w, h, value in ops:
        assert x >= -0.5 and x + w <= width + 1, f"{where}: 가로로 넘침 {value}"
        area = tuple(round(v * scale) for v in (x, y, x + w, y + h))
        if kind == "text":
            text, css = value
            size = num(css["font-size"])
            ratio = contrast(css["color"], css["ground"])
            need = 3 if size >= 24 or (is_bold(css) and size >= 18.66) else 4.5
            assert ratio >= need, f"{where}: 대비 {ratio:.2f} '{text}'"
            face = font(size, is_bold(css), scale)
            draw.text(area[:2], text, css["color"], face, anchor="lm")
            if css.get("text-decoration") == "underline":
                under = round((y + size * 0.62) * scale)
                draw.line((area[0], under, area[2], under), css["color"], scale)
        elif kind == "image":
            src, css = value
            box = (area[2] - area[0], area[3] - area[1])
            shot = picture(src).resize(box, Image.LANCZOS)
            mask = Image.new("L", box)
            radius = num(css.get("border-radius", "0")) * scale
            ImageDraw.Draw(mask).rounded_rectangle(
                (0, 0, box[0] - 1, box[1] - 1), radius, 255
            )
            flat = image.crop(area).convert("RGBA")
            both = Image.composite(Image.alpha_composite(flat, shot), flat, mask)
            image.paste(both.convert("RGB"), area[:2])
        elif kind == "focus":
            out = 5 * scale
            grown = (area[0] - out, area[1] - out, area[2] + out, area[3] + out)
            draw.rounded_rectangle(
                grown, 15 * scale, None, value["vars"]["--teal"], 3 * scale
            )
        else:
            right, bottom = max(area[0], area[2] - 1), max(area[1], area[3] - 1)
            lined = [s for s in SIDES if f"border-{s}" in value]
            color = value[f"border-{lined[0]}"].split()[-1] if lined else None
            if len(lined) == 4:
                radius = num(value.get("border-radius", "0")) * scale
                draw.rounded_rectangle(
                    (*area[:2], right, bottom),
                    radius,
                    value["background"],
                    color,
                    scale,
                )
                continue
            radius = num(value.get("border-radius", "0")) * scale
            if "background" in value:
                draw.rounded_rectangle(
                    (*area[:2], right, bottom), radius, value["background"]
                )
            for side in lined:
                at = area[1] if side == "top" else area[3] - scale
                draw.rectangle((area[0], at, right, at + scale - 1), color)
    return image


def beside(shots: list[Image.Image], gap: int) -> Image.Image:
    wide_, tall = (
        sum(s.width for s in shots) + gap * (len(shots) - 1),
        max(s.height for s in shots),
    )
    sheet = Image.new("RGB", (wide_, tall), "#808080")
    x = 0
    for shot in shots:
        sheet.paste(shot, (x, 0))
        x += shot.width + gap
    return sheet


def main() -> None:
    cards()
    for page in PAGES:
        for name, width, scale in (("desktop", DESKTOP, 1), ("mobile", MOBILE, 2)):
            both = [paint(page, width, dark, scale) for dark in (False, True)]
            beside(both, 24 * scale).save(HERE / f"{page}-{name}.png", optimize=True)
    focused = [paint("home", DESKTOP, dark, 1, "main") for dark in (False, True)]
    beside([f.crop((0, 0, 640, 620)) for f in focused], 24).save(HERE / "focus.png")


if __name__ == "__main__":
    main()
