"""Exact Telegram message links must never enumerate the channel."""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from tvd_job_application import search_coro


@pytest.mark.parametrize("mode, expected", [
    ("video", [422]), ("not_video", []), ("missing", []),
    ("wrong_id", []), ("cancel", None), ("channel", [459]),
    ("scan", [459]),
])
def test_message_permalink_is_an_exact_lookup(mode, expected):
    updates, calls, events = [], [], []
    cancel = threading.Event()
    state = {"test-job": {}}
    store, legacy = {}, {}

    class Jobs:
        def snapshot(self, _job_id):
            return {}

        def update(self, _job_id, **change):
            updates.append(change)

    class Client:
        async def get_entity(self, name):
            calls.append(("entity", name))
            return SimpleNamespace(title="Example")

        async def get_messages(self, _entity, *, ids):
            calls.append(("message", ids))
            assert ids == 422
            if mode == "missing":
                return None
            if mode == "cancel":
                cancel.set()
            return SimpleNamespace(
                id=999 if mode == "wrong_id" else ids, video=mode == "video")

    def record(message, source):
        return {"msg": message, "src": source, "name": "clip.mp4", "size": 18}

    async def history(_client, _entity, _params, cancel=None):
        calls.append(("history", None))
        rec = record(SimpleNamespace(id=459, video=True), "channel")
        yield {"kind": "items", "items": [rec]}
        yield {"kind": "done", "records": [rec], "meta": {}}

    deps = SimpleNamespace(
        jobs=Jobs(), search_tasks={}, preview_lock=threading.Lock(),
        search_event_state=state, search_previews=store,
        preview=lambda: legacy,
        replace_preview=lambda records: (legacy.clear(), legacy.update(records)),
        search_item_of=lambda r, *_: {"id": r["msg"].id},
        search_push=lambda _job_id, frame: events.append(frame),
        scan_search_stream=lambda *_: None,
        client=Client, search_videos_stream=history,
        is_video_message=lambda message: message.video,
        make_record=record, default_source="channel",
        first_items=1, first_secs=0, interval=0, delta_items=1,
    )
    params = {"limit": 1}
    if mode == "scan":
        params["scan_group_info"] = {"item_keys": [], "content_keys": []}
    asyncio.run(search_coro("test-job", cancel, "example",
                            None if mode == "channel" else 422,
                            params, deps=deps))

    if mode in {"channel", "scan"}:
        assert calls == [("entity", "example"), ("history", None)]
        assert not events[-1]["meta"].get("permalink")
    else:
        assert calls == [("entity", "example"), ("message", 422)]

    if mode == "cancel":
        assert updates[-1]["state"] == "cancelled"
        assert not events
        assert not store
        return

    assert events[-1]["final"] is True
    assert [item["id"] for item in events[-1]["items"]] == expected
    assert list(store["test-job"]) == [("channel", item) for item in expected]
    assert updates[-1]["state"] == "done"
    if mode not in {"channel", "scan"}:
        assert len(events) == 1
        assert events[0]["meta"]["permalink"] is True
