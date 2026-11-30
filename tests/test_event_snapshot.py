import threading

import gui


class _Jobs:
    def snapshots(self):
        return [{"job_id": "j1", "state": "running"}]


def _api_with_search_state():
    api = object.__new__(gui.Api)
    api.jobs = _Jobs()
    api.active_states = lambda: [{"task_id": "t1", "phase": "downloading"}]
    api._preview_lock = threading.Lock()
    api._last_search_job_id = "s1"
    api._search_event_state = {
        "s1": {
            "channel": "@example",
            "title": "Example",
            "params": {"channel": "@example", "query": "video"},
            "items": [{"src": "频道", "mid": 7, "name": "clip.mp4"}],
            "meta": {"title": "Example", "n_video": 1},
            "final": True,
        },
        "old-search": {
            "channel": "@old",
            "title": "Old",
            "params": {},
            "items": [{"mid": 1}],
            "meta": {},
            "final": True,
        },
    }
    return api


def test_events_snapshot_contains_jobs_active_and_latest_search():
    api = _api_with_search_state()

    snapshot = api.events_snapshot()

    assert snapshot["jobs"] == [{"job_id": "j1", "state": "running"}]
    assert snapshot["active"] == [
        {"task_id": "t1", "phase": "downloading"},
    ]
    expected_latest = {
        "job_id": "s1",
        "channel": "@example",
        "title": "Example",
        "params": {"channel": "@example", "query": "video"},
        "items": [{"src": "频道", "mid": 7, "name": "clip.mp4"}],
        "meta": {"title": "Example", "n_video": 1},
        "final": True,
    }
    assert snapshot["search"] == expected_latest
    assert [item["job_id"] for item in snapshot["searches"]] == [
        "s1", "old-search",
    ]
    assert snapshot["searches"][0] == expected_latest


def test_events_snapshot_returns_detached_search_payloads():
    api = _api_with_search_state()

    snapshot = api.events_snapshot()
    snapshot["search"]["items"][0]["name"] = "mutated.mp4"
    snapshot["search"]["params"]["query"] = "mutated"

    assert api._search_event_state["s1"]["items"][0]["name"] == "clip.mp4"
    assert api._search_event_state["s1"]["params"]["query"] == "video"


def test_events_snapshot_without_a_search_returns_null_search():
    api = _api_with_search_state()
    api._last_search_job_id = ""

    snapshot = api.events_snapshot()
    assert snapshot["search"] is None
    assert len(snapshot["searches"]) == 2


def test_clear_search_state_clears_resync_and_legacy_preview_maps():
    api = _api_with_search_state()
    api._preview = {("src", 1): {"name": "old"}}
    api._search_previews = {"s1": {("src", 1): {"name": "old"}}}

    api._clear_search_state()

    assert api._preview == {}
    assert api._search_previews == {}
    assert api._search_event_state == {}
    assert api._last_search_job_id == ""


def test_search_snapshot_retention_keeps_all_active_and_latest_completed():
    api = _api_with_search_state()
    api._search_event_state = {
        **{
            f"completed-{i}": {
                "channel": f"@completed{i}", "title": "", "params": {},
                "items": [], "meta": {}, "final": True,
            }
            for i in range(10)
        },
        **{
            f"active-{i}": {
                "channel": f"@active{i}", "title": "", "params": {},
                "items": [], "meta": {}, "final": False,
            }
            for i in range(10)
        },
    }

    with api._preview_lock:
        api._prune_search_event_state_locked({
            f"active-{i}" for i in range(10)
        })

    assert set(api._search_event_state) == {
        *(f"completed-{i}" for i in range(2, 10)),
        *(f"active-{i}" for i in range(10)),
    }
