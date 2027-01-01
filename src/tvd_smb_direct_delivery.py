"""Supervised delivery to one verified ordinary SMB 3.1.1 profile.

Ordinary SMB without a pinned TLS certificate does not provide a durable
server identity proof. The trust boundary here is the exact native profile
record: the user-approved UNC, the direct-transport marker, an existing
verified result, and the opaque ID derived from that same record. An IP,
DNS name, or SMB server GUID is never accepted as identity evidence.
"""
from __future__ import annotations

import multiprocessing
import os
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from smbprotocol import MAX_PAYLOAD_SIZE
from smbprotocol.exceptions import (
    EndOfFile,
    ObjectNameCollision,
    PathNotCovered,
    SMBException,
    SMBResponseException,
)
from smbprotocol.file_info import (
    FileDispositionInformation,
    FileRenameInformation,
)
from smbprotocol.open import (
    CreateDisposition,
    CreateOptions,
    FileAttributes,
    ImpersonationLevel,
    Open,
    SMB2SetInfoRequest,
)
from smbprotocol.open import (
    FilePipePrinterAccessMask as Access,
)
from smbprotocol.session import Session
from smbprotocol.tree import TreeConnect

from tvd_smb import normalize_smb_subdir, parse_smb_target
from tvd_smb_delivery import (
    DeliveryStatus, deliver_staged_file, record_publish_intent, require_unattempted_publish,
)
from tvd_smb_profiles import Profile
from tvd_smb_supervised import DIRECT_SMB_ID, _direct_channel
from tvd_smb_worker import SmbWorkerCleanupError, _reap

_PROFILE_ID = re.compile(r"smb-[a-f0-9]{64}")
_PENDING = re.compile(r"\.tvd-delivery-[a-f0-9]{32}\.tmp")
_FORBIDDEN_FINAL = re.compile(r"^(?:\.tvd-(?:delivery|probe)-)", re.IGNORECASE)
_CREDENTIAL_LIMIT = 4096
_MIN_PROGRESS_RATE = 64 * 1024
_MIN_QUIET_SECONDS = 30.0
_MAX_QUIET_SECONDS = 180.0
_DRAIN_LIMIT = 1.0
_CANCEL_GRACE = 5.0


def _quiet_limit(source_size):
    if type(source_size) is not int or source_size < 0:
        raise ValueError("invalid source size")
    return max(
        _MIN_QUIET_SECONDS,
        min(_MAX_QUIET_SECONDS, source_size / _MIN_PROGRESS_RATE),
    )


def _credit_chunk_limit(connection, maximum_attribute):
    maximum = getattr(connection, maximum_attribute, None)
    if type(maximum) is not int or maximum <= 0:
        raise OSError("SMB negotiated transfer size unavailable")
    window = getattr(connection, "sequence_window", None)
    if type(window) is not dict:
        credits = 1
    else:
        low = window.get("low")
        high = window.get("high")
        if type(low) is not int or type(high) is not int:
            credits = 1
        else:
            credits = high - low
            if credits <= 0:
                raise OSError("SMB credits unavailable")
    return min(maximum, credits * MAX_PAYLOAD_SIZE)


@dataclass(frozen=True)
class DirectDeliveryTarget:
    profile_id: str
    target: object
    subdir: str
    directory: tuple[str, ...]
    source: Path
    final: str


class _DeliveryWriter:
    def __init__(self, handle, progress):
        self.handle = handle
        self.progress = progress
        self.offset = 0

    def write(self, data):
        total = 0
        while total < len(data):
            maximum = _credit_chunk_limit(
                self.handle.connection, "max_write_size"
            )
            piece = data[total : total + maximum]
            written = self.handle.write(piece, offset=self.offset)
            if written != len(piece):
                raise OSError("short SMB write")
            self.offset += written
            total += written
            self.progress()
        return total

    def flush(self):
        self.handle.flush()


