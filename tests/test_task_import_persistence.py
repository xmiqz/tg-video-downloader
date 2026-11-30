import errno
import pathlib

import gui
import tg_video_dl as core


def _bundle(count=1):
    return {
        "format": "tgvd-task-bundle",
        "version": 1,
        "tasks": [
            {
                "channel": f"channel-{index}",
                "channel_title": f"Channel {index}",
                "folder_rel": f"channel-{index}",
                "items": [{
                    "msg": index + 1,
                    "name": f"video-{index}.mp4",
                    "size": 100,
                }],
            }
            for index in range(count)
        ],
    }


def _api(monkeypatch, tmp_path, *, count=1):
    api = object.__new__(gui.Api)
    api.cfg = {}
    monkeypatch.setattr(core, "get_download_root", lambda cfg: tmp_path)
    monkeypatch.setattr(core, "new_task_id", lambda: "import-batch")
    monkeypatch.setattr(core, "task_id_exists", lambda task_id: False)
    return api, _bundle(count)


def test_import_tasks_reports_folder_permission_failure(
    monkeypatch, tmp_path
):
    api, bundle = _api(monkeypatch, tmp_path)
    target = tmp_path / "channel-0"
    original_mkdir = pathlib.Path.mkdir

    def deny_target(self, *args, **kwargs):
        if self == target:
            raise PermissionError("access denied")
        return original_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(gui.pathlib.Path, "mkdir", deny_target)
    creates = []
    monkeypatch.setattr(core, "create_task",
                        lambda task: creates.append(task) or True)

    result = api.import_tasks(bundle)
    assert result["ok"] is False
    assert result["partial"] is False
    assert result["count"] == 0
    assert result["tasks"] == []
    assert result["failed"]["stage"] == "folder"
    assert "目录创建失败" in result["error"]
    assert creates == []


def test_import_tasks_reports_persistence_failure_not_success(
    monkeypatch, tmp_path
):
    api, bundle = _api(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "create_task", lambda task: False)

    result = api.import_tasks(bundle)
    assert result["ok"] is False
    assert result["partial"] is False
    assert result["count"] == 0
    assert result["tasks"] == []
    assert result["failed"]["stage"] == "persist"
    assert "写入失败" in result["error"]


def test_import_tasks_rolls_back_prior_files_when_later_write_fails(
    monkeypatch, tmp_path
):
    api, bundle = _api(monkeypatch, tmp_path, count=2)
    calls = []
    deleted = []

    def create(task):
        calls.append(task)
        return len(calls) == 1

    monkeypatch.setattr(core, "create_task", create)
    monkeypatch.setattr(core, "delete_task",
                        lambda task: deleted.append(task["id"]) or True)

    result = api.import_tasks(bundle)
    assert result["ok"] is False
    assert result["partial"] is False
    assert result["count"] == 0
    assert result["tasks"] == []
    assert result["failed"]["stage"] == "persist"
    assert deleted == ["import-batch_1"]


def test_import_tasks_reports_partial_success_if_rollback_fails(
    monkeypatch, tmp_path
):
    api, bundle = _api(monkeypatch, tmp_path, count=2)
    calls = []
    monkeypatch.setattr(
        core, "create_task",
        lambda task: calls.append(task) or len(calls) == 1,
    )
    monkeypatch.setattr(core, "delete_task", lambda task: False)

    result = api.import_tasks(bundle)
    assert result["ok"] is False
    assert result["partial"] is True
    assert result["count"] == 1
    assert result["tasks"] == [{
        "id": "import-batch_1", "title": "Channel 0",
    }]
    assert result["failed"]["id"] == "import-batch_2"


def test_import_tasks_reports_success_only_after_all_files_exist(
    monkeypatch, tmp_path
):
    api, bundle = _api(monkeypatch, tmp_path, count=2)
    created = []
    monkeypatch.setattr(
        core, "create_task",
        lambda task: created.append(task) or True,
    )

    result = api.import_tasks(bundle)
    assert result["ok"] is True
    assert result["partial"] is False
    assert result["count"] == 2
    assert [task["id"] for task in result["tasks"]] == [
        "import-batch_1", "import-batch_2",
    ]
    assert len(created) == 2


def test_create_task_reports_disk_full_and_cleans_temporary_file(
    monkeypatch, tmp_path
):
    root = tmp_path / "tasks"
    monkeypatch.setattr(core, "TASK_ROOT", root)

    def no_space(*args, **kwargs):
        raise OSError(errno.ENOSPC, "no space left on device")

    monkeypatch.setattr(core.os, "link", no_space)
    monkeypatch.setattr(core.os, "rename", no_space)
    task = {
        "id": "20261130_120000_" + "b" * 32,
        "created": "2026-11-30 12:00:00",
        "channel": "@example",
        "channel_title": "Example",
        "params": {},
        "folder": str(tmp_path),
        "items": [],
    }

    assert core.create_task(task) is False
    assert not (root / f"{task['id']}.json").exists()
    assert list(root.glob(".*.tmp")) == []
