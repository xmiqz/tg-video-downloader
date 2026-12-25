"""Release-edge coverage for storage, recovery, and transfer branches."""
import asyncio
import errno
import json
import os
from collections import deque
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

import tvd_files as files
import tvd_persistence as persistence
import tvd_reconcile as reconcile
import tvd_resume as resume
import tvd_scheduler as scheduler
import tvd_storage as storage
import tvd_transfer as transfer
from tvd_download_errors import DeterministicDownloadError


PART_SIZE = 4


def _artifact_reader(
    *,
    resume_identity=partial(resume._resume_identity, default_source="channel"),
    read_resume_json=resume._read_resume_json,
    manifest_matches=resume._resume_manifest_matches,
    marker_payload=resume._resume_marker_payload,
):
    return partial(
        reconcile.reconcile_artifacts,
        part_size=PART_SIZE,
        default_source="channel",
        resume_identity=resume_identity,
        read_resume_json=read_resume_json,
        manifest_matches=manifest_matches,
        marker_payload=marker_payload,
    )


def _valid_resume_files(folder, *, size=8, name="video.mp4"):
    item = {
        "msg": 41,
        "src": "channel",
        "name": name,
        "size": size,
        "status": "pending",
    }
    task = {"id": "task", "channel": "offline", "folder": str(folder), "items": [item]}
    work = folder / f"{name}.dl"
    meta = Path(f"{work}.meta")
    marker = Path(f"{work}.part0.done")
    identity = resume._resume_identity(task, item["msg"], item["src"], name, default_source="channel")
    manifest = resume._resume_manifest_payload(
        identity, size, PART_SIZE, -(-size // PART_SIZE), "a" * 32,
    )
    work.write_bytes(b"ABCD" + b"x" * (size - 4))
    meta.write_text(json.dumps(manifest), encoding="utf-8")
    marker.write_text(
        json.dumps(resume._resume_marker_payload(manifest, 0, 0, 4)),
        encoding="utf-8",
    )
    return task, item, work, meta, marker, manifest


def _hooks(tmp_path, *, control=lambda _ctl, _state: None, connected=True, net_sleep=None):
    policy = transfer.TransferPolicy(4, 2, 0.05, 0, 0.01, 10, "channel")

    async def faststart(_path):
        return False

    hooks = transfer.TransferHooks(
        validate_target=lambda target, _item, _state: str(target),
        resume_identity=lambda task, msg_id, src, target: resume._resume_identity(
            task, msg_id, src, target, default_source=policy.default_source,
        ),
        prepare_resume=lambda work, ranges, identity, size: resume.prepare_resume_state(
            work, ranges, identity, size, part_size=policy.part_size,
        ),
        remove_resume_file=resume._remove_resume_file,
        marker_payload=resume._resume_marker_payload,
        read_resume_json=resume._read_resume_json,
        write_resume_json=resume._write_resume_json,
        control=control,
        net_sleep=net_sleep or asyncio.sleep,
        is_connected=lambda _client: connected,
        net_log=lambda _line: None,
        shard_wait_for=asyncio.wait_for,
        shard_log=lambda _line: None,
        stall_delay=lambda _reset: 0,
        shard_sleep=asyncio.sleep,
        faststart=faststart,
        publish=lambda source, target: not Path(target).exists() and (
            Path(source).replace(target) or True
        ),
        new_temp=lambda target: str(Path(target).with_name(
            f".{Path(target).name}.{os.getpid()}.part",
        )),
    )
    return policy, hooks


def _item():
    return {
        "msg": SimpleNamespace(id=41, media=object()),
        "name": "video.mp4",
        "size": 8,
        "src": "channel",
    }


def _state(task):
    return {"monitor": None, "session": SimpleNamespace(task=task)}


class _Chunks:
    def __init__(self, chunks):
        self._chunks = iter(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._chunks)
        except StopIteration:
            raise StopAsyncIteration


class _Client:
    def __init__(self, chunks):
        self.chunks = chunks
        self.offsets = []

    def iter_download(self, _media, *, offset=0, **_kwargs):
        self.offsets.append(offset)
        return _Chunks(self.chunks)


def test_part_digest_rejects_reparse_before_reading(monkeypatch, tmp_path):
    work = tmp_path / "work.dl"
    work.write_bytes(b"abcd")
    monkeypatch.setattr(transfer.taskport, "is_reparse_point", lambda _path: True)
    with pytest.raises(DeterministicDownloadError):
        transfer._part_digest(str(work), 0, 4)


def test_part_digest_rejects_short_durable_block(tmp_path):
    work = tmp_path / "work.dl"
    work.write_bytes(b"abc")
    with pytest.raises(OSError, match="Incomplete"):
        transfer._part_digest(str(work), 0, 4)


def test_completed_parts_rejects_linked_marker_before_reading(tmp_path, monkeypatch):
    marker = tmp_path / "video.mp4.dl.part0.done"
    marker.write_text("{}", encoding="utf-8")
    hooks = SimpleNamespace(remove_resume_file=lambda _path: pytest.fail("must not clean through link"))
    monkeypatch.setattr(
        transfer.taskport, "is_reparse_point", lambda path: Path(path) == marker,
    )
    with pytest.raises(DeterministicDownloadError):
        transfer._load_completed_parts(
            str(tmp_path / "video.mp4.dl"), [(0, 4)], {"generation": "a"}, hooks,
        )


@pytest.mark.parametrize("token", ["x", "01", "2"])
def test_completed_parts_removes_noncanonical_or_out_of_range_tokens(tmp_path, token):
    work = str(tmp_path / "video.mp4.dl")
    marker = Path(f"{work}.part{token}.done")
    marker.write_text("{}", encoding="utf-8")
    removed = []
    hooks = SimpleNamespace(remove_resume_file=lambda path: removed.append(Path(path)))
    assert transfer._load_completed_parts(work, [(0, 4), (4, 4)], {}, hooks) == set()
    assert removed == [marker]


def test_completed_parts_verifies_durable_digest_and_cleans_mismatch(tmp_path):
    work = Path(tmp_path / "video.mp4.dl")
    work.write_bytes(b"abcdefgh")
    manifest = {"generation": "a"}
    expected = resume._resume_marker_payload(
        {**manifest, "identity": {}, "size": 8, "part_size": 4, "part_count": 2},
        0, 0, 4,
    )
    good = Path(f"{work}.part0.done")
    bad = Path(f"{work}.part1.done")
    expected["sha256"] = transfer._part_digest(str(work), 0, 4)
    good.write_text(json.dumps(expected), encoding="utf-8")
    wrong = {**expected, "part_index": 1, "offset": 4, "sha256": "f" * 64}
    bad.write_text(json.dumps(wrong), encoding="utf-8")
    removed = []
    hooks = SimpleNamespace(
        marker_payload=lambda _manifest, idx, off, length: {
            **expected, "part_index": idx, "offset": off, "length": length,
        },
        read_resume_json=resume._read_resume_json,
        remove_resume_file=lambda path: removed.append(Path(path)),
    )
    assert transfer._load_completed_parts(
        str(work), [(0, 4), (4, 4)], manifest, hooks, verify_parts=True,
    ) == {0}
    assert removed == [bad]


def test_await_shard_read_observes_control_while_stalled():
    class Blocking:
        async def __anext__(self):
            await asyncio.Future()

    async def run():
        with pytest.raises(RuntimeError, match="stop"):
            await transfer._await_shard_read(
                Blocking(), 10, asyncio.wait_for,
                lambda: RuntimeError("stop"),
            )

    asyncio.run(run())


def test_await_shard_read_rechecks_control_after_completion():
    class Ready:
        async def __anext__(self):
            return b"data"

    async def run():
        with pytest.raises(RuntimeError, match="late"):
            await transfer._await_shard_read(
                Ready(), 10, asyncio.wait_for,
                lambda: RuntimeError("late"),
            )

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["missing", "reparse", "short"])
def test_validate_temp_file_rejects_missing_linked_or_short(monkeypatch, tmp_path, kind):
    path = tmp_path / "stage.part"
    if kind != "missing":
        path.write_bytes(b"x" * (3 if kind == "short" else 4))
    monkeypatch.setattr(
        transfer.taskport, "is_reparse_point",
        lambda _path: kind == "reparse",
    )
    with pytest.raises(OSError):
        transfer._validate_temp_file(str(path), 4)


