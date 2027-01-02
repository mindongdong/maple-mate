"""사이트 (#134) — 새 컨셉의 글, 봇이 그린 그림, 끊기지 않는 옛 주소.

명령 이름은 `tests/test_website_command_drift.py`, 색의 원천은 `tests/test_design_tokens.py` 가 본다.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
from PIL import Image

from maple_mate.bot.embeds import Mate
from scripts.card_gallery import SAMPLES, compare, snapshot

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
SHOTS = SITE / "public/shots"


def _files(*folders: str) -> dict[str, str]:
    """사람이 쓴 사이트 파일 → 글."""
    kinds = {".css", ".html", ".json", ".mdx", ".mjs", ".py", ".ts", ".tsx"}
    return {
        str(path.relative_to(SITE)): path.read_text(encoding="utf-8")
        for folder in folders
        for path in sorted((SITE / folder).rglob("*"))
        if path.suffix in kinds
    }


TEXTS = _files("app", "components", "content", "data", "lib", "scripts")
SITE_TS = TEXTS["lib/site.ts"]
CONFIG = (SITE / "next.config.mjs").read_text(encoding="utf-8")


# ── 글 ──────────────────────────────────────────────────────────────────────


def test_tagline_is_the_concept():
    (tagline,) = re.findall(r"SITE_TAGLINE = '([^']+)'", SITE_TS)
    assert tagline == "서버 친구들이 같이 쓰는 메이플 비서"
    assert f"title: 메이트 — {tagline}\n" in TEXTS["content/index.mdx"]


def test_only_the_real_commands_are_taught():
    """없어진 명령의 이름은 `commands.json` 의 `moved` 에 빗금 없이만 있다."""
    names = {
        (path, name)
        for path, text in TEXTS.items()
        for name in re.findall(r"(?<![\w가-힣\]}])/([가-힣]+)", text)
    }
    assert {name for _, name in names} == {"비교", "일정", "스케줄러"}, names


@pytest.mark.parametrize("word", ["숙제", "분발", "조심하세요"])
def test_words_we_do_not_use(word):
    assert [path for path, text in TEXTS.items() if word in text] == []


def test_no_person_is_named():
    """예시는 지어낸 캐릭터로만 든다. 사람을 부르는 글은 없다."""
    called = {(path, m) for path, t in TEXTS.items() for m in re.findall(r"\S+ 님", t)}
    assert called == set()


@pytest.mark.parametrize(
    "path", ["components/Landing.tsx", "content/getting-started.mdx"]
)
def test_user_install_and_the_dm_scheduler_are_explained(path):
    assert "USER_INSTALL_URL" in TEXTS[path] and "/스케줄러" in TEXTS[path]


def test_scheduler_alerts_start_when_turned_on():
    """처음에는 꺼져 있다. 켜지 않아도 오는 것처럼 쓰지 않는다(#355)."""
    guide = TEXTS["content/getting-started.mdx"]
    assert "설정에서 알림을 켜면 매일 정한 시각에 DM으로도" in guide


def test_user_install_link_asks_for_no_bot_permission():
    (link,) = re.findall(r"USER_INSTALL_URL =[^`]*`([^`]+)`", SITE_TS)
    assert "integration_type=1" in link and "scope=applications.commands" in link
    assert "bot" not in link and "permissions" not in link


# ── 그림과 색 ───────────────────────────────────────────────────────────────


def _render_script():
    path = SITE / "scripts/render_demo_shots.py"
    spec = importlib.util.spec_from_file_location("render_demo_shots", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DRAWN = _render_script().SHOTS


def test_every_picture_is_used_and_every_used_picture_exists():
    listed = dict(
        re.findall(r"file: '([^']+)', width: (\d+, height: \d+)", TEXTS["lib/shots.ts"])
    )
    files = {path.name for path in SHOTS.iterdir()}
    assert files == set(listed) | {"compare.webp"}
    assert files == set(DRAWN) | {"compare.png", "invite-1.png", "invite-2.png"}
    for name, size in listed.items():
        with Image.open(SHOTS / name) as image:
            assert f"{image.width}, height: {image.height}" == size, name


@pytest.mark.skipif(sys.platform != "linux", reason="기준은 리눅스에서 만든다")
@pytest.mark.parametrize("name", DRAWN)
def test_pictures_are_what_the_bot_draws(name):
    now = snapshot((SHOTS / name).read_bytes())
    message = compare(name, now, snapshot(SAMPLES[DRAWN[name]]()))
    again = "`uv run python site/scripts/render_demo_shots.py` 로 다시 뽑는다"
    assert message is None, f"{message} {again}"


def test_colors_live_only_in_the_tokens():
    color = re.compile(
        r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\(|:\s*(?:white|black)\b(?!-)"
    )
    found = {
        path: color.findall(text)
        for path, text in TEXTS.items()
        if path.endswith((".css", ".tsx", ".mdx")) and path != "app/tokens.css"
    }
    assert {path: colors for path, colors in found.items() if colors} == {}


def test_the_nextra_background_is_the_token():
    """Nextra 의 `<Head>`는 CSS 변수를 받지 못해 바탕색을 한 번 더 적는다."""
    light, dark = re.findall(r"--bg-base:\s*(#\w{6});", TEXTS["app/tokens.css"])
    assert f"PAGE_BG = {{ light: '{light}', dark: '{dark}' }}" in SITE_TS
    assert "backgroundColor={PAGE_BG}" in TEXTS["app/layout.tsx"]


def test_the_page_width_beats_the_nextra_default():
    """`<Head>`가 사이트 CSS 뒤에 `:root`로 90rem 을 넣는다. 더 센 선택자에 적어야 1120px 이 된다."""
    width = {
        (path, selector, value)
        for path, text in TEXTS.items()
        if path.endswith(".css")
        for selector, body in re.findall(r"([^{}/;]+)\{([^{}]*)\}", text)
        for value in re.findall(r"--nextra-content-width:\s*([^;]+);", body)
    }
    assert {(p, s.strip(), v) for p, s, v in width} == {
        ("app/globals.css", "html:root", "1120px")
    }


def test_the_logo_on_every_page_is_a_small_file():
    assert "/logo.png" in TEXTS["components/Mushroom.tsx"]
    logo = SITE / "public/logo.png"
    with Image.open(logo) as image:
        assert image.size == (96, 96)
    assert logo.stat().st_size < 20_000


# ── 주소 ────────────────────────────────────────────────────────────────────

PAGES = {
    "/" + path.stem.removeprefix("index"): path
    for path in (SITE / "content").glob("*.mdx")
}
MOVED = dict(re.findall(r"source: '([^']+)', destination: '([^']+)'", CONFIG))


def _ids(page: str) -> set[str]:
    return set(
        re.findall(r"^#+ .*\[#([\w-]+)\]$", PAGES[page].read_text("utf-8"), re.M)
    )


def test_old_addresses_still_open():
    """밖에 퍼진 주소: 옛 `/가이드` 와 환영 메시지(`/tutorial`), 넥슨 애플리케이션 등록(`/`)."""
    assert set(PAGES) == {"/", "/getting-started", "/commands", "/privacy"}
    assert MOVED == {"/tutorial": "/getting-started"}
    assert not (SITE / "app/tutorial").exists()


def test_the_guide_keeps_its_section_ids():
    """봇이 이 절로 바로 보낸다. 제목을 고쳐도 id 는 그대로 둔다."""
    fixed = {"invite", "start", "api-key", "compare", "news", "settings", "scheduler"}
    assert _ids("/getting-started") == fixed


def test_links_between_pages_reach_a_section():
    for path, text in _files("components", "content", "app").items():
        for page, anchor in re.findall(r"[(\"'](/[\w-]*)(?:#([\w-]+))?[)\"']", text):
            assert page in PAGES, (path, page)
            assert not anchor or anchor in _ids(page), (path, page, anchor)


def test_the_bot_links_to_real_pages():
    found = []
    for path in (ROOT / "maple_mate").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        found += re.findall(r"https://maplemate\.site(/[\w/.-]*)(?:#([\w-]+))?", text)
    assert found
    for page, anchor in found:
        if Path(page).suffix:  # 쪽이 아니라 그림이다
            assert (SITE / "public" / page[1:]).is_file(), page
            continue
        if (
            page == "/s/"
        ):  # 공유 링크(#368). 코드가 뒤에 붙고 글이 저장소에 있어 content 에 없다
            continue
        assert page in PAGES, page
        assert not anchor or anchor in _ids(page), (page, anchor)


def test_every_face_of_the_mascot_is_a_small_file():
    """안내 화면의 썸네일. 주소는 봇의 `Mate`, 그리는 코드는 `scripts/mascot_faces.py`."""
    faces = {path.name: path for path in (SITE / "public/mascot").iterdir()}
    assert {*faces} == {mate.value.rpartition("/")[2] for mate in Mate}
    for path in faces.values():
        with Image.open(path) as image:
            assert image.size == (256, 256) and image.mode == "RGBA"
        assert path.stat().st_size < 80_000
