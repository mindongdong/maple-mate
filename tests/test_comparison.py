"""내 캐릭터 전투력의 첨부 그림과 그 밑의 글 단위테스트."""

from __future__ import annotations

from maple_mate.bot import comparison
from maple_mate.bot.names import safe_name
from maple_mate.registration.service import Target, TargetOutcome


def _outcome(nick="닉", *, ok=True, error=None):
    target = Target(guild_id=1, discord_user_id=2, nickname=nick, ocid="oc")
    return TargetOutcome(target=target, data={"x": 1} if ok else None, error=error)


def _lost(nick: str) -> TargetOutcome:
    return _outcome(nick, ok=False, error="닉 변경?")


def test_who_is_missing_is_one_line_like_the_scheduler():
    assert comparison.failure_line([_outcome()]) == ""
    one = comparison.failure_line([_outcome(), _lost("별사탕")])
    assert one == "별사탕은 지금 불러올 수 없어요"
    many = comparison.failure_line([_lost("예티"), _outcome(), _lost("별사탕")])
    assert many == "예티 외 1개는 지금 불러올 수 없어요"


def test_data_footer_null_is_latest():
    assert comparison.data_footer(None) == "최신 기준"
    assert comparison.data_footer("") == "최신 기준"


def test_names_in_embed_text_are_escaped():
    """이름의 꾸밈·멘션·링크는 살아나지 않는다."""
    rough = "**<@1>** [a](https://b)"
    line = comparison.failure_line([_lost(rough), _lost("예티")])
    assert line == f"{safe_name(rough)} 외 1개는 지금 불러올 수 없어요"


def test_the_picture_is_attached_outside_the_embed():
    embed, file = comparison.image_message(
        b"GIF89a fake",
        footer="최신 기준",
        outcomes=[_outcome("단풍이"), _lost("실패자")],
        filename="spec.gif",
    )
    assert file.filename == "spec.gif" and embed.image.url is None
    assert embed.title is None and embed.fields == []
    assert embed.description == "실패자는 지금 불러올 수 없어요"
    assert embed.footer.text == "최신 기준"
