import asyncio
from types import SimpleNamespace

import pytest

import tg_video_dl as core


def _download_context(tmp_path, *, size=4):
    item = {
        "msg": SimpleNamespace(id=101, media=object()),
        "src": core.SRC_CHANNEL,
        "size": size,
        "name": "video.mp4",
    }
    task = {
        "id": "task-33",
        "channel": "retry-budget-test",
        "folder": str(tmp_path),
    }
    key = (item["src"], item["msg"].id)
    mon = core.Monitor(
        [{
            "mid": item["msg"].id,
            "src": item["src"],
            "size": size,
            "name": item["name"],
        }],
        1,
        "shard retry budget",
        vt=False,
    )
    state = {
        "session": SimpleNamespace(task=task),
        "monitor": mon,
    }
    return item, state, mon, key


def _configure(monkeypatch):
    monkeypatch.setattr(core, "PART", 4)
    monkeypatch.setattr(core, "CONCURRENT", 1)
    monkeypatch.setattr(core, "_SHARD_WAIT_FOR", asyncio.wait_for)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(core, "_SHARD_SLEEP", no_sleep)
    monkeypatch.setattr(core, "_net_is_connected", lambda _client: True)


def test_stall_reset_budget_is_cumulative_across_one_byte_progress(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    monkeypatch.setattr(core, "SHARD_RESET_MAX", 3)

    class _OneByteThenTimeout:
        def __init__(self):
            self.sent = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self.sent:
                self.sent = True
                return b"x"
            raise asyncio.TimeoutError

    class _Client:
        def __init__(self):
            self.calls = 0

        def iter_download(self, media, offset, request_size, file_size):
            self.calls += 1
            return _OneByteThenTimeout()

    async def run():
        item, state, mon, key = _download_context(tmp_path)
        client = _Client()
        original = mon.set_part_progress
        history = []

        async def tracked(key_, generation, part_index, bytes_done):
            result = await original(
                key_, generation, part_index, bytes_done)
            history.append((bytes_done, mon.order[key]["done"]))
            return result

        mon.set_part_progress = tracked

        with pytest.raises(core.ShardResetExhausted) as caught:
            await core.parallel_download(
                client, item, str(tmp_path / "video.mp4"),
                SimpleNamespace(tripped=lambda: None), state=state)

        assert client.calls == 4  # first iterator + three permitted resets
        assert caught.value.reset_count == 4  # fourth timeout exhausts budget
        assert mon.order[key]["done"] == 0  # no durable completed marker
        assert max(done for _, done in history) == 1
        info = core.classify_download_error(caught.value)
        assert info["code"] == "network_stalled"
        assert info["retryable"] is True

    asyncio.run(run())


def test_shard_deadline_bounds_continuous_low_speed_progress(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    monkeypatch.setattr(core, "SHARD_MAX_DURATION_SECS", 5.0)
    clock = [0.0]
    monkeypatch.setattr(core, "_SHARD_CLOCK", lambda: clock[0])

    class _SlowProgress:
        def __init__(self):
            self.sent = 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self.sent >= 4:
                raise StopAsyncIteration
            self.sent += 1
            clock[0] += 2.0
            return b"x"

    class _Client:
        def __init__(self):
            self.calls = 0

        def iter_download(self, media, offset, request_size, file_size):
            self.calls += 1
            return _SlowProgress()

    async def run():
        item, state, mon, key = _download_context(tmp_path)
        client = _Client()

        with pytest.raises(core.ShardDeadlineExceeded) as caught:
            await core.parallel_download(
                client, item, str(tmp_path / "video.mp4"),
                SimpleNamespace(tripped=lambda: None), state=state)

        assert client.calls == 1
        assert clock[0] >= 5.0
        assert mon.order[key]["done"] == 0
        info = core.classify_download_error(caught.value)
        assert info["code"] == "network_timeout"
        assert info["retryable"] is True

    asyncio.run(run())


def test_shard_deadline_also_bounds_network_down_wait(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    monkeypatch.setattr(core, "SHARD_MAX_DURATION_SECS", 5.0)
    clock = [0.0]
    monkeypatch.setattr(core, "_SHARD_CLOCK", lambda: clock[0])
    monkeypatch.setattr(core, "_net_is_connected", lambda _client: False)

    async def advance_sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(core, "_NET_SLEEP", advance_sleep)

    class _AlwaysTimeout:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise asyncio.TimeoutError

    class _Client:
        def __init__(self):
            self.calls = 0

        def iter_download(self, media, offset, request_size, file_size):
            self.calls += 1
            return _AlwaysTimeout()

    async def run():
        item, state, mon, key = _download_context(tmp_path)
        client = _Client()
        await mon.set_phase("disk_check")
        await mon.set_phase("downloading")

        with pytest.raises(core.ShardDeadlineExceeded):
            await core.parallel_download(
                client, item, str(tmp_path / "video.mp4"),
                SimpleNamespace(tripped=lambda: None), state=state)

        assert client.calls == 1
        assert clock[0] == 5.0
        assert mon.order[key]["done"] == 0

    asyncio.run(run())
