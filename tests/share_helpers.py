"""공유 링크 테스트의 지어낸 저장소 (#367). 실제 저장소는 부르지 않는다."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from maple_mate.config import ShareBucket
from maple_mate.share.picture import Share
from maple_mate.share.storage import Storage, sign

BUCKET = ShareBucket(
    "https://objects.example.com", "mate-share", "auto", "fake-id", "fake-sign"
)
HIDDEN = (*vars(BUCKET).values(), "objects.example.com")  # 로그에 나오면 안 되는 것
FILES = ("card.png", "info.json", "preview.png")


def share(
    *friends: int, hidden: bool = False, characters: tuple[tuple[int, str], ...] = ()
) -> Share:
    return Share(
        b"card",
        b"preview",
        title="지우 님은 전투력 2위예요",
        description="친구 3명의 비교예요",
        alt="전투력. 1위 친구 4억대",
        friends=friends,
        characters=characters,
        hidden=hidden,
    )


class FakeBucket:
    """서명이 맞는 요청만 받는 S3. before 는 요청을 받은 때 그 사이에 생기는 일이다."""

    def __init__(self) -> None:
        self.files: dict[str, tuple[str, bytes]] = {}  # 이름 → (형식, 내용)
        self.asked: list[tuple[str, str]] = []  # (방법, 파일 이름)
        self.failure: Exception | int | None = None
        self.before: Callable[[str, str], Awaitable[None]] | None = None
        self.storage = Storage(BUCKET, transport=httpx.MockTransport(self._answer))

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        host = urlsplit(str(request.url)).netloc
        assert host == request.headers["host"] == "mate-share.objects.example.com"
        signed = request.headers["authorization"]
        names = signed.split("SignedHeaders=")[1].split(",")[0].split(";")
        assert {"host", "x-amz-date", "x-amz-content-sha256"} <= {*names}
        digest = hashlib.sha256(request.content).hexdigest()
        assert request.headers["x-amz-content-sha256"] == digest
        path = request.url.raw_path.decode()
        headers = {name: request.headers[name] for name in names}
        assert signed == sign(BUCKET, request.method, path, headers, digest)

        name = path.removeprefix("/")
        self.asked.append((request.method, name.rsplit("/")[-1]))
        if self.before is not None:
            await self.before(request.method, name)
        if isinstance(self.failure, Exception):
            raise self.failure
        if self.failure is not None:
            return httpx.Response(self.failure, text=f"<Error>{name}</Error>")
        if request.method == "PUT":
            self.files[name] = (request.headers["content-type"], request.content)
            return httpx.Response(200)
        assert request.method == "DELETE"
        self.files.pop(name, None)
        return httpx.Response(204)

    def of(self, code: str) -> set[str]:
        """그 링크에 남은 파일."""
        start = f"s/{code}/"
        return {n.removeprefix(start) for n in self.files if n.startswith(start)}


def nothing_secret(caplog, *codes: str) -> bool:
    """로그에 저장소의 주소, 이름, 키, 링크의 코드가 없다. httpx 의 줄은 `main` 이 끈다."""
    said = [r for r in caplog.records if not r.name.startswith("http")]
    text = "\n".join(logging.Formatter().format(record) for record in said)
    return not any(w in text for w in (*HIDDEN, *codes) if w != BUCKET.region)
