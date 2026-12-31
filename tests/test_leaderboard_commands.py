"""내 캐릭터 레벨 그래프 단위테스트 — 기준일, 상위 10개, 기간 백필, 얼굴 (넥슨·DB mock)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from maple_mate.bot.canvas import NEUTRAL
from maple_mate.leaderboard import broadcast
from maple_mate.leaderboard.broadcast import _footer_text
from maple_mate.registration.service import Target

# ── 푸터 라벨 ────────────────────────────────────────────────────────────────


async def _noop_backfill(deps, targets, days=8, *, dates=None, pressed=False):
    return None


def _target(user_id: int, nickname: str, ocid: str) -> Target:
    return Target(None, user_id, nickname, ocid)


async def _build(targets: list[Target], **kwargs):
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    labels = {t.ocid: t.nickname for t in targets}
    return await broadcast.build_targets_payload(deps, targets, labels=labels, **kwargs)


def test_footer_label_says_today_current():
    text = _footer_text(date(2026, 6, 13))
    assert "오늘(06/13) 현재" in text  # 표시 레벨이 라이브(오늘 현재)
    assert "NEXON Open API" in text


# ── 스냅샷 0건 → None · 1명 표시 · 기준일 폴백 ─────────────────


async def test_build_payload_returns_none_when_no_snapshots(monkeypatch):
    # 스냅샷이 아예 없으면(신규 길드 + 넥슨 미준비) 표시 불가 → None.
    async def fake_latest(sf, ocids, on_or_before, realm=None):
        return None  # 스냅샷 0건

    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    assert await _build([_target(10, "단풍이", "o1")]) is None


def _single_target_payload_patches(monkeypatch, *, latest: date):
    """1명 등록 + 기준일 latest 스냅샷 → payload 생성 경로의 공통 페이크 배선."""
    targets = [_target(10, "단풍이", "o1")]

    async def fake_latest(sf, ocids, on_or_before, realm=None):
        return latest

    async def fake_snapshots_on(sf, ocids, snap_date, realm=None):
        assert snap_date == latest  # 게이트·순위판이 폴백 기준일을 읽는다
        return [
            SimpleNamespace(
                discord_user_id=10,
                ocid="o1",
                snapshot_date=snap_date,
                character_level=287,
                exp_rate=50.0,
            )
        ]

    async def fake_live_levels(deps, tgts):
        return {}

    captured: dict = {"targets": targets}

    async def fake_history_progress(sf, labels, dates, *, realm=None):
        captured["history_ref"] = dates[-1]
        return {label: [(latest, 287.5)] for label in labels.values()}

    def fake_render(entries, **kwargs):
        captured.update(entries=entries, given=kwargs)
        return b"PNG"

    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    monkeypatch.setattr(broadcast.service, "snapshots_on", fake_snapshots_on)
    monkeypatch.setattr(broadcast.service, "live_levels", fake_live_levels)
    monkeypatch.setattr(broadcast.service, "history_progress", fake_history_progress)
    monkeypatch.setattr(broadcast.service, "backfill", _noop_backfill)
    monkeypatch.setattr(
        broadcast.leaderboard_image, "render_progress_graph", fake_render
    )
    return captured


async def test_build_payload_single_registrant_renders(monkeypatch):
    # 등록 1명 = 1라인 그래프(게이트 1명) — payload 가 생성된다.
    from datetime import datetime, timedelta

    d1 = (datetime.now(broadcast.KST) - timedelta(days=1)).date()
    captured = _single_target_payload_patches(monkeypatch, latest=d1)
    payload = await _build(captured["targets"])
    assert payload is not None
    assert payload.embed.description is None  # 순위는 그림에만
    assert payload.embed.image.url is None  # 임베드에 넣으면 400×300까지 줄어든다
    assert payload.embed.color.to_rgb() == NEUTRAL
    [file] = payload.to_files()
    assert file.filename.endswith(".png")
    [entry] = captured["entries"]
    assert (entry.name, entry.level, entry.percent) == ("단풍이", 287, 50)
    assert entry.face is None  # 라이브 조회 실패 → 실루엣


async def test_payload_face_comes_from_live_basic_and_first_place_cheers(monkeypatch):
    """얼굴은 이미 받은 basic 의 그림 주소로. 그릴 기록이 없는 사람도 얼굴·레벨은 나온다."""
    captured = _period_patches(monkeypatch, n=3)
    urls: list[str] = []

    async def live(deps, tgts):
        return {"o1": (299, 50.0), "o2": (298, None)}  # o3 는 조회 실패

    async def no_history(sf, labels, dates, *, realm=None):
        return {"o1": [(d, 299.0) for d in dates]}

    async def character_basic(ocid):
        return {"character_image": f"https://img/{ocid}"}

    async def fetch_image(url, **kwargs):
        urls.append(url)
        return b"PNG"

    monkeypatch.setattr(broadcast.service, "live_levels", live)
    monkeypatch.setattr(broadcast.service, "history_progress", no_history)
    nexon = SimpleNamespace(character_basic=character_basic, fetch_image=fetch_image)
    deps = SimpleNamespace(session_factory=object(), nexon=nexon)
    targets = captured["targets"]
    assert await broadcast.build_targets_payload(
        deps, targets, labels={t.ocid: t.nickname for t in targets}
    )

    first, second, third = captured["entries"]
    assert [e.face for e in (first, second, third)] == [b"PNG", b"PNG", None]
    assert "o1?" in urls[0] and "emotion=E09" in urls[0]
    assert "o2?" in urls[1] and "emotion=E02" in urls[1]
    assert second.percent is None
    assert len(second.points) == len(first.points)
    assert all(v is None for _, v in second.points)


async def test_mixed_realm_graph_marks_challengers_and_keeps_same_names_apart(
    monkeypatch,
):
    """닉이 같아도 선이 섞이지 않고 챌린저스가 구분된다."""
    captured = _period_patches(monkeypatch, n=2)

    async def history(sf, labels, dates, *, realm=None):
        level = {"o1": 299.0, "o2": 210.0}
        return {key: [(d, level[key]) for d in dates] for key in labels.values()}

    monkeypatch.setattr(broadcast.service, "history_progress", history)
    targets = [
        Target(1, 1, "메이트", "o1", world="스카니아"),
        Target(1, 2, "메이트", "o2", world="챌린저스3"),
    ]
    await _build(targets)
    entries = captured["entries"]
    assert [e.points[0][1] for e in entries] == [299.0, 210.0]
    assert [e.challengers for e in entries] == [False, True]


async def test_ranks_climbs_and_ties_are_counted_among_all_my_characters(monkeypatch):
    """11번째 캐릭터까지 세야 10위 안의 오른 순위가 맞는다. 공동 순위는 같은 숫자다."""
    captured = _period_patches(monkeypatch, n=11)

    async def live(deps, tgts):
        levels = {f"o{i}": (300 - i, 50.0) for i in range(1, 12)}
        return levels | {"o3": (298, 50.0)}

    async def history(sf, labels, dates, *, realm=None):
        first = {f"o{i}": 290.0 - i for i in range(1, 12)} | {"o1": 285.5, "o11": 295.0}
        return {key: [(d, first[key]) for d in dates] for key in labels.values()}

    monkeypatch.setattr(broadcast.service, "live_levels", live)
    monkeypatch.setattr(broadcast.service, "history_progress", history)

    async def no_face(*args):
        return None

    monkeypatch.setattr(broadcast, "_face", no_face)
    payload = await _build(captured["targets"])

    entries = captured["entries"]
    assert [e.rank for e in entries] == [1, 2, 2, *range(4, 11)]
    assert [e.tied for e in entries[:4]] == [False, True, True, False]
    # 첫날 o1 은 o2~o4 와 지금 11위인 o11 의 뒤였다(5위)
    assert entries[0].climbed == 4
    assert captured["given"] == {"period": 30, "stale": False}
    assert "현재" in payload.embed.footer.text


async def test_failed_live_level_is_marked_as_not_current(monkeypatch):
    captured = _period_patches(monkeypatch, n=2)  # 라이브 조회가 모두 실패한다
    payload = await _build(captured["targets"])
    assert captured["given"]["stale"] is True
    assert payload.embed.footer.text.startswith("2026-10-05 기준")


async def test_build_payload_falls_back_to_latest_snapshot_date(monkeypatch):
    # 자정~넥슨 전일 데이터 생성 사이(D-1 미준비): 기준일이 가장 최근 스냅샷 일자(D-2)로
    # 내려가 그래프·순위판이 그대로 뜬다(특정 시각 가정 없음).
    from datetime import datetime, timedelta

    d2 = (datetime.now(broadcast.KST) - timedelta(days=2)).date()
    captured = _single_target_payload_patches(monkeypatch, latest=d2)
    payload = await _build(captured["targets"])
    assert payload is not None
    assert payload.ref_date == d2  # 기준일 = 폴백된 최근 스냅샷 일자
    assert captured["history_ref"] == d2  # 기간 이력 창도 같은 기준일로 끝난다


async def test_build_payload_caps_graph_to_top_ten(monkeypatch):
    # 등재 12명 → 그래프에는 상위 10명(레벨 내림차순).
    n = 12
    targets = [_target(i, f"유저{i:02d}", f"o{i}") for i in range(1, n + 1)]

    async def fake_latest(sf, ocids, on_or_before, realm=None):
        return on_or_before  # D-1 스냅샷 존재(폴백 없음)

    async def fake_snapshots_on(sf, ocids, snap_date, realm=None):
        # 레벨 내림차순이 되도록 character_level 을 i 로 부여(유저01 이 최고 레벨).
        return [
            SimpleNamespace(
                discord_user_id=t.discord_user_id,
                ocid=t.ocid,
                snapshot_date=snap_date,
                character_level=300 - i,
                exp_rate=50.0,
            )
            for i, t in enumerate(targets, start=1)
        ]

    async def fake_live_levels(deps, tgts):
        return {}  # 라이브 실패 → D-1 스냅샷 폴백(결정적 레벨 순서)

    async def fake_history_progress(sf, labels, dates, *, realm=None):
        return {label: [(date(2026, 6, 13), 290.0)] for label in labels.values()}

    captured: dict[str, object] = {}

    def fake_render(entries, **kwargs):
        captured.update(entries=entries, given=kwargs)
        return b"PNG"

    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    monkeypatch.setattr(broadcast.service, "snapshots_on", fake_snapshots_on)
    monkeypatch.setattr(broadcast.service, "live_levels", fake_live_levels)
    monkeypatch.setattr(broadcast.service, "history_progress", fake_history_progress)
    monkeypatch.setattr(broadcast.service, "backfill", _noop_backfill)
    monkeypatch.setattr(
        broadcast.leaderboard_image, "render_progress_graph", fake_render
    )

    payload = await _build(targets)
    assert payload is not None

    # 상위 10명만, 순위 순서 그대로(렌더러는 재정렬 안 함).
    assert broadcast._TOP_N == 10
    assert [e.name for e in captured["entries"]] == [
        f"유저{i:02d}" for i in range(1, 11)
    ]


# ── 기간 확장: 표시 대상만 기간 백필 (docs/exp-period-work-order.md) ──


def _period_patches(monkeypatch, n: int):
    """등록 n명(레벨 내림차순) + 기간 이력 페이크. captured 에 백필·이력·렌더 인자를 모은다."""
    targets = [_target(i, f"유저{i:02d}", f"o{i}") for i in range(1, n + 1)]
    captured: dict = {"targets": targets, "backfills": []}

    async def fake_latest(sf, ocids, on_or_before, realm=None):
        return date(2026, 10, 5)

    async def fake_snapshots_on(sf, ocids, snap_date, realm=None):
        return [
            SimpleNamespace(
                discord_user_id=t.discord_user_id,
                ocid=t.ocid,
                snapshot_date=snap_date,
                character_level=300 - i,
                exp_rate=50.0,
            )
            for i, t in enumerate(targets, start=1)
        ]

    async def fake_live_levels(deps, tgts):
        return {}

    async def fake_backfill(deps, tgts, days=8, *, dates=None, pressed=False):
        captured["backfills"].append(([t.ocid for t in tgts], dates))

    async def fake_history_progress(sf, labels, dates, *, realm=None):
        captured["dates"] = list(dates)
        return {label: [(d, 280.0) for d in dates] for label in labels.values()}

    def fake_render(entries, **kwargs):
        captured.update(entries=entries, given=kwargs)
        return b"PNG"

    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    monkeypatch.setattr(broadcast.service, "snapshots_on", fake_snapshots_on)
    monkeypatch.setattr(broadcast.service, "live_levels", fake_live_levels)
    monkeypatch.setattr(broadcast.service, "backfill", fake_backfill)
    monkeypatch.setattr(broadcast.service, "history_progress", fake_history_progress)
    monkeypatch.setattr(
        broadcast.leaderboard_image, "render_progress_graph", fake_render
    )
    return captured


async def test_build_payload_default_30_days_backfills_only_top_ten_sample_dates(
    monkeypatch,
):
    captured = _period_patches(monkeypatch, n=12)
    payload = await _build(captured["targets"])
    assert payload is not None

    expected_dates = broadcast.service.sample_dates(date(2026, 10, 5), 30)
    [(ocids, dates)] = captured["backfills"]
    assert ocids == [f"o{i}" for i in range(1, 11)]  # 표시 Top10 만(11·12위 0콜, D7)
    assert dates == expected_dates  # 달력 앵커 샘플 날짜만
    assert captured["dates"] == expected_dates  # 이력도 같은 샘플 날짜


async def test_build_payload_period_7_days_samples_every_day(monkeypatch):
    captured = _period_patches(monkeypatch, n=2)
    payload = await _build(captured["targets"], period_days=7)
    assert payload is not None
    assert len(captured["dates"]) == 7  # 7일 = 매일(종전과 동일)
