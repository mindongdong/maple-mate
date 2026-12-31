"""사이트의 카드 그림을 `site/public/shots/` 에 뽑는다. 카드 갤러리의 예시를 그대로 쓴다.

실행(레포 루트):
    uv run python site/scripts/render_demo_shots.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))  # 레포 루트의 scripts 를 읽는다

from scripts.card_gallery import SAMPLES  # noqa: E402

_OUT = _ROOT / "site/public/shots"

# 파일 → 갤러리의 예시 이름
SHOTS = {
    "compare.webp": "사이트, 시상대",
    "level.webp": "레벨, 1위 있음",
    "item.webp": "소개, 아이템",
    "news.webp": "소식, 역전 걷는 그림 없음",
    "characters.webp": "캐릭터 목록, 3명",
    "scheduler.webp": "스케줄러 홈, 3명",
}


def main() -> None:
    for name, sample in SHOTS.items():
        (_OUT / name).write_bytes(SAMPLES[sample]())
    # 움직임 줄이기를 켠 사람과 문서에는 첫 프레임을 보여 준다
    with Image.open(_OUT / "compare.webp") as moving:
        still = io.BytesIO()
        moving.convert("RGB").save(still, "PNG", optimize=True)
    (_OUT / "compare.png").write_bytes(still.getvalue())


if __name__ == "__main__":
    main()
