import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

import tg_video_dl as core


def _item(root, *, name="video.mp4"):
    return {
        "msg": SimpleNamespace(
            id=101,
            media=SimpleNamespace(document=SimpleNamespace(id=9001)),
        ),
        "name": name,
        "size": 8,
        "src": core.SRC_CHANNEL,
    }


def _state(root):
    task = {
        "id": "task-1",
        "channel": "demo",
        "folder": str(root),
    }
    return {"monitor": None, "session": SimpleNamespace(task=task), "cfg": {}}


def _ctl():
    return SimpleNamespace(tripped=lambda: None)


def _make_symlink(link, target, *, directory=False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")


def test_download_one_rejects_traversal_before_touching_outside_file(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"do-not-touch")
    item = _item(root, name="../outside.mp4")

    result = asyncio.run(core.download_one(
        object(), item, str(root / item["name"]), _ctl(), _state(root)))

    assert result[0] == "fail"
    assert "目标路径不安全" in result[1]
    assert outside.read_bytes() == b"do-not-touch"


def test_download_one_rejects_target_argument_outside_task_folder(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"do-not-touch")
    item = _item(root, name="video.mp4")

    result = asyncio.run(core.download_one(
        object(), item, str(outside), _ctl(), _state(root)))

    assert result[0] == "fail"
    assert "与任务文件名不一致" in result[1]
    assert outside.read_bytes() == b"do-not-touch"


def test_download_one_rejects_final_target_symlink(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"do-not-touch")
    _make_symlink(root / "video.mp4", outside)
    item = _item(root)

    result = asyncio.run(core.download_one(
        object(), item, str(root / "video.mp4"), _ctl(), _state(root)))

    assert result[0] == "fail"
    assert "符号链接或重解析点" in result[1]
    assert outside.read_bytes() == b"do-not-touch"


def test_parallel_download_rejects_symlinked_dl_artifact(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    outside = tmp_path / "outside.dl"
    outside.write_bytes(b"do-not-touch")
    _make_symlink(Path(str(target) + ".dl"), outside)
    item = _item(root)

    async def run():
        with pytest.raises(core.DeterministicDownloadError):
            await core.parallel_download(
                object(), item, str(target), _ctl(), _state(root))

    asyncio.run(run())
    assert outside.read_bytes() == b"do-not-touch"


def test_simple_download_rejects_target_symlink_before_client_io(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"do-not-touch")
    _make_symlink(root / "video.mp4", outside)
    item = _item(root)

    class FakeClient:
        called = False

        async def download_media(self, *args, **kwargs):
            self.called = True

    client = FakeClient()

    async def run():
        with pytest.raises(core.DeterministicDownloadError):
            await core.simple_download(
                client, item, str(root / "video.mp4"), _ctl(), _state(root))

    asyncio.run(run())
    assert not client.called
    assert outside.read_bytes() == b"do-not-touch"


def test_reconcile_unlinks_symlinked_dl_without_touching_target(tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    outside = tmp_path / "outside.dl"
    outside.write_bytes(b"do-not-touch")
    work = folder / "video.mp4.dl"
    _make_symlink(work, outside)
    marker = Path(str(work) + ".part0.done")
    marker.write_bytes(b"legacy")
    meta = Path(str(work) + ".meta")
    meta.write_text("{}", encoding="utf-8")
    item = {
        "msg": 101, "src": core.SRC_CHANNEL, "name": "video.mp4",
        "size": 8, "status": "pending",
    }
    task = {"id": "task-1", "channel": "demo"}

    purged, trimmed, kept, removed = core._reconcile_artifacts(
        folder, item, finished_ok=False, task=task)

    assert purged == 1
    assert removed == 2
    assert not work.is_symlink()
    assert not marker.exists()
    assert not meta.exists()
    assert outside.read_bytes() == b"do-not-touch"


def test_reconcile_does_not_promote_symlinked_final_file(tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"12345678")
    _make_symlink(folder / "video.mp4", outside)
    item = {
        "msg": 101, "src": core.SRC_CHANNEL, "name": "video.mp4",
        "size": 8, "status": "done",
    }
    task = {"id": "task-1", "channel": "demo",
            "folder": str(folder), "items": [item]}

    stats = core.reconcile_task(task)

    assert item["status"] == "pending"
    assert stats["reset"] == 1
    assert outside.read_bytes() == b"12345678"


def test_plan_move_files_conflicts_on_symlinked_artifact(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    outside = tmp_path / "outside.dl"
    outside.write_bytes(b"do-not-touch")
    task = {
        "folder": str(old),
        "items": [{
            "msg": 101, "src": core.SRC_CHANNEL,
            "name": "video.mp4", "size": 8, "status": "pending",
        }],
    }
    _make_symlink(old / "video.mp4.dl", outside)

    plan, _ = core.plan_move_files(task, new)
    entry = next(x for x in plan if x["name"] == "video.mp4.dl")
    assert entry["action"] == "conflict"
    assert outside.read_bytes() == b"do-not-touch"


def test_item_rename_rejects_symlink_source(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"do-not-touch")
    _make_symlink(root / "video.mp4", outside)
    task = {"folder": str(root)}
    item = {"msg": 101, "name": "video.mp4", "status": "done"}

    result = core.apply_item_rename(task, item, "renamed.mp4")

    assert result["ok"] is False
    assert "文件路径不安全" in result["error"]
    assert outside.read_bytes() == b"do-not-touch"


def test_download_one_rejects_missing_item_filename(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = root / "video.mp4"
    item = _item(root)
    item.pop("name")

    result = asyncio.run(core.download_one(
        object(), item, str(target), _ctl(), _state(root)))

    assert result[0] == "fail"
    assert "缺少有效媒体文件名" in result[1]
    assert not target.exists()


def test_download_one_revalidates_before_postprocessing(
    tmp_path, monkeypatch
):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"do-not-touch")
    target = root / "video.mp4"
    item = _item(root)
    postprocess_called = False

    async def replace_target_with_symlink(client, item, path, ctl, state):
        _make_symlink(Path(path), outside)
        return None

    def faststart(path):
        nonlocal postprocess_called
        postprocess_called = True

    monkeypatch.setattr(core, "simple_download", replace_target_with_symlink)
    monkeypatch.setattr(core, "faststart_mp4", faststart)

    result = asyncio.run(core.download_one(
        object(), item, str(target), _ctl(), _state(root)))

    assert result[0] == "fail"
    assert "符号链接或重解析点" in result[2]["technical"]
    assert not postprocess_called
    assert outside.read_bytes() == b"do-not-touch"
