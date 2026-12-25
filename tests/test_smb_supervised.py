import hashlib
import ssl
from unittest.mock import MagicMock

import pytest
import tvd_smb_supervised as native

TARGET = native.parse_smb_target(r"\\fixture.invalid\temp\test")


def test_no_adapter_no_sign_in(monkeypatch):
    monkeypatch.setenv("TVD_TEMP_SMB_UNC", TARGET.unc)
    monkeypatch.setenv("TVD_TEMP_SMB_TLS_PORT", "8445")
    monkeypatch.setenv("TVD_TEMP_SMB_CERT_SHA256", "a" * 64)
    assert native.smb_session_from_environment() is None
    session = native.smb_session_from_environment(probe=pytest.fail)
    assert session.approved_for(TARGET)
    assert session.approved_for(native.parse_smb_target(TARGET.unc + "2")) is None
    with pytest.raises(ValueError):
        session.connect_and_verify(session.approval, "fixture", "fixture")
    session.close()
    assert session.approved_for(TARGET) is None


@pytest.mark.parametrize("matches", [True, False])
def test_leaf_pin_and_socket_ownership(monkeypatch, matches):
    raw, ctx = MagicMock(), MagicMock()
    monkeypatch.setattr(native.socket, "create_connection", lambda *a, **kw: raw)
    monkeypatch.setattr(ssl, "SSLContext", lambda *_: ctx)
    conn = ctx.wrap_socket.return_value
    conn.getpeercert.return_value = b"fixture"
    pin = hashlib.sha256(b"fixture").hexdigest()
    if matches:
        assert native._checked_socket(TARGET, 8445, pin) is conn
        conn.close.assert_not_called()
    else:
        with pytest.raises(ValueError, match="untrusted_peer"):
            native._checked_socket(TARGET, 8445, "0" * 64)
        conn.close.assert_called_once()
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
