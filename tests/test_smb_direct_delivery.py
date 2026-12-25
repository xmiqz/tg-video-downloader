import io
import uuid
from collections import deque
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from smbprotocol.exceptions import ObjectNameCollision, SMBException
from smbprotocol.file_info import FileRenameInformation

import tvd_smb_direct_delivery as direct
import tvd_smb_supervised as supervised
import tvd_smb_tls_probe as tls
from tvd_smb import parse_smb_target
from tvd_smb_profiles import Profile, ProfileStore


def verified_profile():
    class Vault:
        def __init__(self):
            self.rows = {}

        def load(self, key):
            return self.rows.get(key)

        def store(self, key, *value):
            self.rows[key] = value

        def delete(self, key):
            self.rows.pop(key, None)

    store = ProfileStore(Vault())
    draft = store.save(
        Profile.direct(r"\\fixture.invalid\media\approved")
    )
    return store.save(
        draft,
        "verified",
        ("fixture-account", "fixture-value"),
        expected=draft,
    )


def source_file(tmp_path):
    source = tmp_path / "synthetic.mp4"
    source.write_bytes(b"synthetic delivery")
    return source


def test_deliver_accepts_only_exact_verified_direct_profile(tmp_path, monkeypatch):
    profile = verified_profile()
    source = source_file(tmp_path)
    seen = []

    def run(delivery, account, password, cancelled):
        seen.append((delivery, account, password, cancelled))
        return True

    monkeypatch.setattr(direct, "_run_supervised", run)
    cancelled = lambda: False
    assert direct.deliver(
        profile, ("fixture-account", "fixture-value"),
        "batch/one", source, "output.mp4", cancelled,
    ) is True
    delivery, account, password, callback = seen[0]
    assert delivery.profile_id == profile.target_id
    assert delivery.subdir == "batch/one"
    assert delivery.directory == ("approved", "batch", "one")
    assert delivery.source == source.resolve()
    assert (account, password, callback) == (
        "fixture-account", "fixture-value", cancelled
    )


@pytest.mark.parametrize("field,value", [
    ("port", 4450),
    ("pin", "ab" * 32),
    ("state", "auth_failed"),
    ("checked", ""),
    ("key", ""),
])
def test_unverified_changed_or_tls_profile_is_refused(
    tmp_path, monkeypatch, field, value,
):
    profile = replace(verified_profile(), **{field: value})
    monkeypatch.setattr(
        direct, "_run_supervised",
        lambda *_: pytest.fail("unverified profile reached a worker"),
    )
    assert direct.deliver(
        profile, ("fixture-account", "fixture-value"),
        "", source_file(tmp_path), "output.mp4", lambda: False,
    ) is False


def test_target_id_shape_is_checked_without_recomputing_profile_logic(
    tmp_path, monkeypatch,
):
    profile = verified_profile()
    profile = SimpleNamespace(
        is_direct=profile.is_direct,
        port=profile.port,
        pin=profile.pin,
        state=profile.state,
        checked=profile.checked,
        key=profile.key,
        unc=profile.unc,
        target_id="smb-not-a-valid-opaque-id",
    )
    monkeypatch.setattr(
        direct, "_run_supervised",
        lambda *_: pytest.fail("invalid opaque ID reached a worker"),
    )
    assert direct.deliver(
        profile, ("fixture-account", "fixture-value"),
        "", source_file(tmp_path), "output.mp4", lambda: False,
    ) is False


def test_tls_profile_without_direct_id_is_refused(tmp_path, monkeypatch):
    class Vault:
        def __init__(self):
            self.rows = {}

        def load(self, key):
            return self.rows.get(key)

        def store(self, key, *value):
            self.rows[key] = value

        def delete(self, key):
            self.rows.pop(key, None)

    store = ProfileStore(Vault())
    draft = store.save(Profile.from_input(
        "TLS", r"\\fixture.invalid\media\approved", "445", "ab" * 32
    ))
    profile = store.save(
        draft, "verified",
        ("fixture-account", "fixture-value"), expected=draft,
    )
    monkeypatch.setattr(
        direct, "_run_supervised",
        lambda *_: pytest.fail("TLS profile reached direct delivery"),
    )
    assert direct.deliver(
        profile, ("fixture-account", "fixture-value"),
        "", source_file(tmp_path), "output.mp4", lambda: False,
    ) is False


