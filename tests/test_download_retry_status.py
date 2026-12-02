"""Keep per-file backoff scoped to the file that is waiting."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

import tg_video_dl as core


@pytest.mark.parametrize("failed_refresh", [False, True])
def test_file_retry_does_not_leave_a_task_wide_countdown(
    monkeypatch, tmp_path, failed_refresh
):
    class ExpiredReference(Exception):
        pass

    async def run():
        target = tmp_path / "clip.mp4"
        mon = core.Monitor([
            {"mid": 1, "src": core.SRC_CHANNEL, "size": 5, "name": target.name},
            {"mid": 2, "src": core.SRC_CHANNEL, "size": 5, "name": "other.mp4"},
        ], 2, "synthetic retry", vt=False)
        await mon.set_phase("disk_check")
        await mon.set_phase("downloading", "其他条目仍在传输")
        state = {"monitor": mon, "session": SimpleNamespace(task={
            "id": "sample", "folder": str(tmp_path), "params": {"retries": 2},
        })}
        item = {"msg": SimpleNamespace(id=1), "name": target.name, "size": 5}
        attempts = 0
        waits = []

        async def transfer(_client, _item, path, _ctl, _state):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                if failed_refresh:
                    raise ExpiredReference()
                raise core.ShardResetExhausted(1, 0)
            assert mon.snapshot_json()["items"][0]["error"] == ""
            Path(path).write_bytes(b"media")

        async def refresh(_client, _session, _item):
            raise TimeoutError("synthetic refresh timeout")

        async def wait(seconds):
            waits.append(seconds)
            state = mon.snapshot_json()
            assert "秒后自动重试" not in state["phase_detail"]
            if not failed_refresh:
                assert "其他条目仍在传输" in state["phase_detail"]
            first, other = state["items"]
            assert first["error_code"] == (
                "network_timeout" if failed_refresh else "network_stalled")
            assert "约 3 秒后自动重试" in first["error"]
            assert other["error"] == ""

        monkeypatch.setattr(core, "FileReferenceExpiredError", ExpiredReference)
        monkeypatch.setattr(core, "simple_download", transfer)
        monkeypatch.setattr(core, "refresh_record", refresh)
        monkeypatch.setattr(core, "_RETRY_SLEEP", wait)
        assert await core.download_one(object(), item, str(target), None, state) == "ok"
        assert attempts == 2 and waits == [3]
        assert target.read_bytes() == b"media"
        assert "秒后自动重试" not in mon.snapshot_json()["phase_detail"]

    asyncio.run(run())
