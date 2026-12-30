"""Single-use, process-local delivery of completed Unix desktop video copies."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import BinaryIO


LIFETIME = 300


@contextlib.contextmanager
def _destination():
    """Pin every directory before descending. No client path is accepted."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with contextlib.ExitStack() as stack:
        directory = os.open(Path.home(), flags)
        stack.callback(os.close, directory)
        for part in ("Downloads", "TVD"):
            try:
                os.mkdir(part, mode=0o700, dir_fd=directory)
            except FileExistsError:
                pass
            directory = os.open(part, flags, dir_fd=directory)
            stack.callback(os.close, directory)
            stat = os.fstat(directory)
            if stat.st_uid != os.geteuid() or stat.st_mode & 0o022:
                raise PermissionError
        yield directory


def _publish(source, size):
    """Publish a complete file with link(2), which never replaces a sibling."""
    filename = time.strftime("TVD-%Y%m%d-%H%M%S-") + secrets.token_hex(5) + ".2x.mp4"
    temporary = ".tvd-" + secrets.token_hex(16) + ".part"
    with _destination() as directory:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(temporary, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as output:
                source.seek(0)
                remaining = size
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk or output.write(chunk) != len(chunk):
                        raise OSError("Incomplete video copy")
                    remaining -= len(chunk)
                output.flush()
                os.fsync(output.fileno())
            os.link(temporary, filename, src_dir_fd=directory,
                    dst_dir_fd=directory, follow_symlinks=False)
        finally:
            # Once link() succeeded, an unlink error must not offer the user
            # another save of the same completed video.
            with contextlib.suppress(OSError):
                os.unlink(temporary, dir_fd=directory)
    return "~/Downloads/TVD/" + filename


def _action(raw):
    pairs = json.loads(raw.decode("utf-8"), object_pairs_hook=list)
    if not (isinstance(pairs, list) and len(pairs) == 2
            and all(isinstance(p, tuple) for p in pairs)):
        raise ValueError
    data = dict(pairs)
    ticket = data.get("ticket")
    if (set(data) != {"operation", "ticket"} or data["operation"] not in ("save", "discard")
            or not isinstance(ticket, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket)):
        raise ValueError
    return data["operation"], ticket


@dataclass
class _Ready:
    owner: str
    ticket: str
    file: BinaryIO
    size: int
    deadline: float
    timer: threading.Timer

    def close(self):
        self.timer.cancel()
        self.file.close()


class NativeCopies:
    """Keep at most one pending result and one explicit save per desktop."""
    def __init__(self):
        self.lock = threading.Condition()
        self.pending = None
        self.closed = False
        self.saving = None

    def _expire(self, ticket):
        with self.lock:
            if self.pending and self.pending.ticket == ticket:
                self.pending.close()
                self.pending = None

    def close(self, on_wait=None):
        with self.lock:
            self.closed = True
            if self.saving and on_wait:
                with contextlib.suppress(OSError):
                    on_wait()
            self.lock.wait_for(lambda: self.saving is None)
            if self.pending:
                self.pending.close()
                self.pending = None

    def stage(self, owner, result):
        # Only the service can supply a finished CopyFile. Retain a descriptor
        # to its anonymous temporary file, releasing the encoder slot at once.
        result.file.flush()
        fd = result.file.fileno()
        if not result.size or os.fstat(fd).st_size != result.size:
            raise OSError("Incomplete video copy")
        ticket = secrets.token_urlsafe(32)
        timer = threading.Timer(LIFETIME, self._expire, args=(ticket,))
        timer.daemon = True
        with self.lock:
            if self.closed:
                raise OSError("Desktop closed")
            candidate = _Ready(owner, ticket, os.fdopen(os.dup(fd), "rb"), result.size,
                               time.monotonic() + LIFETIME, timer)
            try:
                timer.start()
            except RuntimeError:
                candidate.close()
                raise OSError("Cannot schedule expiry") from None
            if self.pending:
                self.pending.close()
            self.pending = candidate
        return {"ok": True, "native_copy": ticket, "expires_in": LIFETIME}

    def finish(self, owner, raw):
        action, ticket = _action(raw)
        with self.lock:
            ready = self.pending
            if (self.closed or not ready or ready is self.saving or ready.owner != owner
                    or not secrets.compare_digest(ready.ticket, ticket)):
                raise KeyError
            if time.monotonic() >= ready.deadline:
                self.pending = None
                ready.close()
                raise KeyError
            if action == "discard":
                self.pending = None
                ready.close()
                return {"ok": True}
            if self.saving:
                raise BlockingIOError
            # The timer or a later generation can retire the original handle
            # while a slow disk finishes this explicitly requested save.
            source = os.fdopen(os.dup(ready.file.fileno()), "rb")
            self.saving = ready
        saved = None
        try:
            with source:
                saved = _publish(source, ready.size)
            return {"ok": True, "saved": saved}
        finally:
            with self.lock:
                self.saving = None
                self.lock.notify_all()
                # A failed write can be retried until the original deadline.
                # Do not resurrect a discarded, expired or replaced result.
                if self.pending is ready and (saved or self.closed or time.monotonic() >= ready.deadline):
                    self.pending = None
                    ready.close()
