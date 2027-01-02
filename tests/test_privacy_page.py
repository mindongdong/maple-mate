"""처리방침(`site/content/privacy.mdx`)이 코드가 저장하는 것, 지우는 때와 같은지 (#149, #135)."""

from __future__ import annotations

import importlib
import pkgutil
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

import maple_mate
from maple_mate.bot import texts
from maple_mate.compare.data import KEEP as COMPARE_KEEP
from maple_mate.database.core import Base
from maple_mate.error_log.summary import RETENTION_DAYS as ERROR_DAYS
from maple_mate.guilds.service import CONFIRM_GAP, FORGET
from maple_mate.guilds.service import KEEP as LEFT_BEHIND
from maple_mate.history.service import HISTORY_CACHE_RETENTION_DAYS
from maple_mate.leaderboard.service import RETENTION_DAYS as EXP_DAYS
from maple_mate.metrics.service import Item
from maple_mate.news.game_achievements import ACHIEVEMENTS
from maple_mate.notification.scheduler import OPS_SUMMARY_HOUR, OPS_SUMMARY_MINUTE
from maple_mate.plan import service as plans
from maple_mate.registration.auto_sync import MAX_SAVED_CHARACTERS
from maple_mate.registration.service import _OWNED, MAX_CHARACTERS_PER_USER
from maple_mate.share.service import KEEP as SHARE_DAYS

_DAILY = f"다음 날 {OPS_SUMMARY_HOUR:02}:{OPS_SUMMARY_MINUTE:02}까지"
_ROOT = Path(__file__).parents[1]
_SITE = _ROOT / "site"
_PAGE = (_SITE / "content/privacy.mdx").read_text(encoding="utf-8")


def _section(anchor: str) -> str:
    """그 절의 글. 소제목이 있으면 다음 제목 앞까지다."""
    (body,) = re.findall(rf"^#+ .*\[#{anchor}\]$(.*?)(?=^#|\Z)", _PAGE, re.M | re.S)
    return body


def _rows(anchor: str) -> dict[str, str]:
    """그 절의 표. 첫 칸 → 둘째 칸."""
    cells = re.findall(r"^\| (.+?) \| (.+) \|$", _section(anchor), re.M)
    return {name: text for name, text in cells if name != "---"}


# ── 저장하는 것 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Stored:
    """표 하나를 처리방침의 어느 줄에 적었는지. 열까지 적어 두어 열을 더해도 페이지를 다시 보게 한다."""

    anchor: str
    rows: tuple[str, ...]
    columns: str


ME, SERVER = "store-me", "store-server"
# 유저와 서버를 가리키는 열. 절의 첫 문장과 줄에 적혀 있다
_IDS = {"guild_id", "discord_user_id"}
_ALERT, _SERVER = "알림 설정", "서버와 채널 설정"
_RIVALS = "소식의 직전 비교 값"
# DB 가 아니라 비공개 저장소에 둔다 (#161)
_INQUIRY = "문의 글과 보낸 사람의 디스코드 유저 ID"

