"""`/경험치`·`/경험치알림` 명령 계층 단위테스트 (Discord/DB mock).

푸터 라벨, 명령 분기(미등록/데이터 없음 → 안내, 그래프 발송), 토글 권한 가드·upsert 호출을
검증한다. 실제 발송·select 시각은 라이브 확인(작업지시서 테스트 전략).
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from maple_mate.leaderboard import broadcast, commands
from maple_mate.leaderboard.broadcast import (
    LeaderboardPayload,
    _footer_text,
)
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

# ── 푸터 라벨 ────────────────────────────────────────────────────────────────


async def _noop_backfill(deps, guild_id, targets, days=8, *, dates=None):
    return None


def test_footer_label_says_today_current():
    text = _footer_text(date(2026, 6, 13))
    assert "오늘(06/13) 현재" in text  # 표시 레벨이 라이브(오늘 현재)
    assert "NEXON Open API" in text


# ── /경험치 명령 분기 (defer → build_payload) ────────────────────────────────


class _FakeResponse:
    def __init__(self) -> None:
        self.done = False

    def is_done(self) -> bool:
        return self.done

    async def defer(self, *, ephemeral: bool = False, thinking: bool = False) -> None:
        self.done = True


class _FakeFollowup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


class _FakeInteraction:
    def __init__(self, *, guild_id: int | None = 1) -> None:
        self.guild_id = guild_id
        self.client = object()
        self.response = _FakeResponse()
        self.followup = _FakeFollowup()


async def _noop_ensure(deps, guild_id, realm=None):
    pass


async def test_leaderboard_command_sends_public_payload(monkeypatch):
    payload = LeaderboardPayload(
        graph_png=b"\x89PNG",
        embed="embed",
        ref_date=date(2026, 6, 13),
    )

    async def fake_build(bot, deps, guild_id, realm=Realm.MAIN, period_days=30):
        return payload

    monkeypatch.setattr(commands, "ensure_guild_data", _noop_ensure)
    monkeypatch.setattr(commands, "build_payload", fake_build)
    interaction = _FakeInteraction()
    await commands.handle_leaderboard(deps=object(), interaction=interaction)
    [call] = interaction.followup.sent
    assert call["embed"] == "embed"
    assert len(call["files"]) == 1  # to_files() → 그래프 1장
    assert "ephemeral" not in call  # 공개 발송


async def test_leaderboard_command_no_targets_prompts_registration(monkeypatch):
    """등록자 0명이면 '캐릭터 등록' 안내."""

    async def fake_build(bot, deps, guild_id, realm=Realm.MAIN, period_days=30):
        return None

    async def fake_get_targets(sf, guild_id, realm=None):
        return []

    monkeypatch.setattr(commands, "ensure_guild_data", _noop_ensure)
    monkeypatch.setattr(commands, "build_payload", fake_build)
    monkeypatch.setattr(commands, "get_targets", fake_get_targets)
    interaction = _FakeInteraction()
    deps = SimpleNamespace(session_factory=object())
    await commands.handle_leaderboard(deps=deps, interaction=interaction)
    [call] = interaction.followup.sent
    assert call["ephemeral"] is True
    assert "캐릭터를 등록" in (call["embed"].description or "")


async def test_leaderboard_command_no_data_data_not_ready(monkeypatch):
    """등록자가 있는데 payload None(스냅샷 0건)이면 '데이터 미준비' 안내 — 1명이어도 표시가
    원칙이라(게이트 1명) 이 분기는 넥슨 미준비뿐이다."""

    async def fake_build(bot, deps, guild_id, realm=Realm.MAIN, period_days=30):
        return None

    async def fake_get_targets(sf, guild_id, realm=None):
        return [SimpleNamespace(discord_user_id=10, nickname="손바", ocid="o1")]

    monkeypatch.setattr(commands, "ensure_guild_data", _noop_ensure)
    monkeypatch.setattr(commands, "build_payload", fake_build)
    monkeypatch.setattr(commands, "get_targets", fake_get_targets)
    interaction = _FakeInteraction()
    deps = SimpleNamespace(session_factory=object())
    await commands.handle_leaderboard(deps=deps, interaction=interaction)
    [call] = interaction.followup.sent
    assert call["ephemeral"] is True
    assert "잠시 후" in (call["embed"].description or "")


async def test_leaderboard_command_dm_guard(monkeypatch):
    called = {"build": False}

    async def fake_build(bot, deps, guild_id, realm=Realm.MAIN, period_days=30):
        called["build"] = True
        return None

    monkeypatch.setattr(commands, "build_payload", fake_build)
    interaction = _FakeInteraction(guild_id=None)  # DM
    await commands.handle_leaderboard(deps=object(), interaction=interaction)
    assert called["build"] is False  # 길드 밖이면 build_payload 호출 안 함
    [call] = interaction.followup.sent
    assert call["ephemeral"] is True


async def test_leaderboard_command_bootstrap_fetches_when_no_snapshot(monkeypatch):
    """온디맨드 부트스트랩: ensure_guild_data(빈 날 백필) 호출 후 build_payload."""
    bootstrap_called: list[int] = []

    async def fake_ensure(deps, guild_id, realm=None):
        bootstrap_called.append(guild_id)

    payload = LeaderboardPayload(
        graph_png=b"\x89PNG",
        embed="embed",
        ref_date=date(2026, 6, 13),
    )

    async def fake_build(bot, deps, guild_id, realm=Realm.MAIN, period_days=30):
        return payload

    monkeypatch.setattr(commands, "ensure_guild_data", fake_ensure)
    monkeypatch.setattr(commands, "build_payload", fake_build)
    interaction = _FakeInteraction(guild_id=42)
    await commands.handle_leaderboard(deps=object(), interaction=interaction)
    assert bootstrap_called == [42]  # ensure_guild_data 호출됨
    [call] = interaction.followup.sent
    assert call["embed"] == "embed"  # 이후 정상 발송


# ── /경험치 대상 지정 (build_specified_payload 분기) ─────────────────────────


def _member(uid: int) -> SimpleNamespace:
    return SimpleNamespace(id=uid, display_name=f"유저{uid}")


async def test_leaderboard_specified_sends_targets_payload(monkeypatch):
    """대상 지정: build_specified_payload(지정 유저 id) 로 그 유저들만 공개 발송."""
    payload = LeaderboardPayload(
        graph_png=b"\x89PNG", embed="targets-embed", ref_date=date(2026, 6, 13)
    )
    captured: dict = {}

    async def fake_specified(
        deps, guild_id, user_ids, realm=Realm.MAIN, period_days=30
    ):
        captured["user_ids"] = list(user_ids)
        return payload

    monkeypatch.setattr(commands, "ensure_guild_data", _noop_ensure)
    monkeypatch.setattr(commands, "build_specified_payload", fake_specified)
    interaction = _FakeInteraction()
    await commands.handle_leaderboard(
        deps=object(), interaction=interaction, members=[_member(7), _member(8)]
    )
    assert captured["user_ids"] == [7, 8]  # 지정 유저 id 만 전달
    [call] = interaction.followup.sent
    assert call["embed"] == "targets-embed"
    assert "ephemeral" not in call  # 공개 발송


async def test_leaderboard_specified_all_missing_prompts(monkeypatch):
    """지정 유저가 전원 미등록/데이터 없음(payload None) → 안내(ephemeral)."""

    async def fake_specified(
        deps, guild_id, user_ids, realm=Realm.MAIN, period_days=30
    ):
        return None

    monkeypatch.setattr(commands, "ensure_guild_data", _noop_ensure)
    monkeypatch.setattr(commands, "build_specified_payload", fake_specified)
    interaction = _FakeInteraction()
    await commands.handle_leaderboard(
        deps=object(), interaction=interaction, members=[_member(7)]
    )
    [call] = interaction.followup.sent
    assert call["ephemeral"] is True
    assert "미등록" in (call["embed"].description or "")


async def test_leaderboard_specified_does_not_use_server_build(monkeypatch):
    """대상 지정 시 서버 리더보드 build_payload 는 호출하지 않는다(무인자 전용)."""
    called = {"server": False}

    async def fake_server(bot, deps, guild_id, realm=Realm.MAIN):
        called["server"] = True
        return None

    async def fake_specified(
        deps, guild_id, user_ids, realm=Realm.MAIN, period_days=30
    ):
        return LeaderboardPayload(
            graph_png=b"\x89PNG", embed="e", ref_date=date(2026, 6, 13)
        )

    monkeypatch.setattr(commands, "ensure_guild_data", _noop_ensure)
    monkeypatch.setattr(commands, "build_payload", fake_server)
    monkeypatch.setattr(commands, "build_specified_payload", fake_specified)
    interaction = _FakeInteraction()
    await commands.handle_leaderboard(
        deps=object(), interaction=interaction, members=[_member(7)]
    )
    assert called["server"] is False


# ── /경험치알림 스펙 배선 (대상 분기 본체는 test_notification_toggle 에서 검증) ──


def test_exp_alert_spec_wires_exp_kind_and_channel_setter():
    # 경험치 알림 스펙이 exp 구독 kind·채널 토글 함수에 묶여 있는지(통일 패턴, ADR-0017).
    assert commands._EXP_SPEC.kind == commands.channel_service.KIND_EXP
    assert commands._EXP_SPEC.set_channel is commands.channel_service.set_exp_alert
    assert commands._EXP_SPEC.title == "경험치 알림"


# ── build_payload: 스냅샷 0건 → None · 1명 표시 · 기준일 폴백 ─────────────────


async def test_build_payload_returns_none_when_no_snapshots(monkeypatch):
    # 스냅샷이 아예 없으면(신규 길드 + 넥슨 미준비) 표시 불가 → None.
    async def fake_get_targets(sf, guild_id, realm=None):
        return [SimpleNamespace(discord_user_id=10, nickname="손바", ocid="o1")]

    async def fake_latest(sf, guild_id, ocids, on_or_before, realm=None):
        return None  # 스냅샷 0건

    monkeypatch.setattr(broadcast, "get_targets", fake_get_targets)
    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    deps = SimpleNamespace(session_factory=object())
    result = await broadcast.build_payload(object(), deps, 1)
    assert result is None


def test_min_ranked_is_one():
    # Q10 개정(2026-07-04): 1명이어도 1라인 그래프 표시 — 어떤 경우에도 조회 가능.
    assert broadcast.MIN_RANKED == 1


def _single_target_payload_patches(monkeypatch, *, latest: date):
    """1명 등록 + 기준일 latest 스냅샷 → payload 생성 경로의 공통 페이크 배선."""
    targets = [SimpleNamespace(discord_user_id=10, nickname="손바", ocid="o1")]

    async def fake_get_targets(sf, guild_id, realm=None):
        return targets

    async def fake_latest(sf, guild_id, ocids, on_or_before, realm=None):
        return latest

    async def fake_snapshots_on(sf, guild_id, snap_date, realm=None):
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

    captured: dict = {}

    async def fake_history_progress(sf, guild_id, labels, dates, *, realm=None):
        captured["history_ref"] = dates[-1]
        return {label: [(latest, 287.5)] for label in labels.values()}

    def fake_render(entries):
        captured["entries"] = entries
        return b"PNG"

    monkeypatch.setattr(broadcast, "get_targets", fake_get_targets)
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
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_payload(object(), deps, 1)
    assert payload is not None
    assert payload.embed.description is None  # 순위는 그림에만
    [entry] = captured["entries"]
    assert (entry.name, entry.level, entry.percent) == ("손바", 287, 50)
    assert entry.face is None  # 라이브 조회 실패 → 실루엣


async def test_payload_face_comes_from_live_basic_and_first_place_cheers(monkeypatch):
    """얼굴은 이미 받은 basic 의 그림 주소로. 그릴 기록이 없는 사람도 얼굴·레벨은 나온다."""
    captured = _period_patches(monkeypatch, n=3)
    urls: list[str] = []

    async def live(deps, tgts):
        return {"o1": (299, 50.0), "o2": (298, None)}  # o3 는 조회 실패

    async def no_history(sf, guild_id, labels, dates, *, realm=None):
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
    assert await broadcast.build_payload(object(), deps, 1) is not None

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
    """`/내캐릭터 경험치`: 닉이 같아도 선이 섞이지 않고 챌린저스가 구분된다."""
    captured = _period_patches(monkeypatch, n=2)

    async def history(sf, guild_id, labels, dates, *, realm=None):
        level = {"o1": 299.0, "o2": 210.0}
        return {key: [(d, level[key]) for d in dates] for key in labels.values()}

    monkeypatch.setattr(broadcast.service, "history_progress", history)
    targets = [
        Target(1, 1, "메이트", "o1", world="스카니아"),
        Target(1, 2, "메이트", "o2", world="챌린저스3"),
    ]
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    for realm, marks in ((None, [False, True]), (Realm.CHALLENGERS, [False, False])):
        await broadcast.build_targets_payload(
            deps,
            1,
            targets,
            labels={"o1": "메이트", "o2": "메이트"},
            title="t",
            min_ranked=1,
            realm=realm,
        )
        entries = captured["entries"]
        assert [e.points[0][1] for e in entries] == [299.0, 210.0]
        assert [e.challengers for e in entries] == marks


async def test_build_payload_falls_back_to_latest_snapshot_date(monkeypatch):
    # 자정~넥슨 전일 데이터 생성 사이(D-1 미준비): 기준일이 가장 최근 스냅샷 일자(D-2)로
    # 내려가 그래프·순위판이 그대로 뜬다(특정 시각 가정 없음).
    from datetime import datetime, timedelta

    d2 = (datetime.now(broadcast.KST) - timedelta(days=2)).date()
    captured = _single_target_payload_patches(monkeypatch, latest=d2)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_payload(object(), deps, 1)
    assert payload is not None
    assert payload.ref_date == d2  # 기준일 = 폴백된 최근 스냅샷 일자
    assert captured["history_ref"] == d2  # 기간 이력 창도 같은 기준일로 끝난다


async def test_build_payload_caps_graph_to_top_ten(monkeypatch):
    # 등재 12명 → 그래프에는 상위 10명(레벨 내림차순).
    n = 12
    targets = [
        SimpleNamespace(discord_user_id=i, nickname=f"유저{i:02d}", ocid=f"o{i}")
        for i in range(1, n + 1)
    ]

    async def fake_get_targets(sf, guild_id, realm=None):
        return targets

    async def fake_latest(sf, guild_id, ocids, on_or_before, realm=None):
        return on_or_before  # D-1 스냅샷 존재(폴백 없음)

    async def fake_snapshots_on(sf, guild_id, snap_date, realm=None):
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

    async def fake_history_progress(sf, guild_id, labels, dates, *, realm=None):
        return {label: [(date(2026, 6, 13), 290.0)] for label in labels.values()}

    captured: dict[str, object] = {}

    def fake_render(entries):
        captured["entries"] = entries
        return b"PNG"

    monkeypatch.setattr(broadcast, "get_targets", fake_get_targets)
    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    monkeypatch.setattr(broadcast.service, "snapshots_on", fake_snapshots_on)
    monkeypatch.setattr(broadcast.service, "live_levels", fake_live_levels)
    monkeypatch.setattr(broadcast.service, "history_progress", fake_history_progress)
    monkeypatch.setattr(broadcast.service, "backfill", _noop_backfill)
    monkeypatch.setattr(
        broadcast.leaderboard_image, "render_progress_graph", fake_render
    )

    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_payload(object(), deps, 1)
    assert payload is not None

    # 상위 10명만, 순위 순서 그대로(렌더러는 재정렬 안 함).
    assert broadcast._TOP_N == 10
    assert [e.name for e in captured["entries"]] == [
        f"유저{i:02d}" for i in range(1, 11)
    ]


# ── build_specified_payload: 지정 유저만 표시 + 빠진 인원 안내 ─────────────────


def _patch_specified(monkeypatch, targets, snap_users):
    """대상 지정 payload 경로 페이크. targets = get_targets 반환, snap_users = 스냅샷 있는 유저 id."""
    captured: dict = {}

    async def fake_get_targets(sf, guild_id, user_ids=None, realm=None):
        ids = set(user_ids or [])
        return [t for t in targets if t.discord_user_id in ids]

    async def fake_latest(sf, guild_id, ocids, on_or_before, realm=None):
        return on_or_before

    async def fake_snapshots_on(sf, guild_id, snap_date, realm=None):
        return [
            SimpleNamespace(
                discord_user_id=t.discord_user_id,
                ocid=t.ocid,
                snapshot_date=snap_date,
                character_level=270 + t.discord_user_id,
                exp_rate=50.0,
            )
            for t in targets
            if t.discord_user_id in snap_users
        ]

    async def fake_live_levels(deps, tgts):
        return {}

    async def fake_history_progress(sf, guild_id, labels, dates, *, realm=None):
        return {label: [(dates[-1], 275.0)] for label in labels.values()}

    def fake_render(entries):
        captured["entries"] = entries
        return b"PNG"

    monkeypatch.setattr(broadcast, "get_targets", fake_get_targets)
    monkeypatch.setattr(broadcast.service, "latest_snapshot_date", fake_latest)
    monkeypatch.setattr(broadcast.service, "snapshots_on", fake_snapshots_on)
    monkeypatch.setattr(broadcast.service, "live_levels", fake_live_levels)
    monkeypatch.setattr(broadcast.service, "history_progress", fake_history_progress)
    monkeypatch.setattr(broadcast.service, "backfill", _noop_backfill)
    monkeypatch.setattr(
        broadcast.leaderboard_image, "render_progress_graph", fake_render
    )
    return captured


async def test_build_specified_payload_shows_only_targets_with_note(monkeypatch):
    # 지정 3명 중 1명은 미등록(target 없음), 1명은 데이터 없음 → 표시 1명 + '2명 미등록/데이터 없음'.
    targets = [
        SimpleNamespace(discord_user_id=1, nickname="손바", ocid="o1"),
        SimpleNamespace(discord_user_id=2, nickname="라딘", ocid="o2"),
    ]
    captured = _patch_specified(
        monkeypatch, targets, snap_users={1}
    )  # uid2 는 스냅샷 없음
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_specified_payload(deps, 1, [1, 2, 999])
    assert payload is not None
    desc = payload.embed.description or ""
    assert [e.name for e in captured["entries"]] == ["손바"]  # 데이터 있는 1명만
    assert "2명은 미등록/데이터 없음" in desc  # uid2(데이터 없음) + uid999(미등록)


async def test_build_specified_payload_none_when_no_registered(monkeypatch):
    # 지정 유저가 전원 미등록(get_targets 빈 목록) → None(호출자가 안내).
    async def fake_get_targets(sf, guild_id, user_ids=None, realm=None):
        return []

    monkeypatch.setattr(broadcast, "get_targets", fake_get_targets)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    assert await broadcast.build_specified_payload(deps, 1, [7, 8]) is None


async def test_build_specified_payload_no_note_when_all_shown(monkeypatch):
    # 지정 2명 전원 표시되면 안내 줄 없음.
    targets = [
        SimpleNamespace(discord_user_id=1, nickname="손바", ocid="o1"),
        SimpleNamespace(discord_user_id=2, nickname="라딘", ocid="o2"),
    ]
    _patch_specified(monkeypatch, targets, snap_users={1, 2})
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_specified_payload(deps, 1, [1, 2])
    assert payload is not None
    assert "미등록/데이터 없음" not in (payload.embed.description or "")


# ── 기간 확장: 표시 대상만 기간 백필 (docs/exp-period-work-order.md) ──


def _period_patches(monkeypatch, n: int):
    """등록 n명(레벨 내림차순) + 기간 이력 페이크. captured 에 백필·이력·렌더 인자를 모은다."""
    targets = [
        SimpleNamespace(discord_user_id=i, nickname=f"유저{i:02d}", ocid=f"o{i}")
        for i in range(1, n + 1)
    ]
    captured: dict = {"backfills": []}

    async def fake_get_targets(sf, guild_id, realm=None):
        return targets

    async def fake_latest(sf, guild_id, ocids, on_or_before, realm=None):
        return date(2026, 10, 5)

    async def fake_snapshots_on(sf, guild_id, snap_date, realm=None):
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

    async def fake_backfill(deps, guild_id, tgts, days=8, *, dates=None):
        captured["backfills"].append(([t.ocid for t in tgts], dates))

    async def fake_history_progress(sf, guild_id, labels, dates, *, realm=None):
        captured["dates"] = list(dates)
        return {label: [(d, 280.0) for d in dates] for label in labels.values()}

    def fake_render(entries):
        captured["entries"] = entries
        return b"PNG"

    monkeypatch.setattr(broadcast, "get_targets", fake_get_targets)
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
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_payload(object(), deps, 1)
    assert payload is not None

    expected_dates = broadcast.service.sample_dates(date(2026, 10, 5), 30)
    [(ocids, dates)] = captured["backfills"]
    assert ocids == [f"o{i}" for i in range(1, 11)]  # 표시 Top10 만(11·12위 0콜, D7)
    assert dates == expected_dates  # 달력 앵커 샘플 날짜만
    assert captured["dates"] == expected_dates  # 이력도 같은 샘플 날짜


async def test_build_payload_period_7_days_samples_every_day(monkeypatch):
    captured = _period_patches(monkeypatch, n=2)
    deps = SimpleNamespace(session_factory=object(), nexon=object())
    payload = await broadcast.build_payload(object(), deps, 1, period_days=7)
    assert payload is not None
    assert len(captured["dates"]) == 7  # 7일 = 매일(종전과 동일)


def test_exp_command_period_option_first_with_30_14_7_choices():
    # `기간`은 유저1~5 앞(D8 — 목록 끝에 묻히지 않게), 기본값 30일이 맨 위.
    from maple_mate.bot.core import MapleMateBot

    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    cmd = bot.tree.get_command("경험치")
    names = [p.display_name for p in cmd.parameters]
    assert names == ["기간", "유저1", "유저2", "유저3", "유저4", "유저5", "모드"]
    assert [c.value for c in cmd.parameters[0].choices] == [30, 14, 7]
    assert not cmd.parameters[0].required
