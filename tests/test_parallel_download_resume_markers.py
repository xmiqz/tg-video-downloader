import asyncio
import builtins
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import tg_video_dl as core


def _configure(monkeypatch):
    monkeypatch.setattr(core, "PART", 4)
    monkeypatch.setattr(core, "CONCURRENT", 2)
    monkeypatch.setattr(core, "STALL_SECS", 60)
    monkeypatch.setattr(core, "_SHARD_WAIT_FOR", asyncio.wait_for)


def _item(msg_id=101, name="video.mp4"):
    return {
        "msg": SimpleNamespace(
            id=msg_id,
            media=SimpleNamespace(document=SimpleNamespace(id=9001)),
        ),
        "name": name,
        "size": 8,
        "src": core.SRC_CHANNEL,
    }


def _task(task_id="task-1"):
    return {"id": task_id, "channel": "demo"}


def _state(task=None):
    return {
        "monitor": None,
        "session": SimpleNamespace(task=task or _task()),
    }


def _write_resume_fixture(target, item=None, task=None, *, generation="a" * 32):
    item = item or _item()
    task = task or _task()
    work = Path(str(target) + ".dl")
    work.write_bytes(b"ABCDxxxx")
    identity = core._resume_identity(
        task, item["msg"].id, item["src"], str(target))
    manifest = core._resume_manifest_payload(
        identity, 8, 4, 2, generation)
    meta = Path(str(work) + ".meta")
    meta.write_text(json.dumps(manifest), encoding="utf-8")
    marker0 = Path(str(work) + ".part0.done")
    marker0.write_text(
        json.dumps(core._resume_marker_payload(manifest, 0, 0, 4)),
        encoding="utf-8",
    )
    return work, meta, marker0, manifest


class _BytesIterator:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.pos >= len(self.data):
            raise StopAsyncIteration
        chunk = self.data[self.pos:self.pos + 2]
        self.pos += len(chunk)
        return chunk


class _BytesClient:
    def __init__(self, data=b"ABCDEFGH"):
        self.data = data
        self.calls = []

    def iter_download(self, media, offset, request_size, file_size):
        self.calls.append(offset)
        length = min(core.PART, file_size - offset)
        return _BytesIterator(self.data[offset:offset + length])


def _download(client, item, target, state=None):
    async def run():
        await core.parallel_download(
            client, item, str(target),
            SimpleNamespace(tripped=lambda: None),
            state=state or _state(),
        )
    asyncio.run(run())


@pytest.mark.parametrize("old_work", ["missing", "wrong-size", "legacy-marker"])
def test_recreated_or_legacy_work_invalidates_old_markers(
    monkeypatch, tmp_path, old_work
):
    _configure(monkeypatch)
    target = tmp_path / "video.mp4"
    item = _item()
    task = _task()
    work, meta, marker, _ = _write_resume_fixture(target, item, task)

    if old_work == "missing":
        work.unlink()
    elif old_work == "wrong-size":
        work.write_bytes(b"short")
    else:
        meta.unlink()
        marker.write_bytes(b"")

    client = _BytesClient()
    _download(client, item, target, _state(task))

    assert sorted(client.calls) == [0, 4]
    assert target.read_bytes() == b"ABCDEFGH"
    assert not work.exists()
    assert not meta.exists()
    assert not marker.exists()