TABLES = {
    "user_profile": Stored(
        ME,
        ("API 키", "대표 캐릭터"),
        "api_key_encrypted key_registered_at key_invalid_at key_merge_notice representative_ocid",
    ),
    "user_character": Stored(
        ME,
        ("캐릭터",),
        "ocid maple_nickname level world pinned excluded scheduler_hidden missed_on created_at",
    ),
    "user_exp_snapshot": Stored(
        ME,
        ("레벨과 경험치 기록",),
        "ocid snapshot_date realm character_level exp_rate fetched_at",
    ),
    "history_cache": Stored(
        ME, ("스타포스·잠재 조회 기록",), "account_key type date payload fetched_at"
    ),
    "news_enhance_mark": Stored(
        ME, ("강화 기록을 어디까지 확인했는지(시각)",), "kind seen_at"
    ),
    "news_game_achievement": Stored(
        ME, ("메이플 업적을 이뤘는지",), "accounts states checked_at"
    ),
    "news_best": Stored(
        ME,
        ("대표 캐릭터의 최고 레벨·유니온·전투력",),
        "ocid kind value updated_at",
    ),
    "user_notification": Stored(ME, (_ALERT,), "kind"),
    "user_dm_block": Stored(ME, (_ALERT,), "blocked_at"),
    "user_scheduler_subscription": Stored(
        ME, (_ALERT,), "hour excluded_categories enabled"
    ),
    "error_log": Stored(
        ME,
        ("오류 기록",),
        "id timestamp command target_ocid error_type retry_count resolved detail",
    ),
    "channel_settings": Stored(
        SERVER,
        (_SERVER,),
        "channel_id notice_alert sunday_alert exp_alert news_alert news_private"
        " news_board_message_id news_thread_id news_stopped_at",
    ),
    "news_card_day": Stored(SERVER, (_SERVER,), "realm day cards"),
    "news_member": Stored(
        SERVER,
        ("참여 여부",),
        "created_at luck_shown enhance_news destroy_news achievement_news share_shown",
    ),
    "share_link": Stored(
        SERVER,
        ("공유 링크",),
        "code field realm slot friend_ids created_at expires_at closed_at",
    ),
    "guild_welcome": Stored(SERVER, ("환영한 기록",), "welcomed_at"),
    "plan": Stored(
        SERVER,
        ("일정",),
        "id kind boss difficulty title start_at channel_id message_id creator_id"
        " capacity weekly moves reminded_at created_at",
    ),
    "plan_member": Stored(ME, ("들어간 일정",), "plan_id joined_at"),
    "news_state": Stored(SERVER, (_RIVALS,), "realm ocid level progress"),
    "news_pair_state": Stored(
        SERVER, (_RIVALS,), "realm ocid_a ocid_b leader anchor last_sent flipped_on"
    ),
    "news_pending": Stored(
        SERVER, ("보낼 소식",), "id realm ocid kind detail created_at"
    ),
    # 이름이 `scheduler:`·`apart:<유저 ID>` 인 행은 알림 설정, 나머지는 서버 설정이다:
    # `guild:`·`first-pair:`·`exp-graph:`·`news-off:`·`share-told:<서버 ID>`.
    # 나머지는 마지막으로 올린 공지처럼 누구의 것도 아니다. 아래 `test_named_marks…` 가 접두사를 지킨다
    "notice_state": Stored(SERVER, (_SERVER,), "category last_identifier updated_at"),
}
LEGACY = "서버마다 따로 저장하던 예전 기록"
LEGACY_TABLES = {
    "registration": "api_key_encrypted representative_ocid created_at updated_at",
    "character": "ocid maple_nickname level world created_at updated_at",
    "scheduler_subscription": "hour excluded_categories created_at updated_at",
    "notification_subscription": "kind created_at",
    "exp_snapshot": "ocid snapshot_date realm character_level exp_rate fetched_at",
}
# 누구의 것인지 알 수 없는 값
NOBODY = {
    "usage_metric": "day item count",
    "learned_equipment_level": "item_name base_equipment_level observed_at",
}


def _models() -> sa.MetaData:
    for module in pkgutil.walk_packages(maple_mate.__path__, "maple_mate."):
        if module.name.endswith(".models"):
            importlib.import_module(module.name)
    return Base.metadata


def _unlisted(metadata: sa.MetaData) -> dict[str, set[str]]:
    """처리방침에 적었는지 확인하지 않은 표와 열."""
    listed = {name: stored.columns for name, stored in TABLES.items()}
    listed |= LEGACY_TABLES | NOBODY
    found = {
        name: {*table.columns.keys()} - _IDS - {*listed.get(name, "").split()}
        for name, table in metadata.tables.items()
    }
    return {name: columns for name, columns in found.items() if columns}


def test_everything_we_store_is_on_the_page():
    metadata = _models()
    assert _unlisted(metadata) == {}, "privacy.mdx 를 고치고 이 파일의 표에 더한다"
    assert {*metadata.tables} == {*TABLES, *LEGACY_TABLES, *NOBODY}
    for name, stored in TABLES.items():
        assert {*stored.rows} <= {*_rows(stored.anchor)}, name
    assert LEGACY in _rows("period")


def test_the_page_tells_nothing_we_do_not_store():
    for anchor in (ME, SERVER):
        told = {row for t in TABLES.values() if t.anchor == anchor for row in t.rows}
        assert {*_rows(anchor)} - {"데이터", _INQUIRY} == told
    for anchor in (ME, "period"):
        assert _INQUIRY in _rows(anchor)
    assert "GitHub" in _section("inquiry") and "[문의](#inquiry)" in _section("out")


