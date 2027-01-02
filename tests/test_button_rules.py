"""버튼과 입력창이 모두 권한 표(`permission_table.py`)에 있고 한 길로만 들어오는지 (#141). 코드를 읽어 본다.

표에 적힌 대로 동작하는지는 `tests/db/test_permissions.py` 가 본다.
"""

from __future__ import annotations

import ast
import importlib
import pkgutil
from collections.abc import Iterator
from pathlib import Path

import discord
import pytest

import maple_mate
from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.old_buttons import NEW_IDS, NEW_IDS_IN_DM, NEW_IDS_UNINVITED
from maple_mate.compare import commands as compare
from maple_mate.compare import item
from maple_mate.cs import intake
from maple_mate.news import commands as news
from maple_mate.onboarding import start
from maple_mate.plan import builder
from maple_mate.plan import commands as plan
from maple_mate.registration.realm import Realm
from maple_mate.scheduler import commands as scheduler
from maple_mate.scheduler import home
from maple_mate.settings import me, server
from maple_mate.share import commands as share

from .button_rows import LIMIT, problems, row_width
from .permission_table import BUTTONS, COMMANDS, SERVER, Who, find
from .test_texts import _strings

_PACKAGE = Path(maple_mate.__file__).parent
_IDS = {button.id for button in BUTTONS}


def _sources() -> dict[str, str]:
    return {
        path.relative_to(_PACKAGE).as_posix(): path.read_text(encoding="utf-8")
        for path in _PACKAGE.rglob("*.py")
        if "alembic" not in path.parts
    }


# ── 표에 있는지 ─────────────────────────────────────────────────────────────


def _names(file: str) -> dict[str, object]:
    """그 파일의 모듈에 있는 이름과 값."""
    module = file.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    return vars(importlib.import_module(f"maple_mate.{module}"))


def _value(node: ast.expr, names: dict[str, object]) -> object:
    """글자열이나 모듈 상수의 값. 돌려 봐야 아는 것이면 None."""
    match node:
        case ast.Constant(value=value):
            return value
        case ast.Name(id=name):
            return names.get(name)
        case ast.Attribute(value=owner, attr=name):
            return getattr(_value(owner, names), name, None)


class _Fill(ast.NodeTransformer):
    """f-string 에 넣은 모듈 상수를 값으로 바꾼다. `f"{ALERT_ID}:off"` → `"mm:sch:alert:off"`"""

    def __init__(self, names: dict[str, object]) -> None:
        self.names = names

    def visit_FormattedValue(self, node: ast.FormattedValue) -> ast.AST:
        value = _value(node.value, self.names)
        return ast.Constant(value) if isinstance(value, str) else node


def _unlisted(source: str, names: dict[str, object] | None = None) -> list[str]:
    """표에도 옛 버튼에도 없는 id. `mm:` 글자열과, `mm:` 이 아니어도 `custom_id=` 에 준 값이다.

    `mm:me:` 처럼 `:` 로 끝나면 앞부분만 맞으면 된다.
    """
    names = names or {}
    tree = _Fill(names).visit(ast.parse(source))
    old = {*NEW_IDS, *(old.rsplit(":", 1)[0] + ":" for old in NEW_IDS)}
    given = [
        _value(node.value, names)
        for node in ast.walk(tree)
        if isinstance(node, ast.keyword) and node.arg == "custom_id"
    ]
    found = [i for i in given if isinstance(i, str) and find(i) is None]
    for text in _strings(ast.unparse(tree)):
        if not text.startswith("mm:") or text in old:
            continue
        text = text.split("{}")[0]
        listed = _IDS
        if text.endswith(":"):
            listed = {button.pressed[: len(text)] for button in BUTTONS}
        if text not in listed and find(text) is None:
            found.append(text)
    return found


def test_every_id_in_the_code_is_in_the_table():
    found = {
        file: ids
        for file, text in _sources().items()
        if file != "__main__.py" and (ids := _unlisted(text, _names(file)))
    }
    assert found == {}, "tests/permission_table.py 에 줄을 더한다"