class _DeliveryReader:
    def __init__(self, handle, progress):
        self.handle = handle
        self.progress = progress
        self.offset = 0

    def read(self, length):
        chunks = []
        remaining = length
        while remaining:
            maximum = _credit_chunk_limit(
                self.handle.connection, "max_read_size"
            )
            try:
                data = self.handle.read(
                    self.offset, min(remaining, maximum)
                )
            except EndOfFile:
                break
            if not data:
                break
            chunks.append(data)
            self.offset += len(data)
            remaining -= len(data)
            self.progress()
        return b"".join(chunks)


def _set_info(handle, information):
    request = SMB2SetInfoRequest()
    request["info_type"] = information.INFO_TYPE
    request["file_info_class"] = information.INFO_CLASS
    request["file_id"] = handle.file_id
    request["buffer"] = information.pack()
    connection = handle.connection
    sent = connection.send(
        request,
        sid=handle.tree_connect.session.session_id,
        tid=handle.tree_connect.tree_connect_id,
    )
    connection.receive(sent)


class _RemoteDirectory:
    """One exclusive remote handle held through verify and atomic rename."""

    def __init__(
        self, tree, directory, progress=None, *, qualified=False,
        share_prefix=(), cleanup_on_disconnect=False,
    ):
        self.tree = tree
        self.directory = tuple(directory)
        self.progress = progress or (lambda: None)
        self.qualified = qualified
        self.share_prefix = tuple(share_prefix)
        self.cleanup_on_disconnect = cleanup_on_disconnect
        self.handle = None
        self.pending = None
        self.publish_started = False

    def _path(self, name):
        return "\\".join((*self.directory, name))

    def _qualified_path(self, name):
        if not self.qualified:
            return self._path(name)
        if len(self.share_prefix) != 2:
            raise OSError("invalid SMB share prefix")
        host, share = self.share_prefix
        return "\\".join((host, share, *self.directory, name))

    def _close(self):
        handle, self.handle = self.handle, None
        if handle is not None:
            try:
                handle.close()
            except SMBException:
                return False
        return True

    def _pending_disposition(self, enabled):
        if self.cleanup_on_disconnect:
            info = FileDispositionInformation()
            info["delete_pending"] = enabled
            try:
                _set_info(self.handle, info)
            except SMBException:
                raise OSError("SMB temporary file disposition failed") from None

    def _abort(self):
        handle = self.handle
        if handle is None:
            return False
        if self.publish_started:
            self._close()
            return False
        confirmed = False
        try:
            disposition = FileDispositionInformation()
            disposition["delete_pending"] = True
            _set_info(handle, disposition)
            confirmed = True
        except SMBException:
            confirmed = False
        finally:
            confirmed = self._close() and confirmed
        return confirmed

    @contextmanager
    def create_exclusive(self, name):
        if self.handle is not None or not _PENDING.fullmatch(name):
            raise OSError("invalid pending handle")
        handle = Open(self.tree, self._qualified_path(name))
        try:
            handle.create(
                ImpersonationLevel.Impersonation,
                Access.FILE_READ_DATA
                | Access.FILE_WRITE_DATA
                | Access.FILE_READ_ATTRIBUTES
                | Access.DELETE,
                FileAttributes.FILE_ATTRIBUTE_NORMAL,
                0,
                CreateDisposition.FILE_CREATE,
                CreateOptions.FILE_NON_DIRECTORY_FILE
                | CreateOptions.FILE_OPEN_REPARSE_POINT,
            )
        except ObjectNameCollision:
            raise FileExistsError() from None
        except SMBException:
            raise OSError("SMB create failed") from None
        self.handle, self.pending = handle, name
        try:
            # Arm deletion on the exclusive handle before sending any bytes.
            # An interrupted transfer must never be cleaned up by path.
            self._pending_disposition(True)
            yield _DeliveryWriter(handle, self.progress)
        except BaseException:
            self._abort()
            raise

    @contextmanager
    def open_read(self, name):
        if self.handle is None or name != self.pending:
            raise OSError("unowned delivery file")
        yield _DeliveryReader(self.handle, self.progress)

    def publish_exclusive(self, pending, final):
        if self.handle is None or pending != self.pending:
            raise OSError("unowned delivery file")
        information = FileRenameInformation()
        information["replace_if_exists"] = False
        information["root_directory"] = 0
        information["file_name"] = self._path(final)
        # Require server acknowledgement before the handle can name a final
        # file. An ambiguous rename must never delete the published file.
        self._pending_disposition(False)
        self.publish_started = True
        try:
            _set_info(self.handle, information)
        except ObjectNameCollision:
            self.publish_started = False
            raise FileExistsError() from None
        except SMBResponseException:
            # A structured server status means the rename did not take place.
            self.publish_started = False
            raise OSError("SMB publish failed") from None
        except SMBException:
            # Transport and timeout failures can occur after the server applied
            # the rename. Keep the handle ambiguous and never delete by name.
            raise OSError("SMB publish failed") from None
        if not self._close():
            # Rename may have committed, but remote handle close is unconfirmed.
            # Keep publish_started/pending intact; remove() must not delete by name.
            raise OSError("SMB close after publish unconfirmed")
        self.publish_started = False
        self.pending = None

    def remove(self, name):
        if name != self.pending:
            return
        ambiguous = self.publish_started
        confirmed = self._abort()
        self.publish_started = False
        if ambiguous or not confirmed:
            raise OSError("SMB cleanup unconfirmed")
        self.pending = None


