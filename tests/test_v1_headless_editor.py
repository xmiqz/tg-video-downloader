"""V1-D4: headless open_editor must hand back the taskedit.html URL.

Regression for "edit task view is a mess in the browser": without a window
host, open_editor answered a bare error and the UI fell back to the in-shell
/task/:id/edit route, which is laid out for the native shell and renders
unusable at browser widths. taskedit.html itself works in any browser.
"""
from __future__ import annotations

import gui


class _Api(gui.Api):
    def __init__(self):
        self.host = None
        self.token = "desk-token"
        self.runtime_mode = "headless"
        self.allowed_roots = ()
        self.base_url = ""

    def _load_one(self, task_id):
        return {"id": task_id, "channel_title": "t"} if task_id == "ok" else None


def test_headless_open_editor_returns_url():
    r = _Api().open_editor("ok")
    assert r["ok"] is False
    assert r["headless"] is True
    assert r["url"] == "/taskedit.html?id=ok&lang=zh-CN#t=desk-token"


def test_headless_open_editor_propagates_supported_locale_only():
    for lang in ("en", "ja", "zh-CN"):
        assert _Api().open_editor("ok", lang)["url"] == "/taskedit.html?id=ok&lang=" + lang + "#t=desk-token"
    assert _Api().open_editor("ok", "en&extra=1")["url"] == "/taskedit.html?id=ok&lang=zh-CN#t=desk-token"


def test_headless_open_editor_missing_task():
    r = _Api().open_editor("nope")
    assert r["ok"] is False
    assert r.get("headless") is None
    assert r["error"] == "任务不存在"


def test_headless_open_editor_quotes_task_id():
    r = _Api().open_editor("ok")
    assert " " not in r["url"] or "%20" in r["url"]
def test_desktop_compatibility_server_keeps_editor_token(tmp_path):
    import server_app

    handle = server_app.start(tmp_path)
    try:
        handle.api._load_one = lambda task_id: {"id": task_id}
        result = handle.api.open_editor("synthetic-editor-task")
        assert handle.api.base_url == handle.base_url
        assert result["headless"] is True
        assert result["url"] == "/taskedit.html?id=synthetic-editor-task&lang=zh-CN#t=" + handle.token
    finally:
        handle.shutdown()