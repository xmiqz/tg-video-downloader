"""Verify local bytes and bounded retry semantics with a fake upstream."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import tg_video_dl as core


def item_for(dest, size=5):
    return dict(msg=SimpleNamespace(id=1, media=object()), name=dest.name, size=size)


def test_large_transfer_keeps_completed_payload_if_identity_commit_fails(monkeypatch, tmp_path):
    dest = tmp_path / "clip.bin"
    parallel = AsyncMock(side_effect=lambda _c, _i, path, _ctl, _s: Path(path).write_bytes(b"completed payload"))
    simple = AsyncMock()
    metadata = Mock(return_value=False)
    monkeypatch.setattr(core, "parallel_download", parallel)
    monkeypatch.setattr(core, "simple_download", simple)
    monkeypatch.setattr(core, "_write_download_metadata", metadata)
    result = asyncio.run(core.download_one(object(), item_for(dest, 5 * 1024**2), str(dest), None))
    assert result[0] == "fail" and "身份校验记录写入失败" in result[1]
    assert dest.read_bytes() == b"completed payload"
    parallel.assert_awaited_once()
    simple.assert_not_awaited()
    metadata.assert_called_once()


def test_orphaned_identity_blocks_retry_without_touching_record(monkeypatch, tmp_path):
    dest = tmp_path / "clip.bin"
    _, orphan = core._download_meta_paths(dest)
    orphan.parent.mkdir()
    orphan.write_bytes(b"stale metadata fixture")
    simple = AsyncMock()
    monkeypatch.setattr(core, "simple_download", simple)
    result = asyncio.run(core.download_one(object(), item_for(dest), str(dest), None))
    assert result[0] == "fail" and "孤立记录" in result[1]
    assert orphan.read_bytes() == b"stale metadata fixture"
    assert not dest.exists()
    simple.assert_not_awaited()


def test_sessionless_flood_wait_retries_with_server_delay(monkeypatch, tmp_path):
    class Flood(Exception):
        seconds = 7
    dest = tmp_path / "clip.bin"
    attempts = []
    async def transfer(_client, _item, path, _ctl, _state):
        attempts.append(path)
        if len(attempts) == 1:
            raise Flood()
        Path(path).write_bytes(b"media")
    wait = AsyncMock()
    monkeypatch.setattr(core, "FloodWaitError", Flood)
    monkeypatch.setattr(core, "simple_download", transfer)
    monkeypatch.setattr(core, "_RETRY_SLEEP", wait)
    assert asyncio.run(core.download_one(object(), item_for(dest), str(dest), None)) == "ok"
    assert attempts == [str(dest), str(dest)]
    wait.assert_awaited_once_with(8)
    assert dest.read_bytes() == b"media"


def test_skip_removes_owned_partial_artifacts_but_preserves_other_file(monkeypatch, tmp_path):
    dest = tmp_path / "clip.bin"
    partials = [tmp_path / ("clip.bin" + suffix) for suffix in (".dl", ".dl.meta", ".dl.part0.done")]
    for partial in partials:
        partial.write_bytes(b"partial")
    other = tmp_path / "other.dl"
    other.write_bytes(b"other")
    monkeypatch.setattr(core, "simple_download", AsyncMock(side_effect=core.SkipFile()))
    assert asyncio.run(core.download_one(object(), item_for(dest), str(dest), None)) == "skipped"
    assert all(not partial.exists() for partial in partials)
    assert other.read_bytes() == b"other"
