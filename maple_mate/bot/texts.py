"""유저가 읽는 문장 (#123). 말투는 `DESIGN.md`, 기준 문구는 `PRODUCT.md` 와 ADR 을 따른다.

`{other}` 같은 자리는 쓰는 곳에서 `.format` 으로 채운다. 이름은 `safe_name` 을 거쳐 넣고, 채운 글에
`.format` 을 다시 부르지 않는다 — 이름에 `{` 가 있으면 깨진다.
"""

from __future__ import annotations

from ..history.starforce_data import MIN_TRIES

# ── 여러 화면 ───────────────────────────────────────────────────────────────

TRY_LATER = "잠시 뒤에 다시 눌러 주세요 ({left})"
OLD_COMMAND = "없어진 명령이에요. 서버에서는 /비교, 봇 DM에서는 /스케줄러를 써 주세요"
RETRY = "다시 시도"
BACK = "돌아가기"  # 보던 화면으로
BROKEN = "잠깐 문제가 생겼어요"
PAUSED = "이 기능은 지금 잠시 쉬고 있어요"  # 운영자가 끈 기능 (#156)
IS = ("이에요", "예요")  # 이름 뒤에 붙인다. 받침이 있을 때와 없을 때(`names.with_is`)

# ── 키 등록 ─────────────────────────────────────────────────────────────────

KEY_REGISTER = "API 키 등록"  # 입력창을 여는 버튼과 입력창의 제목
KEY_PLACEHOLDER = "넥슨 Open API에서 발급한 키를 붙여 넣어 주세요"

# ── 시작하기 (#106) ─────────────────────────────────────────────────────────

START = "시작하기"
START_LOADING = "캐릭터를 불러오고 있어요"
START_KEY_TITLE = "API 키를 한 번만 등록해 주세요"
START_KEY_GUIDE = "캐릭터는 제가 알아서 불러오고 계속 갱신할게요"
START_KEY_STEPS = (  # (작은 제목, 글)
    (
        "넥슨 사이트에서 키 발급",
        "1. openapi.nexon.com에 로그인\n"
        "2. 애플리케이션 등록 (서비스 단계)\n"
        "3. 마이 페이지에서 API 키 복사\n\n"
        "등록할 때 적을 내용은 키 발급 방법에 있어요",
    ),
    ("여기에 붙여 넣기", f"4. 복사한 키를 `{KEY_REGISTER}`에 붙여 넣기"),
)
START_KEY_LABEL = "넥슨 개인 API 키"
START_KEY_SAFE = "키는 암호화해서 보관하고, 채널에 남지 않아요"
START_KEY_REJECTED = "이 키로는 조회할 수 없어요"
START_KEY_RECOPY = "키를 다시 복사해서 넣어 주세요"
START_KEY_UNCHECKED = (
    "지금은 넥슨에서 키를 확인할 수 없어요. 잠시 뒤에 다시 넣어 주세요"
)
START_KEY_AGAIN = "다시 입력"
START_NO_LIST = "키는 저장했어요. 지금은 넥슨에서 기록을 불러올 수 없어요"
START_NO_CHARACTER = "이 키의 계정에는 아직 메이플 캐릭터가 없어요"
START_OTHER_ACCOUNT = (
    "다른 계정의 키로 바꿔서 직접 고른 대표 캐릭터를 자동으로 돌려놨어요."
    " 서버의 내 설정에서 다시 고를 수 있어요"
)
START_RELOAD = "다시 불러오기"
START_OTHER_KEY = "다른 키 입력"
START_CONSENT_TITLE = "이 서버에 내 메이플 기록을 함께 공개할까요?"
# 채널에 새로 나오는 것이 생기면 처리방침의 `밖으로 나가는 것` 과 함께 고친다.
# 업적 소식을 닫으면(`GAME_ACHIEVEMENTS=0`) 업적은 말하지 않는다 (#309)
START_CONSENT = {
    on: f"레벨, 전투력, 장비, {what} 별명과 함께 채널에 올라와요."
    f" 채널을 보는 사람은 누구나 볼 수 {seen}\n"
    "언제든 내 설정에서 끄거나 그만둘 수 있어요"
    for on, what, seen in (
        (  # `같이 노릴 업적`(#312)
            True,
            "강화, 업적이",
            "있고, 지금까지 이룬 업적도 업적 소식을 켠 친구에게 보여요",
        ),
        (False, "강화가", "있어요"),
    )
}
# 동의 글 밑의 칸. 공유 링크를 켰을 때만 있다. 이것을 읽고 참여한 사람은 친구의 링크에 처음부터 나온다 (#369)
START_SHARE = (
    "공유 링크",
    "친구가 결과를 링크로 공유하면 내 캐릭터 이름, 캐릭터, 비교 값이 나와요\n"
    "링크를 아는 사람은 디스코드가 없어도 30일 동안 볼 수 있어요",
)
START_CONSENT_MORE = "공개되는 정보"
START_TWO_WORLDS = "본서버와 챌린저스는 따로 비교해요"
START_TOP_LEVELS = "레벨이 높은 캐릭터부터 가져왔어요"
START_JOIN = "참여하기"
START_LATER = "나중에"
START_LATER_NOTICE = "키와 캐릭터는 저장했어요. 참여는 언제든 할 수 있어요"

# ── 키 안내 (#109) ──────────────────────────────────────────────────────────

KEY_DEAD_TITLE = "API 키가 더는 동작하지 않아요"
KEY_DEAD_GUIDE = "새 키를 넣으면 설정과 참여가 그대로 돌아와요"
KEY_DEAD = f"{KEY_DEAD_TITLE}. {KEY_DEAD_GUIDE}"
KEY_DEAD_DM = f"{KEY_DEAD_GUIDE}\n그동안 스케줄러 알림은 쉬어요"
KEY_AGAIN = "키 다시 등록"
KEY_HOW = "키 발급 방법"
KEY_MERGED_TITLE = "API 키를 하나로 모았어요"
KEY_MERGED = (
    "서버마다 다르던 키 중 하나를 골랐어요\n"
    "원하던 키가 아니면 API 키에서 바꿔 주세요\n"
    "다른 계정의 강화 이력과 스케줄러 알림은 더 볼 수 없어요"
)
KEY_SETTINGS = "API 키"

# ── 환영 메시지 (#110) ──────────────────────────────────────────────────────

WELCOME_TITLE = "안녕하세요, 메이트예요"
WELCOME = "친구들의 메이플 소식을 챙겨 드릴게요. 궁금할 때는 `/비교`로 불러 주세요"
WELCOME_NEWS_CHANNEL = "지금은 {channel}에 소식을 올리고 있어요"
WELCOME_MANAGER_ONLY = "소식 채널은 서버 관리 권한이 있는 분만 정할 수 있어요"
WELCOME_GUIDE = "사용법"

# ── 개편 안내 (#275) ────────────────────────────────────────────────────────

RENEWAL_TITLE = "메이트가 새로워졌어요"
RENEWAL = (
    "이제 서버의 명령은 `/비교`와 `/일정` 둘이에요."
    " `/비교`로 전투력, 레벨, 강화 운, 아이템을 한 번에 비교하고,"
    " `/일정`으로 보스 약속과 길드 일정을 잡아요\n"
    "등록한 키와 캐릭터는 그대로예요."
    f" 비교에는 참여한 친구만 나오니 아직이라면 {START_JOIN}를 눌러 주세요"
)
# 셋째 줄. 소식이 올라가는 서버는 메이플 업적 소식을 열었는지에 따라 다르다
RENEWAL_SWITCHES = {
    True: "전부터 참여한 분은 강화, 파괴, 업적 소식이 처음에는 꺼져 있어요."
    " 내 설정의 참여에서 켤 수 있어요",
    False: "전부터 참여한 분은 강화 소식과 파괴 소식이 처음에는 꺼져 있어요."
    " 내 설정의 참여에서 켤 수 있어요",
}
# 업적 소식을 닫지 않았으면 끝에 넣는다. 이 안내를 올린 뒤부터 끈 사람의 업적도 묻는다
RENEWAL_COUNTED = (
    "앞으로는 업적 소식을 끈 참여자의 업적도 조회해요."
    " 이 서버에서 몇 번째인지 셀 때만 쓰고 이름은 나오지 않아요"
)
RENEWAL_NO_NEWS = "소식을 올릴 채널을 고르면 친구들의 소식이 올라와요"