def test_parallel_control_during_network_recovery_stops_before_retry(tmp_path):
    calls = []

    def control(_ctl, _state):
        calls.append(True)
        return RuntimeError("pause") if len(calls) == 2 else None

    async def net_sleep(_delay):
        return None

    policy, hooks = _hooks(
        tmp_path, control=control, connected=False, net_sleep=net_sleep,
    )
    task = {"id": "task", "channel": "offline", "items": []}
    client = _Client([asyncio.TimeoutError()])

    async def run():
        with pytest.raises(RuntimeError, match="pause"):
            await transfer.parallel_download(
                client, _item(), str(tmp_path / "video.mp4"), None,
                _state(task), policy=policy, hooks=hooks,
            )

    asyncio.run(run())
    assert client.offsets == [0]


def test_parallel_recovers_after_disconnect_and_retries_same_offset(tmp_path):
    attempts = []
    connectivity = iter((False, False, True))
    sleeps = []
    recovered = asyncio.Event()
    disconnected_once = asyncio.Event()

    async def net_sleep(delay):
        sleeps.append(delay)

    policy, hooks = _hooks(
        tmp_path,
        connected=False,
        net_sleep=net_sleep,
    )
    hooks = hooks.__class__(
        **{
            field: getattr(hooks, field)
            for field in hooks.__dataclass_fields__
            if field != "is_connected"
        },
        is_connected=lambda _client: next(connectivity, True),
    )
    task = {"id": "task", "channel": "offline", "items": []}

    class Recovering:
        def iter_download(self, _media, *, offset=0, **_kwargs):
            attempts.append(offset)
            if offset == 0:
                async def disconnected():
                    if recovered.is_set():
                        yield b"abcd"
                        return
                    disconnected_once.set()
                    raise asyncio.TimeoutError
                    yield b""
                return disconnected()
            return _Chunks([b"efgh"])

    async def run():
        worker = asyncio.create_task(transfer.parallel_download(
            Recovering(), _item(), str(tmp_path / "video.mp4"), None,
            _state(task), policy=policy, hooks=hooks,
        ))
        await disconnected_once.wait()
        recovered.set()
        await worker

    asyncio.run(run())
    assert attempts == [0, 4, 0]
    assert sleeps == [policy.net_poll_seconds] * 2
    assert (tmp_path / "video.mp4").read_bytes() == b"abcdefgh"


