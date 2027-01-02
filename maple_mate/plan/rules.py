"""일정의 규칙 — 보스 목록, 제목, 날짜와 시각 (#413). 디스코드와 DB 를 모르는 순수 함수다.

만드는 중인 일정은 저장하지 않고 버튼의 custom_id 에 담는다(ADR-0026). 그래서 다시 읽을 때 모두 확인한다.
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

from ..nexon.client import KST

TITLE_MAX = 20
DAYS = 14  # 오늘부터 며칠까지 잡을 수 있는지
ALONE = 0  # `Draft.place` 의 값. 올리지 않고 나만 본다
MOST = 25  # 정원이 없는 일정에 들어올 수 있는 사람
_NIGHT = timedelta(hours=2)  # 밤 2시까지는 앞날의 밤이다
_DAY = 24 * 60

LEVELS = {
    "easy": "이지",
    "normal": "노멀",
    "hard": "하드",
    "chaos": "카오스",
    "extreme": "익스트림",
}


@dataclass(frozen=True)
class Boss:
    key: str
    name: str
    levels: tuple[str, ...]
    party: int = 6
    monthly: bool = False


def load(path: Path) -> dict[str, Boss]:
    """목록 파일 → 보스. 이름표가 겹치거나 없는 난이도가 있으면 ValueError."""
    listed: dict[str, Boss] = {}
    for row in tomllib.loads(path.read_text(encoding="utf-8"))["boss"]:
        boss = Boss(**row | {"levels": tuple(row["levels"])})
        fits = re.fullmatch(r"[a-z-]{1,32}", boss.key) and boss.key not in listed
        if not fits or not boss.levels or set(boss.levels) - LEVELS.keys():
            raise ValueError(f"읽을 수 없는 보스: {row}")
        listed[boss.key] = boss
    return listed


BOSSES = load(Path(__file__).with_name("bosses.toml"))


# ── 무엇 ────────────────────────────────────────────────────────────────────

_NOT_ALLOWED = re.compile(r"[^가-힣ㄱ-ㅣA-Za-z0-9 .,!?+&%\-·()]")


def clean_title(typed: str) -> str:
    """유저가 적은 제목에서 허용한 글자만 한 줄로 남긴다. 글자나 숫자가 하나도 없으면 빈 글.

    채널에 공개되는 글이다. 꾸밈, 멘션, 링크를 여는 기호와 보이지 않는 글자는 여기에서 모두 없어진다.
    """
    line = re.sub(r"\s", " ", unicodedata.normalize("NFC", typed))
    line = " ".join(_NOT_ALLOWED.sub("", line).split())[:TITLE_MAX].strip()
    return line if any(map(str.isalnum, line)) else ""


@dataclass(frozen=True)
class What:
    """보스 약속이면 boss 와 level, 그 밖의 일정이면 title."""

    boss: Boss | None = None
    level: str | None = None
    title: str | None = None

    @property
    def name(self) -> str:
        return f"{LEVELS[self.level]} {self.boss.name}" if self.boss else self.title

    @property
    def label(self) -> str:
        return f"{self.name} 약속" if self.boss else self.title

    @property
    def capacity(self) -> int | None:
        return self.boss.party if self.boss else None

    @property
    def monthly(self) -> bool:
        return self.boss is not None and self.boss.monthly

    @property
    def code(self) -> str:
        return f"b.{self.boss.key}.{self.level}" if self.boss else f"o.{self.title}"

    @staticmethod
    def read(code: str) -> What | None:
        kind, _, rest = code.partition(".")
        if kind == "b":
            key, _, level = rest.partition(".")
            boss = BOSSES.get(key)
            return What(boss, level) if boss and level in boss.levels else None
        if kind == "o" and rest and clean_title(rest) == rest:
            return What(title=rest)
        return None


# ── 날짜와 시각 ─────────────────────────────────────────────────────────────

# 그날 0시부터의 분. 오전 10시부터 1시간, 오후 6시부터 30분마다 밤 2시까지 25개다(메뉴의 한도)
TIMES = (*range(10 * 60, 18 * 60, 60), *range(18 * 60, 26 * 60 + 1, 30))


def days(now: datetime) -> list[date]:
    """고를 수 있는 날. 밤 2시까지는 아직 어제의 밤이라 어제도 있다."""
    now = now.astimezone(KST)
    first = (now - _NIGHT).date()
    count = (now.date() - first).days + DAYS
    return [first + timedelta(days=n) for n in range(count)]


def start_at(day: date, minute: int) -> datetime:
    return datetime.combine(day, time(), KST) + timedelta(minutes=minute)


def split(start: datetime) -> tuple[date, int]:
    """시작 시각 → 고른 날과 `TIMES` 의 값. 밤 2시까지는 앞날의 밤이다."""
    local = start.astimezone(KST)
    minute = local.hour * 60 + local.minute
    if minute <= _NIGHT.seconds // 60:
        return local.date() - timedelta(days=1), minute + _DAY
    return local.date(), minute


def time_text(minute: int) -> str:
    half = "밤" if minute >= _DAY else "오후" if minute >= _DAY // 2 else "오전"
    return f"{half} {minute // 60 % 12 or 12}:{minute % 60:02}"


def weeks_from(day: date, today: date) -> int:
    """today 가 든 메이플의 한 주(목~수)에서 몇 주 뒤인지."""

    def thursday(at: date) -> date:
        return at - timedelta(days=(at.weekday() - 3) % 7)

    return (thursday(day) - thursday(today)).days // 7


def months_from(day: date, today: date) -> int:
    return (day.year - today.year) * 12 + day.month - today.month


@dataclass(frozen=True)
class Draft:
    """만드는 중인 일정. place = 봇 DM 에서 고른 올릴 채널이나 `ALONE`(#414). 서버에서는 누른 채널에 올려 비어 있다.

    weekly = `매주 같은 때`(#415). 월간 보스에는 없다.
    """

    what: What
    day: date | None = None
    minute: int | None = None
    place: int | None = None
    weekly: bool = False

    @property
    def start(self) -> datetime | None:
        if self.day is None or self.minute is None:
            return None
        return start_at(self.day, self.minute)

    def fresh(self, now: datetime) -> Draft:
        """열어 둔 사이 지나간 날짜는 고르지 않은 것으로 되돌린다."""
        return self if self.day in days(now) else replace(self, day=None)

    def past(self, now: datetime) -> bool:
        return self.start is not None and self.start <= now

    def ready(self, now: datetime) -> bool:
        """날짜와 시각을 모두 골랐고 지금 만들 수 있는 때인지."""
        return self.start is not None and self.start > now and self.day in days(now)

    @property
    def code(self) -> str:
        place = "-" if self.place is None else self.place
        code = f"{self.what.code}:{write_when(self.day, self.minute)}:{place}"
        return f"{code}:w" if self.weekly else code

    @staticmethod
    def read(code: str) -> Draft | None:
        """버튼에 담긴 값. 하나라도 읽을 수 없으면 None."""
        found = re.fullmatch(r"([^:]+):([^:]+:[^:]+):(-|[0-9]{1,20})(:w)?", code)
        what = found and What.read(found[1])
        when = found and read_when(found[2])
        if not what or not when:
            return None
        place = None if found[3] == "-" else int(found[3])
        return Draft(what, *when, place, bool(found[4]) and not what.monthly)


def read_place(text: str) -> int | None:
    """`올릴 곳` 메뉴의 값. 채널의 ID 는 지금 19자리이고 20자리까지 자란다. 읽을 수 없으면 None."""
    return int(text) if re.fullmatch(r"[0-9]{1,20}", text) else None


def write_when(day: date | None, minute: int | None) -> str:
    """`20270105:1290`. 고르지 않은 것은 `-` 다."""
    days = f"{day:%Y%m%d}" if day else "-"
    return f"{days}:{'-' if minute is None else minute}"


def read_when(code: str) -> tuple[date | None, int | None] | None:
    """`write_when` 의 글 → (날짜, 시각). 없는 날짜나 메뉴에 없는 시각이면 None."""
    found = re.fullmatch(r"(-|[0-9]{8}):(-|[0-9]{3,4})", code)
    if not found:
        return None
    day = minute = None
    if found[1] != "-":
        try:
            day = datetime.strptime(found[1], "%Y%m%d").date()
        except ValueError:
            return None
    if found[2] != "-" and (minute := int(found[2])) not in TIMES:
        return None
    return day, minute
