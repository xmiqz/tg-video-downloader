import asyncio
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import tg_video_dl as core


def _item():
    return {
        "msg": SimpleNamespace(
            id=101,
            document=SimpleNamespace(id=9001),
            media=object(),
        ),
        "name": "video.mp4",
        "size": 8,
        "src": core.SRC_CHANNEL,
    }


def _state(root):
    return {
        "monitor": None,
        "session": SimpleNamespace(task={
            "id": "task-1", "channel": "demo", "folder": str(root),
        }),
        "cfg": {},
    }


def _ctl():
    return SimpleNamespace(tripped=lambda: None)


def _write_identity(target, item, state, *, content=None):
    identity = core._download_identity(item, state, str(target))
    digest = core._sha256_file(target) if content is None else __import__(
        "hashlib").sha256(content).hexdigest()
    assert core._write_download_metadata(str(target), identity, digest)


def test_same_size_unknown_file_is_conflict_and_never_overwritten(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"ORIGINAL"
    target.write_bytes(original)
    item = _item()

    class FakeClient:
        called = False

        async def download_media(self, *args, **kwargs):
            self.called = True

    client = FakeClient()

    async def run():
        result = await core.download_one(
            client, item, str(target), _ctl(), _state(root))
        assert result[0] == "fail"
        assert "未覆盖或删除" in result[1]

    asyncio.run(run())
    assert target.read_bytes() == original
    assert not client.called


def test_existing_file_is_skipped_only_with_matching_identity_and_hash(
    tmp_path,
):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    target.write_bytes(b"ABCDEFGH")
    item = _item()
    state = _state(root)
    _write_identity(target, item, state)

    result = asyncio.run(core.download_one(
        SimpleNamespace(), item, str(target), _ctl(), state))

    assert result == "skip-exists"
    assert target.read_bytes() == b"ABCDEFGH"


def test_same_size_file_with_metadata_for_another_media_is_conflict(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    target.write_bytes(b"ABCDEFGH")
    item = _item()
    other_item = _item()
    other_item["msg"] = SimpleNamespace(
        id=202, document=SimpleNamespace(id=9002), media=object())
    state = _state(root)
    _write_identity(target, other_item, state)

    result = asyncio.run(core.download_one(
        SimpleNamespace(), item, str(target), _ctl(), state))

    assert result[0] == "fail"
    assert "未覆盖或删除" in result[1]
    assert target.read_bytes() == b"ABCDEFGH"


def test_same_identity_but_changed_content_is_a_conflict(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    target.write_bytes(b"ABCDEFGH")
    item = _item()
    state = _state(root)
    identity = core._download_identity(item, state, str(target))
    wrong_digest = __import__("hashlib").sha256(b"XXXXXXXX").hexdigest()
    assert core._write_download_metadata(str(target), identity, wrong_digest)

    result = asyncio.run(core.download_one(
        SimpleNamespace(), item, str(target), _ctl(), state))

    assert result[0] == "fail"
    assert target.read_bytes() == b"ABCDEFGH"


def test_readonly_unknown_file_is_preserved(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"READONLY"
    target.write_bytes(original)
    target.chmod(0o444)
    try:
        result = asyncio.run(core.download_one(
            SimpleNamespace(), _item(), str(target), _ctl(), _state(root)))
        assert result[0] == "fail"
        assert target.read_bytes() == original
    finally:
        target.chmod(0o644)


def test_user_renaming_conflicting_file_allows_new_download(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    old = root / "video-old.mp4"
    old.write_bytes(b"KEEPOLD!")
    target = root / "video.mp4"
    item = _item()

    class FakeClient:
        def is_connected(self):
            return True

        async def iter_download(self, media, *, request_size, file_size):
            yield b"NEWFILE!"

    result = asyncio.run(core.download_one(
        FakeClient(), item, str(target), _ctl(), _state(root)))

    assert result == "ok"
    assert old.read_bytes() == b"KEEPOLD!"
    assert target.read_bytes() == b"NEWFILE!"
    assert (root / core.DOWNLOAD_META_DIR).is_dir()


def test_simple_download_does_not_clobber_target_created_during_transfer(
    tmp_path,
):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"KEEPKEEP"

    class FakeClient:
        def is_connected(self):
            return True

        async def iter_download(self, media, *, request_size, file_size):
            # Simulate another process creating the destination mid-transfer.
            target.write_bytes(original)
            yield b"NEWFILE!"

    with pytest.raises(core.DeterministicDownloadError, match="未覆盖原文件"):
        asyncio.run(core.simple_download(
            FakeClient(), _item(), str(target), _ctl(), _state(root)))

    assert target.read_bytes() == original
    assert not list(root.glob(".tgvd-download-*.part"))


def test_atomic_publish_refuses_existing_destination(tmp_path):
    source = tmp_path / "download.tmp"
    target = tmp_path / "video.mp4"
    source.write_bytes(b"NEWFILE!")
    target.write_bytes(b"KEEPKEEP")

    assert core._publish_no_replace(str(source), str(target)) is False
    assert source.read_bytes() == b"NEWFILE!"
    assert target.read_bytes() == b"KEEPKEEP"


def test_parallel_publish_refuses_to_replace_existing_file(tmp_path):
    source = tmp_path / "video.mp4.dl"
    target = tmp_path / "video.mp4"
    source.write_bytes(b"NEWFILE!")
    target.write_bytes(b"KEEPKEEP")

    assert core._publish_no_replace(str(source), str(target)) is False
    assert target.read_bytes() == b"KEEPKEEP"



def test_pause_preserves_target_created_after_preflight(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"USERFILE"
    item = _item()
    item["size"] = 16

    async def create_target_then_pause(client, item_arg, path, ctl, state):
        Path(path).write_bytes(original)
        raise core.PauseFile()

    monkeypatch.setattr(core, "simple_download", create_target_then_pause)

    result = asyncio.run(core.download_one(
        SimpleNamespace(), item, str(target), _ctl(), _state(root)))

    assert result == "paused"
    assert target.read_bytes() == original


def test_pause_during_flood_wait_preserves_target_created_after_preflight(
    tmp_path, monkeypatch
):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"USERFILE"
    item = _item()
    item["size"] = 16

    class FakeFloodWaitError(Exception):
        seconds = 1

    class FakeMonitor:
        async def error(self, *args, **kwargs):
            return None

        async def enter_flood(self, *args, **kwargs):
            raise core.PauseFile()

    async def create_target_then_flood(client, item_arg, path, ctl, state):
        Path(path).write_bytes(original)
        raise FakeFloodWaitError()

    monkeypatch.setattr(core, "FloodWaitError", FakeFloodWaitError)
    monkeypatch.setattr(core, "simple_download", create_target_then_flood)
    state = _state(root)
    state["monitor"] = FakeMonitor()

    result = asyncio.run(core.download_one(
        SimpleNamespace(), item, str(target), _ctl(), state))

    assert result == "paused"
    assert target.read_bytes() == original


def test_simple_download_faststarts_staging_file_before_no_replace_publish(
    tmp_path, monkeypatch
):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"USERFILE"

    class FakeClient:
        def is_connected(self):
            return True

        async def iter_download(self, media, *, request_size, file_size):
            yield b"NEWFILE!"

    def create_target_during_postprocess(path):
        assert Path(path) != target
        target.write_bytes(original)

    monkeypatch.setattr(core, "faststart_mp4", create_target_during_postprocess)

    with pytest.raises(core.DeterministicDownloadError, match="未覆盖原文件"):
        asyncio.run(core.simple_download(
            FakeClient(), _item(), str(target), _ctl(), _state(root)))

    assert target.read_bytes() == original
    assert not list(root.glob(".tgvd-download-*.part"))


def test_parallel_download_faststarts_staging_file_before_no_replace_publish(
    tmp_path, monkeypatch
):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    original = b"USERFILE"
    item = _item()
    monkeypatch.setattr(core, "PART", 4)
    monkeypatch.setattr(core, "CONCURRENT", 2)

    class ChunkIterator:
        def __init__(self, chunk):
            self.chunk = chunk
            self.sent = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self.sent:
                raise StopAsyncIteration
            self.sent = True
            return self.chunk

    class FakeClient:
        def iter_download(self, media, offset, request_size, file_size):
            return ChunkIterator(b"ABCD" if offset == 0 else b"EFGH")

    worker_thread_ids = []

    def create_target_during_postprocess(path):
        worker_thread_ids.append(threading.get_ident())
        assert Path(path) == root / "video.mp4.dl"
        target.write_bytes(original)

    monkeypatch.setattr(core, "faststart_mp4", create_target_during_postprocess)

    with pytest.raises(core.DeterministicDownloadError, match="未覆盖原文件"):
        asyncio.run(core.parallel_download(
            FakeClient(), item, str(target), _ctl(), _state(root)))

    assert target.read_bytes() == original
    assert worker_thread_ids[0] != threading.get_ident()


def test_simple_download_faststart_runs_off_loop_and_drains_before_cleanup(
    tmp_path, monkeypatch
):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    worker_thread_ids = []
    temp_paths = []

    new_temp = core._new_simple_download_temp

    def capture_temp(path):
        value = new_temp(path)
        temp_paths.append(Path(value))
        return value

    monkeypatch.setattr(core, "_new_simple_download_temp", capture_temp)

    class FakeClient:
        def is_connected(self):
            return True

        async def iter_download(self, media, *, request_size, file_size):
            yield b"NEWFILE!"

    def blocking_faststart(path):
        worker_thread_ids.append(threading.get_ident())
        started.set()
        if not release.wait(5):
            raise AssertionError("test did not release faststart worker")
        finished.set()
        return False

    monkeypatch.setattr(core, "faststart_mp4", blocking_faststart)

    async def run():
        download = asyncio.create_task(core.simple_download(
            FakeClient(), _item(), str(target), _ctl(), _state(root)))

        # Wait cooperatively so this test also proves the event loop remains
        # responsive while the synchronous rewrite is blocked in its worker.
        for _ in range(200):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()
        assert worker_thread_ids[0] != threading.get_ident()
        temp = temp_paths[0]
        assert temp.exists()

        loop_responsive = asyncio.Event()
        asyncio.get_running_loop().call_soon(loop_responsive.set)
        await asyncio.wait_for(loop_responsive.wait(), timeout=1)

        # Cancellation must wait for the non-cancellable thread before the
        # simple-download finally block removes its staging file.
        download.cancel()
        await asyncio.sleep(0)
        assert not download.done()
        assert temp.exists()

        release.set()
        with pytest.raises(asyncio.CancelledError):
            await download

        assert finished.is_set()
        assert not temp.exists()
        assert not target.exists()

    asyncio.run(run())


def test_simple_download_partial_transfer_crash_never_publishes_target(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"

    class SimulatedCrash(BaseException):
        pass

    class FakeClient:
        def is_connected(self):
            return True

        async def iter_download(self, media, *, request_size, file_size):
            yield b"PART"
            assert not target.exists()
            raise SimulatedCrash("injected interruption before publish")

    with pytest.raises(SimulatedCrash):
        asyncio.run(core.simple_download(
            FakeClient(), _item(), str(target), _ctl(), _state(root)))

    assert not target.exists()
    assert not list(root.glob(".tgvd-download-*.part"))


def test_simple_download_cancel_drains_child_before_temp_cleanup(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()
    temp_paths = []

    new_temp = core._new_simple_download_temp

    def capture_temp(path):
        value = new_temp(path)
        temp_paths.append(Path(value))
        return value

    monkeypatch.setattr(core, "_new_simple_download_temp", capture_temp)

    class FakeClient:
        def is_connected(self):
            return True

        async def iter_download(self, media, *, request_size, file_size):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleanup_started.set()
                await release_cleanup.wait()
                cleanup_finished.set()
            yield b"PART"

    async def run():
        download = asyncio.create_task(core.simple_download(
            FakeClient(), _item(), str(target), _ctl(), _state(root)))
        await asyncio.wait_for(started.wait(), timeout=1)

        temp = temp_paths[0]
        assert temp.exists()
        assert not target.exists()

        download.cancel()
        await asyncio.wait_for(cleanup_started.wait(), timeout=1)

        # The parent must remain alive until the child has completed its
        # asynchronous cancellation cleanup; only then may finally unlink temp.
        assert not download.done()
        assert temp.exists()
        assert not target.exists()

        release_cleanup.set()
        with pytest.raises(asyncio.CancelledError):
            await download

        assert cleanup_finished.is_set()
        assert not temp.exists()
        assert not target.exists()
        assert not list(root.glob(".tgvd-download-*.part"))

    asyncio.run(run())