def test_parallel_abort_while_waiting_for_slot_drains_without_reading(tmp_path):
    policy, hooks = _hooks(tmp_path)
    task = {"id": "task", "channel": "offline", "items": []}
    client = _Client([b"abcd"])

    async def run():
        original = hooks.prepare_resume

        def prepare(*args):
            return original(*args)

        hooks_with_gate = hooks.__class__(
            **{
                field: getattr(hooks, field)
                for field in hooks.__dataclass_fields__
                if field != "prepare_resume"
            },
            prepare_resume=prepare,
        )
        worker = asyncio.create_task(
            transfer.parallel_download(
                client, _item(), str(tmp_path / "video.mp4"), None,
                _state(task), policy=policy, hooks=hooks_with_gate,
            )
        )
        await asyncio.sleep(0)
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker

    asyncio.run(run())
    assert client.offsets == []


def test_parallel_verify_rechecks_control_before_publish(tmp_path):
    checks = []

    def control(_ctl, _state):
        checks.append(True)
        return RuntimeError("cancel after verify") if len(checks) == 2 else None

    policy, hooks = _hooks(tmp_path, control=control)
    task = {"id": "task", "channel": "offline", "items": []}
    client = _Client([b"abcd", b"efgh"])

    async def run():
        with pytest.raises(RuntimeError, match="cancel after verify"):
            await transfer.parallel_download(
                client, _item(), str(tmp_path / "video.mp4"), None,
                _state(task), policy=policy, hooks=hooks, verify_parts=True,
            )

    asyncio.run(run())
    assert not (tmp_path / "video.mp4").exists()


def test_simple_transfer_control_during_offline_wait_stops_stream(tmp_path):
    checks = []

    def control(_ctl, _state):
        checks.append(True)
        return RuntimeError("pause offline") if len(checks) == 2 else None

    async def net_sleep(_delay):
        return None

    policy, hooks = _hooks(
        tmp_path, control=control, connected=False, net_sleep=net_sleep,
    )
    task = {"id": "task", "channel": "offline", "items": []}
    client = _Client([b"abcdefgh"])

    async def run():
        with pytest.raises(RuntimeError, match="pause offline"):
            await transfer.simple_download(
                client, _item(), str(tmp_path / "video.mp4"), None,
                _state(task), policy=policy, hooks=hooks,
            )

    asyncio.run(run())
    assert not (tmp_path / "video.mp4").exists()


def test_simple_transfer_replaces_swapped_temp_before_writing(tmp_path, monkeypatch):
    policy, hooks = _hooks(tmp_path)
    task = {"id": "task", "channel": "offline", "items": []}
    client = _Client([b"abcdefgh"])
    original = hooks.new_temp
    temp_path = Path(original(tmp_path / "video.mp4"))

    def create_then_mark(target):
        path = Path(original(target))
        path.write_bytes(b"")
        return str(path)

    hooks = hooks.__class__(
        **{
            field: getattr(hooks, field)
            for field in hooks.__dataclass_fields__
            if field != "new_temp"
        },
        new_temp=create_then_mark,
    )
    monkeypatch.setattr(
        transfer.taskport, "is_reparse_point",
        lambda path: Path(path) == temp_path,
    )

    async def run():
        with pytest.raises(DeterministicDownloadError, match="符号链接"):
            await transfer.simple_download(
                client, _item(), str(tmp_path / "video.mp4"), None,
                _state(task), policy=policy, hooks=hooks,
            )

    asyncio.run(run())
    assert client.offsets == []


