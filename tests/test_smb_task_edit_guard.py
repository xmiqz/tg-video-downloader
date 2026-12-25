"""Synthetic guards for persisted SMB tasks edited through the task service."""
from types import SimpleNamespace

import pytest

import tvd_task_application as tasks


SOURCE = "fixture-channel"
DESTINATION = {"kind": "smb", "id": "fixture-destination",
               "subdir": "clips/2026"}


def _item(mid=1, status="pending", name="clip.mp4"):
    return {"msg": mid, "src": SOURCE, "name": name, "size": 4,
            "status": status}


def _task(tmp_path, *, items=None, destination=DESTINATION):
    spool = tmp_path / "spool"
    spool.mkdir(exist_ok=True)
    return {
        "id": "task-fixture",
        "folder": str(spool),
        "smb_destination": destination,
        "items": items or [_item()],
    }


def _deps(task, *, rename=None, restore=None):
    calls = {"set_item": [], "set_items": [], "saved": []}

    def find_item(task, key):
        src, mid = key
        for item in task["items"]:
            if item["msg"] == mid and item.get("src", SOURCE) == src:
                return item
        return None

    def set_item_status(task, key, status):
        calls["set_item"].append((key, status))
        item = find_item(task, key)
        if item is None:
            return False
        item["status"] = status
        return True

    def set_items_status(task, keys, status):
        calls["set_items"].append((list(keys), status))
        for key in keys:
            item = find_item(task, key)
            if item is not None:
                item["status"] = status
        return len(keys)

    def default_rename(task, item, name):
        item["name"] = name
        return {"ok": True, "renamed": True, "name": name, "error": ""}

    def default_restore(task, keys):
        return {"ok": True, "restored": len(keys), "skipped": 0, "errors": []}

    return SimpleNamespace(
        active_session=lambda task_id: None,
        apply_item_rename=rename or default_rename,
        default_source=SOURCE,
        find_item=find_item,
        load_one=lambda task_id: task,
        restore_item_names=restore or default_restore,
        save_task=lambda task, **kwargs: calls["saved"].append(task),
        set_item_status=set_item_status,
        set_items_status=set_items_status,
        sync_live_items=lambda *args, **kwargs: None,
        _calls=calls,
    )


@pytest.mark.parametrize("fields", [
    {"folder": "synthetic/other-spool"},
    {"folder_rel": "synthetic/other-spool"},
    {"move_files": True},
    {"smb_destination": {
        "kind": "smb", "id": "other-fixture", "subdir": "other",
    }},
    {"destination": "synthetic-destination"},
    {"target": "synthetic-target"},
    {"target_id": "synthetic-target-id"},
    {"smb_target": "synthetic-target"},
    {"subdir": "other"},
])
def test_smb_task_rejects_spool_and_destination_edits(tmp_path, fields):
    task = _task(tmp_path)
    original_folder = task["folder"]
    original_destination = dict(task["smb_destination"])
    deps = _deps(task)

    result = tasks.edit_task_fields("task-fixture", fields, task, deps=deps)

    assert result["ok"] is False
    assert "SMB" in result["error"]
    assert task["folder"] == original_folder
    assert task["smb_destination"] == original_destination
    assert deps._calls["saved"] == []


@pytest.mark.parametrize("status", ["done", "exists"])
@pytest.mark.parametrize("initial", ["pending", "failed", "skipped"])
def test_manual_completion_does_not_trust_spool_file(
        tmp_path, status, initial):
    task = _task(tmp_path, items=[_item(status=initial)])
    (tmp_path / "spool" / "clip.mp4").write_bytes(b"spool")
    deps = _deps(task)

    result = tasks.set_item(
        "task-fixture", SOURCE, 1, status, deps=deps)

    assert result["ok"] is False
    assert "交付" in result["error"]
    assert task["items"][0]["status"] == initial
    assert deps._calls["set_item"] == []


