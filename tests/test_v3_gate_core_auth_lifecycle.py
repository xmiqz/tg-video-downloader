"""Exercise private token storage and restart/expiry using synthetic credentials."""
import json
import os
import stat

from server_auth import AuthManager, FAILURE_WINDOW_SECS, tokens_equal

PASSWORD = "synthetic-test-password-for-local-lifecycle"


def test_setup_reuses_token_and_restart_cleans_stale_record(tmp_path):
    first = AuthManager(tmp_path, iterations=10)
    bootstrap = first.bootstrap_token()
    assert bootstrap and AuthManager(tmp_path, iterations=10).bootstrap_token() == bootstrap
    if os.name != "nt":
        assert stat.S_IMODE(first.token_file.stat().st_mode) == 0o600
    assert first.setup(bootstrap, PASSWORD).ok
    if os.name != "nt":
        assert stat.S_IMODE(first.auth_path.stat().st_mode) == 0o600
    first.token_file.write_text("stale-offline-bootstrap-fixture", encoding="utf-8")
    restarted = AuthManager(tmp_path, iterations=10)
    assert restarted.configured and restarted.bootstrap_token() == ""
    assert not restarted.token_file.exists()


def test_expired_failure_window_and_ephemeral_session_are_pruned(tmp_path):
    now = [1_000.0]
    manager = AuthManager(tmp_path, iterations=10, session_hours=1, clock=lambda: now[0])
    initial = manager.setup(manager.bootstrap_token(), PASSWORD)
    assert initial.ok
    assert not manager.login("wrong", "fixture").ok
    assert "fixture" in manager._failures
    now[0] += max(manager.session_seconds, FAILURE_WINDOW_SECS) + 1
    replacement = manager.login(PASSWORD, "fixture")
    assert replacement.ok
    assert initial.session_token not in manager._sessions
    assert "fixture" not in manager._failures
    assert manager.session_valid(replacement.session_token)
    manager.logout(None)
    assert manager.session_valid(replacement.session_token)
    assert not tokens_equal("valid-text", object())


def test_logout_retains_valid_revocation_and_removes_stale_entries(tmp_path):
    now = [1_000.0]
    manager = AuthManager(tmp_path, iterations=10, clock=lambda: now[0])
    assert manager.setup(manager.bootstrap_token(), PASSWORD).ok
    old = manager.login(PASSWORD, "fixture", remember=True)
    assert old.ok
    now[0] = old.expires_at + 1
    manager.logout(old.session_token)
    assert json.loads(manager.auth_path.read_text(encoding="utf-8"))["revoked_sessions"] == []
    active = manager.login(PASSWORD, "fixture", remember=True)
    assert active.ok
    repair = json.loads(manager.auth_path.read_text(encoding="utf-8"))
    repair["revoked_sessions"] = ["damaged-record", {"id": "old", "expires_at": 100}]
    manager.auth_path.write_text(json.dumps(repair), encoding="utf-8")
    restarted = AuthManager(tmp_path, iterations=10, clock=lambda: now[0])
    restarted.logout(active.session_token)
    entries = json.loads(restarted.auth_path.read_text(encoding="utf-8"))["revoked_sessions"]
    assert len(entries) == 1 and entries[0]["expires_at"] == active.expires_at
    assert not restarted.session_valid(active.session_token)