def test_simple_transfer_rejects_empty_chunk_then_publishes_complete_file(tmp_path):
    policy, hooks = _hooks(tmp_path)
    task = {"id": "task", "channel": "offline", "items": []}
    client = _Client([b"", b"abcd", b"efgh"])

    async def run():
        await transfer.simple_download(
            client, _item(), str(tmp_path / "video.mp4"), None,
            _state(task), policy=policy, hooks=hooks,
        )

    asyncio.run(run())
    assert (tmp_path / "video.mp4").read_bytes() == b"abcdefgh"


def test_simple_transfer_timeout_removes_staging_file(tmp_path):
    policy, hooks = _hooks(tmp_path)
    policy = policy.__class__(4, 1, 0.01, 0, 0.01, 0, "channel")
    task = {"id": "task", "channel": "offline", "items": []}

    class Blocked:
        def iter_download(self, _media, **_kwargs):
            async def stream():
                await asyncio.Future()
                yield b""
            return stream()

    async def run():
        with pytest.raises(TimeoutError):
            await transfer.simple_download(
                Blocked(), _item(), str(tmp_path / "video.mp4"), None,
                _state(task), policy=policy, hooks=hooks,
            )

    asyncio.run(run())
    assert not list(tmp_path.glob("*.part"))


def test_finished_reconcile_keeps_unremovable_marker_and_cleans_work(tmp_path, monkeypatch):
    task, item, work, meta, marker, _manifest = _valid_resume_files(tmp_path)
    real_remove = os.remove

    def remove(path):
        if Path(path) == marker:
            raise PermissionError(errno.EACCES, "busy")
        return real_remove(path)

    monkeypatch.setattr(reconcile.os, "remove", remove)
    counts = _artifact_reader()(tmp_path, item, task=task, finished_ok=True)
    assert counts == (0, 0, 0, 2)
    assert marker.exists()
    assert not work.exists() and not meta.exists()


def test_reconcile_unlinks_link_work_and_purges_markers(tmp_path, monkeypatch):
    task, item, work, meta, marker, _manifest = _valid_resume_files(tmp_path)
    monkeypatch.setattr(
        reconcile.taskport, "is_reparse_point",
        lambda path: Path(path) == work,
    )
    counts = _artifact_reader()(tmp_path, item, task=task, finished_ok=False)
    assert counts == (1, 0, 0, 2)
    assert not work.exists() and not marker.exists() and not meta.exists()


def test_reconcile_linked_marker_is_trimmed_without_reading_it(tmp_path, monkeypatch):
    task, item, work, _meta, marker, _manifest = _valid_resume_files(tmp_path)
    monkeypatch.setattr(
        reconcile.taskport, "is_reparse_point",
        lambda path: Path(path) == marker,
    )
    counts = _artifact_reader(
        read_resume_json=lambda path: (
            resume._read_resume_json(path)
            if Path(path).name.endswith(".meta")
            else pytest.fail("must not read linked marker")
        ),
    )(tmp_path, item, task=task, finished_ok=False)
    assert counts == (0, 1, 0, 0)
    assert not marker.exists()


def test_reconcile_linked_manifest_invalidates_markers_without_reading(tmp_path, monkeypatch):
    task, item, work, meta, marker, _manifest = _valid_resume_files(tmp_path)
    monkeypatch.setattr(
        reconcile.taskport, "is_reparse_point",
        lambda path: Path(path) == meta,
    )
    counts = _artifact_reader(
        read_resume_json=lambda _path: pytest.fail("must not read linked manifest"),
    )(tmp_path, item, task=task, finished_ok=False)
    assert counts == (1, 0, 0, 1)
    assert not marker.exists() and not meta.exists() and work.exists()


