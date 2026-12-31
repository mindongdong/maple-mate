"""출력 헬퍼 (빌드 단위 #6, design §7).

- 임베드 통일(`make_embed`)
- 데이터 기준 시점 푸터(`format_footer`) — 지난날짜=YYYY-MM-DD 기준 HH:MM 기준
- defer 헬퍼(`defer`)

`format_footer` 는 순수함수라 단위테스트 대상. 나머지는 discord.py 래핑.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from enum import Enum

import discord

from .command_links import link_commands
from .tokens import COLOR

KST = timezone(timedelta(hours=9))
BRAND_COLOR = discord.Color.from_rgb(*COLOR["accent"])

# 넥슨 이용약관 제6조④: 결과데이터 출처 표시 의무. 데이터 임베드 푸터에만 덧붙인다
# (운영요약·에러·검증·등록결과 등 넥슨 결과데이터가 아닌 임베드에는 적용하지 않음).
DATA_SOURCE = "NEXON Open API"


class Mate(Enum):
    """안내 화면의 마스코트. 어느 화면에 어느 표정인지는 `DESIGN.md` 의 마스코트 표가 정한다.

    사이트에 올린 그림이라 화면을 고칠 때마다 파일을 다시 올리지 않는다. 주소를 못 열어도 글과 버튼은
    그대로다. 그리는 코드는 `scripts/mascot_faces.py`.
    """

    HELLO = "https://maplemate.site/mascot/hello.png"  # 인사
    CHEER = "https://maplemate.site/mascot/cheer.png"  # 축하
    SLEEP = "https://maplemate.site/mascot/sleep.png"  # 잠듦
    STUCK = "https://maplemate.site/mascot/stuck.png"  # 곤란


def append_source(footer: str | None) -> str:
    """데이터 출처표시를 푸터에 덧붙인다. 기존 푸터가 있으면 ` · NEXON Open API`,
    없으면 출처만. 예: '2026-06-08' → '2026-06-08 · NEXON Open API'."""
    return f"{footer} · {DATA_SOURCE}" if footer else DATA_SOURCE


def format_footer(reference: date | datetime, now: datetime) -> str:
    """데이터 기준 시점 푸터 문자열. 날짜와 시각을 늘 함께 적는다.

    reference 가 date 면 오늘은 now 의 시각을 쓰고, 지난 날짜는 시각을 몰라 날짜만 적는다
    (어느 날짜 스냅샷인지 명시 — 유니온 등 D-1 명시 조회).
    """
    if not isinstance(reference, datetime):
        now = now.astimezone(KST)
        if reference != now.date():
            return f"{reference.isoformat()} 기준"
        reference = now
    return f"{reference.astimezone(KST):%Y-%m-%d %H:%M} 기준"


def format_moment(at: datetime) -> str:
    """소식의 시각. 디스코드의 표기를 따른다: `2026년 12월 31일 오후 8:05`."""
    at = at.astimezone(KST)
    half = "오전" if at.hour < 12 else "오후"
    return f"{at.year}년 {at.month}월 {at.day}일 {half} {at.hour % 12 or 12}:{at:%M}"


def make_embed(
    title: str | None = None,
    description: str | None = None,
    *,
    color: discord.Color = BRAND_COLOR,
    footer: str | None = None,
    parts: Iterable[tuple[str, str]] = (),
    mate: Mate | None = None,
) -> discord.Embed:
    """프로젝트 공통 스타일 임베드. 설명의 `/명령` 은 누르는 명령 링크로 바뀐다(ADR-0026).

    parts = 설명 아래에 나눠 읽을 (작은 제목, 글). mate = 오른쪽 위의 마스코트.
    """
    if description:
        description = link_commands(description)
    embed = discord.Embed(title=title, description=description, color=color)
    if footer:
        embed.set_footer(text=footer)
    for name, value in parts:
        embed.add_field(name=name, value=value, inline=False)
    if mate:
        embed.set_thumbnail(url=mate.value)
    return embed


async def defer(interaction: discord.Interaction, *, ephemeral: bool = False) -> None:
    """지연 응답(design §7: 비교 명령 defer 의무). 이미 응답했으면 무시."""
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=ephemeral, thinking=True)
