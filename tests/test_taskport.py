"""Task export/import: no media, path re-anchoring, validation."""
from __future__ import annotations

import json
import pathlib

import pytest

import taskport


def task(tid="20261026_090449", folder=None, status="pending"):
    return {
        "id": tid,
        "created": "2026-10-26 09:04:49",
        "channel": "cctv1",
        "channel_title": "电影频道 【SOTV】",
        "params": {"parallel": 2, "query": "伊吕波"},
        "folder": folder or "/data/downloads/电影频道",
        "items": [
            {"msg": 101, "size": 11111111, "name": "a.mp4",
             "date": "2026-10-24", "status": status, "src": "频道",
             "text": "秋季档日剧", "duration": 33},
            {"msg": 102, "size": 22222222, "name": "b.mp4",
             "date": "2026-10-22", "status": "failed", "src": "频道",
             "text": "姐妹", "duration": 120},
        ],
    }


# ---------------------------------------------------------------- export
def test_export_contains_no_absolute_folder(tmp_path):
    b = taskport.build_bundle([task()], "/data/downloads")
    t0 = b["tasks"][0]
    assert t0["folder_rel"] == "电影频道"
    assert "/data" not in json.dumps(b, ensure_ascii=False)


def test_export_never_carries_media_bytes(tmp_path):
    b = taskport.build_bundle([task()], "/data/downloads")
    item = b["tasks"][0]["items"][0]
    # 9 键：ref_text 是文本元数据（引用命中原文），与 text 同类，
    # 不含媒体字节、不含文件路径
    assert set(item) == {"msg", "src", "name", "size", "date",
                         "duration", "text", "ref_text", "status"}
    assert "path" not in item and "file" not in item


def test_export_resets_done_status(tmp_path):
    b = taskport.build_bundle([task(status="done")], "/data/downloads")
    assert b["tasks"][0]["items"][0]["status"] == "pending"
    # 其它状态保留，便于用户看清哪些失败过
    assert b["tasks"][0]["items"][1]["status"] == "failed"


def test_export_handles_folder_outside_root():
    b = taskport.build_bundle([task(folder="/mnt/other/xyz")], "/data/downloads")
    assert b["tasks"][0]["folder_rel"] == "xyz"


def test_bundle_is_json_roundtrippable(tmp_path):
    b = taskport.build_bundle([task()], "/data/downloads")
    raw = json.dumps(b, ensure_ascii=False)
    assert taskport.parse_bundle(json.loads(raw))


def test_bundle_keeps_registered_rename_without_replacing_original(tmp_path):
    source = task(status="pending")
    source["items"][0]["rename"] = "registered.mp4"
    bundle = taskport.build_bundle([source], "/data/downloads", keep_status=False)
    parsed = taskport.parse_bundle(json.loads(json.dumps(bundle)))
    imported = taskport.materialize(parsed, tmp_path, new_task_id=lambda: "NEW")
    first, second = imported[0]["items"]
    assert first["name"] == "a.mp4"
    assert first["rename"] == "registered.mp4"
    assert first["status"] == "pending"
    assert "rename" not in second


def test_bundle_rejects_non_filename_registered_rename():
    bundle = taskport.build_bundle([task()], "/data/downloads")
    bundle["tasks"][0]["items"][0]["rename"] = 123
    with pytest.raises(ValueError):
        taskport.parse_bundle(bundle)


# ---------------------------------------------------------------- import
def test_import_reanchors_folder_under_target_root(tmp_path):
    b = taskport.build_bundle([task()], "/data/downloads")
    parsed = taskport.parse_bundle(json.loads(json.dumps(b)))
    out = taskport.materialize(parsed, "D:/TG/downloads",
                               new_task_id=lambda: "NEW1")
    folder = out[0]["folder"].replace("\\", "/")
    assert folder.endswith("TG/downloads/电影频道")
    assert "/data" not in folder


def test_import_forces_pending_status():
    b = taskport.build_bundle([task(status="done")], "/data/downloads")
    parsed = taskport.parse_bundle(json.loads(json.dumps(b)))
    out = taskport.materialize(parsed, "/x", new_task_id=lambda: "N")
    assert all(i["status"] == "pending" for i in out[0]["items"])


def test_import_assigns_fresh_ids():
    b = taskport.build_bundle([task(), task(tid="other")], "/data/downloads")
    parsed = taskport.parse_bundle(json.loads(json.dumps(b)))
    out = taskport.materialize(parsed, "/x", new_task_id=lambda: "NEW1")
    ids = [t["id"] for t in out]
    assert len(set(ids)) == 2
    assert "20261026_090449" not in ids


def test_import_rejects_path_traversal_in_folder():
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{"channel": "c", "channel_title": "t",
                   "folder_rel": "../../etc", "items": [
                       {"msg": 1, "name": "x.mp4", "size": 1}]}],
    }
    parsed = taskport.parse_bundle(payload)
    with pytest.raises(ValueError, match=r"\.\."):
        taskport.materialize(parsed, "/safe/root",
                             new_task_id=lambda: "N")