def test_restart_resumes_only_shards_with_durable_matching_markers(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    target = tmp_path / "video.mp4"
    item = _item()
    task = _task()
    work, meta, marker0, _ = _write_resume_fixture(target, item, task)

    client = _BytesClient()
    _download(client, item, target, _state(task))

    assert client.calls == [4]
    assert target.read_bytes() == b"ABCDEFGH"
    assert not work.exists()
    assert not meta.exists()
    assert not marker0.exists()


def test_foreign_task_manifest_cannot_resume_another_task(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    target = tmp_path / "video.mp4"
    item = _item()
    _write_resume_fixture(target, item, _task("different-task"))

    client = _BytesClient()
    _download(client, item, target, _state(_task("task-1")))

    assert sorted(client.calls) == [0, 4]
    assert target.read_bytes() == b"ABCDEFGH"


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("generation", "f" * 32),
        ("identity", {"task_id": "foreign"}),
        ("size", 9),
        ("part_size", 8),
        ("part_count", 3),
        ("part_index", 1),
        ("offset", 4),
        ("length", 3),
    ],
)
def test_marker_must_match_generation_identity_and_exact_range(
    monkeypatch, tmp_path, field, bad_value
):
    _configure(monkeypatch)
    target = tmp_path / "video.mp4"
    item = _item()
    task = _task()
    work, meta, marker0, manifest = _write_resume_fixture(
        target, item, task)
    marker = core._resume_marker_payload(manifest, 0, 0, 4)
    marker[field] = bad_value
    marker0.write_text(json.dumps(marker), encoding="utf-8")

    client = _BytesClient()
    _download(client, item, target, _state(task))

    assert sorted(client.calls) == [0, 4]
    assert target.read_bytes() == b"ABCDEFGH"
    assert not work.exists()
    assert not meta.exists()



@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("version", 2),
        ("generation", "not-a-generation"),
        ("identity", {"task_id": "foreign"}),
        ("size", 9),
        ("part_size", 8),
        ("part_count", 3),
    ],
)
def test_manifest_must_match_task_media_size_and_shard_layout(
    monkeypatch, tmp_path, field, bad_value
):
    _configure(monkeypatch)
    target = tmp_path / "video.mp4"
    item = _item()
    task = _task()
    work, meta, marker0, manifest = _write_resume_fixture(
        target, item, task)
    manifest[field] = bad_value
    meta.write_text(json.dumps(manifest), encoding="utf-8")

    client = _BytesClient()
    _download(client, item, target, _state(task))

    assert sorted(client.calls) == [0, 4]
    assert target.read_bytes() == b"ABCDEFGH"
    assert not work.exists()
    assert not marker0.exists()


