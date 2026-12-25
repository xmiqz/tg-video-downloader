"""Synthetic release regressions for task edits and worker recovery."""
import asyncio
from concurrent.futures import CancelledError, Future
from functools import partial
from threading import Event, Lock
from types import SimpleNamespace as NS
from unittest.mock import Mock, call

import pytest

import tvd_job_application as jobs
import tvd_task_application as tasks


KEYS = [{"mid": "7"}, {"src": "other", "mid": 8}]
PAIRS = [("main", 7), ("other", 8)]


@pytest.fixture
def editor():
    task = {"id": "t", "items": [{"msg": 7, "text": "saved"}]}
    return NS(default_source="main", active_session=Mock(return_value=None),
              load_one=Mock(return_value=task), load_task=Mock(return_value=task),
              load_tasks=lambda: [task], delete_task=Mock(return_value=False),
              task_counts=Mock(return_value=dict(done=1, exists=1, skipped=1, total=3)),
              remove_items=Mock(return_value=1), set_item_status=Mock(return_value=False),
              set_items_status=Mock(return_value=1))


def test_completed_pause_and_remove_counts(editor):
    result = tasks.item_action("t", "pause", KEYS, deps=editor)
    assert result["completed"] and not result["ok"]
    editor.set_item_status.assert_not_called()
    assert tasks.item_action("t", "remove", KEYS, deps=editor) == {"ok": True, "removed": 1}
    assert tasks.remove_items("t", KEYS, deps=editor) == {"ok": True, "removed": 1}
    assert editor.remove_items.call_args_list == [call(editor.load_one.return_value, PAIRS)] * 2
    session = Mock()
    editor.active_session.return_value = session
    assert tasks.remove_items("t", KEYS, deps=editor) == {"ok": True, "removed": 2}
    session.request.assert_called_once_with("remove", PAIRS)
    assert editor.remove_items.call_count == 2
    assert not tasks.delete_task("t", deps=editor)["ok"]
    editor.delete_task.assert_not_called()


def test_status_changes_and_failed_delete(editor):
    task = editor.load_one.return_value
    assert tasks.set_item("t", "main", "7", "pending", deps=editor) == {"ok": False}
    editor.set_item_status.assert_called_once_with(task, PAIRS[0], "pending")
    assert tasks.editor_set_status("t", KEYS, "skipped", deps=editor) == {"ok": True, "n": 1}
    editor.set_items_status.assert_called_once_with(task, PAIRS, "skipped")
    assert "权限" in tasks.delete_task("t", deps=editor)["error"]
    editor.delete_task.assert_called_once_with(task)
    assert not tasks.delete_task("unknown", deps=editor)["ok"]


def test_task_identity_and_source_isolation(editor):
    assert tasks.get_item_text("t", "main", "7", deps=editor)["text"] == "saved"
    assert not tasks.get_item_text("t", "other", 7, deps=editor)["ok"]
    assert not tasks.get_task("wrong", deps=editor)["ok"]
    editor.task_counts.assert_not_called()
    assert tasks.get_task("t", deps=editor)["task"] == editor.load_one.return_value
    editor.load_one.return_value = None
    assert not tasks.item_action("t", "skip", KEYS, deps=editor)["ok"]
    assert not tasks.set_item("t", "main", 7, "pending", deps=editor)["ok"]
    assert not tasks.remove_items("t", KEYS, deps=editor)["ok"]
    assert not tasks.editor_set_status("t", KEYS, "pending", deps=editor)["ok"]
    assert tasks.item_file_info("t", "main", 7, deps=editor) == {"ok": False}


def test_live_rename_survives_loop_shutdown_and_save_failure(editor):
    live = {1: {"name": "old", "status": "done"}, 2: {"rename": "old", "orig_name": "a"},
            3: {"name": "untouched"}}
    loop = Mock()
    loop.is_closed.return_value = False
    loop.call_soon_threadsafe.side_effect = RuntimeError("closed")
    editor.active_session.return_value = NS(task=live, loop=loop)
    editor.find_item = dict.get
    editor.save_task = Mock(side_effect=OSError("full"))
    tasks._sync_live_items("t", {1: {"name": "new"}}, [1, 2, 4], title="updated", deps=editor)
    loop.call_soon_threadsafe.assert_called_once()
    assert live == {1: {"name": "new", "status": "done"}, 2: {},
                    3: {"name": "untouched"}, "channel_title": "updated"}
    editor.save_task.assert_called_once_with(live, force=True)


