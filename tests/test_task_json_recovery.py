import json
from pathlib import Path

import tg_video_dl as core


def _task(task_id, label, *, schema_version=None):
    value = {
        "id": task_id,
        "channel": "demo",
        "items": [],
        "label": label,
    }
    if schema_version is not None:
        value["schema_version"] = schema_version
    return value


def _task_root(monkeypatch, tmp_path):
    root = tmp_path / "tasks"
    root.mkdir()
    monkeypatch.setattr(core, "TASK_ROOT", root)
    return root


def test_load_tasks_recovers_latest_valid_backup_and_preserves_corrupt_original(
    monkeypatch, tmp_path, capsys
):
    root = _task_root(monkeypatch, tmp_path)
    main = root / "task-1.json"
    damaged = b'{"id":"task-1","items":['
    main.write_bytes(damaged)

    (root / "task-1.json.bak1").write_text("{broken", encoding="utf-8")
    newest_valid = _task("task-1", "from-bak2")
    older_valid = _task("task-1", "from-bak3")
    (root / "task-1.json.bak2").write_text(
        json.dumps(newest_valid), encoding="utf-8")
    (root / "task-1.json.bak3").write_text(
        json.dumps(older_valid), encoding="utf-8")

    tasks = core.load_tasks()

    assert len(tasks) == 1
    assert tasks[0] == newest_valid
    assert json.loads(main.read_text(encoding="utf-8")) == newest_valid
    preserved = list(root.glob("task-1.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_bytes() == damaged
    assert (root / "task-1.json.bak2").read_text(
        encoding="utf-8") == json.dumps(newest_valid)

    output = capsys.readouterr().out
    assert "backup_reject id=task-1 source=.bak1" in output
    assert "recovered id=task-1 source=.bak2" in output
    assert preserved[0].name in output


def test_load_task_leaves_main_untouched_when_all_backups_are_invalid(
    monkeypatch, tmp_path, capsys
):
    root = _task_root(monkeypatch, tmp_path)
    main = root / "task-2.json"
    damaged = b"not-json"
    main.write_bytes(damaged)
    (root / "task-2.json.bak1").write_text(
        "{also-broken", encoding="utf-8")
    (root / "task-2.json.bak2").write_text(
        json.dumps(_task("another-id", "wrong-id")), encoding="utf-8")
    (root / "task-2.json.bak3").write_text(
        json.dumps({"id": "task-2", "items": "not-a-list"}),
        encoding="utf-8")

    assert core.load_task("task-2") is None
    assert main.read_bytes() == damaged
    assert not list(root.glob("task-2.json.corrupt-*"))
    assert (root / "task-2.json.bak1").exists()
    assert (root / "task-2.json.bak2").exists()
    assert (root / "task-2.json.bak3").exists()

    output = capsys.readouterr().out
    assert "backup_reject id=task-2 source=.bak1" in output
    assert "backup_reject id=task-2 source=.bak2" in output
    assert "recovery_unavailable id=task-2" in output


def test_load_task_does_not_downgrade_a_future_schema_version(
    monkeypatch, tmp_path, capsys
):
    root = _task_root(monkeypatch, tmp_path)
    main = root / "task-3.json"
    future = _task("task-3", "future", schema_version=core.TASK_SCHEMA_VERSION + 1)
    raw = json.dumps(future).encode("utf-8")
    main.write_bytes(raw)
    backup = _task("task-3", "older-backup")
    backup_path = root / "task-3.json.bak1"
    backup_path.write_text(json.dumps(backup), encoding="utf-8")

    assert core.load_task("task-3") is None
    assert main.read_bytes() == raw
    assert json.loads(backup_path.read_text(encoding="utf-8")) == backup
    assert not list(root.glob("task-3.json.corrupt-*"))

    output = capsys.readouterr().out
    assert "reason=future_version" in output
    assert "recovery_skipped" in output


def test_future_schema_backup_blocks_fallback_to_older_backup(
    monkeypatch, tmp_path, capsys
):
    root = _task_root(monkeypatch, tmp_path)
    main = root / "task-4.json"
    damaged = b"{invalid"
    main.write_bytes(damaged)
    future = _task("task-4", "future-backup",
                   schema_version=core.TASK_SCHEMA_VERSION + 1)
    (root / "task-4.json.bak1").write_text(
        json.dumps(future), encoding="utf-8")
    older = _task("task-4", "older-backup")
    (root / "task-4.json.bak2").write_text(
        json.dumps(older), encoding="utf-8")

    assert core.load_task("task-4") is None
    assert main.read_bytes() == damaged
    assert not list(root.glob("task-4.json.corrupt-*"))

    output = capsys.readouterr().out
    assert "future_backup_version" in output
