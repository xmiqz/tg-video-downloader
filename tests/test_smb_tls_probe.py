from types import SimpleNamespace
from unittest.mock import MagicMock
import socket

import pytest
from tvd_smb import parse_smb_target, SmbProbeStatus, probe_smb_write
import tvd_smb_tls_probe as adapter

TARGET = parse_smb_target(r"\\fixture.invalid\temporary\isolated")


@pytest.mark.parametrize("failure, expected", [
    ("", SmbProbeStatus.WRITABLE), ("corrupt", SmbProbeStatus.VERIFY_FAILED),
    ("write", SmbProbeStatus.IO_ERROR), ("survives", SmbProbeStatus.CLEANUP_FAILED),
    ("collision", SmbProbeStatus.IO_ERROR),
])
def test_one_exclusive_handle(monkeypatch, failure, expected):
    created, check = MagicMock(), MagicMock()
    opens = MagicMock(side_effect=[created, check])
    monkeypatch.setattr(adapter, "Open", opens)
    if failure == "collision":
        created.create.side_effect = FileExistsError
    if failure == "write":
        created.write.side_effect = OSError
    else:
        created.write.side_effect = lambda data, offset: len(data)
    created.read.side_effect = lambda *_: (b"bad" if failure == "corrupt"
                                           else created.write.call_args.args[0])
    if failure != "survives":
        check.create.side_effect = adapter.ObjectNameNotFound()
    result = probe_smb_write(adapter._Directory(None, TARGET))
    assert result is expected
    assert opens.call_args_list[0].args[1].startswith("isolated\\.tvd-probe-")
    create = created.create.call_args.args
    assert create[4] == adapter.CreateDisposition.FILE_CREATE
    assert create[5] & adapter.CreateOptions.FILE_DELETE_ON_CLOSE
    if failure == "collision":
        created.close.assert_not_called()
        assert opens.call_count == 1
    else:
        created.close.assert_called_once()
        assert opens.call_count == 2
        assert opens.call_args_list[0] == opens.call_args_list[1]
        assert check.create.call_args.args[4] == adapter.CreateDisposition.FILE_OPEN
        if failure != "write":
            created.read.assert_called_once_with(0, 17)


@pytest.mark.parametrize("bad", ["dialect", "encryption", "signing", None])
def test_already_bound_transport_and_downgrade(monkeypatch, bad):
    monkeypatch.setattr(adapter.multiprocessing, "parent_process", lambda: object())
    monkeypatch.setattr(socket, "create_connection", lambda *_: pytest.fail("second dial"))
    original = adapter.smb.Tcp

    def negotiate(self, dialect, timeout):
        self.transport = adapter.smb.Tcp(self.server_name, self.port, timeout)
        self.transport.connect()
        self.dialect = 0x302 if bad == "dialect" else dialect
        self.supports_encryption = bad != "encryption"
        self.server_security_mode = 0 if bad == "signing" else 1
        self.preauth_integrity_hash_id = adapter.smb.HashAlgorithms.SHA_512
        self.cipher_id = adapter.smb.Ciphers.AES_128_GCM

    monkeypatch.setattr(adapter._Connection, "connect", negotiate)
    stream = MagicMock()
    if bad:
        with pytest.raises(OSError):
            with adapter.negotiated_channel(stream, TARGET):
                pytest.fail("downgrade accepted")
    else:
        with adapter.negotiated_channel(stream, TARGET) as conn:
            assert conn.transport.stream is stream
            with pytest.raises(OSError):
                conn.transport.connect()
        assert not conn.transport.connected
    assert adapter.smb.Tcp is original


def test_no_authentication_without_native_input(monkeypatch):
    monkeypatch.setattr(adapter, "Session", lambda *_: pytest.fail("unexpected sign-in"))
    for account, value in [("", "fixture"), ("fixture", ""), (" ", "fixture")]:
        assert adapter.check_directory(None, TARGET, account, value) is SmbProbeStatus.IO_ERROR


@pytest.mark.parametrize("encrypted,dfs", [(False, False), (True, True)])
def test_no_io_on_unencrypted_session_or_referral(monkeypatch, encrypted, dfs):
    conn = SimpleNamespace(server_name=TARGET.host, transport=SimpleNamespace(connected=True))
    session = MagicMock(encrypt_data=encrypted)
    tree = MagicMock(is_dfs_share=dfs)
    monkeypatch.setattr(adapter, "Session", MagicMock(return_value=session))
    monkeypatch.setattr(adapter, "TreeConnect", MagicMock(return_value=tree))
    monkeypatch.setattr(adapter, "probe_smb_write", lambda _: pytest.fail("unexpected write"))
    assert adapter.check_directory(conn, TARGET, "fixture", "fixture") is SmbProbeStatus.IO_ERROR
    session.disconnect.assert_called_once()
    assert session.password is None


def test_plain_messages_rejected_after_setup(monkeypatch):
    stream = MagicMock()
    transport = adapter._FramedTLS(stream)
    transport.connect()
    transport.encrypted_only = True
    with pytest.raises(OSError):
        transport.send(b"\xfeSMB")
    stream.sendall.assert_not_called()
    packets = iter([b"\0\0\0\4", b"\xfeSMB"])
    monkeypatch.setattr(transport, "_exact", lambda _: next(packets))
    with pytest.raises(OSError):
        transport.recv(1)


def test_real_library_encrypted_frame_roundtrip():
    import uuid
    conn = adapter._Connection(uuid.uuid4(), TARGET.host, require_signing=True)
    conn.dialect = adapter.Dialects.SMB_3_1_1
    conn.cipher_id = adapter.smb.Ciphers.AES_128_GCM
    session = SimpleNamespace(session_id=1, encryption_key=bytes(16), decryption_key=bytes(16))
    conn.session_table[1] = session
    stream = MagicMock()
    transport = adapter._FramedTLS(stream)
    transport.connect()
    transport.encrypted_only = True
    payload = b"isolated message"
    transport.send(conn._encrypt(payload, session))
    packet = stream.sendall.call_args.args[0]
    assert int.from_bytes(packet[:4], "big") == len(packet) - 4
    assert payload not in packet
    header = adapter.smb.SMB2TransformHeader()
    header.unpack(packet[4:])
    assert conn._decrypt(header) == payload
