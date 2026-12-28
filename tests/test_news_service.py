"""서버 소식 저장 계층 단위테스트 (#129). DB 는 가짜 세션으로 막고 보낸 SQL 만 본다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from maple_mate.news import service


class _Result(list):
    rowcount = 1

    def scalars(self):
        return self

    def all(self):
        return self

    def first(self):
        return self[0] if self else None


def _factory(sent: list[str], *, open_channels=()):
    """실행한 SQL 을 sent 에 쌓는 세션. 소식을 보내는 채널만 open_channels 로 답한다."""

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, stmt):
            sent.append(
                str(
                    stmt.compile(
                        dialect=postgresql.dialect(),
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
            return _Result(open_channels if "news_private IS false" in sent[-1] else ())

        async def scalar(self, stmt):
            row = (await self.execute(stmt)).first()
            return row.channel_id if row else None

        async def commit(self):
            sent.append("COMMIT")

    return _Session


_OPEN = [SimpleNamespace(guild_id=9, channel_id=200)]


async def test_only_participants_with_a_key_in_that_guild():
    sent: list[str] = []
    await service.member_ids(_factory(sent), 9)
    assert (
        "JOIN registration ON registration.guild_id = news_member.guild_id" in sent[0]
    )
    assert "registration.api_key_encrypted IS NOT NULL" in sent[0]


async def test_members_only_channels_are_never_a_destination():
    sent: list[str] = []
    await service.enabled_channels(_factory(sent))
    assert "news_alert IS true" in sent[0] and "news_private IS false" in sent[0]


@pytest.mark.parametrize("running", [True, False])
async def test_picking_a_channel_leaves_one_and_forgets_only_if_stopped(running):
    sent: list[str] = []
    factory = _factory(sent, open_channels=_OPEN if running else ())
    await service.enable_channel(factory, 9, 100)
    assert sent.count("COMMIT") == 1  # 한 트랜잭션
    # 멈춰 있던 서버의 묵은 값은 버린다. 돌던 서버면 이어서 비교한다.
    assert any(s.startswith("DELETE FROM news_state") for s in sent) is not running
    others = next(s for s in sent if s.startswith("UPDATE channel_settings"))
    assert "news_alert=false" in others and "channel_id != 100" in others


@pytest.mark.parametrize(
    "action", [service.disable_channel, service.leave], ids=["끄기", "참여 취소"]
)
async def test_comparison_values_go_when_no_channel_is_left(action):
    kept: list[str] = []
    await action(_factory(kept, open_channels=_OPEN), 9, 100)
    assert not any("news_state" in s for s in kept)
    dropped: list[str] = []
    await action(_factory(dropped), 9, 100)
    assert any(s.startswith("DELETE FROM news_state") for s in dropped)
    assert any(s.startswith("DELETE FROM news_pair_state") for s in dropped)
