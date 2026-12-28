"""넥슨 계약 테스트 — 봇이 쓰는 엔드포인트마다 1건 (#165). 실제 넥슨을 한 번에 70번쯤 부른다.

기본 비활성(`-m 'not live'`). `NEXON_CONTRACT_KEY`가 환경에 없으면 건너뛴다. 실행:
    read -rs NEXON_CONTRACT_KEY && export NEXON_CONTRACT_KEY
    uv run pytest -m live tests/test_nexon_live.py

`CONTRACT_REPORT`에 경로가 있으면 결과를 JSON 으로 쓴다(.github/workflows/nexon-contract.yml).
실패 문구가 공개되므로 `pytest.fail(…, pytrace=False)`만 쓴다. assert 는 받은 값을 찍는다.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from tests import nexon_contract as contract

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def results() -> dict[str, dict]:
    key = os.environ.get("NEXON_CONTRACT_KEY", "").strip()
    if not key:
        pytest.skip("NEXON_CONTRACT_KEY 없음")
    report = os.environ.get("CONTRACT_REPORT")
    found = asyncio.run(contract.run(key, wait=300 if report else 0))
    if report:
        Path(report).write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
    return {r["name"]: r for r in found}


@pytest.mark.parametrize("name", [e.name for e in contract.ENDPOINTS])
def test_contract(results, name):
    result = results[name]
    reason = f"{name}: {', '.join(result['detail'])} (쓰는 곳: {result['used']})"
    if result["status"] == contract.BROKEN:
        pytest.fail(reason, pytrace=False)
    if result["status"] == contract.UNSEEN:
        pytest.skip(reason)
