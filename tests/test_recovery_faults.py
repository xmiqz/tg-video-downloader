"""Disk-only recovery checks with synthetic files and deterministic failures."""
import asyncio
import errno
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import tg_video_dl as core
import tvd_files as files
import tvd_integrity as integrity


@pytest.mark.parametrize("size", [0, None])
@pytest.mark.parametrize("status", ["pending", "done"])
def test_reconcile_reports_only_actual_changes_for_rejected_directory(tmp_path, capsys, size, status):
    target = tmp_path / "clip.mp4"
    target.mkdir()
    member = target / "keep.bin"
    member.write_bytes(b"local file")
    item = {"msg": 1, "name": target.name, "size": size, "status": status}
    task = {"id": "sample", "channel": "sample", "folder": str(tmp_path),
            "items": [item]}
    stats = core.reconcile_task(task)
    assert stats["promote"] == 0
    assert stats["changed"] == stats["reset"] == int(status == "done")
    assert item["status"] == "pending"
    assert member.read_bytes() == b"local file"
    assert core.reconcile_task(task)["changed"] == 0
    output = capsys.readouterr().out
    assert "reject_target" in output and str(target) not in output


@pytest.mark.parametrize("failure", [PermissionError(errno.EACCES, "denied"),
                                     OSError(errno.ENOSPC, "full")])
def test_metadata_sync_failure_leaves_media_and_no_incomplete_record(tmp_path, monkeypatch, failure):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"media")
    meta_dir, meta_path = integrity._download_meta_paths(target)
    digest = integrity._sha256_file(target)

    def fail_sync(_fd):
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(integrity.os, "fsync", fail_sync)
        with pytest.raises(OSError) as error:
            core._write_download_metadata(target, {"size": 5}, digest)
    assert error.value.errno == failure.errno
    assert not meta_path.exists() and not list(meta_dir.iterdir())
    assert target.read_bytes() == b"media"
    assert core._write_download_metadata(target, {"size": 5}, digest)
    assert json.loads(meta_path.read_text(encoding="utf-8"))["sha256"] == digest


@pytest.mark.parametrize("record", [[], {"version": 0}, {"version": 1, "identity": []},
                                    {"version": 1, "identity": {}, "sha256": False},
                                    {"version": 1, "identity": {}, "sha256": "f" * 63}])
def test_malformed_metadata_never_trusted(tmp_path, record):
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    assert integrity._read_download_metadata(path) is None


def test_structured_metadata_with_wrong_size_does_not_read_media(tmp_path, monkeypatch):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"media")
    item = {"msg": SimpleNamespace(id=1), "size": 100, "name": target.name}
    identity = core._download_identity(item, {}, target)
    assert core._write_download_metadata(target, identity, "0" * 64)

    def unexpected_read(_target):
        pytest.fail("size mismatch must not read media for hashing")

    monkeypatch.setattr(core, "_sha256_file", unexpected_read)
    assert not asyncio.run(core._existing_download_matches(target, item, {}))
    assert target.read_bytes() == b"media"


def test_reconcile_permission_denial_leaves_marker_and_retry_repairs(tmp_path, monkeypatch):
    work = tmp_path / "clip.mp4.dl"
    work.write_bytes(b"1234")
    meta = tmp_path / "clip.mp4.dl.meta"
    meta.write_text("{}", encoding="utf-8")  # not a valid generation manifest
    marker = tmp_path / "clip.mp4.dl.part0.done"
    marker.write_bytes(b"stale")
    item = {"msg": 1, "name": "clip.mp4", "size": 4, "status": "pending"}
    task = {"id": "sample", "channel": "sample", "folder": str(tmp_path), "items": [item]}
    real_remove = os.remove

    def refuse_marker(path, *args, **kwargs):
        if Path(path) == marker:
            raise PermissionError(errno.EACCES, "busy")
        return real_remove(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "remove", refuse_marker)
        assert core._reconcile_artifacts(tmp_path, item, finished_ok=False, task=task) == (0, 0, 0, 1)
    assert marker.read_bytes() == b"stale" and not meta.exists()
    assert work.read_bytes() == b"1234"
    assert core._reconcile_artifacts(tmp_path, item, finished_ok=False, task=task) == (1, 0, 0, 0)
    assert not marker.exists() and work.read_bytes() == b"1234"


