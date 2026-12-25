from types import SimpleNamespace

import pytest
import tvd_task_application as app


def test_only_current_page_touches_disk(tmp_path, monkeypatch):
    items = [{"msg": i, "name": f"{i}.mp4"} for i in range(5000)]
    task = {"folder": str(tmp_path), "items": items}
    deps = SimpleNamespace(default_source="src", load_one=lambda _: task)
    touched = []
    def resolve(root, name):
        touched.append(name)
        return root / name
    monkeypatch.setattr(app.taskport, "resolve_item_path", resolve)
    for first in (0, 2400, 4960):
        touched.clear()
        keys = [f"src|{i}" for i in range(first, min(first+80, 5000))]
        result = app.items_file_info("fixture", deps=deps, keys=keys)
        assert list(result["items"]) == keys
        assert touched == [f"{key[4:]}.mp4" for key in keys]
    touched.clear()
    assert app.items_file_info("fixture", deps=deps, keys=["unknown"])["items"] == {}
    assert not touched


@pytest.mark.parametrize("keys", [["x"]*81, [42], "x", {}, ["x"*1025]])
def test_malformed_batch_never_loads_task(keys):
    assert app.items_file_info("fixture", deps=None, keys=keys) == {"ok": False}