@pytest.mark.parametrize("subdir", [
    None, "../escape", "batch/../escape", "/absolute", "batch//child", "batch/",
])
def test_subdir_cannot_escape_verified_directory(tmp_path, monkeypatch, subdir):
    monkeypatch.setattr(
        direct, "_run_supervised",
        lambda *_: pytest.fail("escaped subdirectory reached a worker"),
    )
    assert direct.deliver(
        verified_profile(), ("fixture-account", "fixture-value"),
        subdir, source_file(tmp_path), "output.mp4", lambda: False,
    ) is False


@pytest.mark.parametrize("final", [
    "..", "NUL.txt", "a/b", r"a\b", "x:ads", ".tvd-delivery-evil",
])
def test_final_name_is_one_safe_component(tmp_path, final):
    assert direct.deliver(
        verified_profile(), ("fixture-account", "fixture-value"),
        "", source_file(tmp_path), final, lambda: False,
    ) is False


def test_credentials_require_explicit_nonempty_pair(tmp_path):
    source = source_file(tmp_path)
    for credentials in (
        None, ["fixture-account", "fixture-value"],
        ("", "fixture-value"), ("fixture-account", ""),
        ("fixture\0account", "fixture-value"),
    ):
        assert direct.deliver(
            verified_profile(), credentials, "", source, "output.mp4",
            lambda: False,
        ) is False


def test_cancellation_before_start_touches_no_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(
        direct, "_run_supervised",
        lambda *_: pytest.fail("cancelled delivery reached a worker"),
    )
    assert direct.deliver(
        verified_profile(), ("fixture-account", "fixture-value"),
        "", source_file(tmp_path), "output.mp4", lambda: True,
    ) is False


def test_direct_tcp_gates_plaintext_after_session_setup(monkeypatch):
    transport = tls._DirectTcp("fixture.invalid", 445)
    monkeypatch.setattr(tls.smb.Tcp, "send", lambda *_args: None)
    transport.encrypted_only = True
    with pytest.raises(OSError):
        transport.send(b"\xfeSMB")
    transport.send(b"\xfdSMB" + bytes(12))
    monkeypatch.setattr(tls.smb.Tcp, "recv", lambda *_args: b"\xfeSMB")
    with pytest.raises(OSError):
        transport.recv(1)


def test_direct_tcp_packs_real_library_aes_gcm_transform(monkeypatch):
    connection = tls._Connection(
        uuid.uuid4(), "fixture.invalid", require_signing=True
    )
    connection.dialect = tls.Dialects.SMB_3_1_1
    connection.cipher_id = tls.smb.Ciphers.AES_128_GCM
    session = SimpleNamespace(
        session_id=1,
        encryption_key=bytes(16),
        decryption_key=bytes(16),
    )
    connection.session_table[1] = session
    packets = []
    monkeypatch.setattr(
        tls.smb.Tcp, "send", lambda _self, packet: packets.append(packet)
    )
    transport = tls._DirectTcp("fixture.invalid", 445)
    transport.connected = True
    transport.encrypted_only = True
    payload = b"isolated direct delivery frame"
    transport.send(connection._encrypt(payload, session))
    packet, = packets
    assert isinstance(packet, bytes) and packet[:4] == b"\xfdSMB"
    assert payload not in packet
    header = tls.smb.SMB2TransformHeader()
    header.unpack(packet)
    assert connection._decrypt(header) == payload