def test_a_table_or_a_column_the_page_misses_is_caught():
    metadata = sa.MetaData()
    who = sa.Column("discord_user_id", sa.BigInteger, primary_key=True)
    sa.Table("birthday", metadata, who, sa.Column("born_on", sa.Date))
    old = sa.Column("discord_user_id", sa.BigInteger, primary_key=True)
    sa.Table("user_dm_block", metadata, old, sa.Column("phone", sa.Text))
    assert _unlisted(metadata) == {"birthday": {"born_on"}, "user_dm_block": {"phone"}}


def test_nobody_can_be_found_in_the_tables_the_page_calls_anonymous():
    tables = _models().tables
    for name, columns in NOBODY.items():
        assert {*tables[name].columns.keys()} == {*columns.split()}


def test_named_marks_are_the_ones_on_the_page():
    """`notice_state` 의 이름에 ID 를 넣는 곳. 새로 생기면 페이지에 적고 여기에 더한다."""
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (_ROOT / "maple_mate").rglob("*.py")
        if "alembic" not in path.parts
    )
    assert {*re.findall(r'^([A-Z_]+_KEY) = "[\w-]+:"', source, re.M)} == {
        "ALERTED_KEY",
        "APART_KEY",
        "GUILD_KEY",
        "FIRST_PAIR_KEY",
        "GRAPH_KEY",
        "COUNTED_KEY",
        "NEWS_OFF_KEY",
        "SHARE_TOLD_KEY",
        "JOB_KEY",  # 잡의 이름이라 누구의 것도 아니다
        "CATCH_UP_KEY",  # 위와 같다 (#157)
    }
    for mark in ("오늘 스케줄러 알림을 보냈다는", "알림을 보내지 못했다는"):
        assert f"{mark} 표시" in _rows(ME)[_ALERT]
        assert f"{mark} 표시" in _rows("period")
    for mark in (
        "메이트가 있는 서버인지",
        "첫 비교 카드",
        "소식 없이 쓰기로 했는지",
        "개편 안내를 올렸는지",
        "공유 링크 안내를 올렸는지",
    ):
        assert mark in _rows(SERVER)[_SERVER]


def test_the_number_of_saved_characters_is_real():
    section = _section(ME)
    assert f"레벨이 높은 {MAX_CHARACTERS_PER_USER}개" in section
    assert f"한 사람에 {MAX_SAVED_CHARACTERS}개가 되면 더 넣지 않아요" in section


def test_the_page_tells_about_achievements():
    row = _rows(ME)["메이플 업적을 이뤘는지"]
    assert f"업적 {len(ACHIEVEMENTS)}개" in row
    assert "강화·파괴·업적 소식을" in _rows(SERVER)["참여 여부"]
    assert "새로 이룬 업적" in _section("out")
    assert "이 서버에서 몇 번째인지" in _section("out")  # (#310)
    assert "업적 소식을 꺼도" in _section("out")
    assert "업적" in _rows(SERVER)["보낼 소식"]
    assert "바로" in _rows("period")["메이플 업적을 이뤘는지"]


def test_the_page_tells_who_sees_old_achievements():
    """참여하기 전에 이룬 것도 `같이 노릴 업적` 에서 같은 서버의 켠 친구에게 보인다(#312)."""
    assert "`같이 노릴 업적`" in _rows(ME)["메이플 업적을 이뤘는지"]
    [line] = re.findall(r"^- .*`같이 노릴 업적`.*$", _section("out"), re.M)
    for said in ("참여하기 전에 이룬", "같은 서버", "업적 소식을 켠", "이름"):
        assert said in line, said


def test_the_page_tells_what_goes_out_to_the_channel():
    """유니온의 새 기록도 일일 소식으로 채널에 올라간다(#355)."""
    out = _rows("out")["참여한 서버의 채널"]
    for shown in ("레벨과 경험치", "유니온 레벨", "전투력", "장비", "강화 운"):
        assert shown in out, shown


def test_the_page_tells_how_to_leave_luck():
    """참여는 두고 강화 운에서만 빠질 수 있다(#287)."""
    assert "강화 운과 강화·파괴·업적 소식을 켰는지" in _rows(SERVER)["참여 여부"]
    assert "강화 운은 내 설정의 참여에서 따로 끌 수 있어요" in _section("out")