def test_shard_data_is_fsynced_before_its_completion_marker(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    monkeypatch.setattr(core, "PART", 8)
    target = tmp_path / "video.mp4"
    work = str(target) + ".dl"
    marker0 = work + ".part0.done"
    real_open = builtins.open
    real_fsync = os.fsync
    work_handles = []
    marker_handles = []
    work_fsynced = False
    marker_fsynced = False

    def open_spy(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        path = os.fspath(file)
        if path == work and mode == "r+b":
            work_handles.append(handle)
        if path == marker0 and mode == "w":
            assert work_fsynced, "marker opened before shard data fsync"
            marker_handles.append(handle)
        return handle

    def fsync_spy(fd):
        nonlocal work_fsynced, marker_fsynced
        if any(not h.closed and h.fileno() == fd for h in work_handles):
            work_fsynced = True
        if any(not h.closed and h.fileno() == fd for h in marker_handles):
            marker_fsynced = True
        return real_fsync(fd)

    monkeypatch.setattr(builtins, "open", open_spy)
    monkeypatch.setattr(core.os, "fsync", fsync_spy)

    client = _BytesClient()
    _download(client, _item(), target)

    assert work_fsynced
    assert marker_fsynced
    assert marker_handles
    assert target.read_bytes() == b"ABCDEFGH"


def test_reconcile_purges_markers_when_temp_file_is_missing(tmp_path):
    folder = tmp_path
    item = {
        "msg": 101, "src": core.SRC_CHANNEL, "name": "video.mp4",
        "size": 8, "status": "pending",
    }
    task = {**_task(), "folder": str(folder), "items": [item]}
    work = folder / "video.mp4.dl"
    meta = Path(str(work) + ".meta")
    marker = Path(str(work) + ".part0.done")
    meta.write_text("{}", encoding="utf-8")
    marker.write_bytes(b"")

    purged, trimmed, kept, removed = core._reconcile_artifacts(
        folder, item, finished_ok=False, task=task)

    assert (purged, trimmed, kept) == (1, 0, 0)
    assert removed == 1
    assert not marker.exists()
    assert not meta.exists()


def test_reconcile_keeps_only_markers_matching_the_manifest(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(core, "PART", 4)
    folder = tmp_path
    item = {
        "msg": 101, "src": core.SRC_CHANNEL, "name": "video.mp4",
        "size": 8, "status": "pending",
    }
    task = {**_task(), "folder": str(folder), "items": [item]}
    work, meta, marker0, manifest = _write_resume_fixture(
        folder / "video.mp4", _item(), task)
    marker1 = Path(str(work) + ".part1.done")
    bad = core._resume_marker_payload(manifest, 1, 4, 4)
    bad["offset"] = 0
    marker1.write_text(json.dumps(bad), encoding="utf-8")

    purged, trimmed, kept, removed = core._reconcile_artifacts(
        folder, item, finished_ok=False, task=task)

    assert (purged, trimmed, kept, removed) == (0, 1, 1, 0)
    assert marker0.exists()
    assert not marker1.exists()
    assert meta.exists()


def test_reconcile_removes_manifest_with_finished_artifacts(tmp_path):
    folder = tmp_path
    item = {
        "msg": 101, "src": core.SRC_CHANNEL, "name": "video.mp4",
        "size": 8, "status": "done",
    }
    task = {**_task(), "folder": str(folder), "items": [item]}
    work, meta, marker0, _ = _write_resume_fixture(
        folder / "video.mp4", _item(), task)
    target = folder / "video.mp4"
    target.write_bytes(b"ABCDEFGH")

    purged, trimmed, kept, removed = core._reconcile_artifacts(
        folder, item, finished_ok=True, task=task)

    assert (purged, trimmed, kept, removed) == (1, 0, 0, 2)
    assert not work.exists()
    assert not meta.exists()
    assert not marker0.exists()


def test_plan_move_files_carries_manifest_and_detects_same_size_conflict(
    tmp_path
):
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    task = {
        "folder": str(old),
        "items": [{
            "msg": 101, "src": core.SRC_CHANNEL,
            "name": "video.mp4", "size": 8, "status": "pending",
        }],
    }
    work = old / "video.mp4.dl"
    work.write_bytes(b"12345678")
    meta = Path(str(work) + ".meta")
    meta.write_bytes(b'{"generation":"a"}')
    marker = Path(str(work) + ".part0.done")
    marker.write_bytes(b'{"generation":"a","part":0}')

    plan, _ = core.plan_move_files(task, new)
    names = {entry["name"] for entry in plan}
    assert "video.mp4.dl.meta" in names
    assert "video.mp4.dl.part0.done" in names

    # Same-size JSON sidecars from different generations are not equivalent.
    (new / "video.mp4.dl.meta").write_bytes(b'{"generation":"b"}')
    plan, _ = core.plan_move_files(task, new)
    meta_plan = next(x for x in plan if x["name"] == "video.mp4.dl.meta")
    assert meta_plan["action"] == "conflict"


def test_reconcile_finds_resume_markers_for_literal_bracket_filename(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(core, "PART", 4)
    item = {
        "msg": 101, "src": core.SRC_CHANNEL, "name": "video[1].mp4",
        "size": 8, "status": "pending",
    }
    task = {**_task(), "folder": str(tmp_path), "items": [item]}
    work, meta, marker0, _ = _write_resume_fixture(
        tmp_path / "video[1].mp4", _item(), task)

    purged, trimmed, kept, removed = core._reconcile_artifacts(
        tmp_path, item, finished_ok=False, task=task)

    assert (purged, trimmed, kept, removed) == (0, 0, 1, 0)
    assert marker0.exists()
    assert meta.exists()
    assert work.exists()


def test_recreated_bracket_filename_invalidates_old_markers(
    monkeypatch, tmp_path
):
    _configure(monkeypatch)
    target = tmp_path / "video[1].mp4"
    item = _item(name="video[1].mp4")
    task = _task()
    work, meta, marker0, _ = _write_resume_fixture(target, item, task)
    work.write_bytes(b"short")

    client = _BytesClient()
    _download(client, item, target, _state(task))

    assert sorted(client.calls) == [0, 4]
    assert target.read_bytes() == b"ABCDEFGH"
    assert not work.exists()
    assert not meta.exists()
    assert not marker0.exists()
