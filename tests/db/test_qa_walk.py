"""참여 인원마다 시작하기부터 봇 DM 까지 이어서 눌러 본다 (#151).

진짜 봇(`on_interaction`)과 실제 Postgres 에 가짜 클릭과 가짜 넥슨을 붙였다. 한 사람씩 키를 넣고 참여해 1명부터 20명까지
늘린 뒤, 1위·가운데·꼴찌가 차례로 누른다. 디스코드가 그린 모습은 배포한 뒤 `docs/qa-checklist.md` 로 본다.

`QA_OUT=<폴더>` 를 주면 화면의 그림과 글을 인원별로 남긴다.
"""

from __future__ import annotations

import asyncio
import io
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from maple_mate.bot.cooldowns import ComponentCooldown
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import brag, data, ids, limits, solo
from maple_mate.history import luck
from maple_mate.metrics import service as metrics
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm
from maple_mate.scheduler import fetch as scheduler
from maple_mate.settings import me, notices

from ..card_helpers import texts as drawn_texts
from ..compare_helpers import attempt, custom_ids
from .helpers import bot, insert
from .test_accounts import CIPHER, add_year
from .test_permissions import CHANNEL, DM, GUILD, Nexon, Press, _guild

pytestmark = pytest.mark.db

FIRST = 1001  # 참여자는 여기서부터 차례로. 앞선 사람일수록 전투력과 레벨이 높다
STRANGER = 1900  # 서버에는 있지만 아무것도 누르지 않은 사람
FIELDS = {"전투력", "레벨", "강화 운", "아이템"}


class Town(Nexon):
    """count 명의 서버. 앞의 challengers 명은 챌린저스 캐릭터도 있다. 꼴찌는 강화 기록이 없다."""

    def __init__(self, count: int, challengers: int = 0) -> None:
        super().__init__()
        self.users = [FIRST + i for i in range(count)]
        self.challengers = set(self.users[:challengers])
        for i, user in enumerate(self.users):
            for ocid in (f"a{user}", f"b{user}"):
                self.power[ocid] = 100_000_000 * (count - i)
                self.level[ocid] = 290 - i * 0.35
        for i, user in enumerate(self.users[:-1] or self.users):
            failed = attempt(16, 16, result="실패(유지)")
            tries = [attempt(15, 16)] * (i % 4 + 30) + [failed] * (i % 3)
            self.records[f"typed-{user}", "starforce"] = tries

    async def _answer(self, request):
        answer = await super()._answer(request)
        if request.url.path.endswith("/character/list"):
            body = answer.json()
            [account] = body["account_list"]
            mine = account["character_list"]
            if int(mine[0]["ocid"][1:]) in self.challengers:
                mine[1]["world_name"] = "챌린저스"
            return type(answer)(200, json=body)
        return answer


