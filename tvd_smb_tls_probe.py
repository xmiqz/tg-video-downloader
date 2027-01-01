"""Single-use, pinned TLS transport for the desktop temporary-share check.

Only the spawned native worker enters this module's connection context.
The approved TLS endpoint must terminate on the designated SMB server.
"""
import multiprocessing
import select
import threading
import uuid
from contextlib import contextmanager

from smbprotocol import Dialects
from smbprotocol import connection as smb
from smbprotocol.exceptions import EndOfFile, ObjectNameNotFound, SMBException
from smbprotocol.open import (
    CreateDisposition,
    CreateOptions,
    FileAttributes,
    ImpersonationLevel,
    Open,
)
from smbprotocol.open import (
    FilePipePrinterAccessMask as Access,
)
from smbprotocol.session import Session
from smbprotocol.tree import TreeConnect

from tvd_smb import SmbProbeStatus, probe_smb_write


class _FramedTLS:
    """Direct TCP framing on an already authenticated TLS stream, no dialer."""
    def __init__(self, stream):
        self.stream = stream
        self.connected = False
        self._used = False
        self.encrypted_only = False
        self._lock = threading.Lock()

    def connect(self):
        if self._used:
            raise OSError("single-use transport")
        self._used = self.connected = True

    def close(self):
        with self._lock:
            self.connected = False

    def send(self, message):
        # smbprotocol sends negotiation as bytes but encrypted traffic as
        # SMB2TransformHeader. Pack it exactly once before framing.
        if isinstance(message, smb.SMB2TransformHeader):
            message = message.pack()
        if not isinstance(message, bytes):
            raise OSError("unsupported SMB frame")
        if self.encrypted_only and message[:4] != b"\xfdSMB":
            raise OSError("encrypted SMB required")
        if not 0 < len(message) <= 0xffffff:
            raise OSError("invalid frame size")
        with self._lock:
            if not self.connected:
                raise OSError("closed transport")
            self.stream.sendall(len(message).to_bytes(4, "big") + message)

    def _exact(self, size):
        data = bytearray()
        while self.connected and len(data) < size:
            with self._lock:
                buffered = self.stream.pending()
            if not buffered and not select.select([self.stream], [], [], .1)[0]:
                continue
            with self._lock:
                if not self.connected:
                    break
                # A TLS session ticket may make select readable without
                # application bytes. Never hold the send lock waiting for them.
                self.stream.settimeout(.15)
                try:
                    chunk = self.stream.recv(size - len(data))
                except TimeoutError:
                    continue
                finally:
                    self.stream.settimeout(6)
            if not chunk:
                raise OSError("stream ended")
            data.extend(chunk)
        return bytes(data) if len(data) == size else b""

    def recv(self, timeout):
        # The parent enforces a hard deadline for each phase, including negotiation.
        header = self._exact(4)
        if not header:
            return b""
        length = int.from_bytes(header, "big")
        if not 0 < length <= 0xffffff:
            raise OSError("invalid frame size")
        payload = self._exact(length)
        if self.encrypted_only and payload[:4] != b"\xfdSMB":
            raise OSError("encrypted SMB required")
        return payload


class _Connection(smb.Connection):
    def receive(self, request, wait=True, timeout=None, resolve_symlinks=False):
        return super().receive(request, wait=wait, timeout=timeout or 6, resolve_symlinks=False)