def test_the_table_is_what_the_handlers_take():
    """이어 붙여 만드는 id 까지. 표에만 있거나 처리기에만 있는 버튼이 없다."""
    tabs = {f"{scheduler.OPEN_ID}:{tab}" for tab in scheduler.TABS}
    simple = {*start._STEPS, me.HOME_ID, *me._STEPS, intake.OPEN_ID, intake.SUBMIT_ID}
    simple |= {server.HOME_ID, server.QUIET_ID, *server._COOLDOWNS, *server._GRAPH}
    others = {i for i in _IDS if i.startswith("mm:sch:")} | {share.REMOVE_ID}
    simple |= plan._STEPS.keys()
    assert tabs <= others
    screens = {f"mm:{screen}" for screen in compare._ROUTES}
    compared = {b.id.rstrip(":") for b in BUTTONS if b.who is Who.MEMBER}
    assert screens | {news.CHEER_ID, news.AIM_ID} == compared
    assert simple | others == {b.id for b in BUTTONS if b.who is not Who.MEMBER}


def test_server_settings_are_for_managers_and_nothing_else_is():
    managers = {b.id for b in BUTTONS if b.who is Who.MANAGER}
    assert managers == {i for i in _IDS if i.startswith(server.PREFIX)}


def test_old_buttons_open_screens_that_change_nothing():
    for new in {
        *NEW_IDS.values(),
        *NEW_IDS_IN_DM.values(),
        *NEW_IDS_UNINVITED.values(),
    }:
        button = find(new)
        assert button is not None and button.writes == () and button.public == "", new
        assert button.place & SERVER or new in NEW_IDS_IN_DM.values()


def test_commands_are_in_the_table():
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    assert {c.name for c in bot.tree.get_commands()} == {b.id for b in COMMANDS}


def test_the_only_dialogs_are_the_key_the_title_and_the_inquiry():
    """입력창을 더하면 제출을 `on_interaction` 이 받게 하고 표에 `submit` 줄을 넣는다."""
    for module in pkgutil.walk_packages(maple_mate.__path__, "maple_mate."):
        if not module.name.startswith(("maple_mate.alembic", "maple_mate.__main__")):
            importlib.import_module(module.name)
    ours = {
        dialog
        for dialog in discord.ui.Modal.__subclasses__()
        if dialog.__module__.startswith("maple_mate.")
    }
    assert ours == {start.KeyModal, builder.TitleModal, intake.InquiryModal}
    for dialog, submit in (
        (start.KeyModal, start.SUBMIT_ID),
        (builder.TitleModal, builder.TITLE_ID),
        (intake.InquiryModal, intake.SUBMIT_ID),
    ):
        assert dialog.on_submit is discord.ui.Modal.on_submit
        assert find(submit) is not None


# ── 한 길로만 들어오는지 ────────────────────────────────────────────────────

_ITEMS = {"Button", "Select", "ChannelSelect", "UserSelect", "RoleSelect"}
_ITEMS |= {"MentionableSelect", "DynamicItem"}


def _side_doors(source: str) -> Iterator[str]:
    """`on_interaction` 을 거치지 않거나 아무도 받지 않는 버튼. 누가 눌렀는지 볼 자리가 없다."""
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.ClassDef(bases=bases):
                for base in map(ast.unparse, bases):
                    if base.split("[")[0].split(".")[-1] in {
                        "View",
                        "LayoutView",
                        *_ITEMS,
                    }:
                        yield f"class {node.name}({base})"
            case ast.Attribute(attr="callback" | "custom_id", ctx=ast.Store()):
                yield ast.unparse(node)
            case ast.Attribute(attr="add_view" | "add_dynamic_items"):
                yield ast.unparse(node)
            case ast.Call(func=func, keywords=keywords):
                name = ast.unparse(func).split(".")[-1]
                given = {keyword.arg for keyword in keywords}
                if name in _ITEMS and not given & {"custom_id", "url"}:
                    yield ast.unparse(node)


def test_every_button_goes_through_on_interaction():
    found = {n: d for n, text in _sources().items() if (d := list(_side_doors(text)))}
    assert found == {}


# ── 한 줄의 폭 (#404) ───────────────────────────────────────────────────────


def test_changing_words_fit_at_their_longest():
    """부위 이름, 월드, 켜짐과 꺼짐. 화면을 만들어 보는 것은 `conftest.py` 가 모든 테스트에서 한다."""
    brags = [texts.BRAG_BUTTON.format(part=item.part(s)) for s in item.SLOTS.values()]
    rows = [[texts.COMPARE_FRIEND_NEXT, brag] for brag in brags]
    rows += [[texts.COMPARE_ITEM_DETAIL, texts.NEWS_COMPARE, brag] for brag in brags]
    rows += [[texts.GRAPH_TITLE, world.value, texts.INVITE_BUTTON] for world in Realm]
    rows += [
        [f"{name} {on}" for name in texts.ME_ALERTS.values()]
        for on in (texts.ME_ON, texts.ME_OFF)
    ]
    assert [row for row in rows if row_width(row) > LIMIT] == []


