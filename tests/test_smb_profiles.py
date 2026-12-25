from concurrent.futures import Future
import sys

import pytest
from tvd_smb_profiles import Profile, ProfileStore


def sample():
    return Profile.from_input("QA", r"\\fixture.invalid\temporary\qa", "8445", "ab"*32)


class Vault:
    def __init__(self):
        self.entries = {}

    def load(self, binding):
        return self.entries.get(binding)

    def store(self, binding, account, password):
        self.entries[binding] = (account, password)

    def delete(self, binding):
        self.entries.pop(binding, None)


def test_summary_no_secrets_or_target_and_pin_rotation():
    store = ProfileStore(Vault())
    p = sample()
    store.save(p)
    assert store.summary() == [{"name": "QA", "status": "saved", "checked": ""}]
    stored = store.save(p, "verified", ("fixture-account", "fixture-value"))
    assert store.profiles()["QA"] == stored
    assert store.vault.load(stored.binding) == ("fixture-account", "fixture-value")
    row, = store.summary()
    assert set(row) == {"name", "status", "checked"}
    assert row["checked"] and row["status"] == "verified"
    with pytest.raises(ValueError, match="alias_used"):
        store.save(Profile.from_input(p.alias, p.unc, p.port, "cd"*32))
    updated = store.save(stored, "auth_failed")
    assert updated.key == stored.key
    assert store.summary()[0]["status"] == "auth_failed"
    store.forget(updated)
    assert store.summary() == []
    assert not store.vault.load(stored.binding)


@pytest.mark.parametrize("index,value", [(0, "a\tb"), (1, "bad"), (1, r"\\host\share"),
                                        (2, "0"), (2, "70000"), (3, "01")])
def test_profile_validation(index, value):
    p = sample()
    fields = [p.alias, p.unc, p.port, p.pin]
    fields[index] = value
    with pytest.raises(ValueError):
        Profile.from_input(*fields)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_desktop_save_restart_and_rpc(tmp_path):
    from tvd_smb_vault import WindowsVault
    import gui
    path = tmp_path / "vault"
    store = ProfileStore(WindowsVault(path))
    p = store.save(sample(), "verified", ("fixture-account", "fixture-value"))
    api = object.__new__(gui.Api)
    api.cfg = {}
    api.allowed_roots = []
    api.runtime_mode = "desktop"
    api._desktop_smb_profiles = ProfileStore(WindowsVault(path))
    assert api._desktop_smb_profiles.vault.load(p.binding) == ("fixture-account", "fixture-value")
    assert api.get_settings()["smb_profiles"] == store.summary()
    api.runtime_mode = "headless"
    assert "smb_profiles" not in api.get_settings()
    assert len(list(path.iterdir())) == 2
    for item in path.iterdir():
        assert item.suffix == ".bin"
        assert all(raw not in item.read_bytes() for raw in (b"fixture", b"temporary", b"fixture-value"))


@pytest.fixture
def panel(smb_desktop):
    from tvd_smb_profile_panel import ProfilePanel

    class Session:
        def __init__(self, *args):
            self.approval = object()
            self.ready, self.result = Future(), Future()
            self.failure = "identity"
            self.closed = False

        def live(self):
            return not self.closed

        def verify_peer(self, approval):
            assert approval is self.approval
            return self.ready

        def connect_and_verify(self, approval, account, password):
            assert approval is self.approval and self.ready.result() is True
            assert account and password
            return self.result

        def close(self):
            self.closed = True

    ui = ProfilePanel(smb_desktop, ProfileStore(Vault()), factory=Session)
    for (var, _), value in zip(ui.inputs, ["QA", "fixture.invalid", "temporary", "qa", "8445", "ab"*32]):
        var.set(value)
    yield ui
    ui.destroy()


def complete(ui, value):
    if ui.timer is not None:
        ui.after_cancel(ui.timer)
        ui.timer = None
    ui.pending.set_result(value)
    ui.poll()


def test_draft_identity_rejection_and_edit_reset(panel):
    panel.save()
    assert panel.store.summary()[0]["status"] == "saved"
    assert panel.password.instate(["disabled"])
    panel.verify()
    assert panel.password.instate(["disabled"])
    complete(panel, False)
    assert panel.password.instate(["disabled"])
    assert panel.store.summary()[0]["status"] == "identity"
    panel.verify()
    complete(panel, True)
    panel.password.insert(0, "fixture")
    session = panel.session
    panel.inputs[-1][0].set("cd"*32)
    assert not panel.password.get() and panel.password.instate(["disabled"])
    assert session.closed