def test_the_page_tells_about_plans():
    """제목은 유저가 적은 글이 처음으로 저장되고 공개되는 곳이고, 키가 없는 사람도 저장한다(#413)."""
    row = _rows(SERVER)["일정"]
    for told in ("제목", "시작하는 시각", "만든 사람", "채널", "메시지 ID", "보스"):
        assert told in row, told
    assert "키를 등록하지 않아도" in _rows(ME)["들어간 일정"]
    period = _rows("period")["일정과 들어간 사람"]
    hours = plans.KEEP // timedelta(hours=1)
    assert f"시작하고 {hours}시간 뒤" in period
    for when in (
        "취소하거나",
        "마지막 사람이 빠지면",
        "서버를 나가면",
        "키를 삭제하면",
    ):
        assert when in period, when
    out = _section("out")
    (title,) = re.findall(r"^- .*적은 제목.*$", out, re.M)
    assert "채널" in title and "누구나" in title
    (name,) = re.findall(r"^- .*`같이 가기`.*$", out, re.M)
    assert "참여하지 않아도" in name and "서버 별명" in name


def test_the_page_tells_what_a_share_link_keeps():
    assert "친구의 공유 링크에 나오기를 켰는지" in _rows(SERVER)["참여 여부"]
    row = _rows(SERVER)["공유 링크"]
    for told in ("코드", "만든 사람", "이름이 보이는 친구", "만료 시각", "부위"):
        assert told in row, told
    for told in ("그림", "글"):  # 저장소에 있는 것
        assert told in row, told


def test_the_page_tells_who_sees_a_share_link():
    """참여한 서버 밖으로 나가는 것은 공유 링크뿐이다 (#369)."""
    facts = _PAGE.split("mm-facts")[1].split("</div>")[0]
    assert "서버에만" not in _PAGE and "공유 링크" in facts
    row = _rows("out")["공유 링크를 받은 사람"]
    for told in ("캐릭터의 이름", "캐릭터의 모습", "비교한 값", "디스코드가 없어도"):
        assert told in row, told
    assert "별명은 나가지 않아요" in row
    [hidden] = re.findall(r"^- .*가린 친구.*$", _section("out"), re.M)
    for told in ("순위", "어림수", "꺼 둔", "알리기 전"):
        assert told in hidden, told


def test_the_page_tells_when_a_share_link_closes():
    """닫히는 때는 `tests/db/test_share_links.py` 의 `EVENTS` 가 실제 DB 에서 본다."""
    row = _rows("period")["공유 링크"]
    assert f"{SHARE_DAYS.days}일 뒤" in row
    for told in ("지우거나", "참여를 취소", "키를 삭제", "캐릭터를 빼", "강화 운"):
        assert told in row, told
    how = _rows("delete")
    assert "`공유 링크`" in how["공유 링크 지우기"]
    assert f"`{texts.ME_SHARE_SWITCH}`" in how["친구의 공유 링크에서 빠지기"]
    [left] = re.findall(r"^- 이미 보낸 공유 링크.*$", _section("delete"), re.M)
    assert "미리보기" in left and "저장한" in left
    [gone] = re.findall(r"^- 내가 서버를 나가도.*$", _section("delete"), re.M)
    assert "공유 링크" in gone
    assert "공유 링크" in _section("site") and "저장소" in _section("site")


def test_every_share_sentence_has_the_real_days():
    said = (*texts.START_SHARE, texts.SHARE_TOLD, texts.ME_SHARE_GUIDE)
    days = re.findall(r"(\d+)일", "\n".join((*said, texts.SHARE_MADE)))
    assert len(days) == 4 and {*days} == {str(SHARE_DAYS.days)}


def test_the_page_tells_how_many_rolls_go_out():
    """동의 화면의 `소식` 과 같은 말을 한다(#306)."""
    assert "레전드리를 몇 번 만에 띄웠는지" in _section("out")


def test_the_page_tells_about_cheers():
    """누른 사람의 이름이 공개 소식에 남고, 참여자가 아니면 빼지 못한다(#304)."""
    assert "`축하하기`를 누르면 그 소식에 내 이름이 남아요" in _section("out")
    (line,) = re.findall(r"^- .*`축하하기`로 남긴 이름.*$", _section("delete"), re.M)
    assert "참여를 취소하거나 키를 삭제해도 남고" in line
    assert "스스로 뺄 수 없어요" in line


