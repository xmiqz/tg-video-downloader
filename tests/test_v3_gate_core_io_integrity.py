"""Offline gates for retaining task bytes when filesystem work fails."""
import asyncio
import errno
import hashlib
import pathlib
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from telethon.errors import FileReferenceExpiredError, FloodWaitError

import tvd_integrity as integrity
import tvd_resume as resume
from tvd_download_errors import DeterministicDownloadError
from tvd_io import run_blocking, write_all
from tvd_retry import classify_download_error, describe_exception, shard_stall_delay


def test_no_overwrite_fallback_only_for_windows(monkeypatch, tmp_path):
    src, dest = tmp_path / "transfer.part", tmp_path / "finished.mp4"
    src.write_bytes(b"incomplete until published")
    err = OSError(errno.ENOSYS, "hard link unavailable")
    link = Mock(side_effect=err)
    rename = Mock()
    platform = SimpleNamespace(name="posix", link=link, rename=rename)
    monkeypatch.setattr(integrity, "os", platform)
    with pytest.raises(OSError) as failure:
        integrity._publish_no_replace(src, dest)
    assert failure.value is err and src.is_file() and not dest.exists()
    rename.assert_not_called()
    platform.name = "nt"
    dest.write_bytes(b"existing user download")
    rename.side_effect = FileExistsError(errno.EEXIST, "racing file")
    assert not integrity._publish_no_replace(src, dest)
    assert dest.read_bytes() == b"existing user download" and src.is_file()
    rename.assert_called_once_with(src, dest)


def test_successful_link_is_not_undone_by_failed_temp_cleanup(monkeypatch, tmp_path):
    src, dest = tmp_path / "written.part", tmp_path / "video.mp4"
    src.write_bytes(b"safe complete file")
    # Hard-link semantics without depending on privileges of the test filesystem.
    def publish(from_path, to_path):
        to_path.write_bytes(from_path.read_bytes())
    platform = SimpleNamespace(name="posix", link=publish,
                               unlink=Mock(side_effect=PermissionError()))
    monkeypatch.setattr(integrity, "os", platform)
    assert integrity._publish_no_replace(src, dest)
    assert src.read_bytes() == dest.read_bytes() == b"safe complete file"


def test_unique_download_temp_never_reuses_full_reservation_pool(monkeypatch, tmp_path):
    nonce = SimpleNamespace(hex="a" * 32)
    monkeypatch.setattr(integrity.uuid, "uuid4", lambda: nonce)
    dest = tmp_path / "video.mp4"
    reserved = pathlib.Path(integrity._new_simple_download_temp(dest))
    reserved.write_bytes(b"other operation")
    with pytest.raises(OSError, match="临时文件"):
        integrity._new_simple_download_temp(dest)
    assert reserved.read_bytes() == b"other operation"
    assert integrity._validate_download_target(dest, None) == str(dest.resolve())


def _record_helpers():
    return dict(metadata_paths=integrity._download_meta_paths, read_metadata=integrity._read_download_metadata)


@pytest.mark.parametrize("outcome", ["dir_reparse", "file_reparse", "unreadable", "missing_media"])
def test_existing_bytes_are_never_trusted_on_bad_metadata(outcome, tmp_path, monkeypatch):
    target = tmp_path / "video.mp4"
    path_dir, marker = integrity._download_meta_paths(target)
    path_dir.mkdir()
    marker.write_text("not-json", encoding="utf-8")
    if outcome != "missing_media":
        target.write_bytes(b"payload")
    identity = {"size": 7}
    read = integrity._read_download_metadata
    if outcome == "missing_media":
        read = lambda _path: {"identity": identity, "sha256": hashlib.sha256(b"payload").hexdigest()}
    blocked = {"dir_reparse": path_dir, "file_reparse": marker}.get(outcome)
    monkeypatch.setattr(integrity.taskport, "is_reparse_point", lambda path: pathlib.Path(path) == blocked)
    if outcome == "file_reparse":
        assert integrity._read_download_metadata(marker) is None
    assert asyncio.run(integrity.existing_download_matches(
        target, {}, {}, identity_for=lambda *args: identity, hash_file=integrity._sha256_file,
        metadata_paths=integrity._download_meta_paths, read_metadata=read)) is False