@pytest.mark.parametrize("outcome", ["verified", "auth_failed", "permission", "cleanup", "path"])
def test_native_outcomes(panel, outcome):
    from tvd_smb_add_panel import VerifyResult
    panel.save()
    panel.verify()
    complete(panel, True)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")
    panel.submit()
    assert not panel.password.get()
    complete(panel, VerifyResult(outcome))
    assert panel.secret is None and panel.session is None
    p = panel.store.profiles()["QA"]
    assert p.state == outcome
    assert bool(p.key) == (outcome == "verified")
    if p.key:
        panel.verify()
        complete(panel, True)
        panel.saved.set(True)
        panel.toggle_saved()
        assert not panel.password.get()
        panel.submit()
        complete(panel, VerifyResult.VERIFIED)
        assert not panel.store.vault.load(p.binding)


def test_saved_profile_reopens_as_separate_fields_and_no_secrets(panel):
    panel.save()
    panel.choose()
    assert panel.share.get() == "temporary"
    assert panel.directory.get() == "qa"
    assert panel.account.get() == panel.password.get() == ""
    assert panel.password.instate(["disabled"])
    panel.selector.current(0)
    panel.choose()
    assert all(not var.get() for var, _ in panel.inputs)


@pytest.mark.parametrize("field,value", [(1, "host/share"), (2, ""), (2, "share/path"),
                                         (3, ""), (3, "../outside"), (4, "99999"), (5, "ab")])
def test_bad_target_never_starts_verification(panel, field, value):
    panel.inputs[field][0].set(value)
    panel.verify()
    assert panel.session is None and panel.pending is None
    assert panel.connect.instate(["disabled"])
    assert not panel.store.summary()


def test_disconnected_session_revokes_input_before_submit(panel):
    panel.verify()
    complete(panel, True)
    panel.password.insert(0, "synthetic")
    panel.session.close()
    panel.submit()
    assert panel.password.instate(["disabled"]) and panel.password.get() == ""
    assert panel.session is None


def test_removed_connection_cannot_reuse_verified_session(panel):
    panel.save()
    panel.verify()
    complete(panel, True)
    panel.store.forget(panel.profile)
    panel.submit()
    assert panel.session is None and panel.connect.instate(["disabled"])
    assert panel.store.summary() == []


def test_delete_index_failure_does_not_silently_lose_credentials(monkeypatch):
    store = ProfileStore(Vault())
    stored = store.save(sample(), "verified", ("fixture", "synthetic"))
    def reject(*args):
        raise OSError()
    monkeypatch.setattr(store, "_write", reject)
    with pytest.raises(OSError):
        store.forget(stored)
    assert store.vault.load(stored.binding)
    assert store.profiles()["QA"] == stored


def test_failed_result_update_restores_existing_record(monkeypatch):
    store = ProfileStore(Vault())
    stored = store.save(sample(), "verified", ("fixture", "synthetic"))

    def reject(*args):
        raise OSError()

    monkeypatch.setattr(store, "_write", reject)
    with pytest.raises(OSError):
        store.save(stored, "auth_failed")
    assert store.profiles()["QA"] == stored
    assert store.vault.load(stored.binding) == ("fixture", "synthetic")


def test_stale_profile_cannot_replace_new_credential_binding():
    store = ProfileStore(Vault())
    stale = store.save(sample())
    stored = store.save(stale, "verified", ("fixture", "synthetic"))
    with pytest.raises(ValueError, match="changed"):
        store.save(stale, "auth_failed", expected=stale)
    assert store.profiles()["QA"] == stored
    assert store.vault.load(stored.binding) == ("fixture", "synthetic")


def test_store_cas_rejects_replacement_before_write():
    store = ProfileStore(Vault())
    stale = sample()
    stored = store.save(stale)
    store.forget(stored)
    store.save(Profile.from_input(
        "QA", r"\\fixture.invalid\temporary\other", "8445", "ab"*32))
    with pytest.raises(ValueError, match="changed"):
        store.save(stored, "auth_failed", expected=stored)
    assert store.profiles()["QA"].unc.endswith(r"\other")


def test_store_cas_rejects_removed_record():
    store = ProfileStore(Vault())
    stored = store.save(sample())
    store.forget(stored)
    with pytest.raises(ValueError, match="changed"):
        store.save(stored, "auth_failed", expected=stored)
    assert store.profiles() == {}


def test_store_cas_rejects_unexpected_new_record():
    store = ProfileStore(Vault())
    stored = store.save(sample())
    with pytest.raises(ValueError, match="changed"):
        store.save(stored, "auth_failed", expected=None)
    assert store.profiles()["QA"] == stored


