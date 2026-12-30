"""메이플 업적 이름 대조 — `game_achievements.toml` 의 이름이 넥슨 응답과 같은지 본다(#308).

개인 키로 `user/achievement` 를 한 번 부른다. 화면에는 개수, 응답에 없는 목록의 이름, 그것과 글자가
조금 다른 응답의 이름, 한 계정에 두 번 오는 목록의 이름, 응답의 크기와 걸린 시간만 나온다. 키, 계정 식별자, 나머지 업적은
출력하지 않는다.

없는 이름은 틀렸을 수도 있고 그 계정이 아직 이루지 못했을 수도 있다. 글자가 조금 다른 이름이 나오면
게임 화면과 견줘 목록을 고친다. 보스를 많이 잡은 계정으로 돌릴수록 많이 확인된다.

실행: uv run python -m scripts.check_game_achievements
키는 물어볼 때 붙여 넣는다(화면에 보이지 않는다). 환경변수 NEXON_PERSONAL_KEY 로도 받는다.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import os
import sys
import time
from collections import Counter
from difflib import get_close_matches

from maple_mate.news.game_achievements import ACHIEVEMENTS, names_by_account, to_id
from maple_mate.nexon.client import NexonClient
from maple_mate.nexon.errors import NexonAPIError

_SIMILAR = 0.75  # 네 글자 가운데 하나가 다른 것까지


def report(data: object) -> list[str]:
    """넥슨 응답 → 출력할 줄."""
    accounts = names_by_account(data)
    came = {to_id(name): name for listed in accounts for name in listed}
    listed_ids = {item.id for item in ACHIEVEMENTS}
    others = [key for key in came if key not in listed_ids]

    missing, similar = [], 0
    for item in ACHIEVEMENTS:
        if item.id in came:
            continue
        line = f"- {item.name} ({item.what} {item.how})"
        for key in get_close_matches(item.id, others, n=1, cutoff=_SIMILAR):
            line += f" → 응답의 비슷한 이름: {came[key]}"
            similar += 1
        missing.append(line)
    twice = {
        key
        for listed in accounts
        for key, count in Counter(map(to_id, listed)).items()
        if count > 1
    }
    repeated = [f"- {item.name}" for item in ACHIEVEMENTS if item.id in twice]

    total = len(ACHIEVEMENTS)
    lines = [
        f"목록 {total}개: 응답에 있음 {total - len(missing)}개, 없음 {len(missing)}개",
        f"없는 것 가운데 응답에 글자가 조금 다른 이름 {similar}개",
        f"한 계정에 두 번 오는 이름 {len(repeated)}개",
    ]
    if missing:
        lines += ["", "응답에 없는 이름", *missing]
    if repeated:
        lines += ["", "두 번 오는 이름", *repeated]
    if len(missing) == total:
        lines += ["", "이름이 하나도 맞지 않아요. 목록의 이름을 다시 찾아야 해요."]
    return lines


async def main() -> None:
    key = os.environ.get("NEXON_PERSONAL_KEY", "").strip()
    key = key or getpass.getpass("넥슨 개인 API 키(화면에 보이지 않아요): ").strip()
    if not key:
        sys.exit("개인 키가 필요해요.")
    async with NexonClient(key) as nexon:
        try:
            started = time.monotonic()
            data = await nexon.user_achievement(key)
            took = time.monotonic() - started
        except NexonAPIError as exc:
            sys.exit(f"업적을 불러오지 못했어요: {exc.code} (http {exc.http_status})")
    size = len(json.dumps(data, ensure_ascii=False).encode()) / 1024
    print("\n".join([*report(data), "", f"응답 {size:.0f}KB, {took:.1f}초"]))


if __name__ == "__main__":
    asyncio.run(main())