# ── 기존 참여자에게 공유 링크 알리기 (#369) ──────────────────────────────────

SHARE_TOLD_TITLE = "비교 결과를 링크로 공유할 수 있어요"
SHARE_TOLD = (
    "이제 친구가 만드는 공유 링크에 참여한 분의 캐릭터 이름, 캐릭터, 비교 값이 나와요\n"
    "링크를 아는 사람은 디스코드가 없어도 30일 동안 볼 수 있어요\n"
    "원하지 않으면 내 설정의 공유 링크에서 꺼 주세요. 내가 나온 링크도 함께 닫혀요"
)

# ── 서버 설정 (#110, #111) ────────────────────────────────────────────────────────

SERVER_NEWS_PICK = "소식을 올릴 채널 고르기"
SERVER = "서버 설정"
SERVER_TITLE = "채널에 올릴 소식"
SERVER_GUIDE = "채널을 비우면 보내지 않아요"
SERVER_KINDS = {"news": "서버 소식", "notice": "공지", "sunday": "썬데이"}
SERVER_PICK = "{kind} 채널"
SERVER_NONE = "고르지 않음"
SERVER_PICK_AGAIN = (
    "참여자만 보던 방식이 없어져 소식이 멈췄어요. 소식을 올릴 채널을 골라 주세요"
)
# 소식 채널을 고른 적 없는 서버의 관리자에게 (#273)
SERVER_NEWS_UNSET = (
    "소식을 올릴 채널을 아직 고르지 않았어요. 채널을 고르면 친구들의 소식이 올라와요"
)
SERVER_QUIET = "소식 없이 쓰기"
SERVER_QUIET_DONE = "소식은 올리지 않을게요. 서버 설정에서 언제든 켤 수 있어요"
SERVER_GRAPH = "주간 경험치 그래프"
SERVER_NEWS_SAVED = "이제 {channel}에 소식을 올려요"
SERVER_MANAGER_ONLY = "서버 설정은 서버 관리 권한이 있는 사람만 바꿀 수 있어요"
SERVER_WRONG_CHANNEL = "이 채널에는 소식을 올릴 수 없어요. 글 채널을 골라 주세요"
SERVER_NEED_PERMISSIONS = (
    "{channel}에서 메이트에게 권한이 더 필요해요: {missing}\n"
    "권한을 추가한 뒤 다시 골라 주세요"
)

# ── 보낼 수 없어 멈춘 소식과 알림 (#131) ─────────────────────────────────────

NEWS_STOPPED = "소식 채널에 글을 쓸 수 없어 소식을 멈췄어요"
NEWS_PICK_CHANNEL = "소식 채널 고르기"
ALERT_STOPPED = "DM을 보낼 수 없어 알림을 멈췄어요"
ALERT_RESUME = "알림 다시 켜기"
ALERT_RESUMING = "DM을 보내 보고 있어요"
ALERT_RESUMED = "알림을 다시 켰어요"
ALERT_APART = "알림을 보내지 못했어요. 메이트가 있는 서버에 함께 있으면 받을 수 있어요"
ALERT_INVITE = "서버에 초대하기"

# ── 참여 직후 첫 비교 카드 뒤에 (#281) ──────────────────────────────────────────

# (작은 제목, 글). 칸마다 한 문장이고, 버튼이 하는 말은 적지 않는다 (#354)
NEXT_NO_CHANNEL = (
    "소식 채널",
    "서버 관리 권한이 있는 분이 채널을 고르면 그때부터 소식이 올라와요",
)
NEXT_SCHEDULER = (
    "스케줄러",
    "내 모든 캐릭터의 남은 일일·주간·보스를 모아 보고, 매일 알림도 받을 수 있어요",
)
NEXT_SETTINGS = (
    "내 설정",
    "대표 캐릭터, 알림, 참여를 바꾸는 곳이고, 아무나 우클릭한 뒤 앱의 `메이트 설정`으로도 열려요",
)

# ── 내 설정 (#111, #122) ──────────────────────────────────────────────────────────

ME = "내 설정"
ME_MENU = "메이트 설정"  # 유저 우클릭 메뉴
ME_ON = "켜짐"
ME_OFF = "꺼짐"

ME_CHARACTER = "캐릭터"
ME_CHARACTER_SUMMARY = "**{name}**\n대표 캐릭터 · 모두 {count}개"
ME_CHARACTER_NONE = "없음"
ME_CHARACTER_NOTE = (
    "뺀 캐릭터는 비교와 소식, 스케줄러에서 빠져요. "
    "스케줄러에서만 빼려면 알림에서 골라요"
)
# 봇 DM 의 설정에서 (#184)
ME_CHARACTER_COUNT = "{count}개"
ME_CHARACTER_NOTE_DM = (
    "뺀 캐릭터는 스케줄러와 알림에서 빠지고, 서버의 비교와 소식에서도 빠져요. "
    "스케줄러에서만 빼려면 알림에서 골라요"
)
ME_CHARACTER_NO_KEY = "API 키를 한 번 등록하면 캐릭터를 자동으로 가져와요"
ME_CHARACTER_EMPTY = "아직 불러온 캐릭터가 없어요"
ME_REPRESENTATIVE = "대표 캐릭터 바꾸기"
ME_REPRESENTATIVE_AUTO = "자동"
ME_REPRESENTATIVE_AUTO_NOTE = "레벨이 가장 높은 캐릭터"
ME_SHOW = "보여 줄 캐릭터"
ME_LEVEL = "내 캐릭터 레벨"
ME_POWER = "내 캐릭터 전투력"
ME_POWER_TOP = "레벨이 높은 {count}개만 보여 드려요"
ME_LEVEL_EMPTY = "아직 레벨 기록이 없어요. 넥슨 기록은 하루 늦게 들어와요"
ME_NOT_UPDATED = "아직 넥슨 기록이 갱신되기 전이에요"
ME_NOT_FOUND = "넥슨에서 기록을 찾을 수 없어요"

# 경험치 그래프 (#268)
GRAPH_TITLE = "경험치 그래프"
GRAPH_DAYS = "지난 {days}일"
GRAPH_GAIN = "+{gain:.2f}레벨"
GRAPH_NO_POINTS = "아직 기록이 없어요"
GRAPH_FIRST_DAY = "기록을 모으고 있어요. 내일부터 선이 그려져요"
GRAPH_PERIOD = "{days}일"
# 월요일에 소식 채널로 (#269)
GRAPH_WEEKLY = "지난 7일 동안 친구들이 오른 모습이에요"
GRAPH_WEEKLY_TOP = "레벨이 높은 {count}명만 담았어요"
GRAPH_WEEKLY_MONTH = "30일 보기"