def test_import_rejects_items_without_integer_msg():
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{"channel": "c", "channel_title": "t",
                   "folder_rel": "x", "items": [
                       {"msg": "not-int", "name": "a.mp4"},
                       {"msg": 7, "name": "b.mp4", "size": 5}]}],
    }
    with pytest.raises(ValueError, match="msg"):
        taskport.parse_bundle(payload)


# ---------------------------------------------------------------- validate
@pytest.mark.parametrize("payload,frag", [
    ({}, "不是本应用导出的任务包"),
    ({"format": "tgvd-task-bundle"}, "版本无效"),
    ({"format": "tgvd-task-bundle", "version": 99, "tasks": []}, "高于本程序支持"),
    ({"format": "tgvd-task-bundle", "version": 1, "tasks": []}, "没有任务"),
    ({"format": "tgvd-task-bundle", "version": 1, "tasks": [{}]}, "items"),
])
def test_parse_rejects_bad_bundles(payload, frag):
    with pytest.raises(ValueError) as exc:
        taskport.parse_bundle(payload)
    assert frag in str(exc.value)


def test_parse_rejects_non_object():
    with pytest.raises(ValueError):
        taskport.parse_bundle([1, 2, 3])


def test_filename_is_json():
    assert taskport.safe_bundle_filename("20261027-101010").endswith(".json")


# ---------------------------------------------------------- media path safety
@pytest.mark.parametrize("name", [
    "",
    ".",
    "..",
    "../escape.mp4",
    "/tmp/escape.mp4",
    "C:\\temp\\escape.mp4",
    "C:escape.mp4",
    "\\\\server\\share\\escape.mp4",
    "folder/escape.mp4",
    "folder\\escape.mp4",
    "bad" + chr(0) + ".mp4",
    "CON",
    "NUL.mp4",
    "COM1.txt",
    "LPT9",
    "file?.mp4",
    "file.mp4.",
    "file.mp4 ",
])
def test_parse_rejects_unsafe_media_filenames(name):
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{
            "channel": "c", "folder_rel": "safe",
            "items": [{"msg": 1, "name": name, "size": 8}],
        }],
    }
    with pytest.raises(ValueError):
        taskport.parse_bundle(payload)


def test_materialize_revalidates_names_even_without_parse_bundle():
    parsed = [{
        "channel": "c", "folder_rel": "safe",
        "items": [{"msg": 1, "name": "..\\\\escape.mp4", "size": 8}],
    }]
    with pytest.raises(ValueError):
        taskport.materialize(
            parsed, "/safe/root", new_task_id=lambda: "N")


def test_resolve_item_path_returns_only_a_direct_child(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    target = taskport.resolve_item_path(root, "video.mp4")
    assert target == root.resolve() / "video.mp4"
    assert target.parent == root.resolve()


def test_resolve_item_path_rejects_symlink_to_outside(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"secret")
    link = root / "video.mp4"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")

    with pytest.raises(ValueError, match="符号链接或重解析点"):
        taskport.resolve_item_path(root, "video.mp4")
    assert outside.read_bytes() == b"secret"


def test_resolve_folder_rejects_symlink_component(tmp_path):
    root = tmp_path / "downloads"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    link = root / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory symlink creation unavailable: {exc}")

    with pytest.raises(ValueError, match="符号链接或重解析点"):
        taskport.resolve_folder("linked/subfolder", root)



def test_resolve_folder_rejects_drive_qualified_paths(tmp_path):
    with pytest.raises(ValueError, match="相对路径"):
        taskport.resolve_folder("C:/Windows/System32", tmp_path)


def test_resolve_item_path_canonicalizes_configured_root_symlink(tmp_path):
    root = tmp_path / "real-downloads"
    root.mkdir()
    alias = tmp_path / "downloads-link"
    try:
        alias.symlink_to(root, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory symlink creation unavailable: {exc}")
    target = taskport.resolve_item_path(alias, "video.mp4")
    assert target.parent == root.resolve()

def test_reparse_point_attribute_is_detected_without_following(
    monkeypatch, tmp_path
):
    import pathlib
    import stat as stat_module
    from types import SimpleNamespace

    path = tmp_path / "junction-like"
    path.write_text("placeholder", encoding="utf-8")
    real_lstat = pathlib.Path.lstat

    def fake_lstat(self):
        info = real_lstat(self)
        if self == path:
            return SimpleNamespace(
                st_mode=stat_module.S_IFREG,
                st_file_attributes=0x400,
            )
        return info

    monkeypatch.setattr(pathlib.Path, "lstat", fake_lstat)
    assert taskport.is_reparse_point(path)


@pytest.mark.parametrize("payload", [
    {"format": "tgvd-task-bundle", "version": True,
     "tasks": [{"items": [{"msg": 1, "name": "a.mp4", "size": 1}]}]},
    {"format": "tgvd-task-bundle", "version": 1,
     "tasks": ["not-an-object"]},
    {"format": "tgvd-task-bundle", "version": 1, "count": 2,
     "tasks": [{"items": [{"msg": 1, "name": "a.mp4", "size": 1}]}]},
])
def test_parse_rejects_ambiguous_or_inconsistent_bundle_envelopes(payload):
    with pytest.raises(ValueError):
        taskport.parse_bundle(payload)


@pytest.mark.parametrize("item", [
    {"msg": True, "name": "a.mp4", "size": 1},
    {"msg": 1, "name": "a.mp4", "size": True},
    {"msg": 1, "name": "a.mp4", "size": -1},
    {"msg": 1, "name": "a.mp4", "size": 1, "src": 7},
    {"msg": 1, "name": "a.mp4", "size": 1, "duration": -1},
])
def test_parse_rejects_malformed_bundle_items(item):
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{"channel": "c", "folder_rel": "safe", "items": [item]}],
    }
    with pytest.raises(ValueError):
        taskport.parse_bundle(payload)


