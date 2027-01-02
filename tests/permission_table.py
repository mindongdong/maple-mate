"""버튼, 메뉴, 입력창, 명령마다 누가 쓸 수 있고 누르면 무엇이 바뀌는지의 표 (#141).

새 버튼은 여기에 한 줄을 더한다. 있으면 `tests/db/test_permissions.py` 가 실제 Postgres 에서 눌러 보며 줄에 적힌 대로인지
확인한다. 없으면 두 곳에서 실패한다.

- `tests/conftest.py`: 어느 테스트에서든 봇이 표에 없는 custom_id 로 버튼, 메뉴, 입력창을 만들면
- `tests/test_button_rules.py`: 코드에 적힌 `mm:` id 나 `custom_id=` 의 값이 표에 없으면

잡지 못하는 것: 돌려 봐야 아는 id 이면서, 그 버튼을 만드는 테스트가 하나도 없는 경우.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, Flag, auto

from maple_mate.compare.ids import gear_key
from maple_mate.nexon.client import KST

# 표를 눌러 볼 때 나오는 사람과 서버. 캐릭터의 ocid 는 `a<유저>`, `b<유저>` 다.
FRIEND, ME, OUTSIDER, ELSEWHERE = 101, 102, 103, 104
GUILD, OTHER_GUILD = 1, 2
CHANNEL, NEW_CHANNEL, OTHER_CHANNEL = (1200000000000000000 + n for n in (500, 501, 900))


class Who(Enum):
    ANYONE = "누구나. 누른 사람의 것만 읽고 바꾼다"
    MEMBER = "이 서버에 참여한 사람. 내 공유 링크 말고는 아무것도 바꾸지 않고, 참여자만 보여 준다"
    MANAGER = "서버 관리 권한자. 그 서버의 설정만 바꾼다"
    HOST = "그 일정을 올린 사람이나 서버 관리 권한자. 그 일정만 바꾼다(#413)"


class Place(Flag):
    """받는 곳. 다른 곳에서 누르면 아무것도 바뀌지 않는다."""

    SERVER = auto()
    DM = auto()
    BOTH = SERVER | DM


@dataclass(frozen=True)
class Button:
    id: str  # custom_id. `:` 로 끝나면 뒤에 값이 붙는다. 명령이면 이름
    who: Who
    place: Place
    writes: tuple[str, ...] = ()  # 바뀌는 테이블
    sample: str = ""  # 눌러 볼 때 id 뒤에 붙일 값
    values: tuple[str, ...] = ()  # 메뉴에서 고르거나 입력창에 넣을 값
    before: tuple[str, ...] = ()  # 바뀌는 것이 보이도록 먼저 눌러 둘 버튼
    stopped: bool = False  # 소식이 올라가지 않는 서버(참여자만 보던 서버)에서 눌러 본다
    public: str = ""  # 모두에게 보이는 글을 올려도 되는 이유. 비면 답은 본인만 본다
    edits: str = ""  # 남이 연 메시지를 고쳐도 되는 이유. 비면 그 메시지는 그대로다
    unjoined: str = ""  # 참여하지 않은 사람도 채널에 남길 수 있는 이유
    members: bool = False  # 답에 이 서버 참여자의 이름이 나온다
    everywhere: bool = False  # 이 서버의 것만이 아니라 내 것 전부를 바꾼다

    @property
    def pressed(self) -> str:
        return self.id + self.sample

    def __str__(self) -> str:  # 테스트 이름
        return self.pressed


ANYONE, MEMBER, MANAGER, HOST = Who
SERVER, DM, BOTH = Place.SERVER, Place.DM, Place.BOTH
_PROFILE, _CHARACTER = "user_profile", "user_character"
_SCHEDULER, _ALERT = "user_scheduler_subscription", "user_notification"
_BLOCK = "user_dm_block"  # DM 이 막혀 알림을 멈춘 사람(#131)
_MARK = "news_enhance_mark"  # 어디까지 알린 강화인지. 키가 바뀌면 처음부터 다시 본다
_ACHIEVED = "news_game_achievement"  # 이룬 메이플 업적. 다른 계정의 것이라 함께 지운다
_JOIN, _CHANNELS = "news_member", "channel_settings"
_PLAN = ("plan", "plan_member")
# 갑과 을이 저마다 올린 일정. 을의 것에는 갑도 들어가 있다
FRIEND_PLAN, MY_PLAN = FRIEND, ME
_UNJOINED = "본인이 누른 일정에만 서버 별명이 선다(2027-01-02 소유자 결정)"
_SOON = datetime.now(KST) + timedelta(days=1)
PLAN_DAY, PLAN_TIME = f"{_SOON:%Y%m%d}", "1290"
_GREETING = (
    "처음 참여한 사람을 소식 채널에서 환영한다(#175). 참여 동의 화면에 적혀 있다"
)

BUTTONS = [
    # 시작하기. 이미 참여한 사람에게는 비교를 연다
    Button("mm:start:open", ANYONE, BOTH, members=True),
    Button("mm:start:key", ANYONE, BOTH),
    Button("mm:start:later", ANYONE, SERVER),
    Button(
        "mm:start:join",
        ANYONE,
        SERVER,
        (_JOIN, "guild_welcome"),
        before=("mm:me:join:leave",),
        public=_GREETING,
        members=True,
    ),
    Button(  # 공유 링크가 적힌 동의 화면의 `참여하기`. 친구의 링크에 이름이 나온다(#369)
        "mm:start:join:share",
        ANYONE,
        SERVER,
        (_JOIN, "guild_welcome"),
        before=("mm:me:join:leave",),
        public=_GREETING,
        members=True,
    ),
    Button(  # 입력창의 제출. `registration` 은 이관 전 테이블이라 옛 키를 새 키로 덮는다
        "mm:start:submit",
        ANYONE,
        BOTH,
        (_PROFILE, _CHARACTER, _MARK, _ACHIEVED, "registration"),
        values=("typed",),
        members=True,
        everywhere=True,
    ),
    # 내 설정. 봇 DM 에는 참여와 캐릭터 비교가 없다
    Button("mm:me:home", ANYONE, BOTH),
    Button("mm:me:char", ANYONE, BOTH),
    Button("mm:me:char:rep", ANYONE, SERVER, (_PROFILE,), values=(f"b{ME}",)),
    Button(  # 캐릭터를 빼면 내 이름이 나온 링크를 닫는다(#367)
        "mm:me:char:show",
        ANYONE,
        BOTH,
        (_CHARACTER, "share_link"),
        values=(f"b{ME}",),
    ),
    Button("mm:me:char:level", ANYONE, SERVER, ("user_exp_snapshot",)),
    Button("mm:me:char:power", ANYONE, SERVER),
    Button("mm:me:alert", ANYONE, BOTH),
    Button("mm:me:alert:hour", ANYONE, BOTH, (_SCHEDULER,), values=("8",)),
    Button("mm:me:alert:show", ANYONE, BOTH, (_SCHEDULER,), values=("daily",)),
    Button("mm:me:alert:chars", ANYONE, BOTH, (_CHARACTER,), values=(f"b{ME}",)),
    Button("mm:me:alert:sch:off", ANYONE, BOTH, (_SCHEDULER,)),
    Button(
        "mm:me:alert:sch:on",
        ANYONE,
        BOTH,
        (_SCHEDULER,),
        before=("mm:me:alert:sch:off",),
    ),
    Button("mm:me:alert:sunday:on", ANYONE, BOTH, (_ALERT,)),
    Button(
        "mm:me:alert:sunday:off",
        ANYONE,
        BOTH,
        (_ALERT,),
        before=("mm:me:alert:sunday:on",),
    ),
    Button("mm:me:alert:notice:off", ANYONE, BOTH, (_ALERT,)),
    Button(
        "mm:me:alert:notice:on",
        ANYONE,
        BOTH,
        (_ALERT,),
        before=("mm:me:alert:notice:off",),
    ),
    Button(  # 확인 DM 이 가면 멈춤을 푼다
        "mm:me:alert:resume", ANYONE, BOTH, (_BLOCK,)
    ),
    Button("mm:me:join", ANYONE, SERVER),
    Button("mm:me:join:leave", ANYONE, SERVER, (_JOIN, "news_pending", "share_link")),
    Button(  # 네 가지를 한 번에 켜고 끈다(#404)
        "mm:me:join:pick", ANYONE, SERVER, (_JOIN,), values=("enhance", "achievement")
    ),
    # 0.2.1 까지의 스위치. 이미 열어 둔 화면에만 있다
    Button("mm:me:join:luck:off", ANYONE, SERVER, (_JOIN,)),
    Button(
        "mm:me:join:luck:on",
        ANYONE,
        SERVER,
        (_JOIN,),
        before=("mm:me:join:luck:off",),
    ),
    Button("mm:me:join:enhance:off", ANYONE, SERVER, (_JOIN,)),
    Button(
        "mm:me:join:enhance:on",
        ANYONE,
        SERVER,
        (_JOIN,),
        before=("mm:me:join:enhance:off",),
    ),
    Button("mm:me:join:destroy:off", ANYONE, SERVER, (_JOIN,)),
    Button(
        "mm:me:join:destroy:on",
        ANYONE,
        SERVER,
        (_JOIN,),
        before=("mm:me:join:destroy:off",),
    ),
    Button("mm:me:join:achievement:on", ANYONE, SERVER, (_JOIN,)),
    Button(
        "mm:me:join:achievement:off",
        ANYONE,
        SERVER,
        (_JOIN,),
        before=("mm:me:join:achievement:on",),
    ),
    # 공유 링크(#370). 목록은 내가 만든 것뿐이고 다른 서버의 이름은 나오지 않는다
    Button("mm:me:share", ANYONE, SERVER),
    Button(
        "mm:me:share:pick",
        ANYONE,
        SERVER,
        ("share_link",),
        values=(f"made-{ME}",),
        everywhere=True,
    ),
    Button("mm:me:share:clear", ANYONE, SERVER),
    Button("mm:me:share:clear:yes", ANYONE, SERVER, ("share_link",), everywhere=True),
    Button("mm:me:share:on", ANYONE, SERVER, (_JOIN,)),
    Button(
        "mm:me:share:off",
        ANYONE,
        SERVER,
        (_JOIN, "share_link"),
        before=("mm:me:share:on",),
    ),
    Button("mm:me:key", ANYONE, BOTH),
    Button("mm:me:key:delete", ANYONE, BOTH),
    Button(
        "mm:me:key:delete:yes",
        ANYONE,
        BOTH,
        (
            *(_PROFILE, _CHARACTER, _ALERT, _BLOCK, _SCHEDULER, _JOIN),
            *("user_exp_snapshot", _MARK, _ACHIEVED),
            *("news_state", "news_best", "news_pending", "share_link"),
            *("plan", "plan_member"),
            # 이관 전 테이블
            *("registration", "character", "exp_snapshot"),
            *("scheduler_subscription", "notification_subscription"),
        ),
        everywhere=True,
    ),
    # 서버 설정
    Button("mm:server:home", MANAGER, SERVER),
    Button(
        "mm:server:quiet",  # 소식이 올라가는 서버에서는 아무것도 바꾸지 않는다(#348)
        MANAGER,
        SERVER,
        (_CHANNELS, "news_state", "news_pending", "notice_state"),
        stopped=True,
    ),
    Button(  # 소식이 꺼져 있던 서버에서 고른다. 켜진 채널을 바꾸면 채널에 올리는 글은 없다
        "mm:server:news",
        MANAGER,
        SERVER,
        (_CHANNELS, "news_state", "news_pending", "notice_state"),
        values=(f"{NEW_CHANNEL}",),
        stopped=True,
        public="새로 켠 소식 채널에 참여자를 한 번 알린다(#286)",
        members=True,
    ),
    *(
        Button(
            f"mm:server:{kind}",
            MANAGER,
            SERVER,
            (_CHANNELS,),
            values=(f"{NEW_CHANNEL}",),
        )
        for kind in ("notice", "sunday")
    ),
    Button("mm:server:graph:off", MANAGER, SERVER, ("notice_state",)),
    Button(
        "mm:server:graph:on",
        MANAGER,
        SERVER,
        ("notice_state",),
        before=("mm:server:graph:off",),
    ),
    # 스케줄러. 서버에서 열면 누른 사람의 DM 으로 간다
    Button("mm:sch:open", ANYONE, BOTH),
    Button("mm:sch:open:alert", ANYONE, BOTH),
    Button("mm:sch:open:character", ANYONE, BOTH),
    Button("mm:sch:open:key", ANYONE, BOTH),
    Button("mm:sch:home", ANYONE, DM),
    Button("mm:sch:refresh", ANYONE, DM),
    Button("mm:sch:char", ANYONE, DM, values=(f"b{ME}",)),
    Button("mm:sch:char:", ANYONE, DM, sample=f"b{ME}"),
    Button("mm:sch:last:", ANYONE, DM, sample=f"b{ME}"),
    Button("mm:sch:this:", ANYONE, DM, sample=f"b{ME}"),
    Button("mm:sch:back:", ANYONE, DM, sample=f"b{ME}"),
    Button("mm:sch:alert", ANYONE, DM, (_SCHEDULER,), before=("mm:me:alert:sch:off",)),
    # 비교. 유저 ID 는 36진수다 — `2t`, `2u` 가 `FRIEND`, `ME`
    # 강화 운을 받는 동안의 `새로고침`(#416)도 `다시 시도` 처럼 `mm:retry:` 로 이 화면을 다시 연다
    Button("mm:compare:", MEMBER, SERVER, sample="power:main", members=True),
    Button("mm:rank:", MEMBER, SERVER, sample="level:main:1", members=True),
    Button("mm:graph:", MEMBER, SERVER, sample="main:30:0", members=True),
    Button("mm:pair:", MEMBER, SERVER, sample="power:main:2t.2u", members=True),
    Button(
        "mm:item:",
        MEMBER,
        SERVER,
        sample="pair:power:main:2t.2u:pick",
        values=("hat",),
        members=True,
    ),
    Button("mm:item:", MEMBER, SERVER, sample="open:luck:-:2u:weapon", members=True),
    Button("mm:item:", MEMBER, SERVER, sample="top:level:main:2t.2u:hat", members=True),
    Button(
        "mm:info:", MEMBER, SERVER, sample="pair:power:main:2t.2u:hat", members=True
    ),
    Button(  # 소식과 자랑 카드의 `내 것과 비교`. 뒤는 갑의 `모자` 를 이름으로 찾는 해시다
        "mm:gear:",
        MEMBER,
        SERVER,
        sample=f"main:2t:s22:{gear_key('a101', '모자')}",
        members=True,
    ),
    Button(
        "mm:news:cheer",
        MEMBER,
        SERVER,
        edits="봇이 올린 소식의 맨 아래에 누른 사람의 이름만 더하거나 뺀다(#304)",
    ),
    Button("mm:news:aim", MEMBER, SERVER, members=True),
    Button(
        "mm:brag:",
        MEMBER,
        SERVER,
        sample="main:hat",
        public="본인이 누른 자기 장비 하나다. 올라간다는 것을 버튼이 있는 카드 밑에 적고, 채널에 글을 쓸 수"
        " 있는 사람만, 한 사람이 한 채널에 하루 세 번(#293)",
    ),
    Button(
        "mm:invite",
        MEMBER,
        SERVER,
        public="친구를 부르는 글이라 채널에 올린다. 채널마다 하루 한 번(#113)",
    ),
    # 문의(#161). 비공개 저장소에 새 글로만 남고 DB 는 바뀌지 않는다. 받는 길은 `test_cs_intake.py` 가 본다
    Button("mm:cs:open", ANYONE, BOTH),
    Button("mm:cs:submit", ANYONE, BOTH, values=("typed",)),
    # 일정(#413, #414). 서버에서는 키나 참여가 없어도 된다. `만들기` 까지는 본인만 보고 아무것도 저장하지 않는다.
    # 봇 DM 에서는 스케줄러의 메시지가 바뀌고, 고른 채널에 올리거나 나만 본다
    Button("mm:plan:new", ANYONE, BOTH),
    Button("mm:plan:what", ANYONE, BOTH, values=("seren",)),
    Button("mm:plan:level:", ANYONE, BOTH, sample="seren", values=("hard",)),
    Button("mm:plan:title", ANYONE, BOTH, values=("길드",)),  # 입력창의 제출
    Button(
        "mm:plan:day:",
        ANYONE,
        BOTH,
        sample=f"b.seren.hard:-:{PLAN_TIME}:-",
        values=(PLAN_DAY,),
    ),
    Button(
        "mm:plan:time:",
        ANYONE,
        BOTH,
        sample=f"b.seren.hard:{PLAN_DAY}:-:-",
        values=(PLAN_TIME,),
    ),
    Button(
        "mm:plan:weekly:",
        ANYONE,
        BOTH,
        sample=f"b.seren.hard:{PLAN_DAY}:{PLAN_TIME}:-",
    ),
    Button(
        "mm:plan:place:",
        ANYONE,
        DM,
        sample=f"b.seren.hard:{PLAN_DAY}:{PLAN_TIME}:-",
        values=("0",),
    ),
    Button(
        "mm:plan:make:",
        ANYONE,
        BOTH,
        _PLAN,
        sample=f"b.seren.hard:{PLAN_DAY}:{PLAN_TIME}:{CHANNEL}",
        public="친구를 모으는 카드다. 채널에 글을 쓸 수 있는 사람만, 한 서버에 세 개까지",
        unjoined=_UNJOINED,
    ),
    Button("mm:plan:close", ANYONE, SERVER),
    *(
        Button(
            f"mm:plan:{name}:",
            ANYONE,
            SERVER,
            ("plan_member",),
            sample=f"{plan}",
            edits="일정 카드에서 누른 사람의 이름만 더하거나 뺀다(ADR-0039)",
            unjoined=_UNJOINED,
            members=True,
        )
        for name, plan in (("join", FRIEND_PLAN), ("leave", MY_PLAN))
    ),
    Button("mm:plan:pick", HOST, BOTH, values=(f"{MY_PLAN}",)),
    Button("mm:plan:manage:", HOST, BOTH, sample=f"{MY_PLAN}"),
    *(
        Button(
            f"mm:plan:{name}:",
            HOST,
            BOTH,
            sample=f"{MY_PLAN}:{PLAN_DAY}:{PLAN_TIME}",
            values=(value,),
        )
        for name, value in (("mday", PLAN_DAY), ("mtime", PLAN_TIME))
    ),
    Button(
        "mm:plan:move:",
        HOST,
        BOTH,
        ("plan",),
        sample=f"{MY_PLAN}:{PLAN_DAY}:{PLAN_TIME}",
        public="시각이 바뀐 것을 들어온 사람만 불러 알린다. 세 번까지",
        members=True,  # 채널의 카드를 다시 그린다
    ),
    Button("mm:plan:cancel:", HOST, BOTH, sample=f"{MY_PLAN}"),
    Button(
        "mm:plan:drop:",
        HOST,
        BOTH,
        _PLAN,
        sample=f"{MY_PLAN}",
        public="취소한 것을 들어온 사람만 불러 알린다",
    ),
    # 본인만 보는 답에 링크가 온다. 채널에는 올라가지 않고, 누른 사람의 이름으로만 만든다(#371)
    Button(
        "mm:share:",
        MEMBER,
        SERVER,
        ("share_link",),
        sample="c:power:main",
        members=True,
    ),
    Button("mm:share:", MEMBER, SERVER, ("share_link",), sample="b:main:hat"),
    Button(  # 그 답의 `링크 지우기`. 남의 코드면 지워지지 않는다
        "mm:unshare:", ANYONE, SERVER, ("share_link",), sample=f"made-{ME}"
    ),
]

COMMANDS = [
    Button(
        "비교",
        MEMBER,
        SERVER,
        public="서버에서 함께 보는 카드다(ADR-0034 결정 9)",
        members=True,
    ),
    Button(
        "나와 비교", MEMBER, SERVER, public="`/비교` 와 같다", members=True
    ),  # 유저 우클릭
    Button("일정", ANYONE, SERVER),
    Button("메이트 설정", ANYONE, SERVER),  # 유저 우클릭. 누구를 골라도 내 설정이다
    Button("스케줄러", ANYONE, DM),
]

# 누가 누르든 함께 쓰는 기록. 넥슨에서 받은 값의 캐시, 오류 기록, 누른 수(#133)라 바뀐 것으로 세지 않는다
SHARED = {"history_cache", "learned_equipment_level", "error_log", "usage_metric"}

_BY_ID = {button.id: button for button in BUTTONS}


def find(custom_id: str) -> Button | None:
    """이 custom_id 의 줄. `다시 시도` 는 다시 여는 화면의 줄이다. 없으면 None."""
    custom_id = custom_id.replace("mm:retry:", "mm:", 1)
    if custom_id in _BY_ID:
        return _BY_ID[custom_id]
    with_value = [b for b in BUTTONS if b.id[-1] == ":" and custom_id.startswith(b.id)]
    return with_value[0] if with_value else None
