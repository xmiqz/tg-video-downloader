import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

import tg_video_dl as core


CHUNK = 512 * 1024


class Client:
    def __init__(self, data):
        self.data = data
        self.offsets = []

    async def iter_download(self, media, *, offset=0, request_size, file_size):
        self.offsets.append(offset)
        for pos in range(offset, file_size, request_size):
            yield self.data[pos:pos + request_size]


@pytest.mark.parametrize("resume_case", ["unchanged", "damaged", "new_media"])
@pytest.mark.parametrize("reconcile_first", [False, True], ids=["same-session", "restart"])
def test_known_small_download_resumes_only_verified_chunks(
    monkeypatch, tmp_path, resume_case, reconcile_first
):
    target = tmp_path / "video.mp4"
    work = Path(str(target) + ".dl")
    marker = Path(str(work) + ".part0.done")
    data = b"A" * CHUNK + b"B" * 200
    doc = SimpleNamespace(id=775, size=len(data))
    msg = SimpleNamespace(id=8, media=SimpleNamespace(document=doc))
    item = {"msg": msg, "size": len(data), "name": target.name}
    state = {"session": SimpleNamespace(task={"id": "test-task", "channel": "sample"}, abort=None),
             "monitor": None}
    async def no_faststart(_):
        pass
    monkeypatch.setattr(core, "_faststart_mp4_async", no_faststart)
    first = Client(data)
    paused = SimpleNamespace(tripped=lambda: core.PauseFile() if marker.exists() else None)
    with pytest.raises(core.PauseFile):
        asyncio.run(core.simple_download(first, item, str(target), paused, state))
    assert first.offsets == [0]
    assert marker.is_file() and not target.exists()

    if resume_case == "damaged":
        with work.open("r+b") as out:
            out.write(b"X")
    if reconcile_first:
        counts = core._reconcile_artifacts(
            tmp_path, {"name": target.name, "size": len(data), "msg": msg.id},
            finished_ok=False, task=state["session"].task,
        )
        assert marker.is_file() is (resume_case != "damaged")
        assert counts[2] == int(resume_case != "damaged")
    if resume_case == "new_media":
        doc.id += 1
        data = b"C" * CHUNK + b"D" * 200
    second = Client(data)
    go = SimpleNamespace(tripped=lambda: None)
    asyncio.run(core.simple_download(second, item, str(target), go, state))
    assert second.offsets == ([CHUNK] if resume_case == "unchanged" else [0, CHUNK])
    assert target.read_bytes() == data
    assert list(tmp_path.glob("*.dl*")) == []



def test_pause_interrupts_pending_read_without_losing_verified_chunk(monkeypatch, tmp_path):
    target = tmp_path / "video.mp4"
    marker = Path(str(target) + ".dl.part0.done")
    data = b"A" * CHUNK + b"B" * 200
    msg = SimpleNamespace(id=8, media=SimpleNamespace(
        document=SimpleNamespace(id=775, size=len(data))))
    item = {"msg": msg, "size": len(data), "name": target.name}
    state = {"session": SimpleNamespace(
        task={"id": "wait-task", "channel": "sample"}, abort=None), "monitor": None}

    async def no_faststart(_):
        pass

    monkeypatch.setattr(core, "STALL_SECS", 60)
    monkeypatch.setattr(core, "_faststart_mp4_async", no_faststart)

    async def run():
        blocked = asyncio.Event()
        drained = asyncio.Event()

        class StalledClient(Client):
            async def iter_download(self, media, *, offset=0, request_size, file_size):
                if offset == 0:
                    yield data[:CHUNK]
                    return
                blocked.set()
                try:
                    await asyncio.Future()
                finally:
                    await asyncio.sleep(0)
                    drained.set()

        ctl = core.ItemCtl("8")
        attempt = asyncio.create_task(core.simple_download(
            StalledClient(data), item, str(target), ctl, state))
        try:
            await asyncio.wait_for(blocked.wait(), timeout=5)
            assert marker.exists()
            ctl.pause.set()
            with pytest.raises(core.PauseFile):
                await asyncio.wait_for(asyncio.shield(attempt), timeout=1)
            assert drained.is_set()
            assert marker.exists() and not target.exists()
        finally:
            if not attempt.done():
                attempt.cancel()
                await asyncio.gather(attempt, return_exceptions=True)

        second = Client(data)
        await core.simple_download(
            second, item, str(target), core.ItemCtl("8"), state)
        assert second.offsets == [CHUNK]
        assert target.read_bytes() == data
        assert list(tmp_path.glob("*.dl*")) == []

    asyncio.run(run())