def test_direct_connection_never_resolves_symlink_referrals(monkeypatch):
    calls = []

    def receive(self, request, **kwargs):
        calls.append((request, kwargs))
        return "response"

    monkeypatch.setattr(tls.smb.Connection, "receive", receive)
    connection = tls._Connection(
        uuid.uuid4(), "fixture.invalid", require_signing=True
    )
    marker = object()
    assert connection.receive(marker) == "response"
    assert calls == [(
        marker,
        {"wait": True, "timeout": 6, "resolve_symlinks": False},
    )]


def test_direct_negotiation_keeps_library_algorithm_offer(monkeypatch):
    calls = []

    class Connection:
        def __init__(self, *_args, **_kwargs):
            self.transport = None
            self.dialect = None
            self.require_signing = True
            self.supports_encryption = True
            self.preauth_integrity_hash_id = tls.smb.HashAlgorithms.SHA_512
            self.cipher_id = tls.smb.Ciphers.AES_128_CCM
            self.server_security_mode = 3

        def connect(self, **kwargs):
            calls.append(kwargs)
            self.transport = tls._DirectTcp("fixture.invalid", 445)
            self.transport.connected = True
            self.dialect = tls.Dialects.SMB_3_1_1

        def disconnect(self, **_kwargs):
            self.transport.connected = False

    monkeypatch.setattr(supervised.multiprocessing, "parent_process", lambda: object())
    monkeypatch.setattr(tls, "_Connection", Connection)
    target = parse_smb_target(r"\\fixture.invalid\media\approved")
    with supervised._direct_channel(target) as connection:
        assert connection.transport.encrypted_only is False
    assert calls == [{
        "dialect": tls.Dialects.SMB_3_1_1,
        "timeout": 5,
    }]
    assert tls.smb.Tcp.__name__ == "Tcp"