def test_reconcile_small_verified_hashes_only_complete_durable_range(tmp_path, monkeypatch):
    size = 600 * 1024
    task, item, work, meta, marker, manifest = _valid_resume_files(
        tmp_path, size=size, name="small.mp4",
    )
    manifest["identity"].update(method="small-verified-v1", document_id=9)
    manifest["part_size"] = 512 * 1024
    manifest["part_count"] = 2
    meta.write_text(json.dumps(manifest), encoding="utf-8")
    work.write_bytes(b"A" * 512 * 1024 + b"B" * (size - 512 * 1024))
    payload = resume._resume_marker_payload(manifest, 0, 0, 512 * 1024)
    payload["sha256"] = __import__("hashlib").sha256(work.read_bytes()[:512 * 1024]).hexdigest()
    marker.write_text(json.dumps(payload), encoding="utf-8")
    counts = _artifact_reader()(tmp_path, item, task=task, finished_ok=False)
    assert counts == (0, 0, 1, 0)
    assert marker.exists()


def test_reconcile_discards_small_marker_when_work_becomes_unsafe(tmp_path, monkeypatch):
    size = 600 * 1024
    task, item, work, meta, marker, manifest = _valid_resume_files(
        tmp_path, size=size, name="small.mp4",
    )
    manifest["identity"].update(method="small-verified-v1", document_id=9)
    manifest["part_size"] = 512 * 1024
    manifest["part_count"] = 2
    meta.write_text(json.dumps(manifest), encoding="utf-8")
    work.write_bytes(b"A" * size)
    payload = resume._resume_marker_payload(manifest, 0, 0, 512 * 1024)
    payload["sha256"] = __import__("hashlib").sha256(b"A" * (512 * 1024)).hexdigest()
    marker.write_text(json.dumps(payload), encoding="utf-8")
    calls = []

    def work_is_linked_after_initial_check(path):
        if Path(path) != work:
            return False
        calls.append(Path(path))
        return len(calls) > 1

    monkeypatch.setattr(
        reconcile.taskport, "is_reparse_point",
        work_is_linked_after_initial_check,
    )
    counts = _artifact_reader()(tmp_path, item, task=task, finished_ok=False)
    assert counts == (0, 1, 0, 0)
    assert not marker.exists() and meta.exists()


def test_reconcile_task_rejects_unsafe_name_and_preserves_skipped_status(tmp_path, capsys):
    rows = [
        {"msg": 1, "name": "../escape.mp4", "size": 1, "status": "done"},
        {"msg": 2, "name": "../kept.mp4", "size": 1, "status": "skipped"},
    ]
    task = {"id": "task", "folder": str(tmp_path), "items": rows}
    stats = reconcile.reconcile_task(
        task,
        part_size=PART_SIZE,
        done_statuses={"done"},
        active_statuses={"downloading"},
        promotable_statuses={"pending"},
        reconcile_artifacts=lambda *_args, **_kwargs: (0, 0, 0, 0),
    )
    assert rows[0]["status"] == "failed" and "文件名不安全" in rows[0]["error"]
    assert rows[1]["status"] == "skipped"
    assert stats["changed"] == 1
    assert "kind=reject_name" in capsys.readouterr().out


def test_reconcile_task_recovers_missing_done_and_active_statuses(tmp_path):
    rows = [
        {"msg": 1, "name": "done.mp4", "size": 4, "status": "done"},
        {"msg": 2, "name": "active.mp4", "size": 4, "status": "downloading"},
    ]
    task = {"id": "task", "folder": str(tmp_path), "items": rows}
    stats = reconcile.reconcile_task(
        task,
        part_size=PART_SIZE,
        done_statuses={"done", "exists"},
        active_statuses={"downloading"},
        promotable_statuses={"pending"},
        reconcile_artifacts=lambda *_args, **_kwargs: (0, 0, 0, 0),
    )
    assert [row["status"] for row in rows] == ["pending", "pending"]
    assert stats["reset"] == 2


def test_reconcile_task_does_not_reset_pending_size_mismatch(tmp_path):
    target = tmp_path / "short.mp4"
    target.write_bytes(b"abc")
    item = {"msg": 1, "name": target.name, "size": 4, "status": "pending"}
    task = {"id": "task", "folder": str(tmp_path), "items": [item]}
    stats = reconcile.reconcile_task(
        task,
        part_size=PART_SIZE,
        done_statuses={"done"},
        active_statuses={"downloading"},
        promotable_statuses={"pending"},
        reconcile_artifacts=lambda *_args, **_kwargs: (0, 0, 0, 0),
    )
    assert item["status"] == "pending"
    assert stats["reset"] == 0


def test_reconcile_task_records_stale_work_after_matching_final(tmp_path):
    target = tmp_path / "video.mp4"
    target.write_bytes(b"abcd")
    item = {"msg": 1, "name": target.name, "size": 4, "status": "pending"}
    task = {"id": "task", "folder": str(tmp_path), "items": [item]}
    stats = reconcile.reconcile_task(
        task,
        part_size=PART_SIZE,
        done_statuses={"done"},
        active_statuses={"downloading"},
        promotable_statuses={"pending"},
        reconcile_artifacts=lambda *_args, **_kwargs: (1, 0, 0, 1),
    )
    assert item["status"] == "exists"
    assert stats["promote"] == 1 and stats["stale_work"] == 2


