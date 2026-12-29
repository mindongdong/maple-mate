"""내 캐릭터 화면의 임베드 단위테스트 (실패필드·푸터·그림)."""

from __future__ import annotations

from maple_mate.bot import comparison
from maple_mate.bot.embeds import make_embed
from maple_mate.bot.names import safe_name
from maple_mate.registration.service import Target, TargetOutcome


def _outcome(nick="닉", *, ok=True, error=None):
    target = Target(guild_id=1, discord_user_id=2, nickname=nick, ocid="oc")
    return TargetOutcome(target=target, data={"x": 1} if ok else None, error=error)


def test_attach_failures_adds_one_field():
    embed = make_embed("T")
    outcomes = [_outcome("성공"), _outcome("실패자", ok=False, error="닉 변경?")]
    comparison.attach_failures(embed, outcomes)
    [field] = embed.fields
    assert "조회 실패" in field.name and "실패자" in field.value


def test_attach_failures_noop_when_all_ok():
    embed = make_embed("T")
    comparison.attach_failures(embed, [_outcome(ok=True)])
    assert embed.fields == []


def test_data_footer_null_is_latest():
    assert comparison.data_footer(None) == "최신 기준"
    assert comparison.data_footer("") == "최신 기준"


def test_all_failed_embed_lists_reasons():
    embed = comparison.all_failed_embed(
        "내 캐릭터 전투력", [_outcome("떡볶이", ok=False, error="미등록")]
    )
    assert "떡볶이" in embed.description and "미등록" in embed.description


def test_names_in_embed_text_are_escaped():
    """이름의 꾸밈·멘션·링크는 살아나지 않는다."""
    rough = "**<@1>** [a](https://b)"
    outcomes = [_outcome(rough, ok=False, error="미등록")]
    embed = comparison.all_failed_embed("내 캐릭터 전투력", outcomes)
    assert embed.description == f"• **{safe_name(rough)}** — 미등록"
    comparison.attach_failures(embed, outcomes)
    assert embed.fields[0].value == f"• **{safe_name(rough)}** — 미등록"


def test_image_message_wraps_prerendered_png_with_failures():
    embed, file = comparison.image_message(
        "내 캐릭터 전투력",
        b"\x89PNG\r\n\x1a\n fake png bytes",
        footer="최신 기준",
        outcomes=[_outcome("단풍이"), _outcome("실패자", ok=False, error="닉 변경?")],
        filename="spec.gif",
    )
    assert file.filename == "spec.gif"
    assert embed.image.url == "attachment://spec.gif"
    assert embed.description is None
    assert any("조회 실패" in f.name for f in embed.fields)
    assert embed.footer.text == "최신 기준"
