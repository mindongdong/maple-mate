"""표(`tests/permission_table.py`)의 버튼과 명령을 실제 Postgres 에서 하나씩 눌러 본다 (#141).

서버에는 갑(`FRIEND`, 서버 관리 권한자), 을(`ME`), 참여하지 않은 사람(`OUTSIDER`)이 있다. 갑과 을은 두 서버에
참여했고 저장된 것이 같은 모양이다. 갑이 연 메시지를 을이 눌러, 바뀐 행과 을이 본 글과 채널에 올라간 글을 모은다.
클릭은 봇 전체(`on_interaction`)가 받고, 넥슨은 가짜다. 간격 제한은 없는 것으로 한다.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import httpx
import pytest
import sqlalchemy as sa

from maple_mate.bot.cooldowns import ComponentCooldown
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.old_buttons import NEW_IDS, NEW_IDS_IN_DM
from maple_mate.compare import brag, data, ids, limits, solo
from maple_mate.news import service as news
from maple_mate.news.game_achievements import ACHIEVEMENTS
from maple_mate.scheduler import fetch as scheduler
from maple_mate.settings import me, notices
from maple_mate.share import commands as share
from maple_mate.share.service import KEEP

from ..card_helpers import texts as drawn_texts
from ..compare_helpers import FakeNexon
from ..permission_table import (
    BUTTONS,
    CHANNEL,
    COMMANDS,
    DM,
    ELSEWHERE,
    FRIEND,
    GUILD,
    ME,
    MY_PLAN,
    NEW_CHANNEL,
    OTHER_CHANNEL,
    OTHER_GUILD,
    OUTSIDER,
    SERVER,
    SHARED,
    Button,
    Place,
    Who,
    find,
)
from ..share_helpers import FakeBucket
from .conftest import _database
from .helpers import bot, insert, on_db
from .test_accounts import CIPHER, add_characters, add_profile, join, seed_everything

pytestmark = pytest.mark.db

_CROWD = range(201, 210)  # 전체 순위가 나오게 하는 참여자들
_PLACES = {GUILD: (CHANNEL, NEW_CHANNEL), OTHER_GUILD: (OTHER_CHANNEL,)}


# ── 저장된 것 ───────────────────────────────────────────────────────────────


def _seed(url: str) -> None:
    for user in (FRIEND, ME):
        seed_everything(url, user)
    # 저마다 올린 일정이 모레 시작한다. 을의 것에는 갑도 들어가 있다(#413)
    _run(url, "UPDATE plan SET start_at = now() + interval '2 days'")
    _run(url, "UPDATE plan SET channel_id = :channel, message_id = 77", channel=CHANNEL)
    _run(url, "INSERT INTO plan_member VALUES (:plan, :who)", plan=MY_PLAN, who=FRIEND)
    _run(url, "DELETE FROM guild_welcome")  # 다시 참여하면 환영한다
    for user in _CROWD:
        add_profile(url, user)
        add_characters(url, user, f"a{user}")
    join(url, *((GUILD, user) for user in _CROWD))
    add_profile(url, ELSEWHERE)
    add_characters(url, ELSEWHERE, f"a{ELSEWHERE}")
    join(url, (OTHER_GUILD, ELSEWHERE))
    on = {"news_alert": True, "notice_alert": True, "sunday_alert": True}
    insert(
        url,
        "channel_settings",
        [
            {"guild_id": GUILD, "channel_id": CHANNEL, **on},
            {"guild_id": OTHER_GUILD, "channel_id": OTHER_CHANNEL, **on},
        ],
    )
    # 공유 링크. 을이 만든 것과, 갑이 만들고 을이 나오는 것
    link = {"field": "power", "realm": "본서버", "guild_id": GUILD}
    link["expires_at"] = datetime.now(timezone.utc) + KEEP
    insert(
        url,
        "share_link",
        [
            {**link, "code": f"made-{maker}", "discord_user_id": maker, "friend_ids": f}
            for maker, f in ((ME, []), (FRIEND, [ME]))
        ],
    )
    # 소식이 견주는 앞의 값은 다른 서버에도 있다
    _run(
        url,
        "INSERT INTO news_state SELECT :there, realm, ocid, level, progress"
        " FROM news_state",
        there=OTHER_GUILD,
    )


def _run(url: str, sql: str, **values) -> None:
    on_db(url, lambda conn: conn.execute(sa.text(sql), values))


def _dump(url: str) -> dict[str, Counter[str]]:
    """테이블 → 행들."""

    def read(conn: sa.Connection) -> dict[str, Counter[str]]:
        tables = set(sa.inspect(conn).get_table_names()) - {"alembic_version"}
        return {
            table: Counter(
                conn.scalars(sa.text(f'SELECT to_jsonb(t)::text FROM "{table}" t'))
            )
            for table in sorted(tables)
        }

    return on_db(url, read)


@pytest.fixture(scope="module")
def seeded(server_url, user_template):
    """모든 테스트가 함께 쓰는 DB 의 (주소, 처음 행들)."""
    with _database(server_url, user_template) as (_, url):
        _seed(url)
        yield url, _dump(url)


@pytest.fixture
def world(seeded, monkeypatch):
    """처음 행들로 되돌린 DB 의 주소. 메모리에 둔 것도 비운다."""
    url, first = seeded
    for table, rows in _dump(url).items():
        if rows != first[table]:
            _run(url, f'DELETE FROM "{table}"')
    for table, rows in _dump(url).items():  # 함께 지워진 테이블까지
        if rows != first[table]:
            _run(
                url,
                f'INSERT INTO "{table}" SELECT * FROM'
                f' jsonb_populate_recordset(NULL::"{table}", CAST(:rows AS jsonb))',
                rows=f"[{','.join(first[table].elements())}]",
            )
    monkeypatch.setattr(ComponentCooldown, "retry_after", lambda *_: None)
    kept = data._values, data._failed, limits._busy, solo._invited, me._looks
    kept += (notices._told, share._count, share._recent)
    for memory in (*kept, brag._posted, scheduler._loaded, scheduler._today):
        memory.clear()
    Press.drawn = drawn_texts(monkeypatch)
    return url


# ── 넥슨과 디스코드 ─────────────────────────────────────────────────────────


class Nexon(FakeNexon):
    """키는 `<글>-<유저>` 이고, 그 유저의 계정에는 `a<유저>`, `b<유저>` 가 있다."""

    def __init__(self) -> None:
        super().__init__()
        for user in (FRIEND, ME, OUTSIDER, ELSEWHERE, *_CROWD):
            for ocid in (f"a{user}", f"b{user}"):
                self.power[ocid] = 1_000_000 * user
                self.level[ocid] = 270 + user / 100

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/character/list"):
            user = request.headers["x-nxopen-api-key"].split("-")[-1]
            mine = [
                {
                    "ocid": f"{letter}{user}",
                    "character_name": f"닉{letter}{user}",
                    "world_name": "스카니아",
                    "character_level": 280,
                }
                for letter in "ab"
            ]
            account = {"account_list": [{"character_list": mine}]}
            return httpx.Response(200, json=account)
        if path.endswith("/scheduler/character-state"):
            item = {"content_name": "몬스터파크", "now_count": 0, "max_count": 1}
            item |= {"registration_flag": "true", "type": "contents"}
            return httpx.Response(200, json={"daily_contents": [item]})
        return await super()._answer(request)


_PRESSED, _PRIVATE, _PUBLIC = "누른 메시지", "본인만", "모두"


class Press:
    """가짜 Interaction. 답이 누구에게 보이는지를 디스코드의 규칙대로 가른다."""

    drawn: list = []  # 그림에 그린 글

    def __init__(
        self,
        custom_id: str | None,
        user: int,
        *,
        values: tuple[str, ...] = (),
        place: Place = SERVER,
        group_dm: bool = False,
        own: bool = False,  # 본인만 보는 내 메시지에서 눌렀는지. 아니면 남이 연 공개 메시지다
        manager: bool = False,
    ) -> None:
        self.seen: list[str] = []  # 누른 사람이 본 글
        self.public: list[str] = []  # 채널에 새로 올라간 글
        self.ids: list[str] = []  # 답에 달린 버튼
        self.modals: list = []
        self.touched = False  # 누른 메시지를 바꿨는지
        self.changed: dict[str, list[dict]] = {}  # 테이블 → 생기거나 없어진 행
        self._first: str | None = None  # 첫 답이 보이는 곳
        self._thinking = False

        kinds = discord.InteractionType
        self.type = kinds.component if custom_id else kinds.application_command
        self.data: dict = {"custom_id": custom_id, "values": list(values)}
        if custom_id in ("mm:start:submit", "mm:plan:title"):
            self.type = kinds.modal_submit
            typed = {"type": 4, "value": f"{''.join(values)}-{user}"}
            self.data["components"] = [{"type": 18, "component": typed}]
        self.extras: dict = {}
        self.created_at = datetime.now(timezone.utc)
        self.context = discord.app_commands.AppCommandContext(
            guild=place is SERVER, dm_channel=not group_dm, private_channel=group_dm
        )
        self.guild = _guild(self) if place is SERVER else None
        self.guild_id = self.guild and GUILD
        self.channel_id = CHANNEL if self.guild else 1
        self.channel = self.guild and self.guild.get_channel(CHANNEL)
        self.app_permissions = discord.Permissions.all()
        self.closed = False  # 본인만 보는 메시지를 지웠는지
        self.user = SimpleNamespace(
            id=user, display_name=f"별명{user}", send=self._direct_message
        )
        self.permissions = discord.Permissions(manage_guild=manager, send_messages=True)
        self.dm = place is DM and not group_dm
        self.own = own or self.dm
        self.message = custom_id and _message(self, FRIEND if user != FRIEND else ME)
        self.response = SimpleNamespace(
            is_done=lambda: self._first is not None,
            send_message=self._send_message,
            edit_message=self._edit_message,
            defer=self._defer,
            send_modal=self._send_modal,
        )
        self.followup = SimpleNamespace(send=self._followup)

    def _answer(self, where: str, message: dict) -> None:
        text, ids = _read(message)
        self.seen.append(text)
        self.ids += ids
        if where == _PRESSED:
            self.touched = True
        elif where == _PUBLIC and not self.dm:
            self.public.append(text)

    def _begin(self, where: str) -> None:
        assert self._first is None, "첫 답은 한 번뿐이다"
        self._first = where

    async def _send_message(self, *, ephemeral=False, **message) -> None:
        self._begin(_PRIVATE if ephemeral else _PUBLIC)
        self._answer(self._first, message)

    async def _edit_message(self, **message) -> None:
        self._begin(_PRESSED)
        self._answer(_PRESSED, message)

    async def _defer(self, *, ephemeral=False, thinking=False) -> None:
        where = _PRIVATE if ephemeral else _PUBLIC
        if self.message and not thinking:
            where = _PRESSED
        self._begin(where)
        self._thinking = thinking

    async def _send_modal(self, modal) -> None:
        self._begin(_PRIVATE)
        self.modals.append(modal)

    async def _followup(self, *, ephemeral=False, **message) -> None:
        assert self._first is not None
        where = _PRIVATE if ephemeral else _PUBLIC
        if self._thinking:  # `생각하는 중` 의 자리를 채운다
            where, self._thinking = self._first, False
        self._answer(where, message)

    async def edit_original_response(self, **message) -> None:
        assert self._first is not None
        self._answer(self._first, message)

    async def original_response(self) -> SimpleNamespace:
        assert self._first == _PRESSED
        return SimpleNamespace(content="**소식**")

    async def delete_original_response(self) -> None:
        assert self._first is not None
        self.closed = self.own

    async def _direct_message(self, **message):
        self._answer(_PRIVATE, message)
        return SimpleNamespace(channel=SimpleNamespace(id=9))

    async def post(self, **message) -> SimpleNamespace:
        """봇이 채널에 올린다."""
        self._answer(_PUBLIC, message)
        if self.dm:  # 봇 DM 에서 눌러도 채널의 글은 모두가 본다
            self.public.append(self.seen[-1])
        return SimpleNamespace(id=78)

    def says(self, user: int) -> bool:
        """누른 사람이 본 글이나 채널의 글에 이 유저의 캐릭터나 별명이 있는지."""
        drawn = [str(word) for word, *_ in self.drawn]
        names = f"닉a{user}", f"닉b{user}", f"별명{user}"
        return any(name in text for text in (*self.seen, *drawn) for name in names)


def _message(press: Press, opener: int) -> SimpleNamespace:
    menus = {
        me.SHOW_ID: [f"{letter}{ME}" for letter in "ab"],
        me.SCHEDULER_SHOW_ID: [f"{letter}{ME}" for letter in "ab"],
        me.PICK_ID: ["luck", "enhance", "destroy", "achievement"],
    }
    row = SimpleNamespace(
        children=[
            SimpleNamespace(
                custom_id=menu, options=[SimpleNamespace(value=v) for v in values]
            )
            for menu, values in menus.items()
        ]
    )
    pressed = SimpleNamespace(custom_id=press.data["custom_id"], options=[])
    opened = press.user.id if press.own else opener
    return SimpleNamespace(
        id=77,
        flags=SimpleNamespace(ephemeral=press.own and not press.dm),
        interaction_metadata=SimpleNamespace(user=SimpleNamespace(id=opened)),
        components=[row, SimpleNamespace(children=[pressed])],
        created_at=press.created_at,
    )


def _plan_client(press: Press) -> dict:
    """번호만 아는 채널과 글을 고치고 올리는 길(`plan/post.py`)."""

    async def edit(**message) -> None:
        pass  # 봇이 올려 둔 일정 카드다. 누른 글이 아니다

    card = SimpleNamespace(edit=edit)
    channel = SimpleNamespace(send=press.post, get_partial_message=lambda _: card)
    guild = press.guild or _guild(press)  # 봇 DM 에서도 채널에 올린다
    return {
        "guilds": [guild],
        "get_guild": {GUILD: guild}.get,
        "get_channel": guild.get_channel,
        "get_partial_messageable": lambda channel_id, guild_id: channel,
    }


def _guild(press: Press) -> SimpleNamespace:
    def channel(channel_id: int) -> SimpleNamespace:
        return SimpleNamespace(
            id=channel_id,
            type=discord.ChannelType.text,
            mention="#채널",
            permissions_for=lambda _: discord.Permissions.all(),
            send=press.post,
            guild=guild,
            name="채널",
        )

    guild = SimpleNamespace(id=GUILD, name="서버", chunked=True, unavailable=False)
    channels = {channel_id: channel(channel_id) for channel_id in _PLACES[GUILD]}
    members = {FRIEND, ME, OUTSIDER, *_CROWD}
    vars(guild).update(
        me=SimpleNamespace(id=900),
        get_channel=channels.get,
        get_channel_or_thread=channels.get,
        by_category=lambda: [(None, [*channels.values()])],
        get_member=lambda user: (
            SimpleNamespace(id=user, display_name=f"별명{user}", pending=False)
            if user in members
            else None
        ),
        members=[SimpleNamespace(id=user, bot=False) for user in members],
    )
    return guild


def _read(message: dict) -> tuple[str, list[str]]:
    """메시지의 (모든 글, 버튼과 메뉴의 custom_id)."""
    words = [message.get("content")]
    for embed in (message.get("embed"), *message.get("embeds", ())):
        words.append(embed and json.dumps(embed.to_dict(), ensure_ascii=False))
    items = view.children if (view := message.get("view")) else []
    for item in items:
        words += [getattr(item, "label", None), getattr(item, "placeholder", None)]
        for option in getattr(item, "options", ()):
            words += [option.label, option.description]
    ids = [i.custom_id for i in items if not getattr(i, "url", None)]
    return "\n".join(filter(None, words)), ids


# ── 누르기 ──────────────────────────────────────────────────────────────────


def _act(url: str, press: Press, command=None) -> Press:
    """누르고, 그 앞뒤로 달라진 행을 적는다. command = 버튼 대신 부를 명령(봇 → 할 일)."""

    async def work(sf) -> None:
        async with Nexon().client() as nexon:
            deps = SimpleNamespace(
                session_factory=sf,
                nexon=nexon,
                cipher=CIPHER,
                combat_power_cache={},
                config=SimpleNamespace(
                    cs=None,
                    card_motion=True,
                    game_achievements=True,
                    luck_backfill=False,
                    share_links="1",
                ),
                share_storage=FakeBucket().storage,
            )
            press.user.mutual_guilds = []  # 못 보낸 알림의 표시까지 실제로 읽는다
            press.client = SimpleNamespace(
                **_plan_client(press),
                deps=deps,
                get_user={press.user.id: press.user}.get,
            )
            client = MapleMateBot(deps=deps, dev_guild_id=None)
            if command:
                client._register_commands()
                await command(client)
            else:
                await client.on_interaction(press)

    before = _dump(url)
    press.drawn.clear()
    bot(url, work)
    after = _dump(url)
    for table in before.keys() - SHARED:
        gone, new = before[table] - after[table], after[table] - before[table]
        if rows := [json.loads(row) for row in (gone + new).elements()]:
            press.changed[table] = rows
    return press


def _press(url: str, button: Button, user: int, place: Place, **kwargs) -> Press:
    kwargs = {"values": button.values, "manager": user == FRIEND} | kwargs
    if button.stopped:
        _run(url, "UPDATE channel_settings SET news_private = news_alert")
    for custom_id in button.before:
        first = find(custom_id)
        may = {"values": first.values, "manager": kwargs["manager"]}
        _act(url, Press(custom_id, user, own=True, **may))
    return _act(url, Press(button.pressed, user, place=place, **kwargs))


def _owners(row: dict) -> set[int]:
    """이 행이 누구의 것인지. 서버의 설정이면 빈 집합."""
    ocids = [v for k, v in row.items() if k.startswith("ocid") and v]
    owner = row.get("discord_user_id") or row.get("creator_id")
    return {int(ocid[1:]) for ocid in ocids} | ({owner} if owner else set())


def _only_mine(press: Press, button: Button) -> None:
    """바뀐 행이 모두 누른 사람의 것이거나, 권한자가 바꾼 이 서버의 설정이다."""
    for table, rows in press.changed.items():
        for row in rows:
            if button.who is Who.MANAGER:
                # 소식을 끄면 이 서버의 앞의 값과 보낼 소식도 버린다
                memory = table in ("news_state", "news_pending")
                assert memory or _owners(row) == set(), (table, row)
                if table == "notice_state":  # 이름의 끝이 서버다
                    marks = f"exp-graph:{GUILD}", f"news-off:{GUILD}"
                    assert row["category"] in marks, row
            elif table == "share_link" and row["closed_at"]:
                # 닫으면 코드와 시각만 남는다(#367). 닫기 전의 행은 아래에서 본다
                assert _owners(row) == set() and row["guild_id"] is None, row
                continue
            elif table == "share_link":  # 내가 만들었거나 내 이름이 나온 것
                assert press.user.id in _owners(row) | {*row["friend_ids"]}, row
            elif button.who is Who.HOST:  # 그 일정과 거기 들어온 사람들
                assert row.get("plan_id", row.get("id")) == MY_PLAN, (table, row)
            elif table == "plan" and row["creator_id"] is None:
                assert row["id"] == MY_PLAN, row  # 내 정보를 지웠고 친구는 남았다
            else:
                assert _owners(row) == {press.user.id}, (table, row)
            if "guild_id" in row and not button.everywhere:
                assert row["guild_id"] == GUILD, (table, row)


def _private(press: Press) -> None:
    """답은 누른 사람만 보고, 남이 연 메시지는 그대로다."""
    assert press.public == []
    assert press.own or not press.touched


_CASES = [(b, place) for b in BUTTONS for place in (SERVER, DM) if place & b.place]


@pytest.mark.parametrize(("button", "place"), _CASES, ids=str)
def test_a_button_changes_what_the_table_says(world, button, place):
    """쓸 수 있는 사람이 누르면 표에 적힌 테이블의, 그 사람의 행만 바뀐다."""
    manager = button.who is Who.MANAGER
    own = manager or button.id == "mm:plan:close"  # 본인만 보는 화면에만 있다
    press = _press(world, button, FRIEND if manager else ME, place, own=own)
    assert press.changed.keys() == set(button.writes)
    _only_mine(press, button)
    assert press.seen or press.modals or press.closed
    assert (press.touched and not press.own) == bool(button.edits)
    assert bool(press.public) == bool(button.public)
    if not button.members:
        assert not press.says(ME if manager else FRIEND)
    assert [i for i in press.ids if find(i) is None] == [], "표에 없는 버튼이 나왔다"


@pytest.mark.parametrize("own", [True, False], ids=["내 화면", "환영 메시지"])
@pytest.mark.parametrize(
    "button", [b for b in BUTTONS if b.who is Who.MANAGER], ids=str
)
def test_without_the_permission_the_server_stays(world, button, own):
    for values in (button.values, ()):  # 비우면 끄는 것이다
        press = _press(world, button, ME, SERVER, values=values, own=own)
        assert press.changed == {} and "#채널" not in "".join(press.seen)
        assert [i for i in press.ids if find(i).who is Who.MANAGER] == []
        _private(press)


@pytest.mark.parametrize("user", [FRIEND, OUTSIDER])
@pytest.mark.parametrize("button", [b for b in BUTTONS if b.who is Who.HOST], ids=str)
def test_only_the_host_or_a_manager_touches_a_plan(world, button, user):
    """들어와 있는 갑도, 들어오지 않은 사람도. 서버 관리 권한자는 남의 것도 바꾼다."""
    press = _press(world, button, user, SERVER, manager=False)
    assert press.changed == {} and press.seen
    assert [i for i in press.ids if find(i).who is Who.HOST] == []
    _private(press)
    press = _press(world, button, user, SERVER, manager=True)
    assert press.changed.keys() == set(button.writes)
    _only_mine(press, button)


@pytest.mark.parametrize("button", [b for b in BUTTONS if b.place & SERVER], ids=str)
def test_someone_who_has_not_joined_sees_nobody(world, button):
    button = replace(button, before=())
    press = _press(world, button, OUTSIDER, SERVER)
    assert press.changed.keys() <= set(button.writes)
    _only_mine(press, button)
    if button.unjoined:
        return
    _private(press)
    for user in (FRIEND, ME, *_CROWD):
        assert not press.says(user), user


@pytest.mark.parametrize("button", BUTTONS, ids=str)
def test_elsewhere_nothing_happens(world, button):
    """그룹 DM 과, 표에 적힌 곳이 아닌 데서."""
    button = replace(button, before=())
    places = [{"place": DM, "group_dm": True}]
    places += [{"place": p} for p in (SERVER, DM) if not p & button.place]
    for where in places:
        press = _press(world, button, ME, **where)
        assert press.changed == {}, where
        _private(press)
        assert not press.says(FRIEND)


@pytest.mark.parametrize("button", BUTTONS, ids=str)
def test_when_nexon_is_down_the_answer_stays_private(world, monkeypatch, button):
    async def down(*_) -> httpx.Response:
        return httpx.Response(500)

    monkeypatch.setattr(Nexon, "_answer", down)
    place = SERVER if button.place & SERVER else DM
    press = _press(world, button, ME, place, manager=button.who is Who.MANAGER)
    assert press.changed.keys() <= set(button.writes)
    _only_mine(press, button)
    assert not press.touched or press.own or button.edits
    assert not press.public or button.public
    assert [i for i in press.ids if find(i) is None] == []


# ── 남의 값을 넣어 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("custom_id", "values", "place"),
    [
        ("mm:me:char:rep", (f"b{FRIEND}",), SERVER),
        ("mm:me:char:show", (f"b{FRIEND}",), SERVER),
        ("mm:me:char:show", (f"a{ME}", f"b{FRIEND}"), SERVER),
        ("mm:me:alert:chars", (f"b{FRIEND}",), SERVER),
        ("mm:me:alert:chars", (f"a{ME}", f"b{FRIEND}"), DM),
        ("mm:sch:char", (f"b{FRIEND}",), DM),
        (f"mm:sch:char:b{FRIEND}", (), DM),
        (f"mm:sch:last:b{FRIEND}", (), DM),
        (f"mm:sch:this:b{FRIEND}", (), DM),
        (f"mm:sch:back:b{FRIEND}", (), DM),
    ],
)
def test_a_character_of_someone_else_is_not_mine(world, custom_id, values, place):
    press = _act(world, Press(custom_id, ME, values=values, place=place))
    assert press.changed == {} and press.seen
    _private(press)
    assert not press.says(FRIEND)


@pytest.mark.parametrize("kind", ["news", "notice", "sunday"])
def test_a_channel_of_another_server_is_not_picked(world, kind):
    values = (f"{OTHER_CHANNEL}",)
    press = Press(f"mm:server:{kind}", FRIEND, values=values, own=True, manager=True)
    assert _act(world, press).changed == {} and press.seen


def test_a_manager_changes_only_this_server(world):
    """메뉴를 비우면 끈다. 소식을 끄면 이 서버의 앞의 값과 보낼 소식도 버린다. 다른 서버는 그대로다."""
    silent = {"news": {"news_state", "news_pending", "notice_state"}}
    for kind in ("news", "notice", "sunday"):
        off = Press(f"mm:server:{kind}", FRIEND, own=True, manager=True)
        _act(world, off)
        assert off.changed.keys() == {"channel_settings"} | silent.get(kind, set())
        for mark in off.changed.pop("notice_state", ()):
            assert mark["category"] == f"news-off:{GUILD}"
        rows = [row for rows in off.changed.values() for row in rows]
        assert {row["guild_id"] for row in rows} == {GUILD}


@pytest.mark.parametrize("stranger", [OUTSIDER, ELSEWHERE])
@pytest.mark.parametrize(
    "screen", ["pair:power:main:{}", "item:pair:power:main:{}:hat"]
)
def test_only_members_of_this_server_are_compared(world, stranger, screen):
    """참여하지 않은 사람이나 다른 서버의 참여자가 버튼에 담겨 있어도 나오지 않는다."""
    users = ids.pack_users((ME, stranger))
    press = _act(world, Press(f"mm:{screen.format(users)}", ME))
    assert press.changed == {} and press.seen
    _private(press)
    assert not press.says(stranger)


@pytest.mark.parametrize("user", [ME, OUTSIDER, ELSEWHERE])
def test_goals_show_only_friends_of_this_server(world, user):
    """`같이 노릴 업적`(#312). 표를 누를 때는 모두 업적 소식이 꺼져 있어, 켠 서버에서 한 번 더 본다."""
    _run(world, "UPDATE news_member SET achievement_news = true")
    _run(world, "DELETE FROM news_game_achievement")
    for who in (FRIEND, ME, ELSEWHERE):
        states = {item.id: who != ME for item in ACHIEVEMENTS}
        _run(
            world,
            "INSERT INTO news_game_achievement VALUES (:who, 1, CAST(:s AS jsonb), now())",
            who=who,
            s=json.dumps(states),
        )
    press = _act(world, Press("mm:news:aim", user))
    assert press.changed == {} and press.seen
    _private(press)
    assert press.says(FRIEND) is (user == ME)
    assert not any(press.says(who) for who in (ELSEWHERE, *_CROWD))


@pytest.mark.parametrize("place", [SERVER, DM])
@pytest.mark.parametrize("value", ["zzz", "", "0" * 80])
def test_unknown_ids_change_nothing(world, value, place):
    screens = {button.id.split(":")[1] for button in BUTTONS}
    for screen in sorted(screens):
        press = _act(world, Press(f"mm:{screen}:{value}", ME, place=place))
        assert press.changed == {}, screen
        _private(press)


# ── 명령과 옛 버튼 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("user", [ME, OUTSIDER])
@pytest.mark.parametrize("command", COMMANDS, ids=str)
def test_commands_show_only_what_the_table_says(world, command, user):
    """우클릭은 갑을 고른다."""

    async def call(client: MapleMateBot) -> None:
        [found] = [c for c in client.tree.get_commands() if c.name == command.id]
        picked = SimpleNamespace(id=FRIEND, bot=False, display_name=f"별명{FRIEND}")
        menu = isinstance(found, discord.app_commands.ContextMenu)
        await found.callback(press, *([picked] if menu else []))

    press = Press(None, user, place=command.place)
    _act(world, press, call)
    assert press.changed == {} and press.seen
    assert bool(press.public) == (bool(command.public) and user == ME)
    if user == OUTSIDER or not command.members:
        assert not press.says(FRIEND)
    assert [i for i in press.ids if find(i) is None] == []


@pytest.mark.parametrize(
    ("old", "place"),
    [*((old, SERVER) for old in NEW_IDS), *((old, DM) for old in NEW_IDS_IN_DM)],
)
def test_old_buttons_change_nothing(world, old, place):
    """갑이 채널에 올린 옛 메시지를 을이 누른다."""
    press = _act(world, Press(old, ME, place=place))
    assert press.changed == {} and (press.seen or press.modals)
    _private(press)


# ── 검사 자신 ───────────────────────────────────────────────────────────────


def test_a_handler_that_forgets_who_pressed_is_caught(world, monkeypatch):
    async def leave(deps, interaction) -> None:
        await news.leave(deps.session_factory, GUILD, FRIEND)

    monkeypatch.setitem(me._STEPS, me.LEAVE_ID, leave)
    button = find(me.LEAVE_ID)
    press = _press(world, button, ME, SERVER)
    assert press.changed.keys() == set(button.writes)
    with pytest.raises(AssertionError):
        _only_mine(press, button)


def test_a_manager_menu_that_skips_the_permission_is_caught(world):
    button = find("mm:server:news")
    press = _press(world, button, ME, SERVER, manager=True)
    assert press.changed != {}