def test_partial_file_and_unsafe_partial(editor, tmp_path, monkeypatch):
    editor.load_one.return_value["folder"] = str(tmp_path)
    editor.find_item = Mock(return_value=None)
    info = partial(tasks.item_file_info, "t", "main", 7, deps=editor)
    assert info() == {"ok": False}
    editor.find_item.return_value = {"name": "clip.bin"}
    path = tmp_path / "clip.bin"
    partial_path = tmp_path / "clip.bin.dl"
    partial_path.write_bytes(b"x")
    assert info() == dict(ok=True, path=str(path), exists=False, st_size=0, partial=True)
    partial_path.rename(path)
    assert info() == dict(ok=True, path=str(path), exists=True, st_size=1, partial=False)
    monkeypatch.setattr(tasks.taskport, "is_reparse_point", lambda p: p == partial_path)
    assert "重解析点" in info()["error"]


class Flood(Exception):
    seconds = 2


@pytest.fixture
def worker(monkeypatch):
    frames = []

    def update(job, **frame):
        frames.append(frame)

    def snapshot(job):
        return {key: value for frame in frames for key, value in frame.items()}

    def submit(coro, loop):
        future = Future()
        try:
            future.set_result(asyncio.run(coro))
        except Exception as exc:
            future.set_exception(exc)
        return future

    monkeypatch.setattr(jobs, "asyncio", NS(run_coroutine_threadsafe=submit))
    return NS(frames=frames, jobs=NS(update=update, snapshot=snapshot),
              engine=NS(loop=None), logger=Mock(), client=Mock(),
              friendly_error=lambda exc, scope: {"message": scope + " failed"},
              move_tasks={"t": "j"}, move_lock=Lock(), scan_tasks={"t": "j"},
              scan_lock=Lock(), search_tasks={"j": object()}, flood_error=Flood,
              dl_jobs={"j": "t"}, dl_tasks={"t": "j"}, dl_lock=Lock())


@pytest.mark.parametrize("failure,cancel,state", [
    (Flood, False, "error"), (Flood, True, "cancelled"),
    (CancelledError, False, "cancelled"), (ValueError, False, "error"),
])
def test_search_never_replays_partial_stream(worker, monkeypatch, failure, cancel, state):
    event = Event()
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if cancel:
            event.set()

    async def stream(*args):
        raise failure()

    monkeypatch.setattr(jobs, "time", NS(monotonic=lambda: sum(waits), sleep=sleep))
    worker.search_coro = Mock(side_effect=stream)
    worker.search_flood_wait = partial(jobs.search_flood_wait, deps=worker)
    jobs.search_worker("j", event, "channel", 0, {}, deps=worker)
    worker.search_coro.assert_called_once()
    assert not worker.search_tasks
    last = worker.frames[-1]
    assert last["state"] == state
    if failure is Flood:
        assert waits == ([1] if cancel else [1, 1])
        assert worker.frames[0]["phase_detail"] == "剩余 2 秒"
        if not cancel:
            assert "重试" in last["error"]
    elif failure is ValueError:
        assert last["error"] == "search failed"


@pytest.mark.parametrize("status,state,phase", [
    ("done", "done", "done"), ("aborted", "cancelled", "aborted"),
    ("error", "error", "error"), (None, "error", "error"),
])
def test_download_terminal_cleanup(worker, status, state, phase):
    async def download(*args, **kwargs):
        if status is None:
            raise OSError("synthetic")
        return {"status": status, "error": "detail"}

    worker.run_download_session = download
    worker.get_session_tombstone = lambda tid: ({"phase_detail": "saved"}, 0) if status else None
    worker.phase_text = lambda p: "fallback"
    jobs.dl_worker("j", Event(), "t", {}, object(), [], deps=worker)
    assert worker.frames == [dict(state=state, phase=phase,
                                  phase_detail="saved" if status else "fallback",
                                  error={"error": "detail", None: "download failed"}.get(status, ""))]
    assert not worker.dl_jobs and not worker.dl_tasks


