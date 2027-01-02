"""공유 링크 저장소의 서명과 요청, `SHARE_LINKS` 설정 (#367)."""

from __future__ import annotations

import logging
import traceback

import httpx
import pytest
from cryptography.fernet import Fernet

from maple_mate import main
from maple_mate.compare.fields import luck
from maple_mate.compare.item import SLOTS
from maple_mate.config import Config, ConfigError, ShareBucket
from maple_mate.share import service
from maple_mate.share.models import ShareLink
from maple_mate.share.storage import StorageError, sign

from .share_helpers import BUCKET, HIDDEN, FakeBucket
from .test_config import _VALID

# ── 서명 ────────────────────────────────────────────────────────────────────

# AWS 공식 문서의 예시. 키도 문서에 실린 지어낸 값이다
# https://docs.aws.amazon.com/AmazonS3/latest/API/sig-v4-header-based-auth.html
_EXAMPLE = ShareBucket(
    "https://s3.amazonaws.com",
    "examplebucket",
    "us-east-1",
    "AKIAIOSFODNN7EXAMPLE",
    "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
)
_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_WELCOME = "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072"


@pytest.mark.parametrize(
    ("method", "path", "digest", "extra", "signature"),
    [
        (
            "GET",
            "/test.txt",
            _EMPTY,
            {"range": "bytes=0-9"},
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        ),
        (
            "PUT",
            "/test%24file.text",
            _WELCOME,
            {
                "date": "Fri, 24 May 2013 00:00:00 GMT",
                "x-amz-storage-class": "REDUCED_REDUNDANCY",
            },
            "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
        ),
    ],
    ids=["받기", "올리기"],
)
def test_the_signature_matches_the_examples_of_aws(
    method, path, digest, extra, signature
):
    headers = extra | {
        "x-amz-date": "20130524T000000Z",
        "host": "examplebucket.s3.amazonaws.com",
        "x-amz-content-sha256": digest,
    }
    assert sign(_EXAMPLE, method, path, headers, digest) == (
        "AWS4-HMAC-SHA256"
        " Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,"
        f"SignedHeaders={';'.join(sorted(headers))},Signature={signature}"
    )


# ── 요청 ────────────────────────────────────────────────────────────────────


async def test_files_go_up_and_away():
    bucket = FakeBucket()
    await bucket.storage.put("s/a-_1/card.png", b"png", "image/png")
    assert bucket.files == {"s/a-_1/card.png": ("image/png", b"png")}
    for _ in range(2):  # 없는 파일을 지우는 것도 된다
        await bucket.storage.delete("s/a-_1/card.png")
    assert bucket.files == {}
    await bucket.storage.aclose()


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        (httpx.ConnectError("mate-share.objects.example.com"), "ConnectError"),
        (httpx.ReadTimeout("fake-sign"), "ReadTimeout"),
        (403, "403"),
        (404, "404"),  # 저장소가 없다. 파일이 없는 것으로 보면 행만 지워진다
        (301, "301"),
        (503, "503"),
    ],
)
async def test_a_failure_tells_only_its_kind(failure, said):
    bucket, code = FakeBucket(), "x" * 22
    bucket.failure = failure
    for work in (
        bucket.storage.put(f"s/{code}/card.png", b"", "image/png"),
        bucket.storage.delete(f"s/{code}/card.png"),
    ):
        with pytest.raises(StorageError) as caught:
            await work
        assert str(caught.value) == said
        shown = "".join(traceback.format_exception(caught.value))
        assert not any(word in shown for word in (code, HIDDEN[1], *HIDDEN[3:]))


def test_httpx_does_not_log_the_address():
    """요청마다 찍는 줄에 코드가 든 주소가 있다."""
    assert main and logging.getLogger("httpx").level == logging.WARNING


# ── 설정 ────────────────────────────────────────────────────────────────────

_BUCKET = {
    "SHARE_BUCKET_ENDPOINT": BUCKET.endpoint,
    "SHARE_BUCKET_NAME": BUCKET.name,
    "SHARE_BUCKET_REGION": BUCKET.region,
    "SHARE_BUCKET_ACCESS_KEY_ID": BUCKET.access_key_id,
    "SHARE_BUCKET_SECRET_ACCESS_KEY": BUCKET.secret_access_key,
}


@pytest.mark.parametrize("value", [None, "", "0"])
def test_the_bot_starts_without_a_bucket_while_sharing_is_off(value):
    env = _VALID if value is None else {**_VALID, "SHARE_LINKS": value}
    config = Config.from_env(env)
    assert (config.share_links, config.share_bucket) == (value or "0", None)


@pytest.mark.parametrize("value", ["1", "close"])
def test_sharing_and_closing_need_every_bucket_variable(value):
    """닫을 때도 저장소의 파일을 지워야 페이지가 닫힌다."""
    on = {**_VALID, "SHARE_LINKS": value}
    with pytest.raises(ConfigError) as exc:
        Config.from_env(on)
    assert exc.value.missing == [*_BUCKET]
    for name in _BUCKET:
        with pytest.raises(ConfigError) as exc:
            Config.from_env({**on, **_BUCKET, name: " "})
        assert exc.value.missing == [name]
    config = Config.from_env({**on, **_BUCKET})
    assert (config.share_links, config.share_bucket) == (value, BUCKET)
    assert not any(word in repr(config) for word in HIDDEN if word != "auto")


@pytest.mark.parametrize("value", ["", "0", "1", "close"])
def test_half_a_bucket_stops_the_bot(value):
    """꺼져 있어도 열린 링크를 지우지 못한다. 빠진 것의 이름만 말한다."""
    given = dict([*_BUCKET.items()][:3])
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, **given, "SHARE_LINKS": value})
    assert exc.value.missing == [*_BUCKET][3:]
    assert not any(word in str(exc.value) for word in given.values())


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SHARE_LINKS", "on"),
        ("SHARE_BUCKET_ENDPOINT", "http://objects.example.com"),
        ("SHARE_BUCKET_ENDPOINT", "https://objects.example.com/mate-share"),
        ("SHARE_BUCKET_NAME", "Mate Share"),
    ],
)
def test_a_wrong_value_is_named_but_not_shown(name, value):
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, **_BUCKET, "SHARE_LINKS": "1", name: value})
    assert exc.value.invalid == [name]
    assert value not in str(exc.value) or value == "on"


@pytest.mark.parametrize("bucket", [_BUCKET, {}], ids=["있음", "없음"])
async def test_the_storage_is_ready_whenever_the_variables_are(bucket):
    """꺼도 열린 링크를 지울 수 있어야 한다."""
    master = {"FERNET_MASTER_KEY": Fernet.generate_key().decode()}
    deps, engine = main.build_deps(Config.from_env({**_VALID, **master, **bucket}))
    assert (deps.share_storage is not None) == bool(bucket)
    if bucket:
        await deps.share_storage.aclose()
    await deps.nexon.aclose()
    await engine.dispose()


# ── 비교와 맞는지 ───────────────────────────────────────────────────────────


def test_names_from_the_comparison_fit():
    """순환 import 라 따로 적은 이름과, 행에 적을 글의 길이."""
    assert service.LUCK == luck.KEY
    longest = ShareLink.__table__.c.slot.type.length
    assert max(map(len, SLOTS)) <= longest
