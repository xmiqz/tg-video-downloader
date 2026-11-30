import json
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

import taskport
import tg_video_dl as core


def _ids_in_child(root, count):
    import tg_video_dl as child_core

    child_core.TASK_ROOT = Path(root)
    return [child_core.new_task_id() for _ in range(count)]


def _create_same_id_in_child(root, task, start_event, result_queue):
    import tg_video_dl as child_core

    child_core.TASK_ROOT = Path(root)
    start_event.wait(15)
    result = child_core._persist_write_one(
        task, True, create_only=True)
    result_queue.put(result)


def test_new_task_id_has_timestamp_and_high_entropy_suffix(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    monkeypatch.setattr(core.time, "strftime", lambda _fmt: "20261130_120000")
    values = iter([
        SimpleNamespace(hex="a" * 32),
        SimpleNamespace(hex="b" * 32),
    ])
    monkeypatch.setattr(core.uuid, "uuid4", lambda: next(values))

    existing = tmp_path / ("20261130_120000_" + "a" * 32 + ".json")
    existing.write_text("{}", encoding="utf-8")

    task_id = core.new_task_id()

    assert task_id == "20261130_120000_" + "b" * 32
    assert not (tmp_path / f"{task_id}.json").exists()


def test_new_task_id_is_unique_across_processes(tmp_path):
    # Each worker has its own in-memory reservation set; uniqueness here must
    # come from the cross-process random component, not a shared Python lock.
    with ProcessPoolExecutor(
        max_workers=4,
        mp_context=multiprocessing.get_context("spawn"),
    ) as pool:
        batches = list(pool.map(
            _ids_in_child, [str(tmp_path)] * 4, [50] * 4))

    ids = [task_id for batch in batches for task_id in batch]
    assert len(ids) == 200
    assert len(set(ids)) == 200
    assert all(len(task_id) == 48
               and core._TASK_ID_RE.fullmatch(task_id) for task_id in ids)
    assert all(not (tmp_path / f"{task_id}.json").exists()
               for task_id in ids)


def test_task_file_path_rejects_path_like_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    for bad in ("", ".", "..", "../escape", "C:/escape", "a/b", "a\\b", "CON", "NUL"):
        with pytest.raises(ValueError):
            core.task_file_path({"id": bad})


def test_load_task_rejects_path_traversal_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    outside = tmp_path.parent / "escape.json"
    outside.write_text(json.dumps({
        "id": "escape", "items": [], "marker": "outside",
    }), encoding="utf-8")

    assert core.load_task("../escape") is None
    assert json.loads(outside.read_text(encoding="utf-8"))["marker"] == "outside"


def test_legacy_timestamp_task_ids_remain_readable(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    legacy_id = "20261026_090449"
    task = {"id": legacy_id, "items": [], "created": "2026-10-26"}
    path = core.task_file_path(task)
    path.write_text(json.dumps(task), encoding="utf-8")

    loaded = core.load_tasks()

    assert [item["id"] for item in loaded] == [legacy_id]
    assert core.task_file_path(loaded[0]) == path


def test_build_task_dicts_allocates_distinct_ids_per_split_task(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    monkeypatch.setattr(core, "SPLIT_MAX_ITEMS", 1)
    ids = iter(["task-a", "task-b"])
    monkeypatch.setattr(core, "new_task_id", lambda: next(ids))

    tasks = core.build_task_dicts(
        "channel", "title", {}, str(tmp_path),
        [{"size": 1}, {"size": 1}],
    )

    assert [task["id"] for task in tasks] == ["task-a", "task-b"]


def test_materialize_requests_a_fresh_id_for_each_imported_task(tmp_path):
    parsed = [
        {"channel": "a", "folder_rel": "a", "items": []},
        {"channel": "b", "folder_rel": "b", "items": []},
    ]
    ids = iter(["import-a", "import-b"])

    tasks = taskport.materialize(
        parsed, tmp_path, new_task_id=lambda: next(ids))

    assert [task["id"] for task in tasks] == ["import-a", "import-b"]


def test_create_only_save_never_overwrites_an_existing_task(
    tmp_path, monkeypatch
):
    core.reset_persistence()
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    original = {"id": "collision", "items": [], "marker": "original"}
    path = core.task_file_path(original)
    path.write_text(json.dumps(original), encoding="utf-8")
    replacement = {"id": "collision", "items": [], "marker": "replacement"}

    try:
        assert core.save_task(
            replacement, force=True, create_only=True) is False
        assert json.loads(path.read_text(encoding="utf-8")) == original
        assert not list(tmp_path.glob("*.tmp"))
    finally:
        core.reset_persistence()


def test_create_only_save_publishes_then_existing_task_can_be_updated(
    tmp_path, monkeypatch
):
    core.reset_persistence()
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    first = {"id": "new-task", "items": [], "marker": "first"}
    updated = {"id": "new-task", "items": [], "marker": "updated"}

    try:
        assert core.save_task(first, force=True, create_only=True) is True
        path = core.task_file_path(first)
        assert json.loads(path.read_text(encoding="utf-8")) == first

        assert core.save_task(updated, force=True) is True
        assert json.loads(path.read_text(encoding="utf-8")) == updated
        backup = Path(str(path) + ".bak1")
        assert json.loads(backup.read_text(encoding="utf-8")) == first
    finally:
        core.reset_persistence()


def test_two_processes_cannot_publish_the_same_task_id(
    tmp_path,
):
    context = multiprocessing.get_context("spawn")
    start_event = context.Event()
    result_queue = context.Queue()
    task_a = {"id": "shared-id", "items": [], "marker": "A"}
    task_b = {"id": "shared-id", "items": [], "marker": "B"}
    processes = [
        context.Process(
            target=_create_same_id_in_child,
            args=(str(tmp_path), task, start_event, result_queue),
        )
        for task in (task_a, task_b)
    ]
    try:
        for process in processes:
            process.start()
        start_event.set()
        for process in processes:
            process.join(30)
            assert process.exitcode == 0
        results = [result_queue.get(timeout=5) for _ in processes]
        assert sorted(bool(result) for result in results) == [False, True]

        path = tmp_path / "shared-id.json"
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["marker"] in {"A", "B"}
        assert not list(tmp_path.glob("*.tmp"))
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(5)