def test_move_recovers_after_dropped_progress_frame(worker):
    update = worker.jobs.update

    def unreliable(job, **frame):
        if frame.get("bytes_done") == 1:
            raise OSError("frame dropped")
        update(job, **frame)

    def move(task, path, *, move_files, progress):
        progress(0, 2, 0, 6, "")
        progress(0, 2, 1, 6, "a")
        progress(1, 2, 3, 6, "a")
        progress(1, 2, 4, 6, "b" * 90)
        return {"ok": True, "moved": ["a", "b"]}

    worker.jobs.update = unreliable
    worker.load_task = lambda tid: {}
    worker.change_folder = Mock(side_effect=move)
    jobs.move_worker("j", "t", "target", deps=worker)
    assert worker.change_folder.call_args.kwargs["move_files"]
    assert [f["phase_detail"] for f in worker.frames[:-1]] == [
        "准备移动…", "[1/2] a", "[2/2] " + "b" * 80]
    last = worker.frames[-1]
    assert last["force"] and last["state"] == "done"
    assert last["done"] == last["total"] == 2
    assert last["bytes_done"] == last["bytes_total"] == 6
    assert not worker.move_tasks


@pytest.mark.parametrize("mode,error", [
    ("missing", "任务不存在"), ("failed", "denied"), ("raise", "OSError: full"),
    ("lost", "移动作业未正常收口"),
])
def test_move_failure_releases_slot(worker, mode, error):
    worker.load_task = lambda tid: None if mode == "missing" else {}
    worker.change_folder = Mock(return_value={"ok": False, "error": "denied"})
    if mode == "raise":
        worker.change_folder.side_effect = OSError("full")
    if mode == "lost":
        worker.jobs.snapshot = lambda job: {"state": "running"}
    jobs.move_worker("j", "t", "target", deps=worker)
    assert not worker.move_tasks
    last = worker.frames[-1]
    assert last["force"] and last["state"] == "error" and last["error"] == error
    if mode == "missing":
        worker.change_folder.assert_not_called()


@pytest.mark.parametrize("ending", ["broken", "lost", "cancel", "complete"])
def test_scan_preserves_committed_progress(worker, ending):
    task = {"id": "t", "channel": "channel", "items": []}
    record = {"msg": NS(id=7), "name": "clip", "size": 1}
    event = Event()
    pushes = []

    async def entity(channel):
        return object()

    async def stream(*args, cancel):
        yield {"kind": "items", "items": [record, record]}
        yield dict(kind="progress", scanned=2, matched=2, phase="filter")
        if ending == "broken":
            raise OSError("interrupted")
        if ending == "lost":
            worker.load_task = lambda tid: None
            yield {"kind": "items", "items": [record]}
        if ending == "cancel":
            cancel.set()
            return
        yield dict(kind="done", records=[record, record], meta={})

    def append(current, records):
        current["items"].extend(dict(r, msg=r["msg"].id) for r in records)
        return len(records)

    worker.client.return_value.get_entity = entity
    worker.load_task = lambda tid: task
    worker.search_videos_stream = stream
    worker.scan_coro = partial(jobs.scan_coro, deps=worker)
    worker.default_source = "main"
    worker.first_items = 1
    worker.append_records = append
    worker.save_task = Mock()
    worker.search_push = lambda job, frame: pushes.append((frame, worker.jobs.snapshot(job)["state"]))
    jobs.scan_worker("j", event, "t", {}, deps=worker)
    assert not worker.scan_tasks
    assert task["items"] == [{"msg": 7, "name": "clip", "size": 1}]
    assert pushes[0] == ({"items": task["items"]}, "running")
    last = worker.jobs.snapshot("j")
    assert last["done"] == 1
    if ending == "complete":
        assert last["state"] == "done" and task["last_msg_id"] == 7
        assert pushes[-1] == (dict(items=[], final=True, meta=dict(
            added=1, skipped_dup=1, n_matched=2)), "running")
        worker.save_task.assert_called_once_with(task)
    else:
        worker.save_task.assert_not_called()
        assert len(pushes) == 1
        if ending == "cancel":
            assert last["state"] == "cancelled"
        else:
            assert last["state"] == "error" and "已追加 1 条" in last["error"]
            assert ("scan failed" if ending == "broken" else "任务丢失") in last["error"]
