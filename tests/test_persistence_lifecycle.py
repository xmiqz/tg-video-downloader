"""Deterministic writer and task-group lifecycle regressions."""
import threading
from types import SimpleNamespace

import tg_video_dl as core
import tvd_persistence as persistence
import tvd_storage as storage
import tvd_task_application as app


def _writer(write_one, debounce=60):
    return persistence.PersistenceWriter(
        write_one=write_one, debounce_secs=lambda: debounce,
        max_wait_secs=lambda: 0.2)


def test_deleted_task_cancels_pending_and_rejects_late_snapshot():
    writes = []
    writer = _writer(lambda task, force: writes.append(task["value"]) or True)
    try:
        assert writer.coalesce({"id": "a", "value": 1}) is None
        assert writer.coalesce({"id": "a", "value": 2}) is None
        assert writer.delete("a", lambda: True)
        assert writer.force({"id": "a", "value": 3}) is False
        assert "a" not in writer.pending
        assert writes == [1]
    finally:
        writer.reset()


def test_delete_waits_for_inflight_io_and_prevents_late_writes():
    started, release = threading.Event(), threading.Event()
    disk = {}

    def write(task, force):
        started.set()
        assert release.wait(3)
        disk[task["id"]] = task
        return True

    writer = _writer(write)
    result = []
    worker = threading.Thread(target=lambda: writer.force({"id": "a"}))
    deleter = threading.Thread(target=lambda: result.append(
        writer.delete("a", lambda: disk.pop("a", None) is not None)))
    try:
        worker.start()
        assert started.wait(2)
        deleter.start()
        release.set()
        worker.join(3)
        deleter.join(3)
        assert not worker.is_alive() and not deleter.is_alive()
        assert result == [True]
        assert writer.force({"id": "a"}) is False
        assert disk == {}
    finally:
        release.set()
        writer.reset()


def test_failed_delete_preserves_pending_snapshot():
    writes = []
    writer = _writer(lambda task, force: writes.append(task["value"]) or True)
    try:
        writer.coalesce({"id": "a", "value": 1})
        writer.coalesce({"id": "a", "value": 2})
        assert not writer.delete("a", lambda: False)
        assert writer.pending["a"][0]["value"] == 2
        assert writer.force({"id": "a", "value": 3})
        assert writes == [1, 3]
    finally:
        writer.reset()


def test_writer_exception_does_not_kill_other_tasks():
    writes = []

    def write(task, force):
        if task["id"] == "bad":
            raise OSError("injected")
        writes.append(task["id"])
        return True

    writer = _writer(write)
    try:
        assert not writer.force({"id": "bad"})
        assert writer.force({"id": "good"})
        assert writes == ["good"]
        assert writer.thread.is_alive()
    finally:
        writer.reset()


def test_exit_drains_once_without_retrying_permanent_failure():
    calls = []
    writer = _writer(lambda task, force: calls.append(task["id"]) or False)
    assert not writer.force({"id": "bad"})
    writer.flush_on_exit()
    assert not writer.thread.is_alive()
    assert calls == ["bad", "bad"]
    assert not writer.force({"id": "late"})


def test_stale_reader_cannot_restore_deleted_task(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    task = {"id": "deleted-43", "items": []}
    assert core.create_task(task)
    assert core.save_task(dict(task, title="new"), force=True)
    path = tmp_path / "deleted-43.json"
    assert (tmp_path / "deleted-43.json.bak1").exists()
    assert core.delete_task(task)
    assert core._load_task_path(path, task["id"]) is None
    assert not core.save_task(task, force=True)
    assert not core.create_task(task)
    assert not path.exists()


def test_group_reports_failed_compensating_rollback():
    tasks = [{"id": "one"}, {"id": "two"}, {"id": "three"}]
    deleted = []
    result = app.create_task_group(
        tasks, create_task=lambda task: task["id"] != "three",
        delete_task=lambda task: deleted.append(task["id"]) or task["id"] == "two")
    assert deleted == ["two", "one"]
    assert not result["ok"] and result["partial"]
    assert result["remaining_task_ids"] == ["one"]
    assert result["failed_task_id"] == "three"


def test_rpc_delete_does_not_claim_success_on_io_failure():
    task = {"id": "one", "items": []}
    deps = SimpleNamespace(load_tasks=lambda: [task],
                           active_session=lambda _: None,
                           delete_task=lambda _: False)
    assert not app.delete_task("one", deps=deps)["ok"]
