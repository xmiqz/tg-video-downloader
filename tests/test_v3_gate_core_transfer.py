"""Verify that transfer failures and control flow never publish partial bytes."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import tg_video_dl as core


def item_for(dest, size):
    return dict(msg=SimpleNamespace(id=1, media=object()), size=size, name=dest.name)


def test_simple_transfer_offline_recovers_and_reports_only_nonempty_progress(monkeypatch, tmp_path):
    async def run():
        polls, logs = [], []
        resumed = asyncio.Event()
        async def net_sleep(seconds):
            polls.append(seconds)
            if len(polls) == 2:
                resumed.set()
        class Client:
            def is_connected(self):
                return resumed.is_set()
            async def iter_download(self, media, *, request_size, file_size):
                await resumed.wait()
                yield b""
                yield b"media"
        monkeypatch.setattr(core, "_NET_SLEEP", net_sleep)
        monkeypatch.setattr(core, "_net_log", logs.append)
        mon = AsyncMock()
        dest = tmp_path / "clip.bin"
        await asyncio.wait_for(core.simple_download(Client(), item_for(dest, 5), str(dest),
            SimpleNamespace(tripped=lambda: None), {"monitor": mon}), 5)
        assert dest.read_bytes() == b"media" and len(polls) == 2
        assert sum("down=1" in log for log in logs) == 1
        assert sum("recover=1" in log for log in logs) == 1
        assert mon.set_phase.await_count == 2
        mon.add.assert_awaited_once_with((core.SRC_CHANNEL, 1), 5)
    asyncio.run(run())


@pytest.mark.parametrize("parallel", [False, True])
def test_short_stream_never_publishes_and_keeps_only_eligible_stage(monkeypatch, tmp_path, parallel):
    class Client:
        async def iter_download(self, media, **kwargs):
            yield b""
            yield b"partial"
    async def run():
        dest = tmp_path / "clip.bin"
        monkeypatch.setattr(core, "PART", 10)
        download = core.parallel_download if parallel else core.simple_download
        with pytest.raises(OSError, match="不完整" if parallel else "大小不符"):
            await asyncio.wait_for(download(Client(), item_for(dest, 10), str(dest),
                SimpleNamespace(tripped=lambda: None)), 5)
        assert not dest.exists() and not list(tmp_path.glob("*.done"))
        if parallel:
            assert (tmp_path / "clip.bin.dl.meta").is_file()
        else:
            assert list(tmp_path.iterdir()) == []
    asyncio.run(run())


def test_parallel_disconnect_reopens_same_shard_and_restores_phase(monkeypatch, tmp_path):
    async def run():
        polls, attempts, logs = [], [], []
        class Client:
            def is_connected(self):
                return len(polls) >= 2
            async def iter_download(self, media, *, offset, request_size, file_size):
                attempts.append(offset)
                if len(attempts) == 1:
                    yield b"st"
                    raise TimeoutError("simulated disconnected generator")
                yield b"media"
        async def poll(seconds):
            polls.append(seconds)
        monkeypatch.setattr(core, "PART", 10)
        monkeypatch.setattr(core, "_NET_SLEEP", poll)
        monkeypatch.setattr(core, "_net_log", logs.append)
        mon = AsyncMock()
        dest = tmp_path / "clip.bin"
        await asyncio.wait_for(core.parallel_download(Client(), item_for(dest, 5), str(dest),
            SimpleNamespace(tripped=lambda: None), {"monitor": mon}), 5)
        assert dest.read_bytes() == b"media"
        assert attempts == [0,0] and len(polls) == 2
        assert len(logs) == 2 and "down=1" in logs[0] and "recover=1" in logs[1]
        assert mon.set_phase.await_count == 2
        assert not list(tmp_path.glob("*.done"))
    asyncio.run(run())


def test_parallel_control_during_backoff_does_not_start_another_transfer(monkeypatch, tmp_path):
    paused = False
    attempts = []
    class Client:
        def is_connected(self):
            return True
        async def iter_download(self, media, *, offset, **kwargs):
            attempts.append(offset)
            if paused:
                yield b"unexpected"
            raise TimeoutError("stable-link stalled")
    async def pause_during_wait(seconds):
        nonlocal paused
        assert seconds > 0
        paused = True
    async def run():
        monkeypatch.setattr(core, "PART", 10)
        monkeypatch.setattr(core, "_SHARD_SLEEP", pause_during_wait)
        dest = tmp_path / "clip.bin"
        ctl = SimpleNamespace(tripped=lambda: core.PauseFile() if paused else None)
        with pytest.raises(core.PauseFile):
            await asyncio.wait_for(core.parallel_download(Client(), item_for(dest, 5), str(dest), ctl), 5)
        assert attempts == [0] and not dest.exists() and not list(tmp_path.glob("*.done"))
    asyncio.run(run())