class _DirectTcp(smb.Tcp):
    """Direct SMB TCP with a hard post-authentication encryption gate."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.encrypted_only = False

    def send(self, header):
        if isinstance(header, smb.SMB2TransformHeader):
            header = header.pack()
        if self.encrypted_only and (
            not isinstance(header, bytes) or header[:4] != b"\xfdSMB"
        ):
            raise OSError("encrypted SMB required")
        return super().send(header)

    def recv(self, timeout):
        message = super().recv(timeout)
        if self.encrypted_only and message and message[:4] != b"\xfdSMB":
            raise OSError("unprotected SMB response")
        return message


@contextmanager
def negotiated_channel(stream, target):
    if multiprocessing.parent_process() is None:
        raise RuntimeError("requires isolated desktop worker")
    transport = _FramedTLS(stream)
    connection = _Connection(uuid.uuid4(), target.host, require_signing=True)
    # smbprotocol 1.17 constructs Tcp inside connect(). Bind its factory only
    # in this dedicated child. The single-use transport rejects any reconnect.
    original = smb.Tcp
    smb.Tcp = lambda *_: transport
    try:
        connection.connect(dialect=Dialects.SMB_3_1_1, timeout=5)
        if (connection.transport is not transport or not transport.connected
                or connection.dialect != Dialects.SMB_3_1_1
                or not connection.require_signing or not connection.supports_encryption
                or connection.preauth_integrity_hash_id != smb.HashAlgorithms.SHA_512
                or connection.cipher_id not in (smb.Ciphers.AES_128_CCM, smb.Ciphers.AES_128_GCM,
                                                smb.Ciphers.AES_256_CCM, smb.Ciphers.AES_256_GCM)
                or not connection.server_security_mode & 3):
            raise OSError("required SMB features unavailable")
        yield connection
    finally:
        try:
            if connection.transport is transport:
                connection.disconnect(close=False)
        finally:
            smb.Tcp = original


class _Writer:
    def __init__(self, handle, directory):
        self.handle = handle
        self.directory = directory
        self.offset = 0

    def write(self, data):
        self.directory.stage = SmbProbeStatus.IO_ERROR
        written = self.handle.write(data, offset=self.offset)
        self.offset += written
        return written

    def flush(self):
        self.directory.stage = SmbProbeStatus.FLUSH_FAILED
        self.handle.flush()


class _Directory:
    """Hold one exclusive delete-on-close handle through readback."""
    def __init__(self, tree, target, *, exact_eof=False):
        self.tree = tree
        self.folder = target.directories
        self.handle = self.name = None
        self.stage = SmbProbeStatus.CREATE_FAILED
        self.exact_eof = exact_eof
        self.prefix = (
            (target.host, target.share)
            if exact_eof and getattr(tree, "is_dfs_share", False)
            else ()
        )

    def _open(self, name):
        return Open(
            self.tree, "\\".join((*self.prefix, *self.folder, name))
        )

    @contextmanager
    def create_exclusive(self, name):
        handle = self._open(name)
        handle.create(
            ImpersonationLevel.Impersonation,
            Access.FILE_READ_DATA | Access.FILE_WRITE_DATA | Access.DELETE | Access.FILE_READ_ATTRIBUTES,
            FileAttributes.FILE_ATTRIBUTE_NORMAL, 0, CreateDisposition.FILE_CREATE,
            CreateOptions.FILE_NON_DIRECTORY_FILE | CreateOptions.FILE_DELETE_ON_CLOSE
            | CreateOptions.FILE_OPEN_REPARSE_POINT,
        )
        self.handle, self.name = handle, name
        try:
            yield _Writer(handle, self)
        except SMBException:
            raise OSError("SMB write failed") from None

    def read_prefix(self, name, limit, **_):
        if self.handle is None or name != self.name:
            raise OSError("unowned file")
        self.stage = SmbProbeStatus.READ_FAILED
        try:
            if not self.exact_eof:
                return self.handle.read(0, limit)
            # Some servers fail an over-read of a short file. Read the known
            # payload, then establish EOF without widening the probe scope.
            head = self.handle.read(0, limit - 1)
            if len(head) != limit - 1:
                return head
            try:
                return head + self.handle.read(limit - 1, 1)
            except EndOfFile:
                return head
        except SMBException:
            raise OSError("SMB read failed") from None

    def remove(self, name, **_):
        if self.handle is None or name != self.name:
            raise OSError("unowned file")
        try:
            self.handle.close()
            self.handle = None
            # Check disappearance without ever deleting a replacement by path.
            check = self._open(name)
            try:
                check.create(
                    ImpersonationLevel.Identification, Access.FILE_READ_ATTRIBUTES,
                    FileAttributes.FILE_ATTRIBUTE_NORMAL, 0, CreateDisposition.FILE_OPEN,
                    CreateOptions.FILE_NON_DIRECTORY_FILE | CreateOptions.FILE_OPEN_REPARSE_POINT,
                )
            except ObjectNameNotFound:
                return
            check.close()
            raise OSError("cleanup unconfirmed")
        except SMBException:
            raise OSError("cleanup unconfirmed") from None


def check_directory(connection, target, account, password, *, allow_share_root=False):
    if not account.strip() or not password or (
        not target.directories and not allow_share_root
    ):
        return SmbProbeStatus.IO_ERROR
    if connection.server_name != target.host or not connection.transport.connected:
        return SmbProbeStatus.IO_ERROR
    session = Session(connection, username=account, password=password,
                      require_encryption=True, auth_protocol="ntlm")
    try:
        session.connect()
        # Authenticated encryption covers integrity after SMB session setup.
        if not session.encrypt_data or not session.signing_key or not session.encryption_key:
            return (
                SmbProbeStatus.ENCRYPTION_FAILED
                if allow_share_root else SmbProbeStatus.IO_ERROR
            )
        if hasattr(connection.transport, "encrypted_only"):
            connection.transport.encrypted_only = True
        tree = TreeConnect(session, "\\\\" + target.host + "\\" + target.share)
        tree.connect()
        # Pinned TLS keeps its original DFS rejection. Direct SMB may use a
        # server that advertises DFS capability without issuing a referral.
        if not allow_share_root and tree.is_dfs_share is not False:
            return (
                SmbProbeStatus.IO_ERROR
            )
        directory = _Directory(tree, target, exact_eof=allow_share_root)
        status = probe_smb_write(directory)
        if allow_share_root and status is SmbProbeStatus.IO_ERROR:
            return directory.stage
        return status
    finally:
        session.password = None
        if connection.transport.connected:
            session.disconnect(True, timeout=4)