def test_the_page_tells_when_a_character_leaves():
    """규칙은 `auto_sync._leaving`, 실제로 지우는 것은 `tests/db/test_auto_sync.py` 가 본다."""
    section = _section(ME)
    assert "다른 날 두 번 이어서 빠졌을 때 자동으로 지워요" in section
    for kept in ("직접 등록한", "대표로 고른", "내 설정에서 뺀"):
        assert f"{kept} 캐릭터" in section
    assert "다른 날 두 번 이어서" in _rows("period")["자동으로 저장한 캐릭터"]


COUNTED = {
    Item.GUILDS: "메이트가 있는 서버 수",
    Item.REGISTERED: "키를 등록한 사람 수",
    Item.GUILD_JOIN: "초대되고",
    Item.GUILD_LEAVE: "나간 횟수",
    Item.COMPARE: "`/비교`를 연 횟수",
    Item.COMPARE_CARD: "올라간 비교 카드 수",
    Item.FOLLOW_PRESS: "다른 사람의 카드에서 버튼을 누른 횟수",
    Item.FOLLOWED_CARD: "그런 카드 수",
    Item.ITEM_VIEW: "아이템 화면을 본 횟수",
    Item.GRAPH_VIEW: "경험치 그래프를 본 횟수",
    Item.NEWS_SENT: "올린 소식 수",
    Item.NEWS_REACTION: "소식의 버튼을 누른 횟수",
    Item.ITEM_NEWS: "소식과 자랑 카드의 `내 것과 비교`를 누른 횟수",
    Item.BRAG: "올라간 자랑 카드 수",
    Item.PLAN_NEW: "만든 일정 수",
    Item.PLAN_JOIN: "`같이 가기`로 들어간 횟수",
    Item.SHARE_COMPARE: "비교로 만든 공유 링크 수",
    Item.SHARE_BRAG: "자랑으로 만든 공유 링크 수",
    Item.SHARE_CLOSED: "만든 사람이 지운 공유 링크 수",
}


def test_every_count_is_on_the_page():
    assert {*COUNTED} == {*Item}
    for text in ("날짜, 항목, 횟수만", *COUNTED.values()):
        assert text in _section("usage")


# ── 보관 기간과 지우는 방법 ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("row", "text"),
    [
        ("레벨과 경험치 기록", f"{EXP_DAYS}일 뒤"),
        ("스타포스·잠재 조회 기록", f"{HISTORY_CACHE_RETENTION_DAYS}일 뒤"),
        ("오류 기록", f"{ERROR_DAYS}일 뒤"),
    ],
)
def test_the_page_tells_the_real_retention(row, text):
    assert text in _rows("period")[row]


@pytest.mark.parametrize(
    "text",
    [
        "그 서버의 채널 설정과 소식 참여 기록을 지워요",
        f"늦어도 {_DAILY}",
        f"오프라인이었으면 다시 연결된 {_DAILY}",
    ],
)
def test_the_page_tells_when_a_removed_server_is_forgotten(text):
    (line,) = re.findall(r"^- 메이트를 서버에서 내보내면.*$", _PAGE, re.M)
    assert text in line


def test_the_second_check_fits_in_a_day():
    """켜질 때의 첫 확인과 다음 날의 확인 사이가 이보다 짧으면 지우는 날이 하루 밀린다."""
    assert CONFIRM_GAP < timedelta(hours=OPS_SUMMARY_HOUR)


def test_what_a_removed_server_takes_with_it():
    """서버마다 저장하는 것은 모두 지우고, 남는 것은 페이지에 적힌 둘이다."""
    named = {"notice_state"}  # 서버 ID 가 열이 아니라 이름에 있다
    named.add("share_link")  # 지우지 않고 따로 닫는다. 저장소의 파일을 먼저 지워야 한다
    ours = {name for name, stored in TABLES.items() if stored.anchor == SERVER}
    assert {table.__tablename__ for table in FORGET} == ours - named
    assert {*LEFT_BEHIND} == {"error_log", *LEGACY_TABLES}
    assert "메이트를 서버에서 내보내도 그때까지 남아요" in _rows("period")["오류 기록"]


def test_deleting_the_key_takes_everything_of_mine():
    """어느 표에도 흔적이 없는지는 `tests/db/test_accounts.py` 가 실제 DB 에서 본다."""
    owned = {table.__tablename__ for table in _OWNED}
    assert owned <= {*TABLES}
    mine = {name for name, stored in TABLES.items() if stored.anchor == ME}
    # 유저 ID 가 열에 없어 따로 지우는 둘과, 남는다고 적은 오류 기록
    assert mine - owned == {"history_cache", "news_best", "error_log"}
    assert "오류 기록과 문의를 뺀 내 것" in _rows("delete")["모두 지우기"]


