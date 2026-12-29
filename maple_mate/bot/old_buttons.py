"""없어진 옛 버튼을 새 화면의 버튼으로 바꿔 읽는다 (ADR-0034, #120).

패널, 예전 소식, 등록 안내는 채널과 DM 에 계속 남아 있다. 옛 명령의 코드는 지웠지만(#124) 이 표는 남긴다.
"""

from __future__ import annotations

import discord

from .scope import in_uninvited_guild

OLD = "old_button"  # `interaction.extras` 의 표시. 결과를 누른 사람에게만 보인다

_POWER, _LUCK = "mm:compare:power:-", "mm:compare:luck:-"
_START, _KEY = "mm:start:open", "mm:start:key"
_REGISTER = ("mm:register:nickname", "mm:register:key")

# 옛 custom_id → 가장 가까운 새 화면
NEW_IDS = {
    "mm:panel:my-spec": _POWER,
    "mm:panel:random": _POWER,
    "mm:panel:exp": "mm:compare:level:-",
    "mm:panel:starforce": _LUCK,
    "mm:panel:potential": _LUCK,
    "mm:panel:homework": "mm:me:alert",  # `DM에서 스케줄러 열기` 가 있는 칸
    "mm:panel:manage": "mm:me:char",
    "mm:news:position:main": "mm:compare:level:main",
    "mm:news:position:challengers": "mm:compare:level:chal",
    "mm:news:join": _START,
    "mm:news:leave": "mm:me:join",  # 한 번 눌러 취소되지 않게 참여 칸만 연다
    "mm:news:board": "mm:me:home",
    **dict.fromkeys(_REGISTER, _START),
}
# 봇 DM 에는 등록 안내만 남아 있다. 이미 키를 넣겠다고 누른 것이라 입력창을 바로 연다.
NEW_IDS_IN_DM = dict.fromkeys(_REGISTER, _KEY)
# 봇이 없는 서버(유저 설치)에서는 비교도 시작하기도 할 수 없다. 봇 DM 의 스케줄러를 열고, 키가 없으면
# 거기에서 등록한다.
NEW_IDS_UNINVITED = dict.fromkeys(NEW_IDS, "mm:sch:open")


def reroute(interaction: discord.Interaction) -> None:
    """옛 버튼을 누른 것이면 새 버튼을 누른 것으로 바꾼다. 그 뒤는 새 화면이 받는다."""
    if in_uninvited_guild(interaction):
        table = NEW_IDS_UNINVITED
    else:
        table = NEW_IDS_IN_DM if interaction.guild_id is None else NEW_IDS
    new = table.get((interaction.data or {}).get("custom_id"))
    if new is not None:
        interaction.data["custom_id"] = new
        interaction.extras[OLD] = True