def test_first_unsaved_identity_failure_is_saved_for_settings(panel):
    assert panel.store.summary() == []
    panel.verify()
    complete(panel, False)
    row, = panel.store.summary()
    assert row["name"] == "QA" and row["status"] == "identity"
    assert row["checked"]
    assert not panel.store.profiles()["QA"].key


def test_first_auth_failure_is_saved_without_credentials(panel):
    from tvd_smb_add_panel import VerifyResult

    panel.verify()
    complete(panel, True)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")
    panel.submit()
    complete(panel, VerifyResult.AUTH_FAILED)
    stored = panel.store.profiles()["QA"]
    assert stored.state == "auth_failed" and not stored.key
    assert panel.store.summary()[0]["status"] == "auth_failed"
    assert panel.secret is None and panel.submitted is None


def test_result_storage_failure_leaves_no_new_credential(panel, monkeypatch):
    from tvd_smb_add_panel import VerifyResult

    panel.verify()
    complete(panel, True)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")
    real_write = panel.store._write

    def reject(rows):
        if any(profile.state == "verified" for profile in rows.values()):
            raise OSError()
        real_write(rows)

    monkeypatch.setattr(panel.store, "_write", reject)
    panel.submit()
    complete(panel, VerifyResult.VERIFIED)
    marked = panel.store.profiles()["QA"]
    assert marked.state == "interrupted" and not marked.key
    assert not any(key.startswith("smb-") for key in panel.store.vault.entries)
    assert panel.status.get() == "Windows 本地加密存储不可用，未能保存验证结果。"


def test_record_removed_during_auth_failure_stays_removed(panel):
    from tvd_smb_add_panel import VerifyResult

    panel.save()
    panel.verify()
    complete(panel, True)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")
    panel.submit()
    submitted = panel.profile
    panel.store.forget(submitted)
    complete(panel, VerifyResult.AUTH_FAILED)
    assert panel.store.summary() == []
    assert panel.store.profiles() == {}
    assert panel.session is None


def test_record_replaced_during_verification_cannot_auto_connect(panel):
    panel.save()
    panel.verify()
    complete(panel, True)
    original = panel.profile
    replacement = panel.store.save(
        Profile.from_input("OTHER", r"\\fixture.invalid\temporary\other", "8445", "ab"*32)
    )
    panel.store.forget(original)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")
    panel.submit()
    assert panel.session is None
    assert panel.password.get() == "" and panel.password.instate(["disabled"])
    assert panel.store.profiles() == {"OTHER": replacement}


def test_editor_change_during_submission_cancels_and_does_not_write_back(panel):
    panel.save()
    panel.verify()
    complete(panel, True)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")
    panel.submit()
    marked = panel.store.profiles()["QA"]
    assert marked.state == "interrupted"
    assert panel.submitted == marked
    pending = panel.pending
    panel.inputs[0][0].set("OTHER")
    assert pending.cancelled()
    assert panel.pending is None and panel.submitted is None
    assert panel.store.profiles()["QA"] == marked
    assert "OTHER" not in panel.store.profiles()


def test_interrupted_result_can_be_retried_without_reusing_old_credentials(panel):
    from tvd_smb_add_panel import VerifyResult

    stored = panel.store.save(panel.read_profile(), "verified", ("fixture", "synthetic"))
    panel.refresh(stored.alias)
    panel.choose()
    assert panel.status.get().startswith("上次结果 · 已验证并保存")
    panel.verify()
    complete(panel, True)
    panel.saved.set(True)
    panel.toggle_saved()
    panel.submit()
    marked = panel.store.profiles()[stored.alias]
    assert marked.state == "interrupted"
    panel.reset()
    panel.refresh(stored.alias)
    panel.choose()
    assert panel.status.get().startswith("上次结果 · 上次验证未完成")
    assert panel.account.get() == panel.password.get() == ""
    assert panel.reuse.instate(["disabled"])


def test_old_credential_delete_failure_is_reported(panel, monkeypatch):
    from tvd_smb_add_panel import VerifyResult

    stored = panel.store.save(panel.read_profile(), "verified", ("old-account", "old-value"))
    panel.refresh(stored.alias)
    panel.choose()
    panel.verify()
    complete(panel, True)
    panel.account.insert(0, "synthetic")
    panel.password.insert(0, "synthetic")

    def reject(binding):
        raise OSError("synthetic")

    monkeypatch.setattr(panel.store.vault, "delete", reject)
    panel.submit()
    complete(panel, VerifyResult.VERIFIED)
    updated = panel.store.profiles()["QA"]
    assert updated.state == "verified"
    assert panel.status.get() == "验证结果已保存，但旧凭据未能删除。请由管理员核查本机 SMB 加密存储目录。"