def test_buttons_on_the_page_are_real():
    """지우는 방법에 나오는 버튼과 메뉴의 이름. 봇의 문구가 바뀌면 페이지도 고친다."""
    named = {*re.findall(r"`([^`]+)`", _section("delete"))}
    real = {texts.ME_KEY_DELETE, texts.ME_DATA_DELETE, texts.ME_KEY_CHANGE}
    real |= {texts.ME_LEAVE, texts.ME_SHOW, texts.SCHEDULER_SETTINGS}
    real |= {texts.ME_JOIN_SWITCHES["luck"], texts.NEWS_CHEER}
    real |= {texts.ME_SHARE, texts.ME_SHARE_PICK, texts.ME_SHARE_CLEAR}
    real |= {texts.ME_SHARE_SWITCH, texts.ME_SHARE_KEEP_OFF}
    assert named == real


def test_backups_keep_what_the_page_says():
    script = (_ROOT / "ops/backup/backup.sh").read_text(encoding="utf-8")
    (days,) = re.findall(r"^KEEP=(\d+)$", script, re.M)
    assert f"최근 {days}개를 보관해요" in _section("period")
    assert f"보통 {days}일 안에 사라져요" in _section("period")
    # 지우는 방법만 읽어도 백업에는 남는다는 것을 안다
    assert f"[백업](#period)에는 보통 {days}일" in _section("delete")


def test_the_page_tells_where_the_last_backup_before_the_renewal_is():
    """0.2.0 베타는 배포 직전 백업을 따로 받지 않는다. 남는 것은 Railway 가 떠 둔 하나다(#152)."""
    period = _section("period")
    assert "Railway의 백업 하나는 2027년 1월 12일에 지워져요" in period
    assert "운영자의 컴퓨터" not in period


def test_memory_is_kept_as_long_as_the_page_says():
    hours = COMPARE_KEEP // timedelta(hours=1)
    assert f"비교에 쓴 값은 {hours}시간이 지나면 지워요" in _section("store-memory")


# ── 사이트와 빈칸 ───────────────────────────────────────────────────────────


def test_the_site_has_no_cookies_or_analytics():
    """쓰기 시작하면 `사이트` 절을 고친다."""
    files = [
        path
        for folder in ("app", "components", "lib")
        for path in (_SITE / folder).rglob("*")
        if path.suffix in {".ts", ".tsx", ".css"}
    ]
    code = "\n".join(path.read_text(encoding="utf-8") for path in files)
    code += (_SITE / "package.json").read_text(encoding="utf-8")
    assert not re.search(r"cookie|analytics|gtag|next/script|<script|<iframe", code)
    (outside,) = re.findall(r"@import url\('(https:[^']+)", code)
    font = re.match(
        r"https://cdn\.jsdelivr\.net/gh/orioncactus/pretendard@v\d+\.\d+\.\d+/", outside
    )
    assert font and "jsDelivr" in _section("site")
    # 브라우저에는 그 버전의 글꼴만 바깥에서 받게 한다
    config = (_SITE / "next.config.mjs").read_text(encoding="utf-8")
    assert re.findall(r"https?://[^\s'`]+", config) == [font[0]]


@pytest.mark.parametrize(
    "header",
    [
        "Content-Security-Policy",
        "X-Frame-Options",
        "X-Content-Type-Options",
        "Referrer-Policy",
        "Permissions-Policy",
    ],
)
def test_every_page_has_the_security_headers(header):
    config = (_SITE / "next.config.mjs").read_text(encoding="utf-8")
    assert f"key: '{header}'" in config
    assert "source: '/:path*', headers: SECURITY_HEADERS" in config


def test_blanks_for_the_owner_do_not_show():
    """채우지 않은 자리와 메일 주소가 없다. 문의는 디스코드로 받는다(2026-12-31 소유자 결정).

    Nextra 는 `{/* */}` 주석까지 페이지 소스에 넣으므로 메모도 두지 않는다.
    """
    for word in ("소유자", "채울", "TODO", "미정", "{/*", "<!--"):
        assert word not in _PAGE, word
    assert not re.search(r"<[^>]*[가-힣][^>]*>", _PAGE)  # `<베타 배포일>` 같은 빈칸
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w", _PAGE)
    assert "디스코드로 받아요" in _section("contact")
