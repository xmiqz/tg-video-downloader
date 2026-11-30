"""Offline compatibility regressions without Telegram or credentials."""
import asyncio
import json
from types import SimpleNamespace

import tg_video_dl as core
import tvd_messages as messages
import tvd_config


def test_legacy_empty_source_read_is_nonmutating(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TASK_ROOT", tmp_path)
    path = tmp_path / "legacy.json"
    task = {"id": "legacy", "items": [
        {"msg": 1, "name": "a.mp4", "size": 1, "status": "pending", "src": ""},
        {"msg": 2, "name": "b.mp4", "size": 1, "status": "pending", "src": "unknown"},
    ], "extension": {"preserved": True}}
    raw = json.dumps(task).encode()
    path.write_bytes(raw)
    loaded = core.load_task("legacy")
    assert loaded["items"][0]["src"] == "频道"
    assert loaded["items"][1]["src"] == "unknown"
    assert loaded["extension"] == task["extension"]
    assert path.read_bytes() == raw


def test_pull_records_does_not_fetch_unknown_source_or_abort_valid_items():
    calls, saved = [], []
    class Client:
        async def get_entity(self, channel):
            return "channel"
        async def get_messages(self, entity, ids):
            calls.append((entity, ids))
            return [SimpleNamespace(id=mid, document=SimpleNamespace(size=1))
                    for mid in ids]
    class FakeFlood(Exception):
        pass
    task = {"channel": "example", "items": [
        {"msg": 1, "name": "a.mp4", "size": 1, "status": "pending", "src": "unknown"},
        {"msg": 2, "name": "b.mp4", "size": 1, "status": "pending", "src": ""},
    ]}
    hooks = messages.MessageHooks(None, None, lambda *a, **kw: saved.append(True),
                                  None, None)
    async def run():
        return [row async for row in messages.pull_records(
            Client(), task, ("pending",), hooks=hooks, src_channel="频道",
            src_comment="评论", flood_error=FakeFlood)]
    result = asyncio.run(run())
    assert calls == [("channel", [2])]
    assert [row["msg"].id for row in result] == [2]
    assert task["items"][0]["status"] == "failed"
    assert task["items"][0]["src"] == "unknown"
    assert "未知消息来源" in task["items"][0]["error"]
    assert saved


def test_relocation_rejects_unsafe_foreign_leaf(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    task = {"id": "unsafe", "folder": str(tmp_path / "missing" / "CON"),
            "items": []}
    path = tasks / "unsafe.json"
    raw = json.dumps(task).encode()
    path.write_bytes(raw)
    calls = []
    assert tvd_config.relocate_imported_tasks(
        task_root=tasks, load_config=lambda: {},
        get_download_root=lambda cfg: root,
        save_task=lambda *a, **kw: calls.append(a) or True) == []
    assert not calls and not list(root.iterdir())
    assert path.read_bytes() == raw
