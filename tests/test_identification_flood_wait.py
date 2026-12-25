"""The saved-task identification pass must honor Telegram Premium cooldown."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon.errors import FloodPremiumWaitError, FloodWaitError

import tvd_messages


def _run(client, mon, task, notes, saves):
    async def exercise():
        hooks = tvd_messages.MessageHooks(None, None, lambda *a, **kw: saves.append(True), None, None)
        return [row async for row in tvd_messages.pull_records(
            client, task, ("failed",), mon=mon, progress=lambda *v: notes.append(v),
            hooks=hooks, src_channel="channel", src_comment="comment", flood_error=FloodWaitError)]
    return asyncio.run(exercise())


def _task():
    return {"channel": "fixture", "items": [
        {"msg": 1, "size": 4, "name": "clip.mp4", "status": "failed", "error": "previous"}]}


@pytest.mark.parametrize("on_entity", [False, True])
def test_premium_wait_is_reported_in_identification_before_resolution(monkeypatch, on_entity):
    delay = AsyncMock()
    monkeypatch.setattr(tvd_messages.asyncio, "sleep", delay)
    mon = SimpleNamespace(enter_flood=AsyncMock())
    limited = FloodPremiumWaitError(request=None, capture=7)
    row = SimpleNamespace(id=1, document=SimpleNamespace(size=4))
    client = SimpleNamespace(
        get_entity=AsyncMock(side_effect=[limited, "entity"] if on_entity else ["entity"]),
        get_messages=AsyncMock(side_effect=[[row]] if on_entity else [limited, [row]]),
    )
    task, notes, saves = _task(), [], []
    assert [r["msg"].id for r in _run(client, mon, task, notes, saves)] == [1]
    mon.enter_flood.assert_awaited_once_with(7, "fetching")
    delay.assert_not_awaited()
    assert notes[0][:2] == (0, 1) and "7s" in notes[0][2]
    assert notes[-1][:2] == (1, 1)
    assert task["items"][0]["status"] == "pending"
    assert "error" not in task["items"][0]
    assert saves == [True]


def test_flood_wait_spends_no_generic_io_retry_slot(monkeypatch):
    delay = AsyncMock()
    monkeypatch.setattr(tvd_messages.asyncio, "sleep", delay)
    mon = SimpleNamespace(enter_flood=AsyncMock())
    message = SimpleNamespace(id=1, document=SimpleNamespace(size=4))
    failure = TimeoutError("simulated")
    limited = FloodPremiumWaitError(request=None, capture=7)
    client = SimpleNamespace(
        get_entity=AsyncMock(return_value="entity"),
        get_messages=AsyncMock(side_effect=[failure, limited, failure, failure, [message]]),
    )
    assert len(_run(client, mon, _task(), [], [])) == 1
    assert [call.args for call in delay.await_args_list] == [(2,), (4,), (6,)]
    assert client.get_messages.await_count == 5


def test_repeated_rate_limits_stay_bounded_and_do_not_write_task(monkeypatch):
    delay = AsyncMock()
    monkeypatch.setattr(tvd_messages.asyncio, "sleep", delay)
    mon = SimpleNamespace(enter_flood=AsyncMock())
    limited = FloodPremiumWaitError(request=None, capture=7)
    client = SimpleNamespace(
        get_entity=AsyncMock(return_value="entity"),
        get_messages=AsyncMock(side_effect=limited),
    )
    task, saves = _task(), []
    with pytest.raises(FloodPremiumWaitError):
        _run(client, mon, task, [], saves)
    assert mon.enter_flood.await_count == 4
    assert client.get_messages.await_count == 5
    delay.assert_not_awaited()
    assert task == _task()
    assert saves == []

def test_saved_permalink_uses_normalized_peer_on_every_premium_wait_attempt():
    mon = SimpleNamespace(enter_flood=AsyncMock())
    limited = FloodPremiumWaitError(request=None, capture=7)
    row = SimpleNamespace(id=1, document=SimpleNamespace(size=4))
    client = SimpleNamespace(
        get_entity=AsyncMock(side_effect=[limited, "entity"]),
        get_messages=AsyncMock(return_value=[row]),
    )
    task, notes, saves = _task(), [], []
    task["channel"] = "https://t.me/example/1?single"
    assert [r["msg"].id for r in _run(client, mon, task, notes, saves)] == [1]
    assert [call.args for call in client.get_entity.await_args_list] == [("example",), ("example",)]
    mon.enter_flood.assert_awaited_once_with(7, "fetching")
    assert task["channel"] == "https://t.me/example/1?single"
    assert notes[0][:2] == (0, 1) and "7s" in notes[0][2]