ME_ALERT = "알림"
ME_ALERT_TITLE = "DM으로 받을 알림"
ME_ALERT_GUIDE = "누르면 켜지고 꺼져요"
ME_ALERTS = {"sch": "스케줄러", "sunday": "썬데이", "notice": "공지"}
ME_ALERT_DAILY = "{name} 매일 {time}"  # 봇 DM 의 설정에서 (#184)
ME_ALERT_HOUR = "스케줄러 시각"
ME_ALERT_SHOW = "스케줄러에 보여 줄 내용"
ME_ALERT_SHOW_NOTE = (
    "고른 내용은 알림과 스케줄러 화면에 함께 적용돼요. 하나는 남겨야 해요"
)
# 스케줄러에서만 캐릭터 빼기 (#190)
ME_ALERT_CHARACTERS = "스케줄러에 보여 줄 캐릭터"
ME_ALERT_CHARACTERS_COUNT = "{total}개 중 {count}개"
ME_ALERT_CHARACTERS_NOTE = (
    "고른 내용과 캐릭터만 스케줄러와 알림에 나와요. 비교와 소식은 그대로예요"
)
ME_ALERT_NEEDS_KEY = "스케줄러 알림은 API 키가 있어야 받을 수 있어요"

ME_JOIN = "참여"
ME_JOIN_SUMMARY = "참여 중"
ME_JOIN_SUMMARY_PAUSED = "쉬는 중"
ME_JOIN_SUMMARY_NONE = "참여 전"
ME_JOINED = "이 서버의 비교와 소식에 참여하고 있어요"
ME_JOIN_PAUSED = (
    "쓸 수 있는 API 키가 없어 지금은 비교와 소식에 나오지 않아요."
    " 키를 등록하면 참여가 그대로 돌아와요"
)
# 업적이 적힌 동의 화면을 보지 않고 참여한 사람도 켜기 전에 읽는다. 업적 소식을 닫으면 나오지 않는다 (#348)
ME_JOIN_ACHIEVEMENT = (
    "업적 소식을 켜면 새로 이룬 메이플 업적과 이 서버에서 몇 번째인지가 채널에 올라와요\n"
    "켜면 지금까지 이룬 업적도 친구들이 볼 수 있어요\n"  # `같이 노릴 업적`(#312)
    "업적 소식을 꺼도 친구의 순서를 셀 때는 이름 없이 들어가요"
)
ME_NOT_JOINED = "아직 이 서버에 참여하지 않았어요"
ME_JOIN_PICK = "이 서버에서 켤 것"
ME_JOIN_SWITCHES = {
    "luck": "강화 운",
    "enhance": "강화 소식",
    "destroy": "파괴 소식",
    "achievement": "업적 소식",
}
ME_JOIN_NOTES = {  # 메뉴를 열면 이름 밑에 나온다
    "luck": "끄면 이 서버의 강화 운 순위에서 빠져요",
    "enhance": "20성 이상 성공과 레전드리",
    "destroy": "20성 이상에서 파괴",
    "achievement": "새로 이룬 업적의 소식. 지금까지 이룬 업적도 친구들이 볼 수 있어요",
}
ME_LEAVE = "참여 취소"

# 공유 링크 칸 (#370)
ME_SHARE = "공유 링크"
ME_SHARE_SUMMARY = "열린 링크 {count}개"
ME_SHARE_SUMMARY_NONE = "열린 링크 없음"
ME_SHARE_COUNT = "열려 있는 링크 {count}개"
ME_SHARE_NONE = "열려 있는 링크가 없어요"
ME_SHARE_BRAG = "{part} 자랑"
ME_SHARE_UNTIL = "{until}에 사라져요"
ME_SHARE_ELSEWHERE = "다른 서버"  # 다른 서버에서 만든 내 링크. 서버 이름은 적지 않는다
ME_SHARE_PICK = "지울 링크 고르기"
ME_SHARE_CLEAR = "모두 지우기"
ME_SHARE_CLEAR_TITLE = "열려 있는 링크를 모두 지울까요?"
ME_SHARE_CLEAR_GUIDE = "링크를 받은 사람도 더는 볼 수 없어요"
ME_SHARE_SWITCH = "친구의 공유 링크에 나오기"
ME_SHARE_GUIDE = (
    "켜면 친구가 만드는 공유 링크에 내 캐릭터 이름, 캐릭터, 비교 값이 나와요\n"
    "링크를 아는 사람은 디스코드가 없어도 30일 동안 볼 수 있어요"
)
# 안내 전인 참여자에게 (#369). 안내가 이미 나간 서버에도 있어, 언제 켜지는지는 적지 않는다
ME_SHARE_UNTOLD = (
    "지금은 꺼져 있고 켤 수 있어요."
    " 나중에도 켜지지 않게 하려면 계속 꺼 두기를 눌러 주세요"
)
ME_SHARE_KEEP_OFF = "계속 꺼 두기"
ME_SHARE_CLOSED = "내가 나온 링크를 닫았어요"

ME_KEY = "API 키"
ME_KEY_OK = "정상"
ME_KEY_INVALID = "다시 등록 필요"
ME_KEY_NONE = "미등록"
ME_KEY_STATE = "상태"
ME_KEY_REGISTERED = "등록"
ME_KEY_CHANGE = "키 바꾸기"
ME_KEY_DELETE = "키 삭제"
ME_KEY_DELETE_TITLE = "키를 삭제할까요?"
ME_DATA_DELETE = "내 정보 삭제"
ME_DATA_DELETE_TITLE = "내 정보를 삭제할까요?"
ME_DELETE_GUIDE = "캐릭터, 알림, 모든 서버의 참여가 함께 삭제돼요"
ME_DELETE_YES = "삭제"
ME_DELETE_NO = "취소"
ME_DELETED = "모두 삭제했어요. 다시 쓰고 싶을 때 언제든 시작할 수 있어요"

# ── /비교 ───────────────────────────────────────────────────────────────────

COMPARE_LOADING = "친구들의 기록을 불러오고 있어요"
COMPARE_NO_KEY = "API 키를 한 번 등록하면 바로 비교할 수 있어요"
COMPARE_NOT_JOINED = "참여하면 친구들과 비교할 수 있어요"
COMPARE_NO_CHARACTER = "아직 비교할 캐릭터가 없어요"
COMPARE_UNAVAILABLE = "지금은 넥슨에서 기록을 불러올 수 없어요"
COMPARE_MAINTENANCE = "지금은 넥슨 점검 중이라 새로 불러올 수 없어요"
CARD_POWER = "전투력"
CARD_STALE = "지금 값이 아니에요"
CARD_GAP = "차이"  # 두 사람 사이의 큰 숫자 밑에
COMPARE_MY_WEEK = "{name} 님은 7일 동안 {gain} 올랐어요"
COMPARE_TIED = "동률"
PAIR_PLACE = "서버 {rank}위"  # 둘이 선 카드의 이름 밑
# 둘이 선 카드의 차이 밑. 앞선 사람의 별명에 이어 적는다
PAIR_POWER = " 님이 {percent}% 높아요"
PAIR_AHEAD = " 님이 앞서 있어요"
PAIR_LUCK = " 님의 운이 더 좋아요"
COMPARE_ONLY_ME = "방금 올린 카드가 있어 이번에는 나만 볼 수 있게 열었어요"
COMPARE_CLOSED = "이 채널에는 글을 쓸 수 없어서 나만 볼 수 있게 열었어요"

# ── /비교: 한 명과 친구 초대 (#113) ─────────────────────────────────────────

SOLO_CAPTION = "친구가 참여하면 여기에서 함께 비교해요"
INVITE_BUTTON = "친구 초대하기"
INVITE_START = "시작하기"
INVITE = f"{{who}} 님이 함께 비교할 친구를 기다려요. {COMPARE_NO_KEY}"
INVITE_POSTED = "이 채널에 초대 글을 올렸어요"
INVITE_ALREADY = "오늘은 이 채널에 이미 초대 글을 올렸어요"
INVITE_CLOSED = "이 채널에는 글을 쓸 수 없어서 초대 글을 올릴 수 없어요"

# ── /비교: 나와 비교 (#114) ─────────────────────────────────────────────────

