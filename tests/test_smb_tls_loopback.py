"""Loopback only: real TLS, real client negotiation, synthetic SMB response.

No session setup, credentials, shares or filesystem operations on the peer.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import multiprocessing
import socket
import ssl
import threading
import uuid

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from smbprotocol import connection as smb
from smbprotocol.header import SMB2HeaderResponse, Commands

from tvd_smb import parse_smb_target
from tvd_smb_supervised import NativeProbeSession
from tvd_smb_tls_probe import check_directory


def response():
    msg = smb.SMB2NegotiateResponse()
    msg["security_mode"] = 3
    msg["dialect_revision"] = 0x0311
    msg["server_guid"] = uuid.uuid4()
    msg["system_time"] = msg["server_start_time"] = datetime.now(timezone.utc)
    for field in ("max_read_size", "max_write_size", "max_transact_size"):
        msg[field] = 65536
    integrity = smb.SMB2NegotiateContextRequest()
    integrity["context_type"] = smb.NegotiateContextType.SMB2_PREAUTH_INTEGRITY_CAPABILITIES
    integrity["data"] = smb.SMB2PreauthIntegrityCapabilities()
    integrity["data"]["hash_algorithms"] = [smb.HashAlgorithms.SHA_512]
    integrity["data"]["salt"] = bytes(32)
    enc = smb.SMB2NegotiateContextRequest()
    enc["context_type"] = smb.NegotiateContextType.SMB2_ENCRYPTION_CAPABILITIES
    enc["data"] = smb.SMB2EncryptionCapabilities()
    enc["data"]["ciphers"] = [smb.Ciphers.AES_128_GCM]
    msg["negotiate_context_list"] = [integrity, enc]
    header = SMB2HeaderResponse()
    header["command"] = Commands.SMB2_NEGOTIATE
    header["flags"] = 1
    header["credit_response"] = 1
    header["data"] = msg.pack()
    payload = header.pack()
    return len(payload).to_bytes(4, "big") + payload


def local_context(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "fixture.invalid")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(minutes=5))
            .sign(key, hashes.SHA256()))
    pem = tmp_path / "local.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pem)
    pem.unlink()
    return ctx, sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


@pytest.mark.parametrize("mode", ["match", "wrong", "cancel", "timeout"])
def test_native_precheck_on_loopback(tmp_path, mode):
    pytest.importorskip("tkinter")
    ctx, pin = local_context(tmp_path)
    seen = []
    ready = threading.Event()
    baseline = {p.pid for p in multiprocessing.active_children()}
    data = response()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(10)

        def serve():
            try:
                with listener.accept()[0] as raw, ctx.wrap_socket(raw, server_side=True) as peer:
                    peer.settimeout(12)
                    with peer.makefile("rb") as reader:
                        size = int.from_bytes(reader.read(4), "big")
                        if size:
                            seen.append(reader.read(size))
                            ready.set()
                            if mode == "match":
                                peer.sendall(data)
                            if reader.read(1):
                                seen.append(b"unexpected data")
            except (ConnectionAbortedError, ConnectionResetError, ssl.SSLEOFError):
                # A pin mismatch can close TLS before the peer sends its tickets.
                if mode != "wrong" and not seen:
                    raise

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        target = parse_smb_target(r"\\127.0.0.1\temporary\isolated")
        session = NativeProbeSession(target, listener.getsockname()[1],
                                     "0"*64 if mode == "wrong" else pin, check_directory)
        try:
            future = session.verify_peer(session.approval)
            if mode == "cancel":
                assert ready.wait(8)
                session.cancel()
            assert future.result(timeout=15) is (mode == "match")
        finally:
            session.close()
            worker.join(3)
        assert not worker.is_alive()
        assert not session.live()
        assert {p.pid for p in multiprocessing.active_children()} == baseline
        if mode == "wrong":
            assert not seen
        else:
            assert len(seen) == 1
            assert seen[0][:4] == b"\xfeSMB" and seen[0][12:14] == bytes(2)
