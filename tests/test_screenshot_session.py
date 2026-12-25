"""The screenshot harness must preserve the real item-text RPC contract."""
from __future__ import annotations

import gui


def test_screenshot_session_get_item_text_uses_snapshot_body(monkeypatch):
    snapshot = {
        "task_id": "synthetic-live",
        "items": [
            {"src": "channel", "mid": 7102, "text": "合成消息原文"},
            {"src": "comments", "mid": 7103, "text": "评论消息原文"},
            {"src": "channel", "mid": 7104},
        ],
    }
    monkeypatch.setitem(
        gui.core.ACTIVE_SESSIONS,
        snapshot["task_id"],
        gui._ScreenshotSession(snapshot),
    )
    api = object.__new__(gui.Api)

    assert api.get_item_text("synthetic-live", "channel", 7102) == {
        "ok": True,
        "text": "合成消息原文",
    }
    assert api.get_item_text("synthetic-live", "comments", 7103) == {
        "ok": True,
        "text": "评论消息原文",
    }
    assert api.get_item_text("synthetic-live", "channel", 7104) == {
        "ok": True,
        "text": "",
    }


def test_screenshot_session_get_item_text_rejects_unknown_message(monkeypatch):
    snapshot = {
        "task_id": "synthetic-live",
        "items": [{"src": "channel", "mid": 7102, "text": "合成消息原文"}],
    }
    monkeypatch.setitem(
        gui.core.ACTIVE_SESSIONS,
        snapshot["task_id"],
        gui._ScreenshotSession(snapshot),
    )
    api = object.__new__(gui.Api)
    monkeypatch.setattr(
        gui.Api,
        "_load_one",
        lambda _self, _task_id: {
            "items": [{"src": "channel", "msg": 7102, "text": "合成消息原文"}],
        },
    )

    assert api.get_item_text("synthetic-live", "comments", 7102) == {
        "ok": False,
        "error": "未找到该条目",
    }


def test_screenshot_session_falls_back_to_isolated_task_body(monkeypatch):
    snapshot = {
        "task_id": "synthetic-live",
        "items": [{"src": "channel", "mid": 7102}],
    }
    monkeypatch.setattr(
        gui.core,
        "load_task",
        lambda task_id: {
            "id": task_id,
            "items": [
                {
                    "src": "channel",
                    "msg": 7102,
                    "text": "隔离任务中的合成消息原文",
                },
            ],
        },
    )
    monkeypatch.setitem(
        gui.core.ACTIVE_SESSIONS,
        snapshot["task_id"],
        gui._ScreenshotSession(snapshot),
    )
    api = object.__new__(gui.Api)

    assert api.get_item_text("synthetic-live", "channel", 7102) == {
        "ok": True,
        "text": "隔离任务中的合成消息原文",
    }
