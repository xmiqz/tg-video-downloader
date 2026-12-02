"""Durability and recovery tests against real temporary task directories."""
from functools import partial
import json
from unittest.mock import Mock

import pytest

import tvd_storage as storage


def task(*, tid="sample", **fields):
    return {"id": tid, "items": [], **fields}


def disk(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def writer(root, log, rotate=storage._bak_rotate):
    return partial(storage.write_task, force=True, root=root,
                   path_for=partial(storage.task_file_path, root=root),
                   log=log, rotate=rotate)


def loader(root, log):
    read = partial(storage._read_task_payload, schema_version=1)
    load_path = partial(storage.load_task_path, read_payload=read, log=log,
                        recover=partial(storage._recover_task_from_backups, read_payload=read, log=log))
    return partial(storage.load_task, root=root, load_path=load_path)


def make_link(path, target):
    try:
        path.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links cannot be created on this host")


def test_invalid_disk_ids_and_exhausted_collision_budget(tmp_path):
    for value in ("", "../escape", "x" * 101):
        assert storage.task_id_exists(value, root=tmp_path)
    with pytest.raises(ValueError, match="invalid task header"):
        storage.task_file_path(task(tid="../escape"), root=tmp_path)
    exists = Mock(return_value=True)
    with pytest.raises(RuntimeError, match="无法生成唯一任务 ID"):
        storage.new_task_id(exists=exists)
    assert exists.call_count == 100
    assert not storage.task_id_exists("available", root=tmp_path)


def test_replace_permission_retry_preserves_previous_when_exhausted(tmp_path, monkeypatch):
    old = task(channel_title="old")
    new = task(channel_title="new")
    main = tmp_path / "sample.json"
    disk(main, old)
    (tmp_path / "sample.json.bak1").write_bytes(b"prior bytes")
    replace = storage.os.replace
    attempts = []

    def denied(src, dst):
        if dst == main:
            attempts.append(src)
            raise PermissionError("read-only")
        return replace(src, dst)

    sleep = Mock()
    monkeypatch.setattr(storage.os, "replace", denied)
    monkeypatch.setattr(storage.time, "sleep", sleep)
    log = Mock()
    assert not writer(tmp_path, log)(new)
    assert len(attempts) == 12 and sleep.call_count == 11
    assert json.loads(main.read_text()) == old
    assert (tmp_path / "sample.json.bak1").read_bytes() == b"prior bytes"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["sample.json", "sample.json.bak1"]
    assert "PermissionError" in log.call_args.args[0]


@pytest.mark.parametrize("kind", ["symlink", "future"])
def test_successful_main_write_retains_staged_old_main_when_backup_is_unsafe(tmp_path, kind):
    main = tmp_path / "sample.json"
    backup = tmp_path / "sample.json.bak1"
    protected = tmp_path / "protected"
    protected.write_bytes(b"do not alter")
    old, new = task(channel_title="old"), task(channel_title="new")
    disk(main, old)
    if kind == "symlink":
        make_link(backup, protected)
    else:
        disk(backup, task(schema_version=2))
    backup_before = backup.read_bytes()
    log = Mock()
    assert writer(tmp_path, log)(new)
    assert json.loads(main.read_text()) == new and backup.read_bytes() == backup_before
    assert protected.read_bytes() == b"do not alter"
    staged = list(tmp_path.glob("sample.json.previous-*"))
    assert len(staged) == 1 and json.loads(staged[0].read_text()) == old
    assert "rotate_error" in log.call_args.args[0]


def test_corrupt_main_is_not_silently_replaced_and_update_never_follows_symlink(tmp_path):
    main = tmp_path / "sample.json"
    main.write_bytes(b"malformed-json")
    log = Mock()
    assert not writer(tmp_path, log)(task())
    assert main.read_bytes() == b"malformed-json"
    assert "parse_error" in log.call_args.args[0]
    protected = tmp_path / "protected"
    main.rename(protected)
    make_link(main, protected)
    assert not writer(tmp_path, log)(task())
    assert loader(tmp_path, log)("sample") is None
    assert "reparse_point" in log.call_args.args[0]
    assert protected.read_bytes() == b"malformed-json" and main.is_symlink()


@pytest.mark.parametrize("payload,reason", [
    ({"id": "sample", "items": [], "schema_version": True}, "invalid_version"),
    ({"id": "sample", "items": [], "schema_version": 0}, "incompatible_version"),
    ({"id": "sample", "items": [], "params": "not a mapping"}, "invalid_header"),
])
def test_invalid_payload_reports_schema_or_header_problem(tmp_path, payload, reason):
    path = tmp_path / "sample.json"
    disk(path, payload)
    obj, why, _detail, raw = storage._read_task_payload(path, "sample", schema_version=1)
    assert obj is None and why == reason and raw == path.read_bytes()


def test_recovery_ignores_missing_and_link_backups_and_preserves_exact_damaged_bytes(tmp_path):
    path = tmp_path / "sample.json"
    malformed = b"corrupt\x01\x02"
    path.write_bytes(malformed)
    protected = tmp_path / "protected"
    disk(protected, task(channel_title="do not recover from link"))
    make_link(tmp_path / "sample.json.bak2", protected)
    current = task(channel_title="legitimate backup")
    disk(tmp_path / "sample.json.bak3", current)
    log = Mock()
    assert loader(tmp_path, log)("sample") == current
    assert json.loads(path.read_text()) == current
    assert [p.read_bytes() for p in tmp_path.glob("sample.json.corrupt-*")] == [malformed]
    assert any("source=.bak2 reason=reparse_point" in c.args[0] for c in log.call_args_list)


def test_missing_tasks_not_resurrected_and_directory_listing_omits_bad_entries(tmp_path):
    empty_root = tmp_path / "not-created"
    forbidden = Mock(side_effect=AssertionError("unexpected task read"))
    assert storage.load_tasks(root=empty_root, load_path=forbidden) == []
    assert storage.load_task("../escaped", root=tmp_path, load_path=forbidden) is None
    assert storage.load_task("missing", root=tmp_path, load_path=forbidden) is None
    forbidden.assert_not_called()
    log = Mock()
    disk(tmp_path / "a.json", task(tid="a"))
    disk(tmp_path / "c.json", task(tid="c"))
    (tmp_path / "b.json").write_bytes(b"malformed")
    load = loader(tmp_path, log)
    rows = storage.load_tasks(root=tmp_path, load_path=lambda _path, tid: load(tid))
    assert [row["id"] for row in rows] == ["c", "a"]
    assert any("recovery_unavailable id=b" in c.args[0] for c in log.call_args_list)


def test_windows_filesystem_without_hardlinks_uses_no_overwrite_rename(tmp_path, monkeypatch):
    from types import SimpleNamespace
    main = tmp_path / "sample.json"
    calls = []

    def no_links(src, dst):
        assert dst == main and src.is_file()
        raise OSError("filesystem does not support hard links")

    def windows_rename(src, dst):
        # Simulate Windows rename semantics portably: refuse occupied destinations.
        calls.append((src, dst))
        if dst.exists():
            raise FileExistsError(dst)
        src.rename(dst)

    monkeypatch.setattr(storage, "os", SimpleNamespace(
        name="nt", link=no_links, rename=windows_rename, fsync=storage.os.fsync,
    ))
    log = Mock()
    exists = lambda _tid: False
    assert storage.create_task(task(channel_title="first"), root=tmp_path, exists=exists, log=log)
    assert not storage.create_task(task(channel_title="second"), root=tmp_path, exists=exists, log=log)
    assert len(calls) == 2 and json.loads(main.read_text())["channel_title"] == "first"
    assert [p.name for p in tmp_path.iterdir()] == ["sample.json"]


def test_transient_sharing_violation_retries_before_publishing(tmp_path, monkeypatch):
    main = tmp_path / "sample.json"
    replace = storage.os.replace
    sleep = Mock()
    attempts = []

    def once(src, dst):
        if dst == main:
            attempts.append(src)
            if len(attempts) == 1:
                raise PermissionError("temporary sharing violation")
        return replace(src, dst)

    monkeypatch.setattr(storage.os, "replace", once)
    monkeypatch.setattr(storage.time, "sleep", sleep)
    payload = task(channel_title="published after retry")
    assert writer(tmp_path, Mock())(payload)
    assert json.loads(main.read_text()) == payload
    sleep.assert_called_once_with(0.025)