def test_authenticated_directory_enforces_encryption_and_uses_capability_prefix(
    monkeypatch,
):
    target = parse_smb_target(r"\\fixture.invalid\media\approved")
    delivery = direct.DirectDeliveryTarget(
        "smb-" + "a" * 64, target, "", ("approved",),
        Path(__file__).resolve(), "output.mp4",
    )
    transport = SimpleNamespace(connected=True, encrypted_only=False)
    connection = SimpleNamespace(
        server_name=target.host, transport=transport,
    )
    session = SimpleNamespace(
        encrypt_data=False, signing_key=b"x", encryption_key=b"y",
        password="fixture-value",
        connect=lambda: None,
        disconnect=lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(direct, "Session", lambda *_args, **_kwargs: session)
    with pytest.raises(OSError), direct._authenticated_directory(
        connection, delivery, "fixture-account", "fixture-value",
    ):
        pytest.fail("unencrypted session reached tree connect")

    session.encrypt_data = True
    tree = SimpleNamespace(
        is_dfs_share=True,
        share_name=r"\\fixture.invalid\media",
        connect=lambda: None,
    )
    monkeypatch.setattr(direct, "TreeConnect", lambda *_args: tree)
    with direct._authenticated_directory(
        connection, delivery, "fixture-account", "fixture-value",
    ) as directory:
        assert directory.qualified is True
        assert directory._qualified_path("output.mp4") == (
            r"fixture.invalid\media\approved\output.mp4"
        )


def test_direct_probe_accepts_capability_bit_but_uses_same_tree_prefix(
    monkeypatch,
):
    target = parse_smb_target(r"\\fixture.invalid\media\approved")
    transport = SimpleNamespace(connected=True, encrypted_only=False)
    connection = SimpleNamespace(
        server_name=target.host, transport=transport,
    )
    session = SimpleNamespace(
        encrypt_data=True,
        signing_key=b"x",
        encryption_key=b"y",
        password="fixture-value",
        connect=lambda: None,
        disconnect=lambda *_args, **_kwargs: None,
    )
    tree = SimpleNamespace(is_dfs_share=True, connect=lambda: None)
    seen = []
    monkeypatch.setattr(tls, "Session", lambda *_args, **_kwargs: session)
    monkeypatch.setattr(tls, "TreeConnect", lambda *_args: tree)
    monkeypatch.setattr(
        tls, "probe_smb_write",
        lambda directory: (
            seen.append(directory.prefix), tls.SmbProbeStatus.WRITABLE
        )[1],
    )
    assert tls.check_directory(
        connection, target, "fixture-account", "fixture-value",
        allow_share_root=True,
    ) is tls.SmbProbeStatus.WRITABLE
    assert seen == [(target.host, target.share)]


def test_remote_handle_offsets_and_no_replace_rename(monkeypatch):
    writes = []
    info = []

    class Handle:
        file_id = b"i" * 16
        connection = SimpleNamespace(
            max_write_size=3,
            max_read_size=3,
            send=lambda request, **_kwargs: (info.append(request), object())[1],
            receive=lambda _request: None,
        )
        tree_connect = SimpleNamespace(
            session=SimpleNamespace(session_id=1),
            tree_connect_id=2,
        )

        def write(self, data, offset):
            writes.append((data, offset))
            return len(data)

        def create(self, *_args):
            return None

        def flush(self):
            return None

        def close(self):
            return None

    handle = Handle()
    monkeypatch.setattr(direct, "Open", lambda *_args: handle)
    directory = direct._RemoteDirectory(None, ("approved",))
    with directory.create_exclusive(".tvd-delivery-" + "a" * 32 + ".tmp") as stream:
        assert stream.write(b"first") == 5
        assert stream.write(b"second") == 6
    assert writes == [
        (b"fir", 0), (b"st", 3), (b"sec", 5), (b"ond", 8),
    ]
    directory.publish_exclusive(
        ".tvd-delivery-" + "a" * 32 + ".tmp", "output.mp4"
    )
    assert len(info) == 1


def test_existing_final_is_not_replaced(monkeypatch):
    handle = SimpleNamespace(
        file_id=b"i" * 16,
        connection=SimpleNamespace(connected=True),
        tree_connect=SimpleNamespace(
            session=SimpleNamespace(session_id=1),
            tree_connect_id=2,
        ),
        close=lambda: None,
        flush=lambda: None,
        write=lambda data, offset: len(data),
    )

    def create(*_args):
        return None

    handle.create = create
    monkeypatch.setattr(direct, "Open", lambda *_args: handle)
    pending = ".tvd-delivery-" + "b" * 32 + ".tmp"
    directory = direct._RemoteDirectory(None, ("approved",))
    with directory.create_exclusive(pending) as _stream:
        pass

    def collision(_handle, _information):
        raise ObjectNameCollision()

    monkeypatch.setattr(direct, "_set_info", collision)
    with pytest.raises(FileExistsError):
        directory.publish_exclusive(pending, "output.mp4")


def test_delivery_reader_chunks_above_negotiated_read_limit():
    offsets = []

    class Handle:
        connection = SimpleNamespace(max_read_size=4)

        def read(self, offset, length):
            offsets.append((offset, length))
            data = b"0123456789"[offset : offset + length]
            return data

    reader = direct._DeliveryReader(Handle(), lambda: None)
    assert reader.read(10) == b"0123456789"
    assert offsets == [(0, 4), (4, 4), (8, 2)]


def test_one_credit_bounds_write_and_read_below_large_negotiated_limit():
    payload = b"x" * 65538
    writes = []
    reads = []

    class Handle:
        connection = SimpleNamespace(
            max_write_size=1024 * 1024,
            max_read_size=1024 * 1024,
            sequence_window={"low": 0, "high": 1},
        )

        def write(self, data, offset):
            writes.append((offset, len(data)))
            return len(data)

        def read(self, offset, length):
            reads.append((offset, length))
            return payload[offset : offset + length]

    handle = Handle()
    writer = direct._DeliveryWriter(handle, lambda: None)
    assert writer.write(payload) == len(payload)
    assert writes == [(0, 65536), (65536, 2)]

    reader = direct._DeliveryReader(handle, lambda: None)
    assert reader.read(len(payload)) == payload
    assert reads == [(0, 65536), (65536, 2)]


def test_large_credit_capacity_keeps_negotiated_maximum_as_limit():
    payload = b"x" * 100001
    writes = []

    class Handle:
        connection = SimpleNamespace(
            max_write_size=100000,
            sequence_window={"low": 5, "high": 25},
        )

        def write(self, data, offset):
            writes.append((offset, len(data)))
            return len(data)

    assert direct._DeliveryWriter(Handle(), lambda: None).write(payload) == (
        len(payload)
    )
    assert writes == [(0, 100000), (100000, 1)]


def test_missing_credit_metadata_uses_one_credit_conservatively():
    writes = []

    class Handle:
        connection = SimpleNamespace(max_write_size=1024 * 1024)

        def write(self, data, offset):
            writes.append((offset, len(data)))
            return len(data)

    assert direct._DeliveryWriter(Handle(), lambda: None).write(
        b"x" * 65537
    ) == 65537
    assert writes == [(0, 65536), (65536, 1)]


def test_zero_available_credit_fails_closed_without_io():
    connection = SimpleNamespace(
        max_write_size=1024 * 1024,
        max_read_size=1024 * 1024,
        sequence_window={"low": 2, "high": 2},
    )
    calls = []
    handle = SimpleNamespace(
        connection=connection,
        write=lambda *_args, **_kwargs: calls.append("write"),
        read=lambda *_args, **_kwargs: calls.append("read"),
    )

    with pytest.raises(OSError, match="credits unavailable"):
        direct._DeliveryWriter(handle, lambda: None).write(b"x")
    with pytest.raises(OSError, match="credits unavailable"):
        direct._DeliveryReader(handle, lambda: None).read(1)
    assert calls == []


def test_zero_progress_io_does_not_spin():
    writes = []
    reads = []
    connection = SimpleNamespace(
        max_write_size=8,
        max_read_size=8,
        sequence_window={"low": 0, "high": 8},
    )
    handle = SimpleNamespace(
        connection=connection,
        write=lambda *_args, **_kwargs: writes.append(None) or 0,
        read=lambda *_args, **_kwargs: reads.append(None) or b"",
    )

    with pytest.raises(OSError, match="short SMB write"):
        direct._DeliveryWriter(handle, lambda: None).write(b"x")
    assert direct._DeliveryReader(handle, lambda: None).read(1) == b""
    assert len(writes) == 1
    assert len(reads) == 1


def test_direct_delivery_streams_file_above_write_and_read_limits(monkeypatch):
    class Handle:
        file_id = b"i" * 16
        connection = SimpleNamespace(
            max_write_size=65536,
            max_read_size=65536,
            send=lambda _request, **_kwargs: object(),
            receive=lambda _request: None,
        )
        tree_connect = SimpleNamespace(
            session=SimpleNamespace(session_id=1),
            tree_connect_id=2,
        )

        def __init__(self):
            self.data = bytearray()

        def create(self, *_args):
            return None

        def write(self, data, offset):
            end = offset + len(data)
            if len(self.data) < end:
                self.data.extend(bytes(end - len(self.data)))
            self.data[offset:end] = data
            return len(data)

        def read(self, offset, length):
            return bytes(self.data[offset : offset + length])

        def flush(self):
            return None

        def close(self):
            return None

    handle = Handle()
    monkeypatch.setattr(direct, "Open", lambda *_args: handle)
    directory = direct._RemoteDirectory(None, ("approved",))
    payload = b"x" * (2_500_011)
    result = direct.deliver_staged_file(
        directory,
        io.BytesIO(payload),
        "large-output.mp4",
        cancelled=lambda: False,
    )
    assert result is direct.DeliveryStatus.DELIVERED
    assert handle.data == payload
    assert directory.pending is None


def test_ambiguous_publish_closes_without_deleting_handle(monkeypatch):
    calls = []

    class Handle:
        file_id = b"i" * 16
        connection = SimpleNamespace(max_write_size=8, max_read_size=8)
        tree_connect = SimpleNamespace(
            session=SimpleNamespace(session_id=1),
            tree_connect_id=2,
        )

        def create(self, *_args):
            return None

        def write(self, data, offset):
            return len(data)

        def flush(self):
            return None

        def close(self):
            calls.append("close")

    monkeypatch.setattr(direct, "Open", lambda *_args: Handle())
    pending = ".tvd-delivery-" + "c" * 32 + ".tmp"
    directory = direct._RemoteDirectory(None, ("approved",))
    with directory.create_exclusive(pending):
        pass

    def ambiguous(_handle, _information):
        raise OSError("connection dropped during publish")

    monkeypatch.setattr(direct, "_set_info", ambiguous)
    with pytest.raises(OSError):
        directory.publish_exclusive(pending, "output.mp4")
    with pytest.raises(OSError):
        directory.remove(pending)
    assert calls == ["close"]
    assert directory.pending == pending


def test_generic_smb_publish_exception_keeps_publish_ambiguous(monkeypatch):
    calls = []

    class Handle:
        file_id = b"i" * 16
        connection = SimpleNamespace(max_write_size=8, max_read_size=8)
        tree_connect = SimpleNamespace(
            session=SimpleNamespace(session_id=1),
            tree_connect_id=2,
        )

        def create(self, *_args):
            return None

        def write(self, data, offset):
            return len(data)

        def flush(self):
            return None

        def close(self):
            calls.append("close")

    monkeypatch.setattr(direct, "Open", lambda *_args: Handle())
    pending = ".tvd-delivery-" + "d" * 32 + ".tmp"
    directory = direct._RemoteDirectory(None, ("approved",))
    with directory.create_exclusive(pending):
        pass

    def transport_failure(_handle, _information):
        raise SMBException("connection timed out")

    monkeypatch.setattr(direct, "_set_info", transport_failure)
    with pytest.raises(OSError):
        directory.publish_exclusive(pending, "output.mp4")
    assert directory.publish_started is True
    with pytest.raises(OSError):
        directory.remove(pending)
    assert directory.publish_started is False
    assert directory.pending == pending
    assert calls == ["close"]


def test_rename_information_uses_utf16_text_path():
    information = FileRenameInformation()
    information["replace_if_exists"] = False
    information["root_directory"] = 0
    information["file_name"] = r"fixture.invalid\media\approved\作品.mp4"
    packed = information.pack()
    parsed = FileRenameInformation()
    parsed.unpack(packed)
    assert parsed["file_name"].get_value() == (
        r"fixture.invalid\media\approved\作品.mp4"
    )
    assert parsed["file_name_length"].get_value() == len(
        r"fixture.invalid\media\approved\作品.mp4".encode("utf-16-le")
    )


@pytest.mark.parametrize("size,expected", [
    (0, 30.0),
    (2_500_011, 38.14714050292969),
    (100_000_000_000, 180.0),
])
def test_large_file_watchdog_is_size_aware_and_bounded(size, expected):
    assert direct._quiet_limit(size) == pytest.approx(expected)


def test_delivery_signal_drain_finds_ok_after_queued_progress():
    class Pipe:
        def __init__(self):
            self.frames = deque([b"+", b"+", b"+", b"ok"])

        def poll(self, _timeout):
            return bool(self.frames)

        def recv_bytes(self, _size):
            return self.frames.popleft()

    summary = direct._drain_delivery_signals(Pipe())
    assert summary == {
        "messages": 4,
        "progress": 3,
        "ok": True,
        "invalid": False,
        "eof": False,
    }


@pytest.mark.parametrize("cancelled,protocol_error,exitcode,cleanup_failed,expected", [
    (False, False, 0, False, True),
    (True, False, 0, False, False),
    (False, True, 0, False, False),
    (False, False, 1, False, False),
    (False, False, 0, True, False),
])
def test_success_requires_drain_ack_clean_exit_and_reap(
    cancelled, protocol_error, exitcode, cleanup_failed, expected,
):
    assert direct._delivery_succeeded(
        acknowledged=True,
        cancelled=cancelled,
        protocol_error=protocol_error,
        exitcode=exitcode,
        cleanup_failed=cleanup_failed,
    ) is expected
