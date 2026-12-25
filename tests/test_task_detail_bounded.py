from copy import deepcopy
from json import dumps
from types import SimpleNamespace

import pytest

from tvd_task_application import DETAIL_PAGE_SIZE, get_task


def setup():
    statuses = ("pending", "failed", "done", "exists", "skipped")
    task = {"id": "t", "channel_title": "z", "folder": "/tmp/qa", "params": {"unneeded": "header"},
            "items": [{"msg": i, "src": ("频道" if i % 2 else "评论"), "status": statuses[i % 5],
                       "name": f"项 {i:04}", "error": "A" if i % 3 == 1 else ""} for i in range(5000)]}
    deps = SimpleNamespace(load_task=lambda key: task if key == "t" else None,
                           task_counts=lambda t: {"total": len(t["items"])},
                           active_session=lambda key: None)
    return task, deps


def test_preserves_legacy_and_bounds_page():
    task, deps = setup()
    before = deepcopy(task)
    orig = get_task("t", deps=deps)
    first = get_task("t", {}, deps=deps)
    second = get_task("t", {"page": 1}, deps=deps)
    assert orig["task"] == before == task
    assert first["task"]["items"] == before["items"][:80]
    assert second["task"]["items"] == before["items"][80:160]
    assert first["counts"] == second["counts"] == orig["counts"]
    assert "params" not in first["task"]
    assert len(dumps(first)) * 30 < len(dumps(orig))


def test_search_before_paging_preserves_order_and_clamps():
    task, deps = setup()
    expected = [r for r in task["items"] if r["status"] in ("done", "exists") and r["error"] == "A"]
    last = get_task("t", {"page": 999, "filter": "done", "q": " a "}, deps=deps)
    n = (len(expected) - 1) // DETAIL_PAGE_SIZE
    assert last["detail"] == {"page": n, "last_page": n, "total": len(expected), "filter": "done", "q": " a "}
    assert last["task"]["items"] == expected[n * DETAIL_PAGE_SIZE:]
    empty = get_task("t", {"page": 999, "q": "no match"}, deps=deps)
    assert empty["detail"]["page"] == empty["detail"]["total"] == 0
    assert empty["task"]["items"] == []


@pytest.mark.parametrize("query", [[], {"filter": []}, {"filter": "new"}, {"page": -1},
                                  {"page": True}, {"page": 1.5}, {"page": 2**31},
                                  {"q": "x" * 513}, {"q": 1}, {"size": 5000}])
def test_rejects_bad_queries(query):
    _, deps = setup()
    assert get_task("t", query, deps=deps) == {"ok": False, "error": "invalid_task_detail_query"}
    assert not get_task("wrong", query, deps=deps)["ok"]


def test_real_desktop_rpc_authorizes_and_pages(tmp_path, monkeypatch):
    import gui
    from fastapi.testclient import TestClient
    from _v1_support import FakeApi, make_desktop_app

    _, deps = setup()

    class API(FakeApi):
        get_task = gui.Api.get_task
        def _task_dependencies(self):
            return deps

    with TestClient(make_desktop_app(tmp_path, monkeypatch, api=API())) as client:
        payload = {"method": "get_task", "params": ["t", {"page": 1}]}
        assert client.post("/rpc", json=payload).status_code == 401
        auth = {"authorization": "Bearer desk-token"}
        paged = client.post("/rpc", json=payload, headers=auth)
        full = client.post("/rpc", json={"method": "get_task", "params": ["t"]}, headers=auth)
        assert paged.status_code == full.status_code == 200
        assert len(paged.content) * 30 < len(full.content)
        assert paged.json()["task"]["items"] == full.json()["task"]["items"][80:160]

def test_detail_projects_current_active_flag_without_mutating_task():
    task, deps = setup()
    assert get_task("t", {}, deps=deps)["task"]["active"] is False
    deps.active_session = lambda key: object() if key == "t" else None
    assert get_task("t", {}, deps=deps)["task"]["active"] is True
    assert "active" not in task
    assert "active" not in get_task("t", deps=deps)["task"]
