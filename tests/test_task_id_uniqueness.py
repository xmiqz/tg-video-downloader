import concurrent.futures
import json
import re

import taskport
import tg_video_dl as core


def _task(tid, title):
    return {
        "id": tid,
        "created": "2026-11-30 12:00:00",
        "channel": "@example",
        "channel_title": title,
        "params": {},
        "folder": "/tmp/downloads",
        "items": [],
    }


def test_new_task_ids_are_sortable_and_high_entropy(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path / "tasks")
    ids = [core.new_task_id() for _ in range(256)]
    assert len(set(ids)) == len(ids)
    assert all(re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{32}", tid)
               for tid in ids)
    prefixes = [tid.rsplit("_", 1)[0] for tid in ids]
    assert prefixes == sorted(prefixes)


def test_create_task_never_overwrites_existing_legacy_id(tmp_path, monkeypatch):
    root = tmp_path / "tasks"
    root.mkdir()
    monkeypatch.setattr(core, "TASK_ROOT", root)
    legacy_id = "20261026_090449"
    path = root / f"{legacy_id}.json"
    original = json.dumps(_task(legacy_id, "original"), ensure_ascii=False)
    path.write_text(original, encoding="utf-8")

    assert core.create_task(_task(legacy_id, "attacker")) is False
    assert path.read_text(encoding="utf-8") == original


def test_concurrent_create_same_id_has_exactly_one_winner(tmp_path, monkeypatch):
    root = tmp_path / "tasks"
    monkeypatch.setattr(core, "TASK_ROOT", root)
    tid = "20261130_120000_" + "a" * 32

    def create(index):
        return core.create_task(_task(tid, f"title-{index}"))

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(create, range(32)))

    assert sum(results) == 1
    saved = json.loads((root / f"{tid}.json").read_text(encoding="utf-8"))
    assert saved["id"] == tid
    assert saved["channel_title"].startswith("title-")
    assert list(root.glob("*.tmp")) == []
    assert list(root.glob(".*.tmp")) == []


def test_materialize_retries_ids_already_present_on_disk():
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [
            {"channel": "a", "channel_title": "A", "folder_rel": "a",
             "items": [{"msg": 1, "name": "a.mp4", "size": 1}]},
            {"channel": "b", "channel_title": "B", "folder_rel": "b",
             "items": [{"msg": 2, "name": "b.mp4", "size": 1}]},
        ],
    }
    parsed = taskport.parse_bundle(payload)
    generated = iter(["occupied", "fresh"])
    existing = {"occupied_1", "occupied_2"}

    tasks = taskport.materialize(
        parsed, "/safe/root", new_task_id=lambda: next(generated),
        id_exists=lambda tid: tid in existing,
    )
    assert [task["id"] for task in tasks] == ["fresh_1", "fresh_2"]


def test_legacy_timestamp_task_can_be_loaded_updated_and_deleted(
    tmp_path, monkeypatch
):
    root = tmp_path / "tasks"
    root.mkdir()
    monkeypatch.setattr(core, "TASK_ROOT", root)
    tid = "20261026_090449"
    path = root / f"{tid}.json"
    path.write_text(json.dumps(_task(tid, "before")), encoding="utf-8")

    loaded = core.load_task(tid)
    assert loaded["channel_title"] == "before"
    loaded["channel_title"] = "after"
    assert core.save_task(loaded, force=True) is True
    assert core.load_task(tid)["channel_title"] == "after"

    core.delete_task(loaded)
    assert not path.exists()



def test_concurrent_task_imports_get_distinct_persisted_ids(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path / "tasks")
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{
            "channel": "@example", "channel_title": "Example",
            "folder_rel": "example",
            "items": [{"msg": 1, "name": "video.mp4", "size": 1}],
        }],
    }
    parsed = taskport.parse_bundle(payload)

    def import_one(index):
        tasks = taskport.materialize(
            parsed, "/safe/root", new_task_id=core.new_task_id,
            id_exists=core.task_id_exists,
        )
        task = tasks[0]
        task["channel_title"] = f"import-{index}"
        return task["id"], core.create_task(task)

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(import_one, range(64)))

    ids = [task_id for task_id, created in results]
    assert all(created for task_id, created in results)
    assert len(ids) == len(set(ids)) == 64
    assert len(list((tmp_path / "tasks").glob("*.json"))) == 64