PAIR_NOT_JOINED = "아직 참여하지 않은 친구예요"
PAIR_BOT = "봇과는 비교할 수 없어요"
PAIR_SELF = "나와 비교할 친구를 골라 주세요"
PAIR_NO_SHARED_WORLD = "{who} 님과 같은 월드의 캐릭터가 없어 비교할 수 없어요"
PAIR_GONE = "지금은 이 카드의 친구와 비교할 수 없어요"

# ── /비교: 전체 순위 (#115) ─────────────────────────────────────────────────

COMPARE_RANK = "전체 순위"
COMPARE_RANK_TITLE = "{field} 전체 순위"
COMPARE_RANK_PREVIOUS = "이전"
COMPARE_RANK_NEXT = "다음"

# ── /비교: 강화 운 (#117) ───────────────────────────────────────────────────

LUCK = "강화 운"
LUCK_NOTE = "최근 1년 · 재미로 봐요"
LUCK_TOP = "상위 {top}%"
LUCK_BEST = "상위 1% 미만"
LUCK_WORST = "상위 99% 초과"
LUCK_NOBODY = "최근 1년 동안 강화 기록이 없어요"
LUCK_LOADING = "지난 1년의 강화 기록을 받는 중이에요. 다 받으면 순위가 나와요"
# 처음 누른 사람이 지난 1년을 받는 동안 (#416). 첫 줄, 별과 퍼센트, 셋째 줄
LUCK_FILLING = "지난 1년의 강화 기록을 받고 있어요"
LUCK_ONCE = "처음 한 번만 받아요. 보통 2분쯤 걸리고, 다 받으면 이 자리에 순위가 나와요"
LUCK_TOGETHER = "친구 {count}명도 받는 중이에요. 다 받은 사람부터 순위에 서요"
LUCK_STILL = "아직 받는 중이에요. 새로고침을 누르면 이어서 보여 드려요"
LUCK_ALMOST = "거의 다 됐어요. 운을 계산하고 있어요"
LUCK_LIMITED = "오늘은 넥슨이 정한 하루 조회 횟수를 다 썼어요"
LUCK_TOMORROW = "받은 기록은 그대로 두고 내일 이어서 받아요"
LUCK_STOPPED = "넥슨이 답하지 않아 잠깐 멈췄어요"
LUCK_MAINTENANCE = "넥슨 점검 중이라 잠깐 멈췄어요"
LUCK_SOON = "받은 기록은 그대로 있어요. 곧 이어서 받아요"
LUCK_REFRESH = "새로고침"
LUCK_FEW_TRIES = f"최근 1년 동안 10성 이상 강화를 {MIN_TRIES}번 이상 한 친구가 없어요"
LUCK_OFF = "강화 운을 꺼 두었어요. 켜면 친구들과 함께 볼 수 있어요"
LUCK_ALL_OFF = "강화 운에 나오는 친구가 없어요"
LUCK_WINS = "{tries}번 중 {wins}번 성공"
LUCK_WINS_SHORT = "{tries}번 중 {wins}번"  # 좁은 칸

# ── /비교: 아이템 (#118) ────────────────────────────────────────────────────

COMPARE_ITEM = "아이템"
COMPARE_ITEM_PICK = "부위 고르기"
COMPARE_ITEM_NO_JOB = "{who}의 직업을 아직 몰라서 {what} 뺐어요"
COMPARE_ITEM_DETAIL = "자세히"
COMPARE_FRIEND_NEXT = "다음 친구"
COMPARE_ITEM_NOW = "{who}은 지금 낀 장비예요"
# 소식의 `내 것과 비교` (#292). part = 번호를 뗀 부위와 `이에요`, `예요`
GEAR_STAR = "{who}이 {star}성에 성공한 {part}"
GEAR_LEGEND = "{who}이 레전드리를 띄운 {part}"
GEAR_SOON = "방금 강화한 값은 넥슨 기록에 조금 뒤에 반영돼요"
GEAR_NOW = "지금 넥슨에 기록된 값이에요"
GEAR_NOT_WORN = "{who}은 지금 이 아이템을 끼고 있지 않아요"
GEAR_LEFT = "이 소식의 주인공은 지금 참여하고 있지 않아요"
# 자랑 (#293). part = 번호를 뗀 부위. 올린 글에는 조사까지 붙여 넣는다
BRAG_BUTTON = "내 {part} 자랑하기"
BRAG_BEFORE = "자랑하면 이 채널의 모두에게 내 별명과 캐릭터, 이 장비가 보여요"
BRAG = "{who}이 {part} 자랑해요"
BRAG_POSTED = "채널에 올렸어요"
BRAG_ENOUGH = "이 채널에는 하루에 세 번까지 자랑할 수 있어요"
BRAG_CLOSED = "이 채널에는 글을 쓸 수 없어서 자랑할 수 없어요"
BRAG_NOT_WORN = "지금은 이 부위를 끼고 있지 않아요"
GEAR_BRAG = "{who}이 자랑한 {part}"
GEAR_BRAG_LEFT = "이 장비를 자랑한 친구는 지금 참여하고 있지 않아요"
CARD_NOT_WORN = "끼지 않았어요"
CARD_OVERALL = "한벌옷이에요"
CARD_NO_POTENTIAL = "잠재 없음"
CARD_FLAT = "고정값"
CARD_NONE = "없음"
CARD_SPECIAL_RING = "특수 반지 {level}레벨"

# ── 스케줄러 (#180, #181, #182, #183, #185, #186) ───────────────────────────

