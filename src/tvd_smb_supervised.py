"""One-use desktop SMB probe. The private pipe never crosses the web bridge."""
import hmac
import multiprocessing
import os
import re
import socket
import ssl
import threading
import time
import uuid
from concurrent.futures import Future, InvalidStateError
from contextlib import contextmanager
from hashlib import sha256

from tvd_smb import SmbProbeStatus, parse_smb_target
from tvd_smb_native_add import NativeSmbApproval
from tvd_smb_native_handoff import PromptScope
from tvd_smb_worker import _reap


def _checked_socket(target, port, pin):
    # The provisioned leaf digest is the trust anchor, independent of DNS.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((target.host, port), timeout=6) as raw:
        conn = context.wrap_socket(raw, server_hostname=target.host)
    try:
        if not hmac.compare_digest(sha256(conn.getpeercert(True)).hexdigest(), pin):
            raise ValueError("untrusted_peer")
        return conn
    except BaseException:
        conn.close()
        raise


DIRECT_SMB_ID = "direct-smb3-445"


@contextmanager
def _direct_channel(target):
    """Negotiate direct SMB 3.1.1 without treating negotiation as identity."""
    from smbprotocol import Dialects
    from smbprotocol import connection as smb
    from smbprotocol.exceptions import SMBException

    from tvd_smb_tls_probe import _Connection, _DirectTcp

    if multiprocessing.parent_process() is None:
        raise RuntimeError("requires isolated desktop worker")
    original = smb.Tcp
    smb.Tcp = _DirectTcp
    connection = _Connection(
        uuid.uuid4(), target.host, port=445, require_signing=True
    )
    try:
        connection.connect(dialect=Dialects.SMB_3_1_1, timeout=5)
        if (
            not isinstance(connection.transport, _DirectTcp)
            or connection.dialect != Dialects.SMB_3_1_1
            or not connection.require_signing
            or not connection.supports_encryption
            or connection.preauth_integrity_hash_id != smb.HashAlgorithms.SHA_512
            or connection.cipher_id
            not in (
                smb.Ciphers.AES_128_CCM,
                smb.Ciphers.AES_128_GCM,
                smb.Ciphers.AES_256_CCM,
                smb.Ciphers.AES_256_GCM,
            )
            or not connection.server_security_mode & 3
            or not connection.transport.connected
        ):
            raise SMBException("signed and encrypted SMB 3.1.1 required")
        yield connection
    finally:
        if connection.transport is not None and connection.transport.connected:
            connection.disconnect(close=False)
        smb.Tcp = original


@contextmanager
def _channel(target, port, pin, *, direct=False):
    from tvd_smb_tls_probe import negotiated_channel

    if direct:
        if port != 445 or pin != DIRECT_SMB_ID:
            raise ValueError("invalid direct configuration")
        with _direct_channel(target) as connection:
            yield connection
    else:
        with (
            _checked_socket(target, port, pin) as stream,
            negotiated_channel(stream, target) as connection,
        ):
            yield connection


def _direct_check(connection, target, account, password):
    from tvd_smb_tls_probe import check_directory

    return check_directory(
        connection, target, account, password, allow_share_root=True
    )


def _child(pipe, target, port, pin, probe, direct=False):
    try:
        import logging
        logging.disable(logging.CRITICAL)
        # Do not emit a session key log even if one is configured externally.
        os.environ.pop("SSLKEYLOGFILE", None)
        from smbprotocol.exceptions import (
            AccessDenied,
            BadNetworkName,
            LogonFailure,
            ObjectNameNotFound,
            ObjectPathNotFound,
            PathNotCovered,
            SMBAuthenticationError,
            SMBException,
        )
        with _channel(target, port, pin, direct=direct) as conn:
            pipe.send_bytes(b"ready")
            until = time.monotonic() + 70
            while not pipe.poll(.1):
                if time.monotonic() > until or not conn.transport.connected:
                    return
            account, password = pipe.recv_bytes(4096).decode().split("\0")
            try:
                result = probe(conn, target, account, password)
            finally:
                del account, password
        pipe.send_bytes({
            SmbProbeStatus.WRITABLE: b"ok",
            SmbProbeStatus.CLEANUP_FAILED: b"cleanup",
            SmbProbeStatus.VERIFY_FAILED: b"mismatch",
            SmbProbeStatus.CREATE_FAILED: b"create",
            SmbProbeStatus.FLUSH_FAILED: b"flush",
            SmbProbeStatus.READ_FAILED: b"read",
            SmbProbeStatus.DFS_UNSUPPORTED: b"dfs",
            SmbProbeStatus.ENCRYPTION_FAILED: b"encrypt",
        }.get(result, b"failed"))
    except (SMBAuthenticationError, LogonFailure):
        pipe.send_bytes(b"auth")
    except AccessDenied:
        pipe.send_bytes(b"denied")
    except PathNotCovered:
        pipe.send_bytes(b"dfs")
    except (BadNetworkName, ObjectNameNotFound, ObjectPathNotFound):
        pipe.send_bytes(b"path")
    except (ssl.SSLError, ValueError):
        pipe.send_bytes(b"identity")
    except TimeoutError:
        pipe.send_bytes(b"timeout")
    except SMBException:
        pipe.send_bytes(b"protocol")
    except Exception:  # noqa: BLE001
        # No exception text or tracebacks from the credential-bearing process.
        return
    finally:
        pipe.close()


def _finish(future, value):
    try:
        future.set_result(value)
    except InvalidStateError:
        if not future.cancelled():
            raise