def _components(value, *, empty=False):
    if empty and value == "":
        return (), ""
    normalized = normalize_smb_subdir(value)
    if not normalized:
        raise ValueError("invalid SMB relative path")
    parts = normalized.split("/")
    return tuple(parts), "/".join(parts)


def _validated_target(profile, subdir, source, final) -> DirectDeliveryTarget:
    if (
        type(profile) is not Profile
        or profile.is_direct is not True
        or getattr(profile, "port", None) != 445
        or getattr(profile, "pin", None) != DIRECT_SMB_ID
        or getattr(profile, "state", None) != "verified"
        or not getattr(profile, "checked", "")
        or not re.fullmatch(r"[a-f0-9]{32}", getattr(profile, "key", ""))
        or type(getattr(profile, "binding", None)) is not str
        or not profile.binding
    ):
        raise ValueError("unverified direct SMB profile")
    target = parse_smb_target(profile.unc)
    profile_id = getattr(profile, "target_id", "")
    if (
        type(profile_id) is not str
        or not _PROFILE_ID.fullmatch(profile_id)
    ):
        raise ValueError("changed direct SMB profile")
    relative, normalized = _components(subdir, empty=True)
    if type(final) is not str or _FORBIDDEN_FINAL.match(final):
        raise ValueError("invalid SMB final name")
    final_parts, _ = _components(final)
    if len(final_parts) != 1:
        raise ValueError("invalid SMB final name")
    directory = (*target.directories, *relative)
    parse_smb_target(
        "\\\\"
        + target.host
        + "\\"
        + target.share
        + ("\\" + "\\".join(directory) if directory else "")
    )
    candidate = Path(source)
    if not candidate.is_absolute():
        raise ValueError("source must be absolute")
    if candidate.is_symlink():
        raise ValueError("invalid source")
    candidate = candidate.resolve(strict=True)
    if (
        not candidate.is_file()
        or str(candidate).startswith(("\\\\", "//"))
    ):
        raise ValueError("invalid source")
    return DirectDeliveryTarget(
        profile_id, target, normalized, directory, candidate, final
    )


def _validated_credentials(credentials):
    if (
        type(credentials) is not tuple
        or len(credentials) != 2
        or any(type(value) is not str or not value or "\0" in value
               for value in credentials)
    ):
        raise ValueError("invalid SMB credentials")
    account, password = credentials
    if len((account + "\0" + password).encode("utf-8")) > _CREDENTIAL_LIMIT:
        raise ValueError("SMB credentials too long")
    return account, password