def test_materialize_rejects_unsafe_generated_task_id():
    parsed = [{
        "channel": "c", "folder_rel": "safe",
        "items": [{"msg": 1, "name": "a.mp4", "size": 1}],
    }]
    with pytest.raises(ValueError, match="ID"):
        taskport.materialize(
            parsed, "/safe/root", new_task_id=lambda: "../escape",
            id_exists=lambda _task_id: False,
        )


def test_export_rejects_invalid_stored_task_item():
    value = task()
    value["items"][0]["status"] = "invented"
    with pytest.raises(ValueError, match="status"):
        taskport.export_task(value, "/data/downloads")



def test_large_bundle_roundtrip_never_truncates_items_or_text(tmp_path):
    value = task(folder=str(tmp_path / "source" / "电影"))
    value["items"] = [
        {"msg": i, "name": f"{i}.mp4", "size": i, "status": "pending",
         "text": "正文" * 250, "ref_text": "引用" * 100}
        for i in range(5001)
    ]
    bundle = taskport.build_bundle([value], tmp_path / "source")
    assert bundle["tasks"][0]["item_count"] == 5001
    parsed = taskport.parse_bundle(json.loads(json.dumps(bundle, ensure_ascii=False)))
    out = taskport.materialize(parsed, tmp_path / "target",
                               new_task_id=lambda: "large")
    assert len(out[0]["items"]) == 5001
    assert out[0]["items"][-1]["msg"] == 5000
    assert out[0]["items"][-1]["text"] == "正文" * 250
    assert out[0]["items"][-1]["ref_text"] == "引用" * 100
    with pytest.raises(ValueError, match="1 MiB"):
        taskport.validate_import_rpc_size(bundle)


def test_explicit_empty_task_roundtrip_and_numeric_channel(tmp_path):
    empty = task(tid="empty")
    empty["items"] = []
    empty["channel"] = -1001234567890
    bundle = taskport.build_bundle([empty, task(tid="other")], "/data/downloads")
    parsed = taskport.parse_bundle(bundle)
    result = taskport.materialize(parsed, tmp_path, new_task_id=lambda: "new")
    assert len(result) == 2
    assert result[0]["items"] == []
    assert result[0]["channel"] == -1001234567890


def test_missing_items_and_incorrect_item_count_reject_entire_bundle():
    bundle = taskport.build_bundle([task(), task(tid="other")], "/data/downloads")
    bundle["tasks"][1]["item_count"] = 3
    with pytest.raises(ValueError, match="item_count"):
        taskport.parse_bundle(bundle)
    del bundle["tasks"][1]["items"]
    with pytest.raises(ValueError, match="items"):
        taskport.parse_bundle(bundle)


def test_legacy_source_defaults_to_channel_and_unknown_source_rejected(tmp_path):
    bundle = taskport.build_bundle([task()], "/data/downloads")
    del bundle["tasks"][0]["items"][0]["src"]
    bundle["tasks"][0]["items"][1]["src"] = ""
    parsed = taskport.parse_bundle(bundle)
    result = taskport.materialize(parsed, tmp_path, new_task_id=lambda: "source")
    assert all(item["src"] == "频道" for item in result[0]["items"])
    bundle["tasks"][0]["items"][0]["src"] = "unexpected"
    with pytest.raises(ValueError, match="来源"):
        taskport.parse_bundle(bundle)


@pytest.mark.parametrize("folder", ["CON", "a/NUL.txt", "a/bad?", "a/../b"])
def test_folder_components_are_portable(folder, tmp_path):
    with pytest.raises(ValueError):
        taskport.resolve_folder(folder, tmp_path)


def test_rpc_export_refuses_partial_selection_and_oversized_bundle(tmp_path):
    from types import SimpleNamespace
    import tvd_task_application as app

    value = task(folder=str(tmp_path / "channel"))
    deps = SimpleNamespace(download_root=lambda: tmp_path, load_tasks=lambda: [value])
    assert not app.export_tasks([value["id"], "missing"], deps=deps)["ok"]
    value["items"][0]["text"] = "中" * (taskport.RPC_BODY_LIMIT_BYTES // 3 + 1)
    result = app.export_tasks([value["id"]], deps=deps)
    assert not result["ok"] and "1 MiB" in result["error"]
    value["items"][0]["text"] = "普通文本"
    result = app.export_tasks([value["id"]], deps=deps)
    assert result["ok"] and result["count"] == 1
    taskport.validate_import_rpc_size(result["bundle"])