def test_resume_json_rejects_reparse_target_before_open(tmp_path, monkeypatch):
    marker = tmp_path / "marker.done"
    monkeypatch.setattr(resume.taskport, "is_reparse_point", lambda _path: True)
    with pytest.raises(DeterministicDownloadError):
        resume._write_resume_json(str(marker), {"version": 1})
    assert not marker.exists()


def test_resume_generation_refuses_linked_marker_without_removal(tmp_path, monkeypatch):
    work = str(tmp_path / "video.dl")
    marker = Path(f"{work}.part0.done")
    marker.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        resume.taskport, "is_reparse_point",
        lambda path: Path(path) == marker,
    )
    with pytest.raises(DeterministicDownloadError):
        resume.prepare_resume_state(
            work, [(0, 4)], {"name": "video.mp4"}, 4, part_size=4,
        )
    assert marker.exists()


def _task_file(task_id="one", title="one"):
    return {"id": task_id, "title": title, "items": []}


def _storage_callbacks(root):
    return dict(
        root=root,
        path_for=lambda task: storage.task_file_path(task, root=root),
        log=lambda _line: None,
        rotate=storage._bak_rotate,
    )


def test_storage_rotation_rejects_linked_backup_before_mutation(tmp_path, monkeypatch):
    previous = tmp_path / "previous"
    previous.write_bytes(b"previous")
    backup = tmp_path / "one.json.bak1"
    backup.write_bytes(b"existing")
    monkeypatch.setattr(
        storage.taskport, "is_reparse_point",
        lambda path: Path(path) == backup,
    )
    with pytest.raises(ValueError, match="reparse"):
        storage._bak_rotate(tmp_path / "one.json", "one", previous)
    assert previous.exists() and backup.read_bytes() == b"existing"


def test_storage_create_falls_back_to_rename_when_hardlink_unsupported(tmp_path, monkeypatch):
    real_rename = os.rename
    calls = []

    def unsupported(source, target):
        calls.append("link")
        raise OSError(errno.ENOTSUP, "unsupported")

    def rename(source, target):
        calls.append("rename")
        return real_rename(source, target)

    monkeypatch.setattr(storage.os, "link", unsupported)
    monkeypatch.setattr(storage.os, "rename", rename)
    monkeypatch.setattr(storage.os, "name", "nt")
    assert storage.create_task(
        _task_file(), exists=lambda _tid: False,
        root=tmp_path, log=lambda _line: None,
    )
    assert calls == ["link", "rename"]
    assert (tmp_path / "one.json").exists()


def test_storage_recovery_skips_linked_backup_and_uses_next_valid(tmp_path, monkeypatch):
    path = tmp_path / "one.json"
    path.write_bytes(b"{broken")
    linked = tmp_path / "one.json.bak1"
    valid = tmp_path / "one.json.bak2"
    linked.write_bytes(b"linked")
    valid.write_text(json.dumps(_task_file()), encoding="utf-8")
    logs = []
    monkeypatch.setattr(
        storage.taskport, "is_reparse_point",
        lambda candidate: Path(candidate) == linked,
    )
    restored = storage._recover_task_from_backups(
        path, "one", "parse_error",
        read_payload=lambda candidate, expected: storage._read_task_payload(
            candidate, expected, schema_version=1,
        ),
        log=logs.append,
    )
    assert restored == _task_file()
    assert any("reparse_point" in line for line in logs)
    assert path.read_text(encoding="utf-8").find('"one"') >= 0


def test_storage_recovery_from_absent_main_does_not_create_corrupt_copy(tmp_path):
    path = tmp_path / "one.json"
    backup = tmp_path / "one.json.bak1"
    backup.write_text(json.dumps(_task_file()), encoding="utf-8")
    restored = storage._recover_task_from_backups(
        path, "one", "parse_error",
        read_payload=lambda candidate, expected: storage._read_task_payload(
            candidate, expected, schema_version=1,
        ),
        log=lambda _line: None,
    )
    assert restored == _task_file()
    assert path.exists()
    assert not list(tmp_path.glob("one.json.corrupt-*"))


def test_storage_load_rejects_reparse_without_reading(tmp_path, monkeypatch):
    path = tmp_path / "one.json"
    path.write_text(json.dumps(_task_file()), encoding="utf-8")
    logs = []
    monkeypatch.setattr(
        storage.taskport, "is_reparse_point", lambda _path: True,
    )
    assert storage.load_task_path(
        path, "one",
        read_payload=lambda *_args: pytest.fail("must not read"),
        recover=lambda *_args: pytest.fail("must not recover"),
        log=logs.append,
    ) is None
    assert any("reparse_point" in line for line in logs)


