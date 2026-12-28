"""최고 프리셋 전투력 계산 점검 — 패치 뒤 직업별로 계산이 되는지 확인(ADR-0032).

종합 랭킹에서 직업마다 활성 캐릭터 몇 명을 뽑아 `estimate_best_power` 를 돌리고, 계산 성공률과
실패 사유만 출력한다(닉네임·ocid 는 출력하지 않음). 실패가 특정 사유로 몰리면 그 규칙을 고친다.

실행: NEXON_APP_KEY=... uv run python -m scripts.check_combat_power [--pages 60,400,1500] [--per-job 2]
1명당 넥슨 ≈16콜. 개발 단계 키(1,000회/일)라면 --per-job 1 과 페이지 수를 줄여 쓴다.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from maple_mate.character.service import fetch_best_power
from maple_mate.nexon.client import KST, NexonClient
from maple_mate.nexon.errors import NexonAPIError
from maple_mate.registration.realm import is_challengers


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", default="60,400,1500")
    parser.add_argument("--per-job", type=int, default=2)
    args = parser.parse_args()

    today = datetime.now(KST).date()
    ranking_date = (today - timedelta(days=2)).isoformat()
    names: dict[str, list[str]] = defaultdict(list)
    results: Counter = Counter()
    throttle = float(os.environ.get("NEXON_THROTTLE") or 0.25)
    async with NexonClient(os.environ["NEXON_APP_KEY"], throttle=throttle) as nexon:
        for page in args.pages.split(","):
            ranking = await nexon._request(
                "maplestory/v1/ranking/overall", date=ranking_date, page=page
            )
            for row in ranking["ranking"]:
                job = row["sub_class_name"] or row["class_name"]
                if not is_challengers(row["world_name"]):
                    names[job].append(row["character_name"])
        for job, candidates in sorted(names.items()):
            done = 0
            for name in candidates[: args.per_job * 3]:
                if done == args.per_job:
                    break
                try:
                    ocid = await nexon.get_ocid(name)
                    if (await nexon.character_basic(ocid))["access_flag"] == "false":
                        continue
                    best = await fetch_best_power(nexon, ocid, today)
                except NexonAPIError as exc:
                    print(f"{job}: 조회 실패 {exc}")
                    continue
                done += 1
                results["성공" if best.estimated else "실패"] += 1
                if not best.estimated:
                    print(f"{job}: {best.issue}")
    print(f"직업 {len(names)}개 · {dict(results)}")


if __name__ == "__main__":
    asyncio.run(main())