SCHEDULER_OPEN = "스케줄러 열기"
SCHEDULER_OPEN_IN_DM = "DM에서 스케줄러 열기"
SCHEDULER_ALERT_SETTINGS = "알림 설정"
SCHEDULER_LOADING = "오늘 남은 것을 불러오고 있어요"
SCHEDULER_TITLE = "오늘의 스케줄러"
SCHEDULER_LEFT = "{count}개 남음"
SCHEDULER_COUNT = "{count}개"  # 카드의 한 줄. 남은 수라는 것은 머리에 적는다
SCHEDULER_TODAY_DONE = "오늘은 끝"
SCHEDULER_LATER = "주간·월간 {count}개"
SCHEDULER_DONE = "다 끝냈어요"
SCHEDULER_COMPLETED = "완료 {count}개"
SCHEDULER_DONE_CHARACTERS = "다 끝냄"
SCHEDULER_HIDDEN = "{buckets} 숨김"
SCHEDULER_HIDDEN_CHARACTERS = "캐릭터 {count}개 숨김"
SCHEDULER_ALERT_OFF = "알림이 꺼져 있어요"
SCHEDULER_TURN_ON_ALERT = "알림 켜기"
SCHEDULER_ALERT_LEFT = "오늘 스케줄러가 {count}개 남았어요"
SCHEDULER_ALERT_TODAY_DONE = "오늘 스케줄러는 끝냈어요. 주간·월간은 {count}개 남았어요"
SCHEDULER_ALERT_DONE = "오늘 스케줄러를 다 끝냈어요"
# 정시 알림의 글 밑. 디스코드가 읽는 때에 맞춰 "3시간 후" 로 바꿔 보여 준다
SCHEDULER_ALERT_RESET = "일일 초기화 <t:{at}:R>"
# 수요일의 주간 보스, 말일의 월간 보스. 둘 다면 "주간 보스 3개와 월간 보스 1개는 …"
SCHEDULER_ALERT_BOSS_RESET = "{bosses}는 오늘 자정에 초기화돼요"
SCHEDULER_ALERT_WEEKLY_BOSSES = "주간 보스 {count}개"
SCHEDULER_ALERT_MONTHLY_BOSSES = "월간 보스 {count}개"
SCHEDULER_PICK = "캐릭터 골라서 자세히 보기"
SCHEDULER_ALL = "전체 보기"
SCHEDULER_WEEKLY = "주간"
SCHEDULER_BOSS = "보스"
SCHEDULER_GUILD = "길드"
SCHEDULER_DUE_TODAY = "오늘까지"
SCHEDULER_DUE_WEDNESDAY = "수요일까지"
SCHEDULER_DUE_MONTH = "이달 말까지"
SCHEDULER_REFRESH = "새로고침"
# 캐릭터의 지난 기록 (#191)
SCHEDULER_LAST_WEEK = "지난주"
SCHEDULER_THIS_WEEK = "이번 주"
SCHEDULER_YESTERDAY = "어제"
SCHEDULER_WEEK_LOADING = "{week} 기록을 불러오고 있어요"
SCHEDULER_WEEK_BLOCKS = "보스와 주간"
SCHEDULER_WEEK_DAILY = "일일"
SCHEDULER_WEEKLY_BOSS = "주간 보스"
SCHEDULER_MONTHLY = "{month}월 월간"
SCHEDULER_MISSED = "놓친 것"
SCHEDULER_MISSED_MORE = "외 {count}개"
SCHEDULER_LEFT_TODO = "수요일까지 남은 것"
SCHEDULER_NO_RECORD = "기록 없음"  # 접속하지 않은 날이나 주. 안 한 것이 아니다
SCHEDULER_NOT_FETCHED = "받지 못함"
SCHEDULER_WEEK_UNTIL = "보스와 주간은 {day}까지의 기록이에요"
SCHEDULER_WEEK_LIMIT = (
    "지난 기록은 하루에 캐릭터 10개까지 볼 수 있어요\n내일 다시 열어 주세요"
)
# 못 받은 날을 거듭 물어 하루에 부를 수를 다 썼다
SCHEDULER_WEEK_CALL_LIMIT = (
    "오늘은 지난 기록을 더 불러올 수 없어요\n내일 다시 열어 주세요"
)
SCHEDULER_UNAVAILABLE = COMPARE_UNAVAILABLE
SCHEDULER_MAINTENANCE = COMPARE_MAINTENANCE
SCHEDULER_STALE = "{time} 기준 · 지금 값이 아니에요"
SCHEDULER_EMPTY = (
    "아직 보여 줄 것이 없어요\n"
    "게임의 메이플 스케줄러에 일일·주간·보스를 등록하면 여기에 나와요"
)
SCHEDULER_START_TITLE = "스케줄러를 시작해요"
SCHEDULER_START = (
    "API 키를 한 번 등록하면 캐릭터를 자동으로 가져오고, 매일 남은 것을 챙겨 드려요"
)
SCHEDULER_FETCHED = "캐릭터 {count}개를 가져왔어요"
SCHEDULER_SETTINGS = "설정"
SCHEDULER_BACK = "스케줄러로"
SCHEDULER_SENT = "DM으로 스케줄러를 보냈어요"
SCHEDULER_GO_TO_DM = "DM으로 가기"
SCHEDULER_DM_FAILED_TITLE = "DM을 보낼 수 없어요"
SCHEDULER_DM_FAILED = (
    "디스코드 설정에서 이 서버의 다이렉트 메시지를 허용하거나, "
    "메이트와의 DM에서 /스케줄러를 입력해 주세요"
)

# ── 일정 (#413). what = "하드 세렌 약속" 이나 적은 제목, 조사까지 붙여 넣는다 ────

PLAN_COMMAND = "보스나 길드 일정을 잡고 친구를 모아요"
PLAN_NEW = "일정 추가"
PLAN_WHAT = "무엇을 하나요"
PLAN_OTHER = "그 밖의 일정"
PLAN_OTHER_NOTE = "제목을 적어요"
PLAN_MONTHLY = "월간"
# 넥슨 스케줄러에 남은 보스(#415). who = "별사탕이", "별사탕 외 2개가"
PLAN_LEFT_WEEK = "{who} 이번 주에 남겼어요"
PLAN_LEFT_MONTH = "월간 · {who} 이번 달에 남겼어요"
PLAN_LEFT_MORE = "{name} 외 {count}개"
PLAN_LEVEL = "난이도"
PLAN_TITLE = "제목"
PLAN_TITLE_NOTE = (
    "채널에 올리면 모두에게 보여요. 한글, 영문, 숫자와 몇 가지 부호만 남아요"
)
PLAN_TITLE_EXAMPLE = "예: 길드 플래그 레이스"
PLAN_TITLE_AGAIN = "제목을 다시 적어 주세요"
PLAN_DAY = "날짜"
PLAN_TIME = "시각"
PLAN_TODAY = "오늘 {day}"
PLAN_WEEKS = {-1: "지난주", 0: "이번 주", 1: "다음 주", 2: "다다음 주"}
PLAN_MONTHS = {-1: "지난달", 0: "이번 달", 1: "다음 달"}
PLAN_WEEKLY_RESET = "주간 보스가 초기화되는 날"
PLAN_MONTHLY_RESET = "월간 보스가 초기화되는 날"
PLAN_NEXT_DAY = "다음 날"
PLAN_AFTER_RESET = "초기화 뒤"
PLAN_PICK_WHEN = "날짜와 시각을 골라 주세요"
PLAN_PAST = "이미 지난 시각이에요"
# 만드는 화면의 버튼. 켜면 시작할 때 다음 주의 일정을 만든다(#415)
PLAN_WEEKLY = "매주 같은 때"
PLAN_WEEKLY_ON = "매주 같은 때 켜짐"
PLAN_MAKE = "만들기"
PLAN_AGAIN = "처음으로"
PLAN_CLOSE = "닫기"
PLAN_CANNOT_WRITE = "이 채널에는 글을 쓸 수 없어서 일정을 올릴 수 없어요"
PLAN_CLOSED = "이 채널에는 메이트가 글을 올릴 수 없어요"
PLAN_GUILD_FULL = "이 서버에는 다가오는 일정을 {count}개까지 올릴 수 있어요"
PLAN_MINE_FULL = "다가오는 일정은 한 사람이 {count}개까지 만들 수 있어요"
PLAN_MINE_HERE_FULL = "한 서버에는 다가오는 일정을 {count}개까지 올릴 수 있어요"
PLAN_POSTED = "{what} 이 채널에 올렸어요"
PLAN_CARD = "일정 카드 보기"
# 봇 DM 에서 만들 때 (#414)
PLAN_PICK = "고치거나 지울 일정 고르기"
PLAN_PLACE = "올릴 곳"
PLAN_ALONE = "올리지 않고 나만 보기"
PLAN_LAST_PLACE = "지난번에 올린 곳"
PLAN_PICK_PLACE = "올릴 곳을 골라 주세요"
PLAN_NO_PLACE = "올릴 수 있는 채널이 없어서 나만 보는 일정으로 만들어요"
PLAN_PLACE_CLOSED = "그 채널에는 글을 올릴 수 없어요. 올릴 곳을 다시 골라 주세요"
PLAN_POSTED_IN = "{what} {where}에 올렸어요"
PLAN_KEPT = "{what} 내 스케줄러에 넣었어요"
# 스케줄러 홈의 글 한 줄과 정시 알림. 뒤에 `· 외 2개` 가 붙기도 한다
PLAN_COMING = "{at}에 {what} 있어요"
# 채널의 카드
PLAN_JOIN = "같이 가기"
PLAN_LEAVE = "빠지기"
PLAN_MANAGE = "일정 관리"
PLAN_BY = "{name} 님이 올린 일정"
PLAN_CALLS = "시작 30분 전에 이 채널에서 불러요"
PLAN_EVERY_WEEK = "매주 {day}요일"
PLAN_STARTED = "{what} 시작했어요"
PLAN_CANCELLED = "{what} 취소됐어요"
PLAN_ONLY_ME = "나만"
# 들어온 사람을 멘션으로 부르는 글. who = 멘션들, at = 디스코드의 시각 표기
PLAN_REMIND = "{who} {what} {at} 시작해요"
PLAN_MOVED = "{who} {what} 새 시각으로 바뀌었어요 · {at}"
PLAN_CANCELLED_CALL = "{who} {what} 취소됐어요"
# 누른 사람에게만
PLAN_FULL = "자리가 다 찼어요"
PLAN_ALREADY_STARTED = "이미 시작한 일정이에요"
PLAN_GONE = "지금은 없는 일정이에요"
PLAN_SAVED_SLOW = "저장했어요. 카드는 조금 뒤에 바뀌어요"
PLAN_JOINED = "일정에 들어갔어요. 메이트를 시작하면 친구들과 캐릭터도 비교할 수 있어요"
# 일정 관리
PLAN_HOST_ONLY = (
    "일정을 올린 사람이나 서버 관리 권한이 있는 사람만 바꿀 수 있어요."
    " 올린 사람이 빠졌으면 가장 먼저 들어온 사람이 맡아요"
)
PLAN_MOVE = "시각 바꾸기"
PLAN_MOVES_LEFT = "시각은 {count}번 더 바꿀 수 있어요"
PLAN_NO_MORE_MOVES = "이 일정의 시각은 더 바꿀 수 없어요"
PLAN_WEEKLY_MOVES = "바꾸면 다음 주에도 그때 잡아요"
PLAN_WEEKLY_STOPS = "매주 일정이라 다음 주부터도 만들지 않아요"
PLAN_MOVE_DONE = "시각을 바꿨어요"
PLAN_CANCEL = "일정 취소"
PLAN_CANCEL_ASK = "{what} 취소할까요?"
PLAN_CANCEL_GUIDE = "들어온 친구가 있으면 카드가 있는 채널에서 불러 알려요"
PLAN_CANCEL_DONE = "일정을 취소했어요"


