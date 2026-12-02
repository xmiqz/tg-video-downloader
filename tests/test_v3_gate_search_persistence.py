"""Synchronize the real persistence thread at external I/O boundaries."""
import threading
from unittest.mock import Mock

import pytest

from tvd_persistence import PersistenceWriter


def new_writer(write):
    return PersistenceWriter(write_one=write, debounce_secs=lambda: 0.001,
                             max_wait_secs=lambda: 0.5)


def test_writer_retries_until_limit_and_records_failure_without_blocking_next(capsys):
    writes = []
    failed_thrice = threading.Event()

    def write(data, urgent):
        writes.append((data["id"], urgent))
        if data["id"] == "permanent":
            if sum(tid == "permanent" for tid, _urgent in writes) == 3:
                failed_thrice.set()
            return False
        return True

    writer = new_writer(write)
    try:
        assert not writer.force({"id": "permanent"})
        assert failed_thrice.wait(3)
        assert writer.force({"id": "healthy"})
        with writer.cond:
            assert writer.failures["permanent"] == 3
            assert writer.written_ok["permanent"] is False
            assert writer.written_ok["healthy"] is True
        assert "write_retry_exhausted id=permanent" in capsys.readouterr().out
        assert [urgent for tid, urgent in writes if tid == "permanent"] == [True, False, False]
    finally:
        writer.flush_on_exit()


def test_writer_exit_rejects_new_writes_and_suppresses_late_logging(capsys):
    write = Mock(return_value=True)
    writer = new_writer(write)
    writer.flush_on_exit()
    assert not writer.ensure_writer()
    assert not writer.force({"id": "late"})
    assert writer.wait_seq("late", 1) is False
    writer.log("must not print after shutdown")
    assert capsys.readouterr().out == ""
    write.assert_not_called()


def test_wait_respects_tombstone_and_timeout_without_starting_worker(monkeypatch):
    writer = new_writer(Mock())
    assert writer.delete("removed", lambda: True)
    assert writer.wait_seq("removed", 2) is False
    # A monotonic jump represents the deadline expiring before the next wait.
    import tvd_persistence
    mock_time = Mock()
    mock_time.monotonic.side_effect = [1, 10]
    monkeypatch.setattr(tvd_persistence, "time", mock_time)
    assert writer.wait_seq("never-enqueued", 1) is False


class WorkerGate:
    """Hold the writer between taking a queue batch and entering I/O."""
    def __init__(self):
        self.lock = threading.RLock()
        self.claimed = threading.Event()
        self.proceed = threading.Event()

    def __enter__(self):
        if threading.current_thread().name == "t21-persist-writer":
            self.claimed.set()
            if not self.proceed.wait(3):
                raise RuntimeError("test did not release writer")
        self.lock.acquire()
        return self

    def __exit__(self, *exc):
        self.lock.release()


@pytest.mark.parametrize("concurrent", ["newer", "delete"])
def test_batched_item_is_never_written_after_delete_or_newer_snapshot(concurrent):
    write = Mock(return_value=True)
    writer = PersistenceWriter(write_one=write, debounce_secs=lambda: 30,
                               max_wait_secs=lambda: 0.5)
    gate = WorkerGate()
    writer.io_lock = gate
    results = []
    submit = writer.coalesce if concurrent == "newer" else writer.force
    pending = threading.Thread(target=lambda: results.append(submit({"id": "t", "value": 1})))
    pending.start()
    try:
        assert gate.claimed.wait(3)
        if concurrent == "newer":
            assert writer.coalesce({"id": "t", "value": 2}) is None
            with writer.cond:
                assert writer.pending["t"][2] is False
        else:
            assert writer.delete("t", lambda: True)
        gate.proceed.set()
        pending.join(3)
        assert not pending.is_alive()
        if concurrent == "newer":
            write.assert_called_once_with({"id": "t", "value": 2}, True)
            assert results == [None]
            assert writer.wait_seq("t", 1) is True
        else:
            write.assert_not_called()
            assert results == [False]
            assert writer.is_deleted("t")
    finally:
        gate.proceed.set()
        pending.join(3)
        writer.flush_on_exit()
