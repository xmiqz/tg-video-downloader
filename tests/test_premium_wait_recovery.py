"""Simulated Telegram Premium backoff; no requests go to Telegram."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon.errors import FileReferenceExpiredError, FloodPremiumWaitError

import tg_video_dl as core
from tvd_accounts import _ClientView
from tvd_retry import classify_download_error, describe_exception


def _premium_wait():
    return FloodPremiumWaitError(request=None, capture=7)


@pytest.mark.parametrize("during_refresh", [False, True])
def test_premium_wait_uses_server_delay_without_spending_disabled_retry_budget(monkeypatch, tmp_path, during_refresh):
    dest = tmp_path / "clip.bin"
    item = dict(msg=SimpleNamespace(id=1, media=object()), name=dest.name, size=5)
    attempts = []
    async def transfer(_client, _item, path, _ctl, _state):
        attempts.append(path)
        if len(attempts) == 1:
            if during_refresh:
                raise FileReferenceExpiredError(request=None)
            raise _premium_wait()
        Path(path).write_bytes(b"media")
    wait = AsyncMock()
    refresh = AsyncMock(side_effect=_premium_wait())
    monkeypatch.setattr(core, "simple_download", transfer)
    monkeypatch.setattr(core, "resolve_retries", lambda *_: 0)
    monkeypatch.setattr(core, "refresh_record", refresh, raising=False)
    monkeypatch.setattr(core, "_RETRY_SLEEP", wait)
    state = {"monitor": None, "session": object()} if during_refresh else None
    assert asyncio.run(core.download_one(object(), item, str(dest), None, state)) == "ok"
    assert attempts == [str(dest), str(dest)]
    wait.assert_awaited_once_with(8)
    if during_refresh:
        refresh.assert_awaited_once()
    else:
        refresh.assert_not_awaited()
    assert dest.read_bytes() == b"media"


def test_premium_wait_report_preserves_cooldown_and_is_not_generic_error():
    exc = _premium_wait()
    info = describe_exception(exc, unstable_names=(), deterministic_names=())
    assert (info["code"], info["action"], info["retry_after"]) == ("flood_wait", "wait", 7)
    assert classify_download_error(exc, control_types=(), control_names=(), deterministic_names=()) == "flood"


def test_premium_wait_holds_only_the_reporting_account():
    async def exercise():
        events = []
        pool = SimpleNamespace(note_flood=lambda acct, secs: events.append((acct, secs)))
        async def download(_):
            raise _premium_wait()
        client = _ClientView(
            SimpleNamespace(download_media=download), pool, "alt1",
            flood_error=lambda: core.FloodWaitError, private_names=lambda: (),
        )
        with pytest.raises(FloodPremiumWaitError):
            await client.download_media(object())
        assert events == [("alt1", 7)]
    asyncio.run(exercise())
