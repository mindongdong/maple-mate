"""공유 링크의 파일을 두는 저장소 (S3 호환, #367). 올리기와 지우기만 한다.

서명은 AWS Signature Version 4(한 번에 보내는 본문)다. 저장소의 주소, 이름, 키와 파일 이름은 오류의 글에 넣지
않는다. 파일 이름에 링크의 코드가 있다.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx

from ..config import ShareBucket

TIMEOUT = 10.0  # 한 요청을 기다리는 시간(초)


class StorageError(Exception):
    """저장소가 받지 않았거나 답하지 않았다. 글은 응답 코드나 오류의 이름뿐이다."""


class NoAnswer(StorageError):
    """저장소에 닿지 못했거나 제때 답이 없다."""


def sign(
    bucket: ShareBucket, method: str, path: str, headers: Mapping[str, str], digest: str
) -> str:
    """Authorization 머리글. path 는 이미 인코딩한 것이고, headers 는 모두 서명한다.

    headers 에는 소문자 이름으로 `host` 와 `x-amz-date` 가 있어야 한다. digest 는 본문의 SHA-256 이다.
    """
    names = ";".join(sorted(headers))
    lines = [f"{name}:{headers[name]}" for name in sorted(headers)]
    request = "\n".join([method, path, "", *lines, "", names, digest])
    at = headers["x-amz-date"]
    scope = f"{at[:8]}/{bucket.region}/s3/aws4_request"
    hashed = hashlib.sha256(request.encode()).hexdigest()
    key = f"AWS4{bucket.secret_access_key}".encode()
    for part in (*scope.split("/"), f"AWS4-HMAC-SHA256\n{at}\n{scope}\n{hashed}"):
        key = hmac.digest(key, part.encode(), "sha256")
    credential = f"{bucket.access_key_id}/{scope}"
    return (
        f"AWS4-HMAC-SHA256 Credential={credential},"
        f"SignedHeaders={names},Signature={key.hex()}"
    )


class Storage:
    def __init__(
        self, bucket: ShareBucket, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._bucket = bucket
        endpoint = bucket.endpoint.removeprefix("https://").rstrip("/")
        self._host = f"{bucket.name}.{endpoint}"
        self._client = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def put(self, name: str, body: bytes, content_type: str) -> None:
        await self._send("PUT", name, body, {"content-type": content_type})

    async def delete(self, name: str) -> None:
        """없는 파일이어도 된다. 저장소는 그때도 204 로 답한다."""
        await self._send("DELETE", name, b"", {})

    async def _send(
        self, method: str, name: str, body: bytes, headers: dict[str, str]
    ) -> None:
        """name 은 영문, 숫자, `-_./` 뿐이라 인코딩하지 않는다."""
        digest = hashlib.sha256(body).hexdigest()
        headers |= {
            "host": self._host,
            "x-amz-content-sha256": digest,
            "x-amz-date": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        }
        path = f"/{name}"
        signature = sign(self._bucket, method, path, headers, digest)
        try:
            response = await self._client.request(
                method,
                f"https://{self._host}{path}",
                content=body,
                headers=headers | {"authorization": signature},
            )
        except httpx.HTTPError as exc:
            raise NoAnswer(type(exc).__name__) from None
        # 404 도 실패다. 없는 파일이 아니라 없는 저장소라는 답이다
        if response.status_code not in (200, 204):
            raise StorageError(str(response.status_code))