# ── 일정 카드 (#415) ────────────────────────────────────────────────────────

PLAN_CARD_STARTED = "시작했어요"
PLAN_CARD_LINE = "일정"  # 스케줄러 홈 카드의 일정 줄
PLAN_CARD_MORE = "외 {count}개"
PLAN_CARD_ALONE = "나만"  # 채널에 올리지 않은 일정
# 그림을 못 보는 사람을 위한 글. count = "3/6명", people = "지우, 서준, 하늘"
PLAN_CARD_ALT = "일정 카드. {title}, {at}, {count}. {people}"

# ── 카드에서 빠진 이유. who = "민지 님", "민지 님 외 11명" ──────────────────

MISSING_NOT_UPDATED = "{who}은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요"
MISSING_NEW_CHARACTER = "{who}은 새 캐릭터라 아직 넥슨에 기록이 없어요"
MISSING_LOADING = "{who}은 지난 강화를 받는 중이에요"
MISSING_LOADING_ONE = MISSING_LOADING + " ({percent}%)"  # 그런 사람이 하나일 때
MISSING_LIMITED = "{who}은 지난 강화를 내일 이어서 받아요"
MISSING_NO_HISTORY = "{who}은 이 기간에 강화 기록이 없어요"
MISSING_FEW_TRIES = f"{{who}}은 10성 이상 강화가 {MIN_TRIES}번보다 적어 빠졌어요"
MISSING_LUCK_OFF = "{who}은 강화 운에 나오지 않아요"
MISSING_UNAVAILABLE = "{who} 기록은 지금 불러올 수 없어요"
MISSING_REST = "외 {count}명은 지금 비교할 수 없어요"
# 내 캐릭터가 나오는 화면에서(스케줄러, 내 캐릭터 전투력). who = "별사탕은", "별사탕 외 2개는"
MISSING_CHARACTER = "{who} 지금 불러올 수 없어요"
MISSING_CHARACTERS = "{name} 외 {count}개는"

# ── 소식의 제목 ─────────────────────────────────────────────────────────────

# 종류마다 셋을 돌려 쓰고, 그 서버에서 바로 앞에 쓴 것은 피한다(`news.messages.pick_title`)
NEWS_OVERTAKE = (
    "{actor} 님이 {others} 님의 경험치를 앞질렀어요",
    "{actor} 님이 {others} 님을 제치고 {place}위에 올랐어요",
    "경험치 역전! {actor} 님이 {others} 님 앞에 섰어요",
)
NEWS_RECLAIM = (
    "{actor} 님이 {days} 만에 자리를 되찾았어요",
    "{actor} 님, {days} 만에 다시 앞으로!",
    "{days} 만의 재역전, 이번에는 {actor} 님이에요",
)
NEWS_APPROACH = (
    "{actor} 님이 {others} 님을 바짝 따라붙었어요",
    "{actor} 님이 {others} 님 바로 뒤까지 왔어요",
    "{others} 님, {actor} 님이 코앞이에요",
)
NEWS_WIDEN = (
    "{actor} 님이 {others} 님과 경험치 차이를 벌렸어요",
    "{actor} 님이 더 멀리 앞서가요. {others} 님과 {gap} 차이예요",
    "{actor} 님, {others} 님과 한 걸음 더 멀어졌어요",
)
# 맨 끝 줄의 시각 뒤에 붙는 말. 넥슨이 일어난 시각을 주는 강화 소식에는 붙지 않는다
NEWS_CONFIRMED = "확인"
NEWS_AS_OF = "기준"

# ── 소식의 본문. 응원은 종류마다 3가지를 돌려 쓴다. other = 뒤처지거나 쫓기는 사람 ──

NEWS_OVERTAKE_CHEERS = (
    "{other} 님, 다시 따라잡을 수 있어요!",
    "{other} 님의 반격을 기다릴게요",
    "{other} 님, 다음 사냥도 응원할게요",
)
NEWS_RECLAIM_CHEERS = (
    "이 승부, 아직 끝나지 않았어요",
    "{other} 님, 다시 한번 가 볼까요?",
    "엎치락뒤치락, 다음은 누구 차례일까요?",
)
NEWS_APPROACH_CHEERS = (
    "{other} 님, 여기까지 앞서 온 것도 멋져요",
    "두 사람 모두 응원할게요!",
    "끝까지 멋진 승부를 기대할게요",
)
NEWS_WIDEN_CHEERS = (
    "{other} 님, 다음 사냥을 응원해요",
    "{other} 님, 아직 늦지 않았어요",
    "{other} 님, 천천히 따라가 봐요",
)
NEWS_FORECAST = "이 속도면 {days}쯤 뒤에 역전이에요"

# ── 순위 소식 카드 (#299) ───────────────────────────────────────────────────

NEWS_CARD_OVERTAKE = "역전"
NEWS_CARD_AGAIN = "다시"  # `역전` 위에
NEWS_CARD_AFTER = "{days} 만에"  # 그 아래에
NEWS_CARD_PLACE = "이제 {place}위"
NEWS_CARD_APPROACH = "추격"
NEWS_CARD_WIDEN = "벌리기"

# ── 일일 소식 (#126). feat = "Lv.288", "전투력 5억", "유니온 10,000" ─────────

