import io
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor

import pytest

from tvd_smb_delivery import (
    DeliveryStatus, SmbPublishReviewRequired, deliver_staged_file,
    record_publish_intent, require_unattempted_publish, _intent_path,
)


class Remote:
    def __init__(self, *, corrupt=False, lose_response=False):
        self.corrupt, self.lose_response = corrupt, lose_response
        self.final, self.publish_calls = None, 0

    @contextmanager
    def create_exclusive(self, name):
        with io.BytesIO() as buf:
            yield buf
            self.staged = buf.getvalue()

    def open_read(self, name):
        return io.BytesIO(b"bad" if self.corrupt else self.staged)

    def publish_exclusive(self, pending, final):
        self.publish_calls += 1
        self.final = self.staged
        if self.lose_response:
            raise OSError("synthetic lost response after rename")

    def remove(self, name):
        self.staged = None


def test_readback_failure_remains_retryable(tmp_path):
    file = tmp_path / "sample.mp4"
    file.write_bytes(b"synthetic")
    remote = Remote(corrupt=True)
    with file.open("rb") as handle:
        assert deliver_staged_file(remote, handle, file.name, cancelled=lambda: False,
            before_publish=lambda: record_publish_intent(file)) is DeliveryStatus.VERIFY_FAILED
    require_unattempted_publish(file)
    assert remote.publish_calls == 0


def test_lost_ack_persists_across_new_process_and_no_second_publish(tmp_path):
    import subprocess
    import sys

    file = tmp_path / "sample.mp4"
    file.write_bytes(b"synthetic")
    remote = Remote(lose_response=True)
    with file.open("rb") as handle:
        assert deliver_staged_file(remote, handle, file.name, cancelled=lambda: False,
            before_publish=lambda: record_publish_intent(file)) is DeliveryStatus.IO_ERROR
    assert remote.final == file.read_bytes()
    code = (
        "from pathlib import Path; from tvd_smb_delivery import "
        "require_unattempted_publish, SmbPublishReviewRequired\n"
        "import sys\n"
        "try: require_unattempted_publish(Path(sys.argv[1]))\n"
        "except SmbPublishReviewRequired: sys.exit(31)\n"
        "sys.exit(0)"
    )
    p = subprocess.run([sys.executable, "-c", code, str(file)], capture_output=True, timeout=8)
    assert p.returncode == 31 and not p.stdout and not p.stderr
    with file.open("rb") as handle:
        assert deliver_staged_file(remote, handle, file.name, cancelled=lambda: False,
            before_publish=lambda: record_publish_intent(file)) is DeliveryStatus.IO_ERROR
    assert remote.publish_calls == 1


def test_exclusive_marker_and_empty_marker_block_reentry(tmp_path):
    file = tmp_path / "sample.mp4"
    def try_write():
        try:
            record_publish_intent(file)
            return True
        except SmbPublishReviewRequired:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(lambda _: try_write(), range(8))) == 1
    _intent_path(file).write_bytes(b"")
    with pytest.raises(SmbPublishReviewRequired):
        require_unattempted_publish(file)


def test_local_journal_failure_stops_before_rename(tmp_path, monkeypatch):
    import tvd_smb_delivery as module
    file = tmp_path / "sample.mp4"
    file.write_bytes(b"synthetic")
    def fail_fsync(_):
        raise OSError("disk full")
    monkeypatch.setattr(module.os, "fsync", fail_fsync)
    remote = Remote()
    with file.open("rb") as handle:
        assert deliver_staged_file(remote, handle, file.name, cancelled=lambda: False,
            before_publish=lambda: record_publish_intent(file)) is DeliveryStatus.IO_ERROR
    assert remote.publish_calls == 0
    assert file.read_bytes() == b"synthetic"


def test_download_retains_specific_review_state_and_local_spool(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from tvd_download import _deliver_verified_download
    file = tmp_path / "sample.mp4"
    file.write_bytes(b"synthetic")
    record_publish_intent(file)
    def attempt(source, *args):
        require_unattempted_publish(source)
        raise AssertionError("unexpected delivery dispatch")
    result = asyncio.run(_deliver_verified_download(file, {}, None, SimpleNamespace(deliver_verified=attempt)))
    assert result == ("fail", "SMB publish needs read-back before retry; verified local spool was kept.")
    assert file.read_bytes() == b"synthetic"


def test_cancel_after_local_intent_does_not_publish(tmp_path):
    file = tmp_path / "sample.mp4"
    file.write_bytes(b"synthetic")
    remote = Remote()
    stop = False
    def prepare():
        nonlocal stop
        record_publish_intent(file)
        stop = True
    with file.open("rb") as handle:
        assert deliver_staged_file(remote, handle, file.name, cancelled=lambda: stop,
            before_publish=prepare) is DeliveryStatus.CANCELLED
    assert remote.publish_calls == 0
    with pytest.raises(SmbPublishReviewRequired):
        require_unattempted_publish(file)