def test_storage_load_rejects_path_check_error_without_reading(tmp_path, monkeypatch):
    path = tmp_path / "one.json"
    path.write_text(json.dumps(_task_file()), encoding="utf-8")
    logs = []

    def invalid(_path):
        raise ValueError("unreadable metadata")

    monkeypatch.setattr(storage.taskport, "is_reparse_point", invalid)
    assert storage.load_task_path(
        path, "one",
        read_payload=lambda *_args: pytest.fail("must not read"),
        recover=lambda *_args: pytest.fail("must not recover"),
        log=logs.append,
    ) is None
    assert any("path_check_error" in line for line in logs)


def test_rename_rejects_extension_only_name_without_mutation(tmp_path):
    source = tmp_path / "old.mp4"
    source.write_bytes(b"video")
    assert files.rename_on_disk(
        tmp_path, source.name, ".mp4",
        split_name_stem=lambda _name: ("", ".mp4"),
        max_len=40, max_total=50,
    ) == (None, "新名为空")
    assert source.read_bytes() == b"video"


def test_apply_rename_returns_disk_error_without_updating_record(tmp_path):
    task = {"folder": str(tmp_path)}
    item = {"name": "old.mp4"}
    (tmp_path / "old.mp4").write_bytes(b"video")
    result = files.apply_item_rename(
        task, item, "new.mp4",
        safe_name=lambda value, _fallback: value,
        split_name_stem=os.path.splitext,
        done_statuses={"done"},
        rename_on_disk=lambda *_args, **_kwargs: (None, "disk busy"),
    )
    assert result == {
        "ok": False, "renamed": False, "name": "old.mp4", "error": "disk busy",
    }
    assert "rename" not in item


def test_plan_move_files_marks_reparse_src_conflict(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "video.mp4").write_bytes(b"video")
    task = {"folder": str(old), "items": [{"name": "video.mp4"}]}
    monkeypatch.setattr(
        files.taskport, "is_reparse_point",
        lambda path: Path(path) == old / "video.mp4",
    )
    plan, _total = files.plan_move_files(task, str(new), norm_dir=files._norm_dir)
    assert plan == [{
        "name": "video.mp4",
        "src": str(old / "video.mp4"),
        "dst": str(new / "video.mp4"),
        "size": 0,
        "action": "conflict",
    }]


def _folder_change_callbacks(tmp_path):
    return dict(
        norm_dir=files._norm_dir,
        save_task=lambda _task, **_kwargs: True,
        move_lock=__import__("threading").Lock(),
        moving_tasks=set(),
        plan_move_files=lambda task, path: files.plan_move_files(
            task, path, norm_dir=files._norm_dir,
        ),
        copy_file_chunked=lambda source, target, callback: files.copy_file_chunked(
            source, target, callback, chunk_size=2,
        ),
    )


def test_change_folder_same_path_is_noop_and_swallows_progress_errors(tmp_path):
    task = {"id": "one", "folder": str(tmp_path), "items": []}
    callbacks = _folder_change_callbacks(tmp_path)
    assert files.change_folder(task, str(tmp_path), True, **callbacks)["unchanged"]
    assert files.change_folder(
        task, str(tmp_path / "new"), False,
        progress=lambda *_args: (_ for _ in ()).throw(RuntimeError("ui")),
        **callbacks,
    )["ok"]
    assert Path(task["folder"]) == tmp_path / "new"