DAILY_TITLE = "오늘의 소식"  # 카드의 제목
DAILY_REACHED = "달성"
# feat_is = "Lv.288이에요", "전투력 5억이에요"
DAILY_ONE = (
    "{name} 님 {feat} 달성!",
    "{name} 님이 {feat}에 도착했어요",
    "축하해요! {name} 님이 이제 {feat_is}",
)
DAILY_ONE_MANY = "{name} 님이 새 기록을 {count}개나 세웠어요"
DAILY_MANY = (
    "친구 {count}명이 새 기록을 세웠어요",
    "오늘의 주인공은 {count}명이에요",
    "{count}명이 한 걸음 더 나아갔어요",
)
DAILY_PLACES = (
    "함께하는 친구 중 가장 먼저 도착했어요",
    "함께하는 친구 중 두 번째예요",
    "함께하는 친구 중 세 번째예요",
)
# 두 명부터는 응원 대신 이름. who = "서준, 지우 님", "서준, 지우, 하늘, 민지, 도윤 님 외 2명"
DAILY_NAMES = "{who}을 함께 축하해 주세요!"
DAILY_CHEERS = (
    "함께 축하해 주세요!",
    "다음 기록도 응원할게요",
    "오늘도 멋진 하루였어요",
)
# 한 사람이 전투력 역전 하나만 이룬 날 (#285). who = "지우 님", "지우 님 외 1명". other = 앞지른 상대
DAILY_POWER_OVERTAKE = (
    "{name} 님이 {who}의 전투력을 앞질렀어요",
    "{name} 님의 전투력이 {who}을 넘었어요",
    "전투력 역전! {name} 님이 {who} 앞에 섰어요",
)
DAILY_POWER_CHEERS = (
    "{other} 님, 다시 따라잡을 수 있어요!",
    "{other} 님의 반격을 기다릴게요",
    "{other} 님, 다음 강화도 응원할게요",
)
DAILY_POWER = "전투력으로 {who}을 역전"
DAILY_POWER_BRIEF = "전투력 {who}을 역전"  # 한 줄에 두 명인 카드의 좁은 칸
# 카드를 못 그렸을 때와, 여러 명인 날 메이플 업적이나 전투력 역전을 이룬 사람의 한 줄 (#348)
DAILY_LINE = "{name} 님 {feats}"
DAILY_REST = "외 {count}명"
# 위 한 줄씩이 석 줄을 넘을 때의 마지막 줄 (#354)
DAILY_ALSO = "역전이나 업적은 모두 {count}명이에요"

# ── 새 친구 환영 (#175) ─────────────────────────────────────────────────────

NEWCOMER = (
    "{name} 님이 참여했어요",
    "어서 와요, {name} 님!",
    "새 친구 {name} 님이 왔어요",
)
NEWCOMER_CARD = "새 친구"
NEWCOMER_LINE = "반가워요!"
NEWCOMER_PAIR = "반가워요! 이제 둘이 비교할 수 있어요"

# ── 새로 켠 소식 채널의 첫 글 (#286). names = "서준 님, 지우 님" ─────────────

NEWS_OPENED = "이제 이 채널에 소식을 올려요"
NEWS_OPENED_WHO = "지금 {names}이 참여하고 있어요"
NEWS_OPENED_MANY = "지금 {name} 님 외 {count}명이 참여하고 있어요"
NEWS_OPENED_PAIR = "이제 둘이 비교할 수 있어요"

# ── 하루 상한을 넘친 소식이 든 일일 소식 (#128). who = "서준 님", "서준 님 외 1명" ──

DAILY_SPILLED = "친구 {count}명의 소식을 모았어요"
# 파괴와 추격도 섞여 있어 축하하지 않는다
DAILY_SPILLED_NAMES = "{who}의 소식이에요"
DAILY_SPILLED_CHEERS = (
    "모두의 모험을 응원할게요",
    "다음 소식도 기대할게요",
    "오늘도 신나는 하루가 될 거예요",
)
# 위 `DAILY_LINE` 의 자리에 쓰는 한 줄. 상대의 이름이 이어져 콜론으로 가른다
DAILY_SPILLED_LINE = "{name} 님: {feats}"
DAILY_WHO = "{name} 님"
DAILY_WHO_MORE = "{name} 님 외 {count}명"
DAILY_OVERTAKE = "{who}을 역전"
DAILY_RECLAIM = "{who}을 다시 역전"
DAILY_APPROACH = "{who}을 추격"
DAILY_WIDEN = "{who}과 차이 벌림"
DAILY_TIMES = "{feat} {count}번"
DAILY_FEATS_REST = "외 {count}건"

# ── 강화 소식 (#125). item = "앱솔랩스 케이프", "아케인셰이드 완드 · 잠재" ─────

NEWS_STAR = (
    "{name} 님이 {star}성에 성공했어요",
    "{name} 님의 장비에 {star}번째 별이 붙었어요",
    "{star}성 성공! {name} 님이 해냈어요",
)
NEWS_LEGEND = (
    "{name} 님이 레전드리를 띄웠어요",
    "{name} 님에게 레전드리가 찾아왔어요",
    "레전드리 등장! 주인공은 {name} 님이에요",
)
NEWS_DESTROY = (
    "{name} 님의 {star}성이 파괴됐어요",
    "아쉬워요. {name} 님의 {star}성이 파괴됐어요",
    "{star}성에서 멈췄어요. {name} 님의 장비가 파괴됐어요",
)
NEWS_STAR_CHEERS = (
    "별이 하나 더 반짝여요. 축하해요!",
    "오늘은 별이 편을 들어 줬어요",
    "숨 참고 지켜본 보람이 있어요",
)
# 조건을 모두 채운 성공은 응원 대신 이것을 적는다(#294)
NEWS_ONLY_ONE = "참여한 친구 {count}명이 낀 {part} 중 {star}성 이상은 이것뿐이에요"
NEWS_LEGEND_CHEERS = (
    "초록빛이 반짝반짝해요. 축하해요!",
    "오늘 운은 여기에 다 모였나 봐요",
    "기다리던 순간이 왔어요. 축하해요!",
)
# 농담은 아이템과 별에게만 하고 응원으로 끝낸다
NEWS_DESTROY_CHEERS = (
    "아이템이 별을 보러 먼저 떠났어요. 다음에는 꼭 붙을 거예요!",
    "메이트도 눈을 질끈 감았어요. 다음 도전을 응원할게요",
    "오늘은 별이 조금 무거웠나 봐요. 다음 별은 가벼울 거예요",
)
# 레전드리가 몇 번 만인지 (#306). 셀 수 있으면 응원 대신 적는다. 많고 적음은 말하지 않는다
NEWS_TRIES = "{count:,}번 만에"
NEWS_TRIES_ONCE = "한 번에"
NEWS_LEGEND_ROLLS = "유니크에서 {tries} 올렸어요"
# 언제 유니크가 됐는지 모를 때. 기록에서 본 만큼만 말한다
NEWS_LEGEND_SEEN = "최근 7일 기록에서 {count:,}번 돌린 끝에 올렸어요"
# 카드의 큰 글
NEWS_STAR_CARD = "{star}성 성공"
NEWS_LEGEND_CARD = "레전드리"
NEWS_DESTROY_CARD = "{star}성에서 파괴"
# 줄바꿈 없는 빈칸. 휴대폰에서 `· 잠재` 만 다음 줄로 떨어지지 않는다
NEWS_POTENTIAL = "\u00a0·\u00a0잠재"
NEWS_ADDITIONAL = "\u00a0·\u00a0에디셔널"
NEWS_GEAR = "내 것과 비교"
NEWS_COMPARE = "비교하기"

# ── 문의 (#161) ─────────────────────────────────────────────────────────────

