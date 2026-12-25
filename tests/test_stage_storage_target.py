import shutil

from gui import Api
import gui


def test_focused_stage_storage_reads_task_folder_without_exposing_path(tmp_path, monkeypatch):
    default = tmp_path / "default"
    target = tmp_path / "target"
    default.mkdir()
    target.mkdir()
    app = object.__new__(Api)
    app.runtime_mode = "desktop"
    app.cfg = {"download_root": str(default)}
    monkeypatch.setattr(gui.core, "load_task", lambda key: {"id": key, "folder": str(target)})
    actual = shutil.disk_usage(str(target))
    seen = []
    monkeypatch.setattr(gui.shutil, "disk_usage", lambda path: seen.append(path) or actual)
    assert app.disk_space()["path"] == str(default)
    result = app.disk_space("test-task")
    assert result["scope"] == "task"
    assert result["total"] == actual.total
    assert "path" not in result
    assert seen == [str(default), str(target)]


def test_focused_stage_storage_never_falls_back_or_creates_a_folder(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    missing = allowed / "missing"
    outside = tmp_path / "outside"
    outside.mkdir()
    app = object.__new__(Api)
    app.runtime_mode = "headless"
    app.allowed_roots = (allowed,)
    app.cfg = {"download_root": str(allowed)}
    paths = {"missing": missing, "outside": outside}
    monkeypatch.setattr(gui.core, "load_task", lambda key:
        {"id": key, "folder": str(paths[key])} if key in paths else None)
    for key in ("missing", "outside", "unknown", "", 1):
        assert app.disk_space(key) == {"ok": False, "scope": "task"}
    assert not missing.exists()
