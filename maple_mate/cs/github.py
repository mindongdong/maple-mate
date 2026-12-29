"""문의를 두는 GitHub 비공개 레포 (#161). 토큰은 그 레포의 이슈만 읽고 쓴다."""

from __future__ import annotations

import httpx

from ..config import Cs

_TIMEOUT = 10.0
TRANSPORT: httpx.AsyncBaseTransport | None = None  # 테스트가 가짜 GitHub 을 넣는다


class Refused(Exception):
    """GitHub 이 답하지 않았거나 거절했다. 주소와 본문은 글에 넣지 않는다."""


async def _call(cs: Cs, method: str, path: str = "", **kwargs):
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {cs.token}",
        "User-Agent": "maple-mate",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=TRANSPORT) as client:
            url = f"https://api.github.com/repos/{cs.repo}{path}"
            response = await client.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise Refused(type(exc).__name__) from None
    if not response.is_success:
        raise Refused(f"응답 코드 {response.status_code}")
    return response.json()


async def is_private(cs: Cs) -> bool:
    return (await _call(cs, "GET"))["private"] is True


async def find(cs: Cs, *labels: str, state: str = "open") -> list[dict]:
    """라벨이 모두 붙은 이슈. 새것부터 100건까지."""
    params = {"labels": ",".join(labels), "state": state, "per_page": 100}
    return await _call(cs, "GET", "/issues", params=params)


async def add(cs: Cs, title: str, body: str, labels: list[str]) -> None:
    issue = {"title": title, "body": body, "labels": labels}
    await _call(cs, "POST", "/issues", json=issue)


async def change(cs: Cs, number: int, labels: list[str], *, close: bool = False):
    """라벨을 통째로 바꾼다."""
    changed = {"labels": labels} | ({"state": "closed"} if close else {})
    await _call(cs, "PATCH", f"/issues/{number}", json=changed)