@pytest.mark.parametrize("status", ["done", "exists"])
def test_bulk_manual_completion_rejected_without_partial_write(
        tmp_path, status):
    task = _task(tmp_path, items=[
        _item(1, "pending", "one.mp4"),
        _item(2, "pending", "two.mp4"),
    ])
    (tmp_path / "spool" / "one.mp4").write_bytes(b"one")
    (tmp_path / "spool" / "two.mp4").write_bytes(b"two")
    deps = _deps(task)

    result = tasks.editor_set_status(
        "task-fixture", [{"mid": 1}, {"mid": 2}], status, deps=deps)

    assert result["ok"] is False
    assert "交付" in result["error"]
    assert [item["status"] for item in task["items"]] == [
        "pending", "pending"]
    assert deps._calls["set_items"] == []


def test_existing_delivery_status_can_remain_terminal(tmp_path):
    task = _task(tmp_path, items=[_item(status="done")])
    deps = _deps(task)

    result = tasks.set_item(
        "task-fixture", SOURCE, 1, "done", deps=deps)

    assert result == {"ok": True}
    assert task["items"][0]["status"] == "done"
    assert deps._calls["set_item"] == [((SOURCE, 1), "done")]


def test_rename_cannot_promote_smb_item_and_skipped_stays_skipped(tmp_path):
    task = _task(tmp_path, items=[_item(status="skipped")])

    def rename_and_mark_done(task, item, name):
        item["name"] = name
        item["status"] = "done"
        return {"ok": True, "renamed": True, "name": name, "error": ""}

    deps = _deps(task, rename=rename_and_mark_done)

    result = tasks.edit_task_fields(
        "task-fixture",
        {"renames": [{"src": SOURCE, "mid": 1, "name": "renamed.mp4"}]},
        task,
        deps=deps,
    )

    assert result["ok"] is False
    assert "状态" in result["error"]
    assert task["items"][0]["name"] == "renamed.mp4"
    assert task["items"][0]["status"] == "skipped"
    assert deps._calls["saved"][-1]["items"][0]["status"] == "skipped"


def test_restore_cannot_promote_smb_item(tmp_path):
    item = _item(status="pending")
    item["orig_name"] = "original.mp4"
    task = _task(tmp_path, items=[item])

    def restore_and_mark_exists(task, keys):
        task["items"][0]["name"] = "original.mp4"
        task["items"][0]["status"] = "exists"
        return {"ok": True, "restored": 1, "skipped": 0, "errors": []}

    deps = _deps(task, restore=restore_and_mark_exists)

    result = tasks.edit_task_fields(
        "task-fixture",
        {"restore": [{"src": SOURCE, "mid": 1}]},
        task,
        deps=deps,
    )

    assert result["ok"] is False
    assert "状态" in result["error"]
    assert task["items"][0]["status"] == "pending"
    assert deps._calls["saved"][-1]["items"][0]["status"] == "pending"


def test_skipped_is_user_intent_not_delivery(tmp_path):
    task = _task(tmp_path, items=[_item(status="pending")])
    deps = _deps(task)

    result = tasks.editor_set_status(
        "task-fixture", [{"mid": 1}], "skipped", deps=deps)

    assert result == {"ok": True, "n": 1}
    assert task["items"][0]["status"] == "skipped"
    assert task["items"][0]["status"] not in {"done", "exists"}


