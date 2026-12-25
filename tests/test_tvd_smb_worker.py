from __future__ import annotations

import multiprocessing
import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event, Thread

from tvd_smb import SmbProbeStatus
from tvd_smb_worker import BoundedSmbProbeWorker, SmbWorkerOutcome

APPROVED = "smb-" + "a" * 32


def _happy_probe(_id, scratch):
    staged = scratch / "fixture.tmp"
    try:
        with staged.open("xb") as file:
            file.write(b"synthetic")
        return (
            SmbProbeStatus.WRITABLE
            if staged.read_bytes() == b"synthetic" else SmbProbeStatus.VERIFY_FAILED
        )
    finally:
        staged.unlink()


def _stalling_writer(_id, scratch):
    (scratch / "started.pid").write_text(str(os.getpid()), encoding="ascii")
    with (scratch / "heartbeat").open("ab", buffering=0) as output:
        while True:
            output.write(b"fixture")
            time.sleep(.025)


def _raising_probe(_id, _scratch):
    raise RuntimeError("offline-private-fixture")


def _bad_result(_id, _scratch):
    return {"invalid": "offline-private-fixture"}


def _crash(_id, _scratch):
    os._exit(17)


class TestWorker(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.scratch = Path(directory.name)

    def new_worker(self, probe, timeout=5.0):
        return BoundedSmbProbeWorker(
            {APPROVED}, probe=probe, scratch=self.scratch, timeout=timeout, reap_timeout=1.0
        )

    def test_happy_path_writes_reads_and_cleans_in_independent_process(self):
        before = {p.pid for p in multiprocessing.active_children()}
        result = self.new_worker(_happy_probe).run_probe(APPROVED)
        self.assertEqual(result, SmbWorkerOutcome(SmbProbeStatus.WRITABLE))
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_timeout_terminates_and_reaps_worker_that_was_writing(self):
        duration = 2.5
        before = {p.pid for p in multiprocessing.active_children()}
        started = time.monotonic()
        result = self.new_worker(_stalling_writer, timeout=duration).run_probe(APPROVED)
        self.assertLess(time.monotonic() - started, duration + 2.0)
        self.assertEqual(result, SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, timed_out=True))
        worker_pid = int((self.scratch / "started.pid").read_text(encoding="ascii"))
        self.assertNotEqual(worker_pid, os.getpid())
        self.assertNotIn(worker_pid, {p.pid for p in multiprocessing.active_children()})
        marker = self.scratch / "heartbeat"
        content = marker.read_bytes()
        self.assertGreaterEqual(len(content), len(b"fixture"))
        time.sleep(.20)
        self.assertEqual(marker.read_bytes(), content)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_cancel_before_launch_writes_nothing(self):
        cancelled = Event()
        cancelled.set()
        result = self.new_worker(_stalling_writer).run_probe(
            APPROVED, cancel=cancelled
        )
        self.assertEqual(
            result, SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, cancelled=True)
        )
        self.assertFalse(result.timed_out)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_cancel_while_writing_reaps_before_return(self):
        cancelled = Event()
        observed_active = Event()
        heartbeat = self.scratch / "heartbeat"

        def request_cancel():
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if heartbeat.exists() and heartbeat.stat().st_size:
                    observed_active.set()
                    cancelled.set()
                    return
                time.sleep(.015)

        thread = Thread(target=request_cancel, daemon=True)
        thread.start()
        before = {p.pid for p in multiprocessing.active_children()}
        started = time.monotonic()
        result = self.new_worker(_stalling_writer, timeout=8.0).run_probe(
            APPROVED, cancel=cancelled
        )
        thread.join(1)
        self.assertTrue(observed_active.is_set())
        self.assertEqual(
            result, SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, cancelled=True)
        )
        self.assertFalse(result.timed_out)
        self.assertLess(time.monotonic() - started, 6.0)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)
        written = heartbeat.read_bytes()
        time.sleep(.20)
        self.assertEqual(heartbeat.read_bytes(), written)

    def test_cancel_rejects_non_event_without_starting_a_process(self):
        before = {p.pid for p in multiprocessing.active_children()}
        with self.assertRaisesRegex(
            TypeError, "^invalid_smb_probe_cancellation$"
        ):
            self.new_worker(_stalling_writer).run_probe(
                APPROVED, cancel=object()
            )
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_unknown_id_does_not_create_a_process_or_write(self):
        before = {p.pid for p in multiprocessing.active_children()}
        with self.assertRaisesRegex(ValueError, "^unknown_smb_destination$"):
            self.new_worker(_stalling_writer).run_probe("smb-" + "b" * 32)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_program_error_exit_failure_and_nonenum_return_are_redacted(self):
        for probe in (_raising_probe, _bad_result, _crash):
            with self.subTest(probe=probe.__name__):
                result = self.new_worker(probe).run_probe(APPROVED)
                self.assertEqual(result, SmbWorkerOutcome(SmbProbeStatus.IO_ERROR))
                self.assertNotIn("offline-private", repr(result))

    def test_injection_does_not_accept_callable_closures(self):
        def _closure(_id, _path):
            return self

        with self.assertRaisesRegex(ValueError, "^invalid_smb_worker_configuration$"):
            self.new_worker(_closure)


if __name__ == "__main__":
    unittest.main()
