"""문의 테스트가 함께 쓰는 가짜 GitHub 비공개 레포와 디스코드 (#161). 글과 ID 는 모두 지어낸 값이다."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx

from maple_mate.config import Cs

REPO = "someone/private-cs"
CONFIG = Cs(token="fake-token", repo=REPO, channel_id=900)


def config(cs: Cs | None = CONFIG) -> SimpleNamespace:
    return SimpleNamespace(cs=cs)


class GitHub:
    """비공개 레포의 이슈. down 이면 답하지 않고, readonly 면 쓰기를 거절한다."""

    def __init__(self) -> None:
        self.issues: list[dict] = []
        self.private = True
        self.down = self.readonly = False
        self.calls: list[tuple[str, str]] = []

    def add(self, body: str, *labels: str, at: datetime | None = None) -> dict:
        issue = {
            "number": len(self.issues) + 1,
            "title": "문의",
            "body": body,
            "state": "open",
            "labels": [{"name": name} for name in labels],
            "created_at": f"{at or datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}",
        }
        self.issues.append(issue)
        return issue

    def labels(self, number: int) -> list[str]:
        return [label["name"] for label in self.issues[number - 1]["labels"]]

    def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer fake-token"
        path = request.url.path.removeprefix(f"/repos/{REPO}")
        self.calls.append((request.method, path))
        if self.down:
            raise httpx.ConnectError("no route to secret.host", request=request)
        if request.method != "GET" and self.readonly:
            return httpx.Response(403, json={"message": "no"})
        if path == "":
            return httpx.Response(200, json={"private": self.private})
        if request.method == "GET":
            wanted = set(request.url.params["labels"].split(","))
            state = request.url.params["state"]
            found = [
                issue
                for issue in reversed(self.issues)
                if wanted <= {label["name"] for label in issue["labels"]}
                and state in ("all", issue["state"])
            ]
            return httpx.Response(200, json=found[:100])
        body = json.loads(request.content)
        if request.method == "POST":
            issue = self.add(body["body"], *body["labels"])
            issue["title"] = body["title"]
            return httpx.Response(201, json=issue)
        issue = self.issues[int(path.rsplit("/", 1)[1]) - 1]
        issue["labels"] = [{"name": name} for name in body.pop("labels")]
        issue.update(body)
        return httpx.Response(200, json=issue)