@contextmanager
def _authenticated_directory(
    connection, delivery, account, password, *, progress=None,
):
    if (
        connection.server_name != delivery.target.host
        or not connection.transport.connected
    ):
        raise OSError("SMB target changed")
    session = Session(
        connection,
        username=account,
        password=password,
        require_encryption=True,
        auth_protocol="ntlm",
    )
    try:
        session.connect()
        if (
            not session.encrypt_data
            or not session.signing_key
            or not session.encryption_key
        ):
            raise OSError("encrypted SMB session unavailable")
        if not hasattr(connection.transport, "encrypted_only"):
            raise OSError("encrypted transport unavailable")
        connection.transport.encrypted_only = True
        tree = TreeConnect(
            session,
            "\\\\" + delivery.target.host + "\\" + delivery.target.share,
        )
        tree.connect()
        qualified = bool(tree.is_dfs_share)
        yield _RemoteDirectory(
            tree,
            delivery.directory,
            progress,
            qualified=qualified,
            cleanup_on_disconnect=True,
            share_prefix=(delivery.target.host, delivery.target.share),
        )
    finally:
        session.password = None
        if connection.transport.connected:
            session.disconnect(True, timeout=4)

def _control_cancelled(pipe):
    try:
        if not pipe.poll(0):
            return False
        return pipe.recv_bytes(16) == b"cancel"
    except (EOFError, OSError):
        return True


def _delivery_child(pipe, delivery):
    try:
        import logging

        logging.disable(logging.CRITICAL)
        os.environ.pop("SSLKEYLOGFILE", None)
        with _direct_channel(delivery.target) as connection:
            pipe.send_bytes(b"ready")
            raw = pipe.recv_bytes(_CREDENTIAL_LIMIT)
            text = raw.decode("utf-8")
            raw = b""
            account, password = text.split("\0")
            del text
            try:
                progress = lambda: pipe.send_bytes(b"+")
                result = DeliveryStatus.IO_ERROR
                with _authenticated_directory(
                    connection, delivery, account, password,
                    progress=progress,
                ) as directory, delivery.source.open("rb") as source:
                    result = deliver_staged_file(
                        directory,
                        source,
                        delivery.final,
                        cancelled=lambda: _control_cancelled(pipe),
                        before_publish=lambda: record_publish_intent(delivery.source),
                    )
                if result is not DeliveryStatus.DELIVERED:
                    return
            finally:
                del account, password
        pipe.send_bytes(b"ok")
    except (EOFError, OSError, PathNotCovered, SMBException, ValueError):
        return
    except Exception:  # noqa: BLE001
        # The credential-bearing process never emits exception text.
        return
    finally:
        pipe.close()


def _wait_for_ready(pipe, process, cancel):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if cancel():
            return False
        if pipe.poll(0.05):
            try:
                return pipe.recv_bytes(8) == b"ready"
            except (EOFError, OSError):
                return False
        if not process.is_alive():
            return False
    return False


def _drain_delivery_signals(pipe, wait=0.0):
    summary = {
        "messages": 0,
        "progress": 0,
        "ok": False,
        "invalid": False,
        "eof": False,
    }
    first = True
    while True:
        try:
            available = pipe.poll(wait if first else 0)
        except EOFError:
            summary["eof"] = True
            break
        except (OSError, ValueError) as exc:
            # Windows named pipes can report peer close while polling,
            # including immediately after the worker's explicit success ACK.
            if isinstance(exc, BrokenPipeError) and getattr(exc, "winerror", None) == 109:
                summary["eof"] = True
            else:
                summary["invalid"] = True
            break
        if not available:
            break
        first = False
        try:
            signal = pipe.recv_bytes(8)
        except (EOFError, OSError):
            summary["eof"] = True
            break
        summary["messages"] += 1
        if signal == b"+":
            summary["progress"] += 1
        elif signal == b"ok":
            summary["ok"] = True
        else:
            summary["invalid"] = True
    return summary


def _delivery_succeeded(
    *, acknowledged, cancelled, protocol_error, exitcode, cleanup_failed,
):
    return bool(
        acknowledged
        and not cancelled
        and not protocol_error
        and not cleanup_failed
        and exitcode == 0
    )


