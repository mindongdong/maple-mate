"""디자인 토큰 읽기 (#96). 값의 유일한 출처는 사이트와 같이 쓰는 `site/app/tokens.css` 다.

`--card-` 로 시작하는 줄만 읽는다. 이름과 쓰는 곳은 `DESIGN.md` 에 있다.
"""

from __future__ import annotations

import re
from pathlib import Path

RGB = tuple[int, int, int]

_CSS = Path(__file__).resolve().parents[2] / "site" / "app" / "tokens.css"


def read(path: Path) -> tuple[dict[str, RGB], dict[str, int]]:
    """CSS → (색, 픽셀 값). 이름은 `--card-` 를 뺀 것. 읽을 수 없는 값이면 ValueError."""
    css = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
    colors: dict[str, RGB] = {}
    sizes: dict[str, int] = {}
    for name, value in re.findall(r"--card-([\w-]+)\s*:\s*([^;]+);", css):
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            red, green, blue = bytes.fromhex(value[1:])
            colors[name] = (red, green, blue)
        elif re.fullmatch(r"\d+px", value):
            sizes[name] = int(value[:-2])
        else:
            raise ValueError(f"읽을 수 없는 토큰 값: --card-{name}: {value}")
    return colors, sizes


COLOR, PX = read(_CSS)