def test_folder_copy_enospc_keeps_sources_and_supports_retry(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    names = ["a.mp4", "b.mp4"]
    for name in names:
        (old / name).write_bytes(name.encode())
    task = {"id": "sample", "folder": str(old),
            "items": [{"name": name, "size": len(name)} for name in names]}
    saves, moving = [], set()
    monkeypatch.setenv("TG_T50_FORCE_COPY", "1")
    monkeypatch.delenv("TG_T50_FAIL_AT", raising=False)

    def run(copy):
        return files.change_folder(
            task, str(new), True, norm_dir=files._norm_dir,
            save_task=lambda task, **_kw: saves.append(task["folder"]),
            move_lock=threading.Lock(), moving_tasks=moving,
            plan_move_files=lambda task, path: files.plan_move_files(
                task, path, norm_dir=files._norm_dir),
            copy_file_chunked=copy)

    def copy_until_full(src, tmp, report):
        if Path(src).name == "b.mp4":
            Path(tmp).write_bytes(b"partial")
            report(2)
            raise OSError(errno.ENOSPC, "full")
        files.copy_file_chunked(src, tmp, report, chunk_size=2)

    result = run(copy_until_full)
    assert not result["ok"] and result["moved"] == ["a.mp4"] and result["pending"] == ["b.mp4"]
    assert not saves and not moving and Path(task["folder"]) == old
    assert (old / "b.mp4").read_bytes() == b"b.mp4"
    assert (new / "a.mp4").read_bytes() == b"a.mp4"
    assert not (new / "b.mp4").exists() and not (new / "b.mp4.t50tmp").exists()
    assert run(lambda src, dst, report: files.copy_file_chunked(
        src, dst, report, chunk_size=2))["ok"]
    assert [Path(folder) for folder in saves] == [new]
    assert not list(old.iterdir()) and not moving
    assert [(new / name).read_bytes() for name in names] == [name.encode() for name in names]


@pytest.mark.parametrize(
    ("scenario", "attempts", "refreshes", "delays", "outcome"),
    [("success-without-retries", 2, 1, [], "ok"),
     ("refresh-cap", 3, 2, [], "fail"),
     ("refresh-timeout", 2, 1, [3], "ok"),
     ("refresh-permanent-failure", 1, 1, [], "fail")])
def test_download_reference_refresh_budget_is_separate(
    tmp_path, monkeypatch, scenario, attempts, refreshes, delays, outcome
):
    from unittest.mock import AsyncMock

    class ExpiredReference(Exception):
        pass

    target = tmp_path / "clip.mp4"
    item = {"msg": SimpleNamespace(id=1), "name": target.name, "size": 5}
    mon = SimpleNamespace(error=AsyncMock(), set_phase=AsyncMock())
    state = {"monitor": mon, "session": SimpleNamespace(task={
        "id": "sample", "channel": "sample", "folder": str(tmp_path),
        "params": {"retries": 2 if scenario == "refresh-timeout" else 0},
    })}
    calls = []
    retry_sleep = AsyncMock()

    async def fetch(_client, _item, path, _ctl, _state):
        calls.append(path)
        if len(calls) == 1 or scenario == "refresh-cap":
            raise ExpiredReference()
        Path(path).write_bytes(b"media")

    async def refresh(_client, session, actual_item):
        assert session is state["session"] and actual_item is item
        if scenario == "refresh-timeout":
            raise TimeoutError("synthetic timeout")
        if scenario == "refresh-permanent-failure":
            raise core.DeterministicDownloadError("synthetic terminal error")

    refresh_record = AsyncMock(side_effect=refresh)
    monkeypatch.setattr(core, "FILE_REFRESH_MAX", 2)
    monkeypatch.setattr(core, "FileReferenceExpiredError", ExpiredReference)
    monkeypatch.setattr(core, "simple_download", fetch)
    monkeypatch.setattr(core, "refresh_record", refresh_record)
    monkeypatch.setattr(core, "_RETRY_SLEEP", retry_sleep)
    result = asyncio.run(core.download_one(object(), item, str(target), None, state))

    assert len(calls) == attempts and refresh_record.await_count == refreshes
    assert [entry.args[0] for entry in retry_sleep.await_args_list] == delays
    assert sum(entry.args[0] == "refreshing" for entry in mon.set_phase.await_args_list) == refreshes
    if outcome == "ok":
        assert result == "ok" and target.read_bytes() == b"media"
        assert asyncio.run(core._existing_download_matches(target, item, state))
    else:
        assert result[0] == "fail" and not target.exists()
        assert not integrity._download_meta_paths(target)[1].exists()


def test_download_reports_failed_identity_write_without_losing_media(tmp_path, monkeypatch):
    target = tmp_path / "clip.mp4"
    item = {"msg": SimpleNamespace(id=1), "name": target.name, "size": 5}

    async def fetch(_client, _item, path, _ctl, _state):
        Path(path).write_bytes(b"media")

    def cannot_write_metadata(*_args):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(core, "simple_download", fetch)
    monkeypatch.setattr(core, "_write_download_metadata", cannot_write_metadata)
    result = asyncio.run(core.download_one(object(), item, str(target), None))
    assert result[0] == "fail" and "身份校验记录写入失败" in result[1]
    assert target.read_bytes() == b"media"