@pytest.mark.parametrize("destination", [
    None,
    [],
    {},
    {"kind": "local", "id": "fixture", "subdir": "clips"},
    {"kind": "smb", "id": "", "subdir": "clips"},
    {"kind": "smb", "id": "fixture", "subdir": "/absolute"},
    {"kind": "smb", "id": "fixture", "subdir": r"clips\windows"},
    {"kind": "smb", "id": "fixture", "subdir": "clips/../escape"},
    {"kind": "smb", "id": "fixture", "subdir": "clips//nested"},
    {"kind": "smb", "id": "fixture", "subdir": "CON"},
    {"kind": "smb", "id": "fixture", "subdir": "clips/name."},
    {"kind": "smb", "id": "fixture", "subdir": "clips/bad?name"},
    {"kind": "smb", "id": "fixture", "subdir": r"\\private.example.test\share"},
    {"kind": "smb", "id": "fixture", "subdir": "clips", "extra": "x"},
])
def test_malformed_smb_destination_is_rejected(tmp_path, destination):
    task = _task(tmp_path, destination=destination)
    deps = _deps(task)

    edit = tasks.edit_task_fields(
        "task-fixture", {"title": "safe"}, task, deps=deps)
    status = tasks.set_item(
        "task-fixture", SOURCE, 1, "done", deps=deps)
    skipped = tasks.item_action(
        "task-fixture", "skip", [{"mid": 1}], deps=deps)

    assert edit["ok"] is False and status["ok"] is False
    assert skipped["ok"] is False
    assert "SMB" in edit["error"] and "SMB" in status["error"]
    assert "private.example.test" not in repr(edit)
    assert "private.example.test" not in repr(status)
    assert "private.example.test" not in repr(skipped)
    assert task["items"][0]["status"] == "pending"
    assert deps._calls["saved"] == []


def test_local_task_behavior_is_unchanged(tmp_path):
    task = {
        "id": "local-task",
        "folder": str(tmp_path / "local"),
        "items": [_item()],
    }
    deps = _deps(task)

    assert tasks.edit_task_fields(
        "local-task", {"folder": "synthetic/new"}, task, deps=deps) is None
    assert tasks.set_item(
        "local-task", SOURCE, 1, "done", deps=deps) == {"ok": True}
    assert task["items"][0]["status"] == "done"
    assert deps._calls["set_item"] == [((SOURCE, 1), "done")]


def test_detection_uses_only_smb_destination(tmp_path):
    task = {
        "id": "local-task",
        "folder": r"\\fixture.invalid\share",
        "items": [_item()],
    }
    deps = _deps(task)

    assert tasks.edit_task_fields(
        "local-task", {"folder": "synthetic/new"}, task, deps=deps) is None
    assert tasks.set_item(
        "local-task", SOURCE, 1, "done", deps=deps) == {"ok": True}


def test_rename_early_return_restores_smb_status(tmp_path):
    task = _task(tmp_path)

    def rename_and_mark_done(task, item, name):
        item["name"] = name
        item["status"] = "done"
        return {"ok": True, "renamed": True, "name": name, "error": ""}

    deps = _deps(task, rename=rename_and_mark_done)

    result = tasks.edit_task_fields(
        "task-fixture",
        {"renames": [
            {"src": SOURCE, "mid": 1, "name": "renamed.mp4"},
            {"src": SOURCE, "mid": "invalid", "name": "ignored.mp4"},
        ]},
        task,
        deps=deps,
    )

    assert result == {"ok": False, "error": "renames 条目 mid 无效"}
    assert task["items"][0]["status"] == "pending"


def test_smb_rename_and_restore_failures_do_not_echo_paths(tmp_path):
    task = _task(tmp_path)
    task["items"][0]["orig_name"] = "original.mp4"
    secret_path = r"C:\private-spool\fixture.mp4"

    def rename_error(task, item, name):
        return {"ok": False, "renamed": False, "name": item["name"],
                "error": secret_path}

    def restore_error(task, keys):
        return {"ok": True, "restored": 0, "skipped": 0,
                "errors": [secret_path]}

    deps = _deps(task, rename=rename_error, restore=restore_error)

    renamed = tasks.edit_task_fields(
        "task-fixture",
        {"renames": [{"src": SOURCE, "mid": 1, "name": "renamed.mp4"}]},
        task,
        deps=deps,
    )
    restored = tasks.edit_task_fields(
        "task-fixture",
        {"restore": [{"src": SOURCE, "mid": 1}]},
        task,
        deps=deps,
    )

    assert renamed["warnings"] == ["#1 改名失败"]
    assert restored["errors"] == ["还原命名失败"]
    assert secret_path not in repr(renamed)
    assert secret_path not in repr(restored)