CS_PANEL = (
    "메이트를 쓰다 궁금한 점이나 불편한 점을 알려 주세요. 답은 DM으로 보내 드려요"
)
CS_OPEN = "문의하기"
CS_PRIVACY = "개인정보"
CS_INPUT = "내용"
CS_INPUT_NOTE = "키와 비밀번호는 적지 말아 주세요"
CS_RECEIVED = "문의를 받았어요. 답은 DM으로 보내 드릴게요"
CS_RECEIVED_SELF = "키 삭제와 참여 취소는 내 설정에서 바로 할 수 있어요"
CS_KEY_REMOVED = (
    "글에 있던 키는 지우고 받았어요. "
    "넥슨 Open API에서 그 키를 없애고 새로 발급받아 주세요"
)
CS_PRIVACY_GUIDE = "개인정보 안내"
CS_EMPTY = "내용을 적어서 다시 보내 주세요"
CS_FULL = "오늘은 문의를 더 받을 수 없어요. 내일 다시 보내 주세요"
CS_FAILED = "지금은 문의를 받지 못했어요"
CS_ANSWER_TITLE = "보내 주신 문의의 답이에요"
# 고를 수 있는 답의 전부. 종류와 링크는 `cs/table.py` 에 있다
CS_ANSWERS = {
    "start": "`시작하기`에서 API 키를 한 번 등록하면 캐릭터를 자동으로 가져와요",
    "compare": "서버에서 `/비교`를 부르고 버튼으로 분야를 바꿔 볼 수 있어요",
    "scheduler": "봇 DM에서 `/스케줄러`를 부르면 캐릭터마다 남은 것을 볼 수 있어요",
    "plan": (
        "서버에서 `/일정`을 부르면 일정을 만들 수 있고, "
        "채널의 일정 카드에서 `같이 가기`를 누르면 들어가요"
    ),
    "news": (
        "소식은 일이 생긴 바로 뒤와 하루 한 번 채널에 올라와요. "
        "강화 소식과 DM 알림은 내 설정에서 끌 수 있어요"
    ),
    "key": "API 키는 내 설정에서 바꾸거나 삭제할 수 있어요",
    "delete": (
        "내 설정의 `키 삭제`로 캐릭터와 기록을 지울 수 있고, "
        "`참여 취소`로 그 서버의 비교와 소식에서 빠질 수 있어요"
    ),
    "bug": "알려 주신 문제를 버그로 받았어요",
    "more": "어느 화면에서 무엇을 눌렀는지 다시 보내 주세요",
    "idea": "제안으로 적어 뒀어요. 고마워요",
    "later": "운영자가 확인하고 있어요",
}

# ── 축하하기 (#304) ─────────────────────────────────────────────────────────

NEWS_CHEER = "축하하기"
NEWS_CHEERED = "-# {who} 님이 축하했어요"  # 본문의 맨 아래 줄. who 는 멘션들이다
NEWS_CHEER_NOT_JOINED = "이 서버에 참여한 친구만 축하할 수 있어요"
NEWS_CHEER_FULL = "축하는 열 명까지 남길 수 있어요"
NEWS_CHEER_FAILED = "지금은 표시할 수 없어요. 잠시 뒤에 다시 눌러 주세요"

# ── 메이플 업적 소식 (#310). said = "하드 세렌 1인 격파에 성공했어요" ──

# feat = "하드 세렌 1인 격파", feat_is = "하드 세렌 1인 격파예요"
NEWS_GAME = (
    "{name} 님이 {said}",
    "{name} 님, {feat}!",
    "해냈어요! {name} 님의 {feat_is}",
)
# 넥슨에 하루 이틀 늦게 들어와도 맞는 말만 쓴다
NEWS_GAME_CHEERS = (
    "멋지게 해냈어요. 축하해요!",
    "기다리던 순간이 왔어요. 축하해요!",
    "함께 축하해 주세요!",
)
# 카드의 칸과 글. 업적 소식을 끈 친구도 이름 없이 센다
NEWS_GAME_PLACES = ("첫 번째", "두 번째", "세 번째")
NEWS_GAME_PLACE_CARD = "이 서버에서 {place}"
NEWS_GAME_PLACE = f"{NEWS_GAME_PLACE_CARD}예요"
NEWS_GAME_NAME = "업적 ‘{name}’"  # 게임 안의 이름

# ── 같이 노릴 업적 (#312) ───────────────────────────────────────────────────

NEWS_AIM = "같이 노릴 업적"  # 버튼과 카드의 제목
NEWS_AIM_AHEAD = "먼저 가 본 친구"
NEWS_AIM_REST = " 외 {count}명"
NEWS_AIM_NAMELESS = "친구"  # 별명을 그릴 수 없고 대표 캐릭터도 없는 친구
# 아직 못 한 친구는 이름도 수도 적지 않는다. 몇 명뿐이면 누구인지 드러난다
NEWS_AIM_NOBODY = ("아직 아무도 안 가 봤어요", "같이 가 볼까요?")
NEWS_AIM_ALONE = "친구가 참여하면 먼저 가 본 친구가 함께 나와요"
NEWS_AIM_SHARED = "업적 소식을 켠 친구끼리만 보여요. 지금까지 이룬 업적이 함께 나와요"
NEWS_AIM_DONE = "다음 보스를 기다리는 중이에요"
NEWS_AIM_OFF = (
    "업적 소식을 켜면 볼 수 있어요. 켜면 지금까지 이룬 업적도 친구들이 볼 수 있어요"
)
NEWS_AIM_CHECKING = "업적을 확인하는 중이에요. 조금 뒤에 다시 눌러 주세요"
NEWS_AIM_NOT_JOINED = "이 서버에 참여한 친구만 볼 수 있어요"
NEWS_AIM_CLOSED = "지금은 볼 수 없어요"

# 운영 요약에 나오는 글. 금요일 마지막 회차까지 보내지 못한 주에 한 번 (#380)
SUNDAY_MISSING = "이번 주 썬데이를 아직 보내지 못했어요"
# 다시 보내지는 않는다. kind 는 오류의 종류
SUNDAY_UNMARKED = "썬데이를 보냈다는 표시를 적지 못했어요 ({kind})"

# ── 공유용 그림과 글 (#366). 디스코드 밖으로 나가 이름에 역슬래시를 붙이지 않는다 ──

SHARE_FRIEND = "친구"  # 가린 친구의 이름
# 가린 친구의 어림수
SHARE_EOK = "{eok}억대"
SHARE_MAN = "{man}천만대"
SHARE_MAN_LESS = "1천만 아래"
SHARE_LEVEL = "Lv.{level}"
SHARE_PLACE = "{rank}위"  # 둘이 선 그림의 이름 밑
SHARE_TITLE = "{name} 님은 {field} {rank}위예요"  # rank = "2", "공동 2"
SHARE_NOTE = "메이트 · {count}명 비교"
SHARE_BRAG_NOTE = "메이트 · 아이템 자랑"
# 그림을 못 보는 사람을 위한 글. people = "1위 친구 4억대, 2위 돌의정령 4억 1050만"
SHARE_ALT = "{field} 비교. {people}"
SHARE_PERSON = "{rank}위 {who} {value}"
SHARE_BRAG_ALT = "{who}의 {part}. {gear}"
SHARE_STAR = "{star}성"
SHARE_POTENTIAL = "잠재 {grade}"
SHARE_ADDITIONAL = "에디셔널 {grade}"

# ── 링크로 공유하기 (#371) ──────────────────────────────────────────────────

SHARE_BUTTON = "링크로 공유하기"
SHARE_MADE_TITLE = "공유 링크를 만들었어요"
SHARE_MADE = "링크를 아는 사람은 누구나 볼 수 있어요. 30일 뒤에 사라져요"
# 그림에 이름이 나온 친구가 있을 때와 가린 친구가 있을 때. 가린 친구는 끈 사람이거나 아직 안내를 받지 못한 사람이다
SHARE_MADE_SHOWN = "이름이 나온 친구가 끄면 그 전에 닫혀요"
SHARE_MADE_HIDDEN = "공유 링크에 나오기가 꺼져 있는 친구는 가렸어요"
SHARE_MADE_WHERE = "나중에는 아무나 우클릭하고 앱의 메이트 설정에서 지울 수 있어요"
SHARE_SEND = "보내기"
SHARE_REMOVE = "링크 지우기"
SHARE_REMOVED = "링크를 지웠어요"
SHARE_GONE = "이미 닫힌 링크예요"
SHARE_NOTHING = "공유할 내 결과가 없어요"
SHARE_UNABLE = "지금은 링크를 만들 수 없어요"
SHARE_ENOUGH = "공유 링크는 하루에 10개까지 만들 수 있어요"
SHARE_FULL = "열려 있는 공유 링크가 많아요. 안 쓰는 링크를 지워 주세요"
