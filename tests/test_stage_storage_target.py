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


def test_smb_stage_never_reports_local_spool_capacity(tmp_path, monkeypatch):
    spool = tmp_path / "private_spool"
    spool.mkdir()
    app = object.__new__(Api)
    app.runtime_mode = "desktop"
    app.cfg = {}

    def unexpected(*args, **kwargs):
        raise AssertionError("SMB stage must not inspect local spool or open remote share")

    monkeypatch.setattr(app, "_resolve_runtime_folder", unexpected)
    monkeypatch.setattr(gui.shutil, "disk_usage", unexpected)
    for destination in ({"kind": "smb", "id": "saved", "subdir": "media"}, None):
        monkeypatch.setattr(gui.core, "load_task", lambda key: {
            "id": key, "folder": str(spool), "smb_destination": destination,
        })
        assert app.disk_space("smb-task") == {
            "ok": False, "scope": "task", "capacity_unknown": True,
            "storage_kind": "smb", "profile_state": "unavailable"}


def test_smb_stage_reports_verified_alias_and_relative_dir_not_spool(tmp_path, monkeypatch):
    from types import SimpleNamespace
    app = object.__new__(Api)
    app.runtime_mode = "desktop"
    destination = {"kind": "smb", "id": "saved", "subdir": "media/channel"}
    app._desktop_smb_profiles = SimpleNamespace(summary=lambda: [
        {"name": "NAS label", "id": "saved", "status": "verified"},
        {"name": "Other", "id": "other", "status": "verified"}])
    monkeypatch.setattr(gui.core, "load_task", lambda key: {
        "id": key, "folder": str(tmp_path), "smb_destination": destination})
    monkeypatch.setattr(app, "_validate_smb_destination", lambda d: d)
    monkeypatch.setattr(gui.shutil, "disk_usage", lambda *_: (_ for _ in ()).throw(AssertionError("local disk")))
    assert app.disk_space("smb-task") == {
        "ok": False, "scope": "task", "capacity_unknown": True,
        "storage_kind": "smb", "profile_state": "verified",
        "label": "NAS label", "subdir": "media/channel"}
