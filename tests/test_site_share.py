"""사이트의 결과 페이지 (#368). Node 로 페이지를 만들어 보고, 저장소는 지어낸 것을 쓴다."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from maple_mate.nexon.client import KST
from maple_mate.share.service import _info
from maple_mate.share.storage import sign

from .share_helpers import BUCKET, HIDDEN, share
from .test_share_storage import _EMPTY, _EXAMPLE

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
CODE = "AbCdEfGhIjKlMnOpQr-_09"
URL = f"https://mate.example.com/s/{CODE}"
INVITE = "https://discord.com/oauth2/authorize?client_id=1&scope=bot"
LINKS = {"site": "https://mate.example.com", "invite": INVITE}
AS_OF = datetime(2026, 12, 31, 21, 12, tzinfo=KST)
ENV = {
    "SHARE_BUCKET_ENDPOINT": BUCKET.endpoint,
    "SHARE_BUCKET_NAME": BUCKET.name,
    "SHARE_BUCKET_REGION": BUCKET.region,
    "SHARE_BUCKET_READ_ACCESS_KEY_ID": BUCKET.access_key_id,
    "SHARE_BUCKET_READ_SECRET_ACCESS_KEY": BUCKET.secret_access_key,
}
PAGE, CARD, PREVIEW = (CODE,), (CODE, "card.png"), (CODE, "preview.png")
ENDED, DOWN = "이 링크는 끝났어요", "지금은 열 수 없어요"


def _node(script: str, given: dict, env: dict[str, str] | None = None) -> dict:
    done = subprocess.run(
        ["node", ROOT / "tests" / script],
        input=json.dumps(given),
        capture_output=True,
        text=True,
        cwd=SITE,  # 사이트 서버처럼 `site/` 에서 CSS 를 읽는다
        env={"PATH": os.environ["PATH"], **(ENV if env is None else env)},
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _files(expires: timedelta = timedelta(days=30), **changes) -> dict[str, str]:
    """봇이 올린 그대로. changes 는 `info.json` 에서 바꿀 칸."""
    info = json.loads(_info(share(), AS_OF, datetime.now(KST) + expires))
    files = {"info.json": json.dumps(info | changes), "card.png": "card"}
    files["preview.png"] = "preview"
    return {f"s/{CODE}/{name}": body for name, body in files.items()}


def _ask(*ask: tuple, files=None, failure=None, env=None) -> dict:
    files = _files() if files is None else files
    given = {"files": files, "failure": failure, "ask": ask, "links": LINKS}
    return _node("site_share.mjs", given, env)


def _open(**kwargs) -> dict:
    (answer,) = _ask(PAGE, **kwargs)["answers"]
    return answer


class _Page(HTMLParser):
    """받은 HTML 그대로. 스크립트를 돌리지 않는다."""

    def __init__(self, body: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.meta: dict[str, str] = {}
        self.title = self.text = self.send = ""
        self.in_head: set[str] = set()
        self._open: list[str] = []
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        got = dict(attrs)
        self.tags.append((tag, got))
        if tag == "meta" and "content" in got:
            name = got.get("property") or got.get("name")
            self.meta[name] = got["content"]
            if "head" in self._open:
                self.in_head.add(name)
        if tag not in {"meta", "link", "img", "br"}:
            self._open.append(tag)

    def handle_endtag(self, tag):
        assert self._open.pop() == tag

    def handle_data(self, data):
        if "title" in self._open:
            self.title += data
        elif "template" in self._open:
            self.send += data
        elif "style" not in self._open:
            self.text += data

    def of(self, tag: str) -> list[dict]:
        return [attrs for name, attrs in self.tags if name == tag]


# ── 저장소 ──────────────────────────────────────────────────────────────────


def test_the_signature_matches_the_example_of_aws():
    """봇의 서명(`test_share_storage.py`)과 같은 예시."""
    headers = {
        "range": "bytes=0-9",
        "x-amz-date": "20130524T000000Z",
        "host": "examplebucket.s3.amazonaws.com",
        "x-amz-content-sha256": _EMPTY,
    }
    bucket = {
        "region": _EXAMPLE.region,
        "keyId": _EXAMPLE.access_key_id,
        "secret": _EXAMPLE.secret_access_key,
    }
    code = (
        "import { sign } from './lib/share-store.mjs';"
        f"console.log(sign(...{json.dumps([bucket, '/test.txt', headers])}))"
    )
    done = subprocess.run(
        ["node", "--input-type=module", "-e", code],
        capture_output=True,
        text=True,
        cwd=SITE,
        check=True,
    )
    assert done.stdout.strip() == (
        "AWS4-HMAC-SHA256"
        " Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,"
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date,"
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_every_request_is_a_signed_read():
    asked = _ask(PAGE, CARD, PREVIEW)["asked"]
    names = [urlsplit(one["url"]).path.rsplit("/")[-1] for one in asked]
    # 그림도 만료 시각부터 본다
    assert names == ["info.json", "info.json", "card.png", "info.json", "preview.png"]
    for one in asked:
        url, headers = urlsplit(one["url"]), dict(one["headers"])
        assert (url.scheme, url.netloc) == ("https", "mate-share.objects.example.com")
        signature = headers.pop("authorization")
        headers["host"] = url.netloc
        assert signature == sign(BUCKET, "GET", url.path, headers, _EMPTY)
        assert "method" not in one["options"] and one["redirect"] == "manual"


@pytest.mark.parametrize(
    "code",
    ["", CODE[1:], f"{CODE}a", f"{CODE[1:]}.", f"{CODE[1:]}%", f"{CODE}\n", "../" * 7],
)
def test_a_wrong_code_never_reaches_the_bucket(code):
    got = _ask((code,), (code, "card.png"))
    assert [one["status"] for one in got["answers"]] == [404, 404]
    assert ENDED in got["answers"][0]["body"]
    assert got["asked"] == []


def test_only_the_two_pictures_are_given():
    got = _ask(
        *((CODE, name) for name in ("info.json", "card.webp", "../x", "__proto__"))
    )
    assert {one["status"] for one in got["answers"]} == {404}
    assert got["asked"] == []


# ── 받은 사람의 화면 ────────────────────────────────────────────────────────


def test_the_page_says_everything_without_a_script():
    got = _open(files=_files(expires_at="2027-01-30T21:12:00+09:00"))
    assert got["status"] == 200
    page = _Page(got["body"])
    lines = [line.strip() for line in page.text.splitlines() if line.strip()]
    assert lines == [
        "메이트",
        "지우 님은 전투력 2위예요",
        "12월 31일 21:12 기준 · Data based on NEXON Open API",
        "메이트는 디스코드 서버의 친구들끼리 메이플 캐릭터를 비교하는 봇이에요.",
        "메이트 알아보기",
        "우리 서버에 초대하기",
        "1월 30일에 사라져요",
    ]
    assert {"src": f"/s/{CODE}/card.png", "alt": "전투력. 1위 친구 4억대"}.items() <= (
        page.of("img")[1].items()
    )
    main, invite = page.of("a")
    assert (main["href"], invite["href"]) == ("/", INVITE)
    assert "mm-btn--main" in main["class"] and "mm-btn--main" not in invite["class"]
    # 보내는 화면은 자바스크립트가 꺼낼 때까지 그려지지 않는다
    assert "보내기" not in page.text and "주소 복사" not in page.text
    assert all(word in page.send for word in ("보내기", "주소 복사"))


def test_the_first_html_has_the_preview():
    page = _Page(_open()["body"])
    wanted = {
        "description": "친구 3명의 비교예요",
        "og:title": "지우 님은 전투력 2위예요",
        "og:description": "친구 3명의 비교예요",
        "og:url": URL,
        "og:image": f"{URL}/preview.png",
        "robots": "noindex",
    }
    assert page.title == wanted["og:title"]
    assert wanted.items() <= page.meta.items()
    assert {*wanted} <= page.in_head


def _pictures(body: str) -> list[str]:
    """화면의 그림. 보내는 화면의 것이 맨 뒤다."""
    return [one["src"] for one in _Page(body).of("img")]


def test_the_mascot_says_which_screen_it_is():
    card, preview = f"/s/{CODE}/card.png", f"/s/{CODE}/preview.png"
    opened = ["/logo.png", card, "/mascot/hello.png", preview]
    assert _pictures(_open()["body"]) == opened
    assert _pictures(_open(files={})["body"]) == ["/mascot/sleep.png"]
    assert _pictures(_open(failure="down")["body"]) == ["/mascot/stuck.png"]
    for path in (
        "logo.png",
        "mascot/hello.png",
        "mascot/sleep.png",
        "mascot/stuck.png",
    ):
        assert (SITE / "public" / path).exists()


def test_the_sender_sees_the_talk_preview():
    """대화방에서처럼 그림, 제목, 설명이 한 덩어리다."""
    page = _Page(_open()["body"])
    lines = [line.strip() for line in page.send.splitlines() if line.strip()]
    assert lines == [
        "받은 사람에게는 이렇게 보여요",
        "지우 님은 전투력 2위예요",
        "친구 3명의 비교예요",
        "보내기",
        "주소 복사",
    ]


def test_the_dark_screen_needs_no_script():
    """사이트의 `.dark` 는 자바스크립트가 붙인다."""
    (css,) = re.findall(r"<style>(.*?)</style>", _open()["body"], re.S)
    (dark,) = re.findall(
        r"@media \(prefers-color-scheme: dark\) \{ :root \{(.*?)\}", css
    )
    assert "--bg-base: #0F172A;" in dark and "--tx-primary: #E2E8F0;" in dark
    assert "--hero-band-bg: #1C1008;" in dark
    assert ".dark" not in css and "/*" not in css


def test_times_are_korean():
    """Vercel 의 서버는 UTC 다."""
    times = {
        "as_of": "2026-12-31T15:05:00+00:00",
        "expires_at": "2027-01-30T15:05:00+00:00",
    }
    for zone in ("UTC", "America/Los_Angeles"):
        body = _open(files=_files(**times), env={**ENV, "TZ": zone})["body"]
        assert "1월 1일 00:05 기준" in body and "1월 31일에 사라져요" in body


NASTY = "\"><script>alert(1)</script><img src=x onerror='alert(2)'>&lt;${1}</title></template>"


def test_a_nickname_is_only_ever_text():
    nasty = {key: f"{key} {NASTY}" for key in ("title", "description", "alt")}
    plain, page = (_Page(_open(files=_files(**x))["body"]) for x in ({}, nasty))
    assert [tag for tag, _ in page.tags] == [tag for tag, _ in plain.tags]
    assert [[*attrs] for _, attrs in page.tags] == [[*attrs] for _, attrs in plain.tags]
    assert page.title == page.meta["og:title"] == nasty["title"]
    assert nasty["title"] in page.text
    description = nasty["description"]
    assert page.meta["description"] == page.meta["og:description"] == description
    assert page.of("img")[1]["alt"] == nasty["alt"]
    assert nasty["title"] in page.send and description in page.send


# ── 그림 ────────────────────────────────────────────────────────────────────


def test_pictures_are_passed_on_and_never_kept():
    page, card, preview = _ask(PAGE, CARD, PREVIEW)["answers"]
    assert (card["body"], preview["body"]) == ("card", "preview")
    for one in (card, preview):
        assert one["headers"]["content-type"] == "image/png"
    assert page["headers"]["content-type"] == "text/html; charset=utf-8"
    for failure in (None, {"status": 503}):
        for one in _ask(PAGE, CARD, ("x",), files={}, failure=failure)["answers"]:
            assert one["headers"]["cache-control"] == "no-store"
    assert page["headers"]["cache-control"] == card["headers"]["cache-control"]
    assert page["headers"]["cache-control"] == "no-store"


# ── 끝난 링크와 장애 ────────────────────────────────────────────────────────


def test_every_ended_link_looks_the_same():
    """없는 코드, 파일이 남은 만료된 링크, 형식이 다른 코드."""
    past = _files(expires=-timedelta(seconds=1))
    gone = _ask(PAGE, CARD, PREVIEW, files={})["answers"]
    late = _ask(PAGE, CARD, PREVIEW, files=past)["answers"]
    wrong = _ask(("x",))["answers"]
    assert {one["status"] for one in (*gone, *late, *wrong)} == {404}
    assert len({one["body"] for one in (gone[0], late[0], *wrong)}) == 1
    assert {one["body"] for one in (*gone[1:], *late[1:])} == {""}
    page = _Page(gone[0]["body"])
    assert ENDED in page.text and "새 링크를 부탁해 주세요" in page.text
    assert [one["href"] for one in page.of("a")] == ["/"]
    assert page.meta["robots"] == "noindex" and "og:title" not in page.meta
    assert "지우" not in gone[0]["body"] + late[0]["body"]


@pytest.mark.parametrize("when", ["", "내일", None])
def test_a_link_without_an_end_does_not_open(when):
    assert _open(files=_files(expires_at=when))["status"] == 404


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        ("down", "TypeError"),
        ("hang", "TimeoutError"),
        ({"status": 301}, "301"),
        ({"status": 403}, "403"),
        ({"status": 500}, "500"),
        # 저장소의 이름이 틀렸다. 끝난 링크로 보이면 아무도 모른다
        ({"status": 404, "body": "<Code>NoSuchBucket</Code>"}, "404"),
    ],
)
def test_a_silent_bucket_is_not_an_ended_link(failure, said):
    got = _ask(PAGE, CARD, failure=failure)
    page, card = got["answers"]
    assert (page["status"], card["status"]) == (503, 503)
    assert got["waits"] and max(got["waits"]) <= 5000
    assert DOWN in page["body"] and ENDED not in page["body"]
    assert all(said in line for line in got["logs"]) and len(got["logs"]) == 2
    _nothing_secret(got)


@pytest.mark.parametrize(
    "info", ["", "null", "[]", "{", json.dumps({"version": 2, "title": "지우"})]
)
def test_an_unknown_info_is_a_failure(info):
    got = _ask(PAGE, CARD, files=_files() | {f"s/{CODE}/info.json": info})
    assert [one["status"] for one in got["answers"]] == [503, 503]
    _nothing_secret(got)


@pytest.mark.parametrize("when", ["", "어제", None])
def test_a_broken_time_of_the_values_is_a_failure(when):
    got = _ask(PAGE, CARD, files=_files(as_of=when))
    assert [one["status"] for one in got["answers"]] == [503, 503]
    assert DOWN in got["answers"][0]["body"] and len(got["logs"]) == 2
    _nothing_secret(got)


@pytest.mark.parametrize("missing", [*ENV, None])
def test_without_the_variables_nothing_is_asked(missing):
    env = {k: " " if k == missing else v for k, v in ENV.items()} if missing else {}
    got = _ask(PAGE, CARD, env=env)
    assert [one["status"] for one in got["answers"]] == [503, 503]
    assert got["asked"] == []
    _nothing_secret(got)


def _nothing_secret(got: dict) -> None:
    """응답과 로그에 저장소의 주소와 키가 없고, 로그에는 코드도 없다."""
    said, logs = json.dumps(got["answers"]), "\n".join(got["logs"])
    words = [word for word in HIDDEN if word != BUCKET.region]
    assert not any(word in said + logs for word in words)
    assert CODE not in logs


def test_an_open_link_tells_nothing_about_the_bucket():
    _nothing_secret(_ask(PAGE, CARD, PREVIEW))


# ── 보내는 화면 ─────────────────────────────────────────────────────────────


def _sender(*click: str, url: str = f"{URL}#send", **how) -> dict:
    how = {"share": "ok", "copies": True, "mouse": False} | how
    return _node("site_share_send.mjs", {"url": url, "click": click, **how})


SEND, COPY = ["보내기", True], ["주소 복사", False]
ONLY_COPY = [["주소 복사", True]]


def test_only_the_send_address_shows_the_buttons():
    got = _sender()
    assert got["replaced"] and got["address"] == URL
    assert got["shown"] == [SEND, COPY]
    for url in (URL, f"{URL}#x"):
        got = _sender(url=url)
        assert not got["replaced"] and got["address"] == url


def test_what_goes_out_is_the_bare_address():
    """글을 함께 넘기면 대화방에 글과 주소가 섞인다."""
    got = _sender("보내기", "주소 복사", url=f"{URL}?from=discord#send")
    assert (got["sent"], got["copied"]) == ([{"url": URL}], [URL])
    assert got["said"] == "주소를 복사했어요"


def test_copy_leads_where_sharing_is_not_natural():
    assert _sender(share=None)["shown"] == ONLY_COPY
    assert _sender(share=None, mouse=True)["shown"] == ONLY_COPY
    mouse = _sender(mouse=True)
    assert mouse["shown"] == [["보내기", False], ["주소 복사", True]]


def test_a_broken_share_sheet_turns_into_copy_but_closing_it_does_not():
    assert _sender("보내기", share="NotAllowedError")["shown"] == ONLY_COPY
    assert _sender("보내기", share="AbortError")["shown"] == [SEND, COPY]


def test_a_blocked_copy_leaves_the_address_to_pick():
    got = _sender("주소 복사", copies=False)
    assert got["said"] == URL and got["selected"]


# ── 사이트 설정 ─────────────────────────────────────────────────────────────


def test_the_rules_of_the_address_are_in_the_config():
    config = (SITE / "next.config.mjs").read_text(encoding="utf-8")
    sources = re.findall(r"source: '([^']+)', headers:", config)
    assert sources == ["/:path*", "/s/:path*", "/s/:code"]  # 뒤의 것이 이긴다
    (rules,) = re.findall(r"SHARE_HEADERS = \[\n(.*?)\n\]", config, re.S)
    assert "key: 'Referrer-Policy', value: 'no-referrer'" in rules
    assert "key: 'X-Robots-Tag', value: 'noindex'" in rules
    (policy,) = re.findall(r"SHARE_CSP = \[(.*?)\]", config, re.S)
    assert "script-src 'self'\"" in policy and "default-src 'none'" in policy


def test_nothing_leads_to_a_shared_result():
    """검색은 `noindex` 로 막는다. robots.txt 로 막으면 그것을 읽지 못한다."""
    assert not (SITE / "app/s/page.tsx").exists()
    assert not [*SITE.glob("app/**/sitemap.*"), *SITE.glob("public/sitemap*")]
    assert not [*SITE.glob("app/**/robots.*"), *SITE.glob("public/robots*")]
    pages = [*SITE.glob("content/*"), *SITE.glob("components/*"), *SITE.glob("data/*")]
    assert not [path for path in pages if "/s/" in path.read_text(encoding="utf-8")]