def test_change_folder_rejects_duplicate_move_before_planning(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    task = {"id": "one", "folder": str(old), "items": []}
    callbacks = _folder_change_callbacks(tmp_path)
    callbacks["moving_tasks"].add("one")
    callbacks["plan_move_files"] = lambda *_args: pytest.fail("must not plan")
    result = files.change_folder(task, str(new), True, **callbacks)
    assert not result["ok"] and "正在移动" in result["error"]


def test_change_folder_conflict_reports_skips_and_pending(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "video.mp4").write_bytes(b"long")
    (new / "video.mp4").write_bytes(b"x")
    (new / "skip.mp4").write_bytes(b"skip")
    task = {
        "id": "one",
        "folder": str(old),
        "items": [{"name": "video.mp4"}, {"name": "skip.mp4"}],
    }
    callbacks = _folder_change_callbacks(tmp_path)
    callbacks["plan_move_files"] = lambda *_args: ([
        {"name": "skip.mp4", "src": str(old / "skip.mp4"), "dst": str(new / "skip.mp4"), "size": 4, "action": "skip"},
        {"name": "video.mp4", "src": str(old / "video.mp4"), "dst": str(new / "video.mp4"), "size": 1, "action": "conflict"},
    ], 5)
    result = files.change_folder(task, str(new), True, **callbacks)
    assert not result["ok"]
    assert result["skipped"] == ["skip.mp4"]
    assert result["pending"] == ["video.mp4"]
    assert (old / "video.mp4").read_bytes() == b"long"


def test_change_folder_cleans_staged_copy_when_cleanup_fails(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "video.mp4").write_bytes(b"video")
    task = {"id": "one", "folder": str(old), "items": [{"name": "video.mp4"}]}
    callbacks = _folder_change_callbacks(tmp_path)
    callbacks["copy_file_chunked"] = lambda *_args: (_ for _ in ()).throw(
        OSError(errno.ENOSPC, "full")
    )
    real_exists = os.path.exists
    real_remove = os.remove
    staged = new / "video.mp4.t50tmp"

    def exists(path):
        return Path(path) == staged or real_exists(path)

    def remove(path):
        if Path(path) == staged:
            raise PermissionError("locked")
        return real_remove(path)

    monkeypatch.setenv("TG_T50_FORCE_COPY", "1")
    monkeypatch.setattr(files.os.path, "exists", exists)
    monkeypatch.setattr(files.os, "remove", remove)
    result = files.change_folder(task, str(new), True, **callbacks)
    assert not result["ok"] and result["pending"] == ["video.mp4"]
    assert Path(task["folder"]) == old


def test_remove_task_media_skips_invalid_and_unlinks_reparse(tmp_path, monkeypatch):
    item = {"msg": 1, "name": "video.mp4"}
    task = {"folder": str(tmp_path), "items": [item]}
    target = tmp_path / "video.mp4"
    target.write_bytes(b"video")
    monkeypatch.setattr(
        files.taskport, "resolve_item_path",
        lambda _folder, _name: target,
    )
    monkeypatch.setattr(
        files.taskport, "is_reparse_point",
        lambda path: Path(path) == target,
    )
    removed = []
    result = files.remove_task_media(
        task, {("channel", 1)},
        item_key=lambda row: ("channel", row["msg"]),
        remove_items=lambda _task, keys: removed.extend(keys) or True,
    )
    assert result is True and removed == [("channel", 1)]
    assert not target.exists()


def test_persistence_worker_does_not_downgrade_waiting_force(monkeypatch):
    writer = persistence.PersistenceWriter(
        write_one=lambda _task, _force: True,
        debounce_secs=lambda: 60,
        max_wait_secs=lambda: 0.2,
    )
    try:
        with writer.cond:
            writer.pending["task"] = ({"id": "task", "value": 1}, 1, True)
            writer.pending["task"] = ({"id": "task", "value": 2}, 2, False)
        original = persistence.time.monotonic
        monkeypatch.setattr(persistence.time, "monotonic", lambda: 0)
        assert writer.force({"id": "task", "value": 3})
        assert writer.written_ok["task"]
        assert writer.pending == {}
        monkeypatch.setattr(persistence.time, "monotonic", original)
    finally:
        writer.flush_on_exit()


def test_persistence_reset_without_thread_clears_lifecycle_state():
    writer = persistence.PersistenceWriter(
        write_one=lambda _task, _force: True,
        debounce_secs=lambda: 60,
        max_wait_secs=lambda: 0.1,
    )
    writer.pending["old"] = ({"id": "old"}, 1, True)
    writer.window["old"] = 1
    writer.deleted.add((writer.scope(), "gone"))
    writer.reset()
    assert writer.thread is None
    assert writer.pending == {} and writer.window == {} and writer.deleted == set()
    assert not writer.stop.is_set()


def test_scheduler_breaker_wait_loops_until_release():
    async def run():
        calls = []
        sess = SimpleNamespace(
            abort=asyncio.Event(),
            tasks={},
            breaker_until=float("inf"),
            breaker_hold=True,
            resume_q=deque(),
            queue=deque(),
            paused={},
            wake=asyncio.Event(),
        )

        async def await_breaker():
            calls.append(True)
            sess.breaker_until = 0
            sess.breaker_hold = False
            return True

        sess.await_breaker = await_breaker
        await asyncio.wait_for(
            scheduler.schedule(
                sess, asyncio.Semaphore(1), None,
                feeder_task=None,
                feeder_done=lambda: True,
                record_key=lambda value: value,
            ),
            2,
        )
        assert calls == [True]

    asyncio.run(run())
