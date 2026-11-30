import asyncio
from types import SimpleNamespace

import pytest

import tg_video_dl as core


class _GateSleep:
    """Let each FloodWait worker advance independently without wall-clock waits."""

    def __init__(self, *names):
        self.started = {name: asyncio.Event() for name in names}
        self.release = {name: asyncio.Event() for name in names}

    async def __call__(self, _seconds):
        name = asyncio.current_task().get_name()
        self.started[name].set()
        await self.release[name].wait()


def _monitor(planned=()):
    return core.Monitor(list(planned), 2, "FloodWait isolation", vt=False)


async def _set_downloading(mon):
    await mon.set_phase("disk_check")
    await mon.set_phase("downloading", "starting")


def test_concurrent_flood_waiters_keep_aggregate_phase_until_last_exit(
    monkeypatch,
):
    async def run():
        mon = _monitor()
        await _set_downloading(mon)
        gate = _GateSleep("worker-a", "worker-b")
        monkeypatch.setattr(core.asyncio, "sleep", gate)

        worker_a = asyncio.create_task(
            mon.enter_flood(1, "downloading"), name="worker-a")
        worker_b = asyncio.create_task(
            mon.enter_flood(1, "downloading"), name="worker-b")
        await asyncio.gather(
            gate.started["worker-a"].wait(),
            gate.started["worker-b"].wait(),
        )

        assert mon.phase == "flood_wait"
        assert "2 项" in mon.phase_detail
        assert len(mon._flood_waiters) == 2

        # A concurrent worker may advance the underlying stage, but it must
        # not hide the visible aggregate FloodWait phase.
        await mon.set_phase("downloading", "another worker active")
        assert mon.phase == "flood_wait"

        gate.release["worker-a"].set()
        await worker_a
        assert mon.phase == "flood_wait"
        assert len(mon._flood_waiters) == 1

        gate.release["worker-b"].set()
        await worker_b
        assert mon.phase == "downloading"
        assert mon.phase_detail == core.phase_text(
            "downloading", "another worker active")
        assert mon._flood_waiters == {}
        assert mon._phase_under_flood is None

    asyncio.run(run())


@pytest.mark.parametrize(
    "signal",
    [core.PauseFile, core.SkipFile, core.RemoveFile, asyncio.CancelledError],
)
def test_flood_control_probe_is_owned_by_its_waiter(monkeypatch, signal):
    async def run():
        mon = _monitor()
        await _set_downloading(mon)
        gate = _GateSleep("worker-a", "worker-b")
        monkeypatch.setattr(core.asyncio, "sleep", gate)
        probe_calls = {"a": 0, "b": 0}

        def probe_a():
            probe_calls["a"] += 1
            return signal

        def probe_b():
            probe_calls["b"] += 1
            return None

        worker_a = asyncio.create_task(
            mon.enter_flood(1, "downloading", probe=probe_a),
            name="worker-a",
        )
        worker_b = asyncio.create_task(
            mon.enter_flood(1, "downloading", probe=probe_b),
            name="worker-b",
        )
        await asyncio.gather(
            gate.started["worker-a"].wait(),
            gate.started["worker-b"].wait(),
        )

        gate.release["worker-a"].set()
        with pytest.raises(signal):
            await worker_a

        # A's pause/skip/remove/abort only releases A's token. B remains in
        # FloodWait and keeps the aggregate phase active.
        assert probe_calls == {"a": 1, "b": 0}
        assert mon.phase == "flood_wait"
        assert len(mon._flood_waiters) == 1

        gate.release["worker-b"].set()
        await worker_b
        assert probe_calls == {"a": 1, "b": 1}
        assert mon.phase == "downloading"
        assert mon._flood_waiters == {}

    asyncio.run(run())


def test_terminal_phase_is_not_reverted_when_flood_wait_unwinds(monkeypatch):
    async def run():
        mon = _monitor()
        await _set_downloading(mon)
        gate = _GateSleep("worker")
        monkeypatch.setattr(core.asyncio, "sleep", gate)

        worker = asyncio.create_task(
            mon.enter_flood(1, "downloading"), name="worker")
        await gate.started["worker"].wait()

        await mon.set_phase("aborted")
        assert mon.phase == "aborted"

        gate.release["worker"].set()
        await worker
        assert mon.phase == "aborted"
        assert mon._flood_waiters == {}
        assert mon._phase_under_flood is None

    asyncio.run(run())


@pytest.mark.parametrize(
    ("signal_name", "expected"),
    [
        ("pause", "paused"),
        ("skip", "skipped"),
        ("remove", "removed"),
        ("abort", asyncio.CancelledError),
    ],
)
def test_download_one_passes_its_own_control_probe_to_flood_wait(
    tmp_path, monkeypatch, signal_name, expected
):
    async def run():
        root = tmp_path / "downloads"
        root.mkdir()
        mon = _monitor([
            {"mid": 101, "src": "channel", "size": 8, "name": "video.mp4"},
        ])
        await _set_downloading(mon)
        ctl = core.ItemCtl(("channel", 101))
        abort = asyncio.Event()
        session = SimpleNamespace(
            task={
                "id": "task-1",
                "channel": "channel",
                "folder": str(root),
            },
            abort=abort,
        )
        state = {"monitor": mon, "session": session, "cfg": {}}
        item = {
            "size": 8,
            "name": "video.mp4",
            "src": "channel",
            "msg": SimpleNamespace(
                id=101,
                document=SimpleNamespace(id=9001),
                media=object(),
            ),
        }

        class FakeFloodWaitError(Exception):
            seconds = 1

        async def fake_simple_download(*_args, **_kwargs):
            raise FakeFloodWaitError()

        async def no_sleep(_seconds):
            return None

        monkeypatch.setattr(core, "FloodWaitError", FakeFloodWaitError)
        monkeypatch.setattr(core, "simple_download", fake_simple_download)
        monkeypatch.setattr(core.asyncio, "sleep", no_sleep)

        if signal_name == "pause":
            ctl.pause.set()
        elif signal_name == "skip":
            ctl.skip.set()
        elif signal_name == "remove":
            ctl.cancel.set()
        else:
            abort.set()

        if expected is asyncio.CancelledError:
            with pytest.raises(asyncio.CancelledError):
                await core.download_one(
                    SimpleNamespace(), item, str(root / item["name"]),
                    ctl, state)
        else:
            result = await core.download_one(
                SimpleNamespace(), item, str(root / item["name"]),
                ctl, state)
            assert result == expected

        assert mon.phase == "downloading"
        assert mon._flood_waiters == {}
        assert mon._phase_under_flood is None
        assert not hasattr(mon, "flood_probe")

    asyncio.run(run())