def _run_supervised(delivery, account, password, cancel):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(
        target=_delivery_child,
        args=(child, delivery),
        name="tvd-smb-delivery",
        daemon=True,
    )
    payload = bytearray(account + "\0" + password, "utf-8")
    outcome = False
    cleanup_failed = False
    try:
        process.start()
        child.close()
        if _wait_for_ready(parent, process, cancel):
            try:
                parent.send_bytes(payload)
            finally:
                payload[:] = bytes(len(payload))
            quiet_limit = _quiet_limit(delivery.source.stat().st_size)
            last_progress = time.monotonic()
            acknowledged = False
            cancelled = False
            protocol_error = False
            cancel_sent = False
            cancel_deadline = None
            drained_eof = False
            while process.is_alive():
                try:
                    cancel_requested = bool(cancel())
                except Exception:  # noqa: BLE001
                    cancel_requested = True
                now = time.monotonic()
                if cancel_requested:
                    cancelled = True
                if cancelled and not cancel_sent:
                    try:
                        parent.send_bytes(b"cancel")
                    except (BrokenPipeError, EOFError, OSError):
                        pass
                    cancel_sent = True
                    cancel_deadline = now + _CANCEL_GRACE

                signals = _drain_delivery_signals(parent)
                if signals["progress"]:
                    last_progress = now
                acknowledged = acknowledged or signals["ok"]
                protocol_error = protocol_error or signals["invalid"]
                drained_eof = drained_eof or signals["eof"]
                if protocol_error or drained_eof:
                    break
                if cancelled and now >= cancel_deadline:
                    break
                if not cancelled and now - last_progress > quiet_limit:
                    cancelled = True
                    try:
                        parent.send_bytes(b"cancel")
                    except (BrokenPipeError, EOFError, OSError):
                        pass
                    cancel_sent = True
                    cancel_deadline = now + _CANCEL_GRACE
                process.join(0.04)

            drain_deadline = time.monotonic() + _DRAIN_LIMIT
            while not drained_eof:
                remaining = drain_deadline - time.monotonic()
                if remaining <= 0:
                    break
                signals = _drain_delivery_signals(
                    parent, wait=min(remaining, 0.05)
                )
                if signals["progress"]:
                    last_progress = time.monotonic()
                acknowledged = acknowledged or signals["ok"]
                protocol_error = protocol_error or signals["invalid"]
                drained_eof = drained_eof or signals["eof"]
                if signals["messages"]:
                    continue
                if not process.is_alive() and not signals["eof"]:
                    process.join(0.01)
                    continue
            try:
                cancelled = cancelled or bool(cancel())
            except Exception:  # noqa: BLE001
                cancelled = True
            # The child can finish the remote rename and close its pipe
            # before Windows reports its exit code. Wait briefly for a clean
            # exit, but never turn cancellation or a hung worker into success.
            if acknowledged and not cancelled and not protocol_error:
                if process.exitcode is None:
                    process.join(1.5)
                try:
                    cancelled = cancelled or bool(cancel())
                except Exception:  # noqa: BLE001
                    cancelled = True
            outcome = _delivery_succeeded(
                acknowledged=acknowledged,
                cancelled=cancelled,
                protocol_error=protocol_error,
                exitcode=process.exitcode,
                cleanup_failed=False,
            )
    except Exception:  # noqa: BLE001
        outcome = False
    finally:
        payload[:] = bytes(len(payload))
        parent.close()
        child.close()
        if process.pid is not None:
            try:
                _reap(process, 1.5)
            except SmbWorkerCleanupError:
                cleanup_failed = True
        try:
            process.close()
        except (AttributeError, ValueError):
            cleanup_failed = True
    return outcome and not cleanup_failed


def deliver(
    profile,
    credentials,
    subdir,
    source,
    final,
    cancelled: Callable[[], bool],
) -> bool:
    """Deliver one validated local file to a verified direct SMB profile.

    The function never falls back to TLS, local storage, guest access, SMB1,
    or a pre-mounted share. It returns ``False`` for every unverified,
    changed, protected-session, DFS, conflict, I/O, verification, cleanup, or
    cancellation outcome so the task layer can retain a retryable state.
    """
    try:
        if not callable(cancelled) or cancelled():
            return False
        account, password = _validated_credentials(credentials)
        delivery = _validated_target(profile, subdir, source, final)
        require_unattempted_publish(delivery.source)
        return _run_supervised(delivery, account, password, cancelled)
    except (OSError, TypeError, ValueError):
        return False
    finally:
        try:
            del account, password
        except UnboundLocalError:
            pass
