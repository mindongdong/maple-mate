"""채널에 올라온 소식을 읽는 테스트 도구 (#298)."""

from __future__ import annotations

from types import SimpleNamespace

CONFIG = SimpleNamespace(card_motion=True)  # 소식 잡이 읽는 설정


def news_in(message: dict) -> list[tuple[str, str]]:
    """보낸 소식의 (첫 줄, 나머지 글). 한 건이면 본문 하나, 묶음이면 임베드마다. 작은 기준 줄은 뺀다."""
    if "embeds" in message:
        assert "content" not in message
        return [(e.title, e.description) for e in message["embeds"]]
    title, *lines = message["content"].split("\n")
    assert title.startswith("**") and title.endswith("**")
    if lines and lines[-1].startswith("-# "):
        lines.pop()
    return [(title[2:-2], "\n".join(lines))]
