"""직접 보내기 스크립트: DM 까지 보낼 만큼 기다리고, 시간이 넘으면 다시 누르지 않게 한다 (#380)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from scripts import trigger_sunday


@pytest.fixture(autouse=True)
def _config(monkeypatch):
    config = SimpleNamespace(operator_token="tok")
    monkeypatch.setattr(trigger_sunday, "load_config", lambda: config)


def test_waits_long_enough_for_the_dms(monkeypatch, capsys):
    seen = {}

    def post(url, **kwargs):
        seen.update(kwargs)
        return httpx.Response(200, json={"sent": 1, "total": 1, "dm_sent": 2})

    monkeypatch.setattr(httpx, "post", post)
    trigger_sunday.main("썬데이", None, None, None)
    assert httpx.Timeout(seen["timeout"]).read >= 600
    assert "HTTP 200" in capsys.readouterr().out


def test_a_timeout_says_to_look_at_the_channel_first(monkeypatch, capsys):
    def post(url, **kwargs):
        raise httpx.ReadTimeout("")

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(SystemExit) as stop:
        trigger_sunday.main("썬데이", None, None, None)
    assert stop.value.code == 1
    err = capsys.readouterr().err
    assert "다시 실행하지 말고" in err and "채널" in err
