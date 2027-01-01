"""Deliver a completed staged download to an already-authorized SMB directory.

No credentials, network discovery, or raw UNC routing. Implementations must
supply bounded I/O and atomic same-directory rename without replacement.
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from enum import Enum
from pathlib import Path
from typing import BinaryIO, Callable, ContextManager, Protocol

from tvd_smb import parse_smb_target

_CHUNK = 1024 * 1024
_TEMP = re.compile(r"\.tvd-(?:delivery|probe)-", re.I)


class DeliveryDirectory(Protocol):
    def create_exclusive(self, name: str) -> ContextManager[BinaryIO]: ...
    def open_read(self, name: str) -> ContextManager[BinaryIO]: ...
    def publish_exclusive(self, pending: str, final: str) -> None: ...
    def remove(self, name: str) -> None: ...


class DeliveryStatus(str, Enum):
    DELIVERED = "delivered"
    CONFLICT = "conflict"
    VERIFY_FAILED = "verify_failed"
    CANCELLED = "cancelled"
    IO_ERROR = "io_error"
    CLEANUP_FAILED = "cleanup_failed"
    INVALID_NAME = "invalid_name"


class _Cancelled(Exception):
    pass


class SmbPublishReviewRequired(OSError):
    """The last remote publish may already have crossed its commit point."""


def _intent_path(source: Path) -> Path:
    # One marker per local staged filename, regardless of account or target
    # changes. It contains no SMB identifiers, paths, or secrets.
    key = hashlib.sha256(os.path.normcase(source.name).encode("utf-8")).hexdigest()
    return source.with_name(f".tvd-smb-publish-{key}.intent")


def require_unattempted_publish(source: Path) -> None:
    try:
        _intent_path(source).lstat()
    except FileNotFoundError:
        return
    except OSError:
        raise SmbPublishReviewRequired("smb_publish_state_unavailable") from None
    raise SmbPublishReviewRequired("smb_publish_needs_readback")


def record_publish_intent(source: Path) -> None:
    """Exclusive persistent guard. Never clear it after ambiguous I/O."""
    try:
        fd = os.open(_intent_path(source), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"tvd smb publish intent v1\n")
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            fd = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    except OSError:
        # An empty or partial marker still prevents re-entry. No remote
        # rename is attempted if the marker cannot be recorded.
        raise SmbPublishReviewRequired("smb_publish_intent_not_recorded") from None


def deliver_staged_file(
    directory: DeliveryDirectory,
    source: BinaryIO,
    final: str,
    *,
    cancelled: Callable[[], bool],
    before_publish: Callable[[], None] | None = None,
) -> DeliveryStatus:
    """Stream, verify remote bytes, then publish; never overwrite a file."""
    if type(final) is not str or _TEMP.match(final):
        return DeliveryStatus.INVALID_NAME
    try:
        parts = parse_smb_target("\\\\test.invalid\\downloads\\" + final).directories
        if parts != (final,):
            return DeliveryStatus.INVALID_NAME
    except ValueError:
        return DeliveryStatus.INVALID_NAME
    # Set only following successful exclusive creation. Failed creates don't
    # authorize deleting a path that might belong to another writer.
    pending = f".tvd-delivery-{uuid.uuid4().hex}.tmp"
    owned = False
    result = DeliveryStatus.IO_ERROR
    source_hash = hashlib.sha256()
    size = 0

    def checkpoint() -> None:
        if cancelled():
            raise _Cancelled

    try:
        checkpoint()
        with directory.create_exclusive(pending) as output:
            owned = True
            while True:
                checkpoint()
                data = source.read(_CHUNK)
                if not data:
                    break
                if output.write(data) != len(data):
                    raise OSError("short write")
                source_hash.update(data)
                size += len(data)
            output.flush()
        remote_hash = hashlib.sha256()
        seen = 0
        with directory.open_read(pending) as remote:
            while seen <= size:
                checkpoint()
                data = remote.read(min(_CHUNK, size - seen + 1))
                if not data:
                    break
                remote_hash.update(data)
                seen += len(data)
        if seen != size or remote_hash.digest() != source_hash.digest():
            result = DeliveryStatus.VERIFY_FAILED
        else:
            checkpoint()
            if before_publish is not None:
                before_publish()
                checkpoint()
            directory.publish_exclusive(pending, final)
            owned = False
            result = DeliveryStatus.DELIVERED
    except _Cancelled:
        result = DeliveryStatus.CANCELLED
    except FileExistsError:
        result = DeliveryStatus.CONFLICT
    except OSError:
        result = DeliveryStatus.IO_ERROR
    finally:
        if owned:
            try:
                directory.remove(pending)
            except OSError:
                result = DeliveryStatus.CLEANUP_FAILED
    return result