class Click(Press):
    """보낸 메시지를 (보이는 곳, 메시지) 로도 남긴다."""

    def __init__(self, town: Town, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.messages: list[tuple[str, dict]] = []
        if self.guild:
            members = {*town.users, STRANGER}
            self.guild = _guild(self)
            self.guild.get_member = lambda user: (
                SimpleNamespace(display_name=f"별명{user}") if user in members else None
            )
            self.guild.members = [SimpleNamespace(id=u, bot=False) for u in members]

    def _answer(self, where: str, message: dict) -> None:
        self.messages.append((where, message))
        super()._answer(where, message)

    @property
    def last(self) -> dict:
        return self.messages[-1][1]

    @property
    def labels(self) -> list[str]:
        """마지막 화면의 버튼."""
        view = self.last.get("view")
        return [b.label for b in view.children if _is_button(b)] if view else []

    @property
    def cards(self) -> list[discord.File]:
        """마지막 화면의 그림."""
        return _files(self.last)


def _files(message: dict) -> list[discord.File]:
    return message.get("files") or message.get("attachments") or []


def _is_button(item) -> bool:
    return isinstance(item, discord.ui.Button)


class Walk:
    """한 서버를 돌며 화면마다 `check` 를 건다."""

    def __init__(self, sf, nexon, town: Town, out: Path | None) -> None:
        self.town, self.out, self.shots = town, out, 0
        self.deps = SimpleNamespace(
            session_factory=sf,
            nexon=nexon,
            cipher=CIPHER,
            combat_power_cache={},
            config=SimpleNamespace(
                card_motion=True,
                game_achievements=True,
                share_links="0",
                share_notice=False,
                luck_backfill=False,
            ),
        )
        self.bot = MapleMateBot(deps=self.deps, dev_guild_id=None)
        self.bot._register_commands()
        self.joined: set[int] = set()

    async def press(self, custom_id: str, user: int, *values: str, **where) -> Click:
        click = self._click(custom_id, user, values=values, **where)
        await self.bot.on_interaction(click)
        self.check(click)
        return click

    async def command(self, name: str, user: int, *picked, **where) -> Click:
        click = self._click(None, user, **where)
        [found] = [c for c in self.bot.tree.get_commands() if c.name == name]
        await found.callback(click, *picked)
        self.check(click)
        return click

    def _click(self, *args, **kwargs) -> Click:
        click = Click(self.town, *args, **kwargs)
        click.user.mutual_guilds = ["서버"]
        click.client = SimpleNamespace(
            deps=self.deps,
            get_channel=click.guild and click.guild.get_channel,
            get_user={click.user.id: click.user}.get,
        )
        Press.drawn.clear()
        return click

    def check(self, click: Click) -> None:
        """`PRODUCT.md` 화면 체크리스트 가운데 기계로 볼 수 있는 것."""
        assert click.messages or click.modals, "답이 없다"
        pressed = click.data["custom_id"] or ""
        for where, message in click.messages:
            look(where, message, beside=pressed.startswith("mm:info:"))
        for user in {STRANGER, *self.town.users} - self.joined - {click.user.id}:
            assert not click.says(user), f"참여하지 않은 사람이 나왔다: {user}"
        self._keep(click)

    def _keep(self, click: Click) -> None:
        if self.out is None or not click.messages:
            return
        self.shots += 1
        self.out.mkdir(parents=True, exist_ok=True)
        what = (click.data["custom_id"] or "command").replace(":", "_")
        name = f"{self.shots:03}-{what}-{click.user.id}"
        screens = zip((where for where, _ in click.messages), click.seen, strict=True)
        text = "\n---\n".join(f"[{where}]\n{seen}" for where, seen in screens)
        (self.out / f"{name}.txt").write_text(text)
        files = [file for _, message in click.messages for file in _files(message)]
        for i, file in enumerate(files):
            picture = self.out / f"{name}-{i}{Path(file.filename).suffix}"
            picture.write_bytes(file.fp.getvalue())


def look(where: str, message: dict, *, beside: bool = False) -> None:
    """한 메시지의 버튼 줄, 카드 밖의 글, 멘션, 파일 크기, 공개 범위.

    beside = 보던 화면 옆에 새로 연 것(`자세히`). 넘길 친구도 자랑할 내 장비도 없으면 버튼이 없다.
    """
    embeds = [e for e in (message.get("embed"), *message.get("embeds", ())) if e]
    view, words = message.get("view"), [e.description or "" for e in embeds]
    text = "\n".join([message.get("content") or "", *words])
    assert "<@" not in text and "@everyone" not in text
    rows: dict[int, int] = {}
    for item in filter(_is_button, view.children if view else ()):
        row = item._rendered_row or 0
        rows[row] = rows.get(row, 0) + 1
    assert len(rows) <= 2 and max(rows.values(), default=0) <= 5, rows
    files = _files(message)
    if files:
        assert rows or beside, "카드에 다음 행동 버튼이 없다"
        content = (message.get("content") or "").split("\n")
        words.append("\n".join(x for x in content if not x.startswith("-# ")))
        assert all(len(word.split("\n")) <= 3 for word in words)
    for file in files:
        moving = Image.open(io.BytesIO(file.fp.getvalue())).is_animated
        size = file.fp.getbuffer().nbytes
        assert size <= (1_000_000 if moving else 300_000)
    settings = [i.custom_id for i in (view.children if view else ()) if _mine_only(i)]
    assert where != "모두" or not settings, f"설정 화면이 채널에 올라갔다: {settings}"


def _mine_only(item) -> bool:
    custom_id = getattr(item, "custom_id", None) or ""
    return custom_id.startswith(("mm:me:key", "mm:me:alert:", "mm:server:"))


@pytest.fixture
def forgotten(monkeypatch):
    """간격과 하루 한도를 없애고, 메모리에 둔 값을 비운다."""
    monkeypatch.setattr(ComponentCooldown, "retry_after", lambda *_: None)
    kept = data._values, data._failed, data._locks, limits._busy, solo._invited
    kept += (notices._told,)
    for memory in (*kept, brag._posted, me._looks, scheduler._loaded, scheduler._today):
        memory.clear()
    metrics._followed.clear()
    # 앞 테스트의 이벤트 루프에 묶인 것이 남는다
    monkeypatch.setattr(luck, "_turn", asyncio.Semaphore(2))
    Press.drawn = drawn_texts(monkeypatch)


def walk(url: str, town: Town, steps, name: str) -> None:
    out = os.environ.get("QA_OUT")

    async def go(sf) -> None:
        async with town.client() as nexon:
            await steps(Walk(sf, nexon, town, out and Path(out) / name))

    bot(url, go)


async def everyone_joins(w: Walk) -> None:
    """한 사람씩 시작하기 → 키 → 참여. 새 친구가 참여할 때마다 환영이 한 번 올라간다."""
    for n, user in enumerate(w.town.users, start=1):
        before = await w.command("비교", user)
        assert before.public == [] and "시작하기" in before.labels
        await w.press("mm:start:open", user, own=True)
        typed = await w.press("mm:start:key", user, own=True)
        assert typed.modals, "키 입력창이 열리지 않았다"
        consent = await w.press("mm:start:submit", user, "typed", own=True)
        assert "참여하기" in consent.labels
        w.joined.add(user)
        done = await w.press("mm:start:join", user, own=True)
        cards = [m for where, m in done.messages if where == "모두" and _files(m)]
        welcomed = [text for text in done.public if f"별명{user}" in text]
        assert len(welcomed) == 1, done.public
        [[card]] = [_files(m) for m in cards]
        kind = "first-pair" if n == 2 else "newcomer"
        assert card.filename.startswith(kind), f"{n}명째의 카드"
        # 카드와 환영 다음에 본인만 보는 안내 한 장
        assert done.messages[-1][0] == "본인만"
        assert done.labels == ["DM에서 스케줄러 열기", "내 설정"]
        opened = await w.press("mm:sch:open", user, own=True)
        assert opened.public == [] and opened.labels == ["DM으로 가기"]


async def everyone_compares(w: Walk) -> None:
    """1위, 가운데, 꼴찌가 `/비교` 와 버튼을 모두 누른다."""
    count, challengers = len(w.town.users), len(w.town.challengers)
    users = w.town.users
    for user in dict.fromkeys((users[0], users[count // 2], users[-1])):
        card = await w.command("비교", user)
        assert card.public and card.cards
        labels = set(card.labels)
        assert labels >= FIELDS or count == 1
        # 참여하지 않은 사람이 있으니 9명까지는 부를 수 있다
        assert card.labels.count("친구 초대하기") == (count < 10)
        assert ("전체 순위" in labels) == (count >= 10)
        assert ("챌린저스" in labels) == (challengers > 0)
        assert card.says(user)
        if count >= 3:  # 누가 실행해도 1·2·3위가 서고, 9명까지는 모두가 나온다
            assert all(card.says(top) for top in users[: 3 if count >= 10 else count])
        for button in card.last["view"].children:
            opened = await w.press(button.custom_id, user, own=True)
            assert opened.messages, button.label
            if button.label == "친구 초대하기":
                assert not opened.touched, "보던 카드가 안내로 바뀌었다"
                assert len(opened.public) == (user == users[0]), "하루 한 장이다"
            if button.label == "강화 운":  # 기록이 없는 사람은 카드 대신 안내
                assert bool(opened.cards) == (user != users[-1])
            if button.label == "아이템":
                await everyone_turns_items(w, user, button.custom_id, opened)
        if count >= 10:
            for field in ("power", "level"):
                first = await w.press(f"mm:rank:{field}:main:1", user, own=True)
                assert all(first.says(top) for top in users[:10])
        if count >= 2:
            await everyone_opens_graphs(w, user)
            other = await w.press("mm:compare:level:main", user)
            assert other.public == [], "남이 연 카드의 답은 본인만 본다"
            friend = next(u for u in users if u != user)
            picked = SimpleNamespace(id=friend, bot=False, display_name="별명")
            pair = await w.command("나와 비교", user, picked)
            assert pair.says(user) and pair.says(friend)
            await everyone_opens_news(w, user, friend)
            await everyone_brags(w, user, friend)
        picked = SimpleNamespace(id=STRANGER, bot=False, display_name="별명")
        alone = await w.command("나와 비교", user, picked)
        assert alone.public == [] and "친구 초대하기" in alone.labels


async def everyone_turns_items(w: Walk, user: int, custom_id: str, mine: Click) -> None:
    """내 카드의 아이템을 한 번 넘기고, 카드에 없던 친구가 눌러 자기 줄을 보고 자세히 연다."""
    users = w.town.users
    assert mine.cards and mine.says(user) and "돌아가기" in mine.labels
    [turn] = [b for b in mine.last["view"].children if b.custom_id.endswith(":hat")]
    assert (await w.press(turn.custom_id, user, own=True)).cards
    for friend in (users[0], users[-1]):
        theirs = await w.press(custom_id, friend)
        assert theirs.public == [] and theirs.cards
        assert theirs.says(friend) and theirs.says(user)
        detail = custom_ids(theirs.last)["자세히"]
        opened = await w.press(detail, friend)
        assert opened.public == [] and opened.cards and opened.says(friend)


async def everyone_opens_graphs(w: Walk, user: int) -> None:
    """레벨 카드에서 경험치 그래프를 열고, 그 화면의 버튼을 모두 누른다."""
    level = await w.press("mm:compare:level:main", user, own=True)
    opened = await w.press(custom_ids(level.last)["경험치 그래프"], user, own=True)
    assert opened.cards and opened.says(user), "내 쪽이 열리지 않았다"
    assert opened.labels[:3] == ["7일", "30일", "돌아가기"]
    assert ("챌린저스" in opened.labels) == (len(w.town.challengers) >= 2)
    turns = {"이전", "다음"} & set(opened.labels)
    assert bool(turns) == (len(w.town.users) > 10)
    for button in opened.last["view"].children:
        assert (await w.press(button.custom_id, user, own=True)).cards
    for friend in (w.town.users[0], w.town.users[-1]):
        theirs = await w.press(custom_ids(opened.last)["7일"], friend)
        assert theirs.public == [] and theirs.cards and theirs.says(friend)


async def everyone_opens_news(w: Walk, user: int, friend: int) -> None:
    """친구와 나의 강화 소식에서 `내 것과 비교` 를 누르고 비교로 간다."""
    for hero in (friend, user):
        news = ids.gear_id(Realm.MAIN, hero, "s22", f"a{hero}", "모자")
        opened = await w.press(news, user)
        assert opened.public == [] and opened.cards
        assert opened.says(hero) and opened.says(user)
        assert {"자세히", "비교하기"} <= set(opened.labels)
        assert (
            await w.press(custom_ids(opened.last)["비교하기"], user, own=True)
        ).cards


async def everyone_brags(w: Walk, user: int, friend: int) -> None:
    """나는 `자세히` 에서 내 모자를 채널에 올리고, 친구와 내가 그 카드에서 `내 것과 비교` 를 누른다."""
    detail = ids.info_id("compare", "power", Realm.MAIN, (friend, user), "hat")
    opened = await w.press(detail, user, own=True)
    assert "내 모자 자랑하기" in opened.labels
    done = await w.press(custom_ids(opened.last)["내 모자 자랑하기"], user, own=True)
    [card] = [m for where, m in done.messages if where == "모두"]
    assert _files(card) and f"별명{user}" in card["content"]
    assert not done.says(friend), "남의 이름이 올라갔다"
    for presser in (friend, user):
        answer = await w.press(custom_ids(card)["내 것과 비교"], presser)
        assert answer.public == [] and answer.cards
        assert answer.says(user) and answer.says(friend)


async def settings_and_dm(w: Walk) -> None:
    """꼴찌가 내 설정과 봇 DM 을 돌고, 1위가 참여를 취소한다. 인원이 줄면 줄어든 화면이 나온다."""
    users = w.town.users
    user = users[-1]
    picked = SimpleNamespace(id=user, bot=False, display_name="별명")
    mine = await w.command("메이트 설정", user, picked)
    assert mine.public == [] and "서버 설정" not in mine.labels
    for step in ("char", "alert", "join", "key"):
        assert (await w.press(f"mm:me:{step}", user, own=True)).public == []
    home = await w.command("스케줄러", user, place=DM)
    assert home.cards
    for step in ("mm:sch:refresh", f"mm:sch:char:a{user}", "mm:me:home"):
        await w.press(step, user, place=DM)
    last = await w.press(f"mm:sch:last:a{user}", user, place=DM)
    assert last.cards and "돌아가기" in last.labels
    stranger = await w.command("스케줄러", STRANGER, place=DM)
    assert not stranger.cards and stranger.labels

    manager = await w.command("메이트 설정", user, picked, manager=True)
    assert "서버 설정" in manager.labels
    first = users[0]
    await w.press("mm:me:join:leave", first, own=True)
    w.joined.discard(first)
    if len(users) == 1:
        return
    left = await w.command("비교", user)
    assert not left.says(first), "참여를 취소한 사람이 나왔다"
    labels = set(left.labels)
    assert ("전체 순위" in labels) == (len(users) - 1 >= 10)
    assert ("친구 초대하기" in labels) == (len(users) - 1 < 10)
    await w.press("mm:me:key:delete:yes", user, own=True)
    w.joined.discard(user)
    gone = await w.command("비교", user)
    assert gone.public == [] and "시작하기" in gone.labels


def month(town: Town) -> list[dict]:
    """매일 10시 잡이 모은 30일. 세 번째마다 새로 온 사람이라 사흘뿐이고, 네 번째마다 열흘이 비었다."""
    today = datetime.now(KST).date()
    rows = []
    for i, user in enumerate(town.users):
        for ago in range(1, 31):
            if (i % 3 == 2 and ago > 3) or (i % 4 == 3 and 8 <= ago <= 18):
                continue
            for letter in "ab":
                now = town.level[f"{letter}{user}"]
                level, rate = divmod(now - ago * 0.01 * (i % 5 + 1), 1)
                rows.append(
                    {
                        "discord_user_id": user,
                        "ocid": f"{letter}{user}",
                        "snapshot_date": today - timedelta(days=ago),
                        "realm": "본서버",
                        "character_level": int(level),
                        "exp_rate": rate * 100,
                    }
                )
    return rows


@pytest.mark.parametrize(
    ("count", "challengers"),
    [(1, 0), (2, 0), (3, 0), (5, 2), (10, 1), (20, 2)],
    ids=lambda value: str(value),
)
def test_a_server_of_this_size(user_db, forgotten, count, challengers):
    settings = {"guild_id": GUILD, "channel_id": CHANNEL, "news_alert": True}
    insert(user_db, "channel_settings", [settings])

    town = Town(count, challengers)
    insert(user_db, "user_exp_snapshot", month(town))
    keys = [f"typed-{user}" for user in town.users]
    add_year(user_db, datetime.now(KST).date(), *keys)

    async def steps(w: Walk) -> None:
        await everyone_joins(w)
        await everyone_compares(w)
        await settings_and_dm(w)

    walk(user_db, town, steps, f"{count}명")


# ── 검사 자신 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("message", "caught"),
    [
        ({"content": f"별명{STRANGER}", "ephemeral": True}, "참여하지 않은 사람"),
        ({"content": f"<@{FIRST}>", "ephemeral": True}, "<@"),
        ({"content": "내 키", "ephemeral": False}, "설정 화면이 채널에"),
    ],
)
def test_a_wrong_screen_is_caught(user_db, forgotten, monkeypatch, message, caught):
    """참여하지 않은 사람의 이름, 멘션, 채널에 올라간 설정 화면."""

    async def wrong(deps, interaction) -> None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="삭제", custom_id="mm:me:key:delete"))
        await interaction.response.send_message(view=view, **message)

    monkeypatch.setitem(me._STEPS, "mm:me:key", wrong)

    async def steps(w: Walk) -> None:
        with pytest.raises(AssertionError, match=caught):
            await w.press("mm:me:key", FIRST)

    walk(user_db, Town(1), steps, "검사")