def test_metadata_race_only_accepts_identical_completed_record(tmp_path):
    target = tmp_path / "video.mp4"
    digest = hashlib.sha256(b"seven!!").hexdigest()
    identity = {"name": "video.mp4", "size": 7}
    seen = []
    def raced(tmp, dest):
        seen.append(tmp)
        dest.write_bytes(tmp.read_bytes())
        return False
    kwargs = dict(publish=raced, version=integrity.DOWNLOAD_META_VERSION, **_record_helpers())
    assert integrity.write_download_metadata(target, identity, digest, **kwargs)
    assert integrity.write_download_metadata(target, identity, digest, **kwargs)
    assert not integrity.write_download_metadata(target, {"size": 8}, digest, **kwargs)
    assert len(seen) == 1 and not seen[0].exists()


@pytest.mark.parametrize("where", ["parent", "parent_after_create", "record"])
def test_metadata_refuses_substituted_paths(where, tmp_path, monkeypatch):
    target = tmp_path / "video.mp4"
    folder, entry = integrity._download_meta_paths(target)
    def unsafe(path):
        if where == "parent":
            return path == folder
        if where == "parent_after_create":
            return path == folder and folder.exists()
        return path == entry
    monkeypatch.setattr(integrity.taskport, "is_reparse_point", unsafe)
    publish = Mock()
    with pytest.raises(OSError):
        integrity.write_download_metadata(target, {}, "f" * 64, publish=publish,
                                          version=1, **_record_helpers())
    assert not entry.exists()
    publish.assert_not_called()


@pytest.mark.parametrize("marker", ["data", "meta", "old_part"])
def test_resume_rejects_substituted_generations(marker, tmp_path, monkeypatch):
    target = str(tmp_path / "video.dl")
    data = pathlib.Path(target)
    data.write_bytes(b"old!")
    bad = {"data": target, "meta": target + ".meta", "old_part": target + ".part0.done"}[marker]
    if marker != "data":
        pathlib.Path(bad).write_bytes(b"untouched")
    monkeypatch.setattr(resume.taskport, "is_reparse_point", lambda p: str(p) == bad)
    with pytest.raises(DeterministicDownloadError):
        resume.prepare_resume_state(target, [(0, 4)], {"name": "video"}, 4, part_size=4)
    assert pathlib.Path(bad).read_bytes() == (b"old!" if marker == "data" else b"untouched")


@pytest.mark.parametrize("wrote", [None, 0])
def test_disk_write_no_progress_is_not_a_successful_commit(wrote):
    out = Mock()
    out.write.return_value = wrote
    with pytest.raises(OSError, match="no progress"):
        write_all(out, b"data")
    assert bytes(out.write.call_args.args[0]) == b"data"


@pytest.mark.parametrize("disposition", ["commit", "predicate_raises", "worker_raises"])
def test_cancellation_drains_worker_and_does_not_discard_committed_bytes(disposition):
    async def exercise():
        started, release = threading.Event(), threading.Event()
        def worker():
            started.set()
            if not release.wait(3):
                raise AssertionError("no release signal")
            if disposition == "worker_raises":
                raise OSError("device removed")
            return b"finished"
        cleanup = Mock()
        def keep(result):
            if disposition == "predicate_raises":
                raise ValueError("could not confirm commit")
            return result == b"finished"
        task = asyncio.create_task(run_blocking(worker, cancel_cleanup=cleanup, return_on_cancel_if=keep))
        assert await asyncio.to_thread(started.wait, 3)
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        if disposition == "commit":
            assert await asyncio.wait_for(task, 3) == b"finished"
            cleanup.assert_not_called()
        else:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 3)
            if disposition == "predicate_raises":
                cleanup.assert_called_once_with(b"finished")
            else:
                cleanup.assert_not_called()
    asyncio.run(exercise())


@pytest.mark.parametrize("retry_after, want", [(None, 21), (8, 8)])
def test_flood_wait_preserves_server_wait_unless_override(retry_after, want):
    exc = FloodWaitError(request=None, capture=21)
    info = describe_exception(exc, retry_after=retry_after,
                              unstable_names=(), deterministic_names=())
    assert (info["code"], info["action"], info["retry_after"]) == ("flood_wait", "wait", want)
    assert describe_exception(OSError(), scope="search", unstable_names=(),
                              deterministic_names=())["code"] == "scan_failed"


def test_typed_and_legacy_download_error_families():
    class ReferenceSubclass(FileReferenceExpiredError):
        pass
    class LegacyTerminalError(Exception):
        pass
    opts = dict(control_types=(), control_names=(), deterministic_names=("LegacyTerminalError",))
    assert classify_download_error(FloodWaitError(request=None, capture=1), **opts) == "flood"
    assert classify_download_error(ReferenceSubclass(request=None), **opts) == "reference"
    assert classify_download_error(LegacyTerminalError(), **opts) == "deterministic"
    assert shard_stall_delay("unavailable", jitter=0, backoff=(1, 3, 6)) == 1
