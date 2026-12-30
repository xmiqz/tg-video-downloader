"""Per-process work admission and per-download adaptive parallelism."""
from __future__ import annotations

import asyncio
import contextvars
import functools
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor


class Busy(Exception):
    """The operation was not submitted. The caller may try again later."""


class BoundedPool:
    """Charge capacity until the worker finishes, even on client disconnect."""

    def __init__(self, name, workers, backlog):
        self._slots = threading.BoundedSemaphore(workers + backlog)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"tvd-{name}")

    async def run(self, func, *args, **kwargs):
        if not self._slots.acquire(blocking=False):
            raise Busy
        try:
            work = functools.partial(func, *args, **kwargs)
            future = self._pool.submit(contextvars.copy_context().run, work)
        except BaseException:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        return await asyncio.wrap_future(future)

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)


class ExecutionLanes:
    # A blocked file share or slow account must not starve abort/status RPCs.
    LIMITS = (("io", 8, 16), ("network", 4, 8), ("cpu", 2, 4),
              ("external", 2, 4), ("urgent", 2, 6), ("control", 2, 4))

    def __init__(self):
        self.pools = {name: BoundedPool(name, workers, backlog)
                      for name, workers, backlog in self.LIMITS}

    async def rpc(self, method, handler, params):
        if method in {"job_cancel", "job_state", "jobs_state", "active_states",
                      "abort_task", "item_action", "preview_cancel", "qr_login_cancel"}:
            lane = "urgent"
        elif method in {"browse_smb_folders", "wallpaper_refresh", "choose_folder",
                        "open_item_file", "open_folder", "open_editor"}:
            lane = "external"
        elif method in {"export_tasks", "import_tasks"}:
            lane = "cpu"
        elif (method.startswith(("account_", "qr_login_"))
              or method in {"connect", "logout", "send_code", "verify_code",
                            "verify_password", "start_download", "resume_task"}):
            lane = "network"
        else:
            lane = "io"
        return await self.pools[lane].run(handler, *params)

    def close(self):
        for pool in self.pools.values():
            pool.close()


class AdaptiveSlots:
    """Single-loop admission gate. Shrinking never interrupts an active item."""

    def __init__(self, maximum, *, adaptive=True, low_space=False):
        self.maximum = max(1, min(maximum, 8))
        self.adaptive = adaptive
        self.limit = 1 if low_space and adaptive else self.maximum
        self.low_space = low_space
        self.running = 0
        self._changed = asyncio.Event()
        self._failures = deque(maxlen=6)
        self._baseline = 0
        self._slow = 0
        self._healthy = 0

    async def acquire(self):
        while self.running >= self.limit:
            self._changed.clear()
            await self._changed.wait()
        self.running += 1
        return True

    def release(self):
        if not self.running:
            raise RuntimeError("unbalanced worker admission")
        self.running -= 1
        self._changed.set()

    def observe(self, *, failed, queue, samples):
        if not self.adaptive or self.low_space or self.maximum == 1:
            return
        self._failures.append(failed)
        # Use actual transferred bytes within one generation, excluding resume
        # seeds, skips, pauses, tiny intervals and synthetic completion bytes.
        if failed:
            self._slow = self._healthy = 0
        else:
            self._healthy += 1
            if len(samples) >= 2:
                elapsed = samples[-1][0] - samples[0][0]
                size = samples[-1][1] - samples[0][1]
                if elapsed >= 1 and size > 0:
                    rate = size / elapsed
                    if self._baseline and rate < self._baseline * 0.4:
                        self._slow += 1
                        self._healthy = 0
                    else:
                        self._slow = 0
                    self._baseline = (0.8 * self._baseline + 0.2 * rate
                                      if self._baseline else rate)
        if sum(self._failures) >= 2 or self._slow >= 2:
            self.limit = max(1, self.limit // 2)
            self._failures.clear()
            self._baseline = self._slow = self._healthy = 0
        elif self._healthy >= 3 and queue >= self.limit and self.limit < self.maximum:
            self.limit += 1
            self._healthy = 0
            self._changed.set()
