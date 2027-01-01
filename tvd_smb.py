"""Credential-free SMB destination and write-probe primitives for TVD.

Do not use the UNC string to open a Windows system connection. The session
behind a probe must already be bound to the configured, authorized share.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import unicodedata
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import BinaryIO, ContextManager, Protocol

_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_FORBIDDEN = frozenset('<>:"/\\|?*')
_DEVICES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}) | {
    f"{group}{suffix}" for group in ("COM", "LPT") for suffix in "123456789¹²³"
}


@dataclass(frozen=True)
class SmbTarget:
    host: str
    share: str
    directories: tuple[str, ...]

    @property
    def unc(self) -> str:
        return "\\\\" + "\\".join((self.host, self.share, *self.directories))


def parse_smb_target(value: str) -> SmbTarget:
    """Validate a Windows UNC destination without resolving its host.

    Restrict this first version to an ordinary hostname or canonical IPv4
    address on the default SMB port. Preserve the share and folder spelling.
    """
    if not isinstance(value, str) or not value.startswith("\\\\") or len(value) > 2048:
        raise ValueError("invalid_smb_target")
    host, *parts = value[2:].split("\\")
    if not parts or len(host) > 253 or not all(
        _HOST_LABEL.fullmatch(label) for label in host.split(".")
    ):
        raise ValueError("invalid_smb_host")
    if all(c in "0123456789." for c in host):
        try:
            ipaddress.IPv4Address(host)
        except ipaddress.AddressValueError:
            raise ValueError("invalid_smb_host") from None
    if re.fullmatch(r"[A-Za-z]\$", parts[0]) or parts[0].upper() in {
        "ADMIN$", "IPC$", "PRINT$",
    }:
        raise ValueError("invalid_smb_share")

    for part in parts:
        if (
            not part
            or part in {".", ".."}
            or part != part.strip()
            or part.endswith(".")
            or part.split(".", 1)[0].rstrip().upper() in _DEVICES
            or any(c in _FORBIDDEN or unicodedata.category(c).startswith("C") for c in part)
            or len(part.encode("utf-16-le")) // 2 > 255
        ):
            raise ValueError("invalid_smb_component")
    return SmbTarget(host.lower(), parts[0], tuple(parts[1:]))


def normalize_smb_subdir(value: str) -> str:
    """Return one safe share-relative path using forward slashes."""
    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError("invalid_smb_subdir")
    normalized = value.replace("\\", "/")
    if not normalized:
        return ""
    if (
        normalized.startswith("/")
        or normalized.endswith("/")
        or any(unicodedata.category(c).startswith("C") for c in normalized)
    ):
        raise ValueError("invalid_smb_subdir")
    parse_smb_target(
        "\\\\fixture.invalid\\share\\" + "\\".join(normalized.split("/"))
    )
    return normalized


class SmbProbeSession(Protocol):
    """Transport bound to one selected SMB directory, never a raw URL.

    create_exclusive must raise if the name exists and must transfer ownership
    at context entry. read_prefix must read no more than the requested bytes.
    The transport is responsible for I/O timeouts and authentication.
    """

    def create_exclusive(self, name: str) -> ContextManager[BinaryIO]: ...
    def read_prefix(self, name: str, limit: int) -> bytes: ...
    def remove(self, name: str) -> None: ...


class SmbProbeStatus(str, Enum):
    WRITABLE = "writable"
    IO_ERROR = "io_error"
    CREATE_FAILED = "create_failed"
    FLUSH_FAILED = "flush_failed"
    READ_FAILED = "read_failed"
    VERIFY_FAILED = "verify_failed"
    DFS_UNSUPPORTED = "dfs_unsupported"
    ENCRYPTION_FAILED = "encryption_failed"
    CLEANUP_FAILED = "cleanup_failed"


def probe_smb_write(session: SmbProbeSession) -> SmbProbeStatus:
    """Explicitly create, read, and clean one small file on an authorized target."""

    probe_id = uuid.uuid4()
    name = f".tvd-probe-{probe_id.hex}.tmp"
    payload = probe_id.bytes
    owned = False
    status = SmbProbeStatus.IO_ERROR
    try:
        with session.create_exclusive(name) as output:
            owned = True
            if output.write(payload) != len(payload):
                raise OSError("short probe write")
            output.flush()
        readback = session.read_prefix(name, len(payload) + 1)
        status = (
            SmbProbeStatus.WRITABLE
            if isinstance(readback, bytes) and len(readback) == len(payload)
            and hashlib.sha256(readback).digest() == hashlib.sha256(payload).digest()
            else SmbProbeStatus.VERIFY_FAILED
        )
    except OSError:
        # The raw exception can include private endpoints. Return no details.
        status = SmbProbeStatus.IO_ERROR
    finally:
        if owned:
            try:
                session.remove(name)
            except OSError:
                status = SmbProbeStatus.CLEANUP_FAILED
    return status