# ── 검사 자신 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "source",
    [
        'ID = "mm:gift:send"',
        'ID = "mm:me:char:rename"',
        'PREFIX = "mm:gift:"',
        'made = f"mm:gift:{user_id}"',
        'made = f"mm:news:cheer:{user_id}"',
        'made = f"mm:server:all:{kind}"',
        'made = f"{ALERT_ID}:off"',
        'made = f"{home.ALERT_ID}:off"',
        'discord.ui.Button(label="선물", custom_id="gift:send")',
        "discord.ui.Button(label=label, custom_id=GIFT_ID)",
    ],
)
def test_a_new_button_outside_the_table_is_caught(source):
    names = {"ALERT_ID": home.ALERT_ID, "home": home, "GIFT_ID": "gift:send"}
    assert _unlisted(source, names) != []


@pytest.mark.parametrize(
    "source",
    ['ID = "mm:me:char"', 'PREFIX = "mm:me:"', 'made = f"mm:rank:{field}:{page}"'],
)
def test_buttons_in_the_table_pass(source):
    assert _unlisted(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "class Panel(discord.ui.View): pass",
        "button.callback = opened",
        "button.custom_id = made",
        "bot.add_view(view)",
        'discord.ui.Button(label="보내기")',
        "class Gift(discord.ui.DynamicItem[discord.ui.Button]): pass",
    ],
)
def test_a_side_door_is_caught(source):
    assert list(_side_doors(source)) != []


@pytest.mark.parametrize("made", [["gift:", "send"], [home.ALERT_ID, ":off"]])
def test_a_button_made_outside_the_table_is_caught(made, listed_buttons):
    """코드만 읽어서는 알 수 없는 id 도 만들 때 잡는다(`conftest.py`)."""
    home.button("선물", "".join(made))
    assert listed_buttons == ["".join(made)]
    listed_buttons.clear()


@pytest.mark.parametrize(
    ("labels", "width"),
    [
        (["캐릭터", "알림", "참여", "API 키"], 218),
        (["강화 운 켜짐", "강화 소식 꺼짐", "파괴 소식 꺼짐", "업적 소식 꺼짐"], 375.5),
        (["참여 취소", "돌아가기"], 137),
    ],
)
def test_the_width_is_what_was_measured(labels, width):
    """그림에서 잰 `내 설정` 의 줄들이다."""
    assert row_width(labels) == width


def _made(*rows: list[str]) -> discord.ui.View:
    """봇의 부품으로 만든 화면. 맨 위에는 메뉴 줄이 있다."""
    menu = discord.ui.Select(options=[discord.SelectOption(label="가" * 50)], row=0)
    buttons = [home.button(label, home.HOME_ID) for row in rows for label in row]
    places = [n for n, row in enumerate(rows, 1) for _ in row]
    for button, place in zip(buttons, places, strict=True):
        button.row = place
    return home._view([menu, *buttons])


@pytest.mark.parametrize(
    "rows",
    [
        [["가" * 24]],
        [["돌아가기"], ["경험치 그래프", "챌린저스", "친구 초대하기", texts.RETRY]],
        [["이전"], ["다음"], ["돌아가기"]],
        [["이전"], ["다음"], ["돌아가기", texts.RETRY]],
    ],
)
def test_a_wide_row_or_a_third_row_is_caught(rows, short_rows):
    view = _made(*rows)
    assert short_rows == [("maple_mate.scheduler.home._view", view)]
    assert problems(view) != []
    short_rows.clear()


@pytest.mark.parametrize(
    "rows",
    [
        [["가" * 23]],
        [["경험치 그래프", "챌린저스", "친구 초대하기"]],
        [["이전"], ["다음"], [texts.RETRY]],  # `다시 시도` 는 셋째 줄에 혼자 온다
    ],
)
def test_rows_that_fit_pass(rows):
    assert problems(_made(*rows)) == []


def test_a_link_takes_more_room_than_its_words():
    """디스코드가 링크 버튼의 끝에 화살표를 붙인다."""
    words, link = "가" * 23, "https://maplemate.site"
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label=words, url=link))
    assert problems(view) != []


def test_the_join_menu_may_be_emptied():
    """디스코드는 꼭 골라야 하는 메뉴의 0개 고르기를 받지 않는다."""
    menu = me._join_menu({"luck": True, "enhance": False}).to_component_dict()
    assert (menu["min_values"], menu["required"]) == (0, False)
