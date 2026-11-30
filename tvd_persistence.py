"""Ordered coalescing JSON writer with instance-owned lifecycle and state."""
import copy as _copy
import threading
import time


class PersistenceWriter:
    """Single writer; I/O and deletion share one lock, then queue lock."""

    def __init__(self, *, write_one, debounce_secs, max_wait_secs,
                 scope=lambda: None):
        self.write_one = write_one
        self.debounce_secs = debounce_secs
        self.max_wait_secs = max_wait_secs
        self.scope = scope
        self.lock = threading.Lock()
        self.io_lock = threading.RLock()
        self.pending = {}
        self.window = {}
        self.written = {}
        self.written_ok = {}
        self.deleted = set()
        self.failures = {}
        self.seq = 0
        self.replace_count = 0
        self.thread = None
        self.stop = threading.Event()
        self.cond = threading.Condition(self.lock)
        self.exiting = False

    def log(self, msg):
        if not self.exiting:
            print(f"[persist] {msg}", flush=True)

    def snapshot(self, task):
        return _copy.deepcopy(task)

    def _deleted(self, tid):
        # Caller holds queue lock.
        return (self.scope(), tid) in self.deleted

    def is_deleted(self, tid):
        with self.lock:
            return self._deleted(tid)

    def delete(self, tid, remove):
        """Serialize deletion with in-flight writes; cancel queued snapshots.

        A successful delete retires the ID for this process/data directory.
        A failed delete leaves the queue and the previous lifecycle intact.
        """
        with self.io_lock:
            if not remove():
                return False
            with self.cond:
                self.deleted.add((self.scope(), tid))
                self.pending.pop(tid, None)
                self.window.pop(tid, None)
                self.failures.pop(tid, None)
                self.cond.notify_all()
            return True

    def _ensure_writer_locked(self):
        if self.stop.is_set() or self.exiting:
            return False
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(
                target=self.writer_main, name="t21-persist-writer", daemon=True)
            self.thread.start()
        return True

    def ensure_writer(self):
        with self.lock:
            return self._ensure_writer_locked()

    def _enqueue(self, task, force):
        try:
            tid = task["id"]
            snap = self.snapshot(task)
        except Exception as exc:
            self.log(f"snapshot_error exc={type(exc).__name__}")
            return False
        with self.cond:
            if self._deleted(tid) or not self._ensure_writer_locked():
                return False
            self.seq += 1
            seq = self.seq
            now = time.monotonic()
            previous = self.pending.get(tid)
            cold = now >= self.window.get(tid, 0)
            # A later coalesced update must not downgrade a waiting force write.
            urgent = force or cold or bool(previous and previous[2])
            self.pending[tid] = (snap, seq, urgent)
            self.failures.pop(tid, None)
            if force:
                self.window[tid] = now
            elif cold:
                self.window[tid] = now + self.debounce_secs()
            self.cond.notify_all()
        if force or cold:
            result = self.wait_seq(tid, seq)
            return result if force else None
        return None

    def coalesce(self, task):
        return self._enqueue(task, False)

    def force(self, task):
        return self._enqueue(task, True)

    def wait_seq(self, tid, seq):
        with self.cond:
            deadline = time.monotonic() + self.max_wait_secs() * 2 + 2.0
            while True:
                if self._deleted(tid):
                    return False
                if self.written.get(tid, -1) >= seq:
                    return bool(self.written_ok.get(tid, False))
                if self.stop.is_set():
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.cond.wait(remaining)

    def writer_main(self):
        while True:
            with self.cond:
                while True:
                    now = time.monotonic()
                    stopping = self.stop.is_set()
                    ready = [tid for tid, (_, _, force) in self.pending.items()
                             if stopping or force or now >= self.window.get(tid, 0)]
                    if ready or stopping:
                        break
                    self.cond.wait(0.05)
                if not ready and stopping:
                    return
                batch = [(tid, self.pending.pop(tid)) for tid in ready]
            for tid, (snap, seq, force) in batch:
                with self.io_lock:
                    with self.cond:
                        if self._deleted(tid):
                            continue
                        # A newer request may have arrived while this batch
                        # was waiting for the I/O lock.
                        newer = self.pending.get(tid)
                        if newer is not None and newer[1] > seq:
                            if force and not newer[2]:
                                self.pending[tid] = (newer[0], newer[1], True)
                            self.cond.notify_all()
                            continue
                    try:
                        ok = bool(self.write_one(snap, force))
                    except Exception as exc:
                        self.log(f"writer_error id={tid} exc={type(exc).__name__}")
                        ok = False
                    with self.cond:
                        self.written[tid] = seq
                        self.written_ok[tid] = ok
                        cur = self.pending.get(tid)
                        if ok:
                            self.failures.pop(tid, None)
                        elif cur is None and not self.stop.is_set():
                            attempts = self.failures.get(tid, 0) + 1
                            self.failures[tid] = attempts
                            if attempts < 3:
                                self.pending[tid] = (snap, seq, False)
                                self.window[tid] = (time.monotonic()
                                                    + self.debounce_secs())
                            else:
                                self.log(f"write_retry_exhausted id={tid} seq={seq}")
                        self.cond.notify_all()

    def reset(self):
        """Test-only reset; never restart while the previous writer is alive."""
        with self.cond:
            self.stop.set()
            self.pending.clear()
            self.cond.notify_all()
        if self.thread is not None:
            self.thread.join(timeout=self.max_wait_secs() + 1.0)
            if self.thread.is_alive():
                raise RuntimeError("persistence writer did not stop")
        with self.cond:
            self.pending.clear()
            self.window.clear()
            self.written.clear()
            self.written_ok.clear()
            self.deleted.clear()
            self.failures.clear()
            self.seq = 0
            self.replace_count = 0
            self.stop.clear()

    def flush_on_exit(self):
        """Drain queued snapshots once; never create a competing exit writer."""
        with self.cond:
            self.exiting = True
            self.stop.set()
            self.cond.notify_all()
        if self.thread is not None:
            self.thread.join(timeout=self.max_wait_secs() + 1.0)
