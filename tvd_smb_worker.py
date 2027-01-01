"""Disabled-by-default process boundary for trusted owner-approved SMB probes.

No routes, vault, sockets or SMB implementation are enabled by this module.
Only a trusted startup caller can inject an importable probe. A real worker
must not spawn descendants. Packaging, vault and wire qualification remain.
"""

from __future__ import annotations

import math
import multiprocessing
import re
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from types import FunctionType
from typing import Callable

from tvd_smb import SmbProbeStatus

_DESTINATION_ID = re.compile(r"smb-[a-f0-9]{32}")
_WIRE_LIMIT = 32


@dataclass(frozen=True)
class SmbWorkerOutcome:
    status: SmbProbeStatus
    timed_out: bool = False
    cancelled: bool = False


class SmbWorkerCleanupError(RuntimeError):
    """The caller cannot safely advance until a termination is confirmed."""


def _child(send, probe, destination_id, scratch):
    try:
        value = probe(destination_id, Path(scratch))
        if not isinstance(value, SmbProbeStatus):
            value = SmbProbeStatus.IO_ERROR
    except Exception:
        value = SmbProbeStatus.IO_ERROR
    try:
        send.send_bytes(value.value.encode("ascii"))
    finally:
        send.close()


def _reap(process, timeout):
    """Terminate this single worker and prove the child is no longer alive."""
    finish = time.monotonic() + timeout
    for action in (process.terminate, process.kill):
        if not process.is_alive():
            break
        try:
            action()
        except OSError:
            pass
        process.join(max(0.0, (finish - time.monotonic()) / 2))
    if process.is_alive():
        process.join(max(0.0, finish - time.monotonic()))
    if process.is_alive():
        raise SmbWorkerCleanupError("smb_worker_could_not_be_reaped")
    process.join(0)


class BoundedSmbProbeWorker:
    """Spawn one process for a single validated operation; no arbitrary commands.

    No credential, user-supplied path, output text, callable closure or process
    configuration is accepted per request. Scratch is supplied at construction
    by the trusted host; callers own cleanup of its directory. The worker only
    receives a fixed callable, approved target ID and local scratch path.
    """

    def __init__(
        self, approved_ids: set[str], *,
        probe: Callable[[str, Path], SmbProbeStatus], scratch: Path,
        timeout: float = 10.0, reap_timeout: float = 2.0,
    ):
        if (
            len(approved_ids) > 32
            or any(not isinstance(i, str) or not _DESTINATION_ID.fullmatch(i) for i in approved_ids)
            or type(probe) is not FunctionType
            or probe.__qualname__ != probe.__name__
            or probe.__closure__ is not None
            or probe.__defaults__ is not None
            or probe.__kwdefaults__ is not None
            or type(timeout) is not float or not math.isfinite(timeout) or not 0 < timeout <= 10
            or type(reap_timeout) is not float
            or not math.isfinite(reap_timeout) or not 0 < reap_timeout <= 2
        ):
            raise ValueError("invalid_smb_worker_configuration")
        self._ids = frozenset(approved_ids)
        self._probe = probe
        candidate = Path(scratch)
        if str(candidate).startswith(("\\\\", "//")):
            raise ValueError("invalid_smb_worker_scratch")
        self._scratch = candidate.resolve(strict=True)
        if str(self._scratch).startswith(("\\\\", "//")) or not self._scratch.is_dir():
            raise ValueError("invalid_smb_worker_scratch")
        self._timeout = timeout
        self._reap_timeout = reap_timeout

    def run_probe(
        self, destination_id: str, *, cancel: Event | None = None
    ) -> SmbWorkerOutcome:
        if not isinstance(destination_id, str) or destination_id not in self._ids:
            raise ValueError("unknown_smb_destination")
        if cancel is not None and type(cancel) is not Event:
            raise TypeError("invalid_smb_probe_cancellation")
        if cancel is not None and cancel.is_set():
            return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, cancelled=True)
        context = multiprocessing.get_context("spawn")
        recv, send = context.Pipe(duplex=False)
        process = context.Process(
            target=_child,
            args=(send, self._probe, destination_id, str(self._scratch)),
            name="tvd-smb-probe",
            daemon=True,
        )
        deadline = time.monotonic() + self._timeout
        try:
            try:
                process.start()
            except Exception:
                return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR)
            send.close()
            while process.is_alive():
                if cancel is not None and cancel.is_set():
                    return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, cancelled=True)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, timed_out=True)
                process.join(
                    remaining if cancel is None else min(remaining, 0.05)
                )
            if cancel is not None and cancel.is_set():
                return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, cancelled=True)
            if time.monotonic() >= deadline:
                return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR, timed_out=True)
            if process.exitcode != 0 or not recv.poll(0):
                return SmbWorkerOutcome(SmbProbeStatus.IO_ERROR)
            try:
                result = SmbProbeStatus(recv.recv_bytes(_WIRE_LIMIT).decode("ascii"))
            except (EOFError, OSError, ValueError):
                result = SmbProbeStatus.IO_ERROR
            return SmbWorkerOutcome(result)
        finally:
            recv.close()
            send.close()
            # Includes unexpected parent exceptions, cancellation and deadline
            # expiry. Do not return a terminal result until the process is dead.
            try:
                if process.pid is not None:
                    _reap(process, self._reap_timeout)
            finally:
                if not process.is_alive():
                    process.close()