class NativeProbeSession:
    def __init__(self, target, port, pin, probe, *, direct=False):
        self._probe = probe
        self._direct = direct
        self.failure = "unavailable"
        self.approval = NativeSmbApproval(
            PromptScope("desktop", "smb-" + uuid.uuid4().hex), target, pin)
        self.port = port
        self._active = None
        self._closed = False

    def approved_for(self, target):
        if not self._closed and target == self.approval.target:
            return self.approval

    def live(self):
        return bool(self._active and not self._active[0].is_set()
                    and self._active[1].is_alive() and not self._closed)

    def cancel(self):
        previous, self._active = self._active, None
        if previous:
            previous[0].set()
            previous[1].join(3)
            if previous[1].is_alive():
                self._closed = True
                raise RuntimeError("SMB supervisor still running")

    def close(self):
        self._closed = True
        self.cancel()

    def verify_peer(self, approval):
        self.cancel()
        if self._closed or approval != self.approval:
            raise ValueError("invalid_approval")
        stop, ready, request, result = threading.Event(), Future(), Future(), Future()
        thread = threading.Thread(target=self._supervise, args=(stop, ready, request, result))
        self._active = stop, thread, ready, request, result
        thread.start()
        return ready

    def connect_and_verify(self, approval, account, password):
        if not self._active or approval != self.approval or self._closed:
            raise ValueError("no_verified_peer")
        stop, thread, ready, request, result = self._active
        if (not ready.done() or ready.result() is not True or stop.is_set()
                or not thread.is_alive() or request.done() or not account or not password
                or "\0" in account or "\0" in password):
            raise ValueError("no_verified_peer")
        data = bytearray(account + "\0" + password, "utf8")
        if len(data) > 4096:
            raise ValueError("input_too_long")
        request.set_result(data)
        return result

    def _supervise(self, stop, ready, request, result):
        from tvd_smb_add_panel import VerifyResult
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=_child, args=(child, self.approval.target,
                           self.port, self.approval.identity_ref, self._probe,
                           self._direct), daemon=True)
        verdict = VerifyResult.UNAVAILABLE

        def wait_until(check, seconds):
            end = time.monotonic() + seconds
            while not stop.is_set() and not ready.cancelled() and not result.cancelled():
                if time.monotonic() >= end:
                    break
                if check():
                    return
                if not proc.is_alive():
                    break
                stop.wait(.04)
            raise TimeoutError()

        try:
            proc.start()
            child.close()
            wait_until(parent.poll, 12)
            signal = parent.recv_bytes(8)
            if signal != b"ready":
                self.failure = {b"identity": "identity", b"protocol": "protocol",
                                b"timeout": "timeout"}.get(signal, "unavailable")
                return
            ready.set_result(True)
            wait_until(request.done, 65)
            data = request.result()
            try:
                parent.send_bytes(data)
            finally:
                data[:] = bytes(len(data))
            wait_until(parent.poll, 22)
            reply = parent.recv_bytes(8)
            proc.join(1)
            if proc.exitcode == 0:
                verdict = {
                    b"ok": VerifyResult.VERIFIED, b"auth": VerifyResult.AUTH_FAILED,
                    b"denied": VerifyResult.PERMISSION, b"path": VerifyResult.PATH,
                    b"timeout": VerifyResult.TIMEOUT, b"mismatch": VerifyResult.MISMATCH,
                    b"cleanup": VerifyResult.CLEANUP, b"protocol": VerifyResult.PROTOCOL,
                    b"identity": VerifyResult.TRUST_CHANGED, b"failed": VerifyResult.WRITE_FAILED,
                    b"create": VerifyResult.CREATE_FAILED,
                    b"flush": VerifyResult.FLUSH_FAILED,
                    b"read": VerifyResult.READ_FAILED,
                    b"dfs": VerifyResult.DFS_UNSUPPORTED,
                    b"encrypt": VerifyResult.ENCRYPTION_FAILED,
                }.get(reply, VerifyResult.UNAVAILABLE)
        except TimeoutError:
            self.failure = "timeout"
            verdict = VerifyResult.TIMEOUT
        except Exception:  # noqa: BLE001
            return
        finally:
            stop.set()
            parent.close()
            child.close()
            if proc.pid is not None:
                _reap(proc, 1.5)
            proc.close()
            if request.done():
                buf = request.result()
                buf[:] = bytes(len(buf))
            if not ready.done():
                _finish(ready, False)
            if not result.done():
                _finish(result, verdict)


class DirectNativeProbeSession(NativeProbeSession):
    """Direct SMB 3.1.1 capability and authorized-write check.

    This does not establish a durable server identity. The native profile is
    trusted because the user approves the exact configured share and the
    subsequent write/read/cleanup check succeeds on that same target.
    """

    def __init__(self, target):
        super().__init__(target, 445, DIRECT_SMB_ID, _direct_check, direct=True)


def smb_session_from_environment(*, probe=None):
    """Local opt-in only. No default destination, port, discovery or credentials."""
    # Only the native composition root can bind the transport adapter.
    if not callable(probe):
        return None
    try:
        target = parse_smb_target(os.environ["TVD_TEMP_SMB_UNC"])
        port = int(os.environ["TVD_TEMP_SMB_TLS_PORT"])
        pin = os.environ["TVD_TEMP_SMB_CERT_SHA256"].lower()
        if (target.directories and 1024 <= port <= 65535
                and re.fullmatch("[a-f0-9]{64}", pin)):
            return NativeProbeSession(target, port, pin, probe)
    except (KeyError, ValueError):
        pass
    return None


def desktop_smb_session():
    """Fail closed when the optional desktop transport is unavailable."""
    try:
        from tvd_smb_tls_probe import check_directory
    except ImportError:
        return None
    return smb_session_from_environment(probe=check_directory)
