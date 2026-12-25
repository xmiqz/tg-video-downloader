import re
import sys
from concurrent.futures import Future
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from tvd_smb import SmbProbeStatus, parse_smb_target
from tvd_smb_add_panel import VerifyResult
from tvd_smb_profiles import (
    DIRECT_SMB_MODE,
    Profile,
    ProfileStore,
)


class Vault:
    def __init__(self):
        self.records = {}

    def load(self, key):
        return self.records.get(key)

    def store(self, key, *payload):
        self.records[key] = payload

    def delete(self, key):
        self.records.pop(key, None)


def test_direct_profile_root_mode_id_and_old_summary_shape():
    store = ProfileStore(Vault())
    profile = Profile.direct(r"\\fixture-nas.example.test\media")
    assert (profile.port, profile.pin, profile.unc) == (
        445,
        DIRECT_SMB_MODE,
        r"\\fixture-nas.example.test\media",
    )
    assert profile.alias.startswith("SMB ")
    assert "fixture-nas" not in profile.alias
    assert "media" not in profile.alias
    draft = store.save(profile)
    assert set(store.summary()[0]) == {"name", "status", "checked"}
    verified = store.save(
        draft,
        "verified",
        ("fixture-user", "fixture-secret"),
        expected=draft,
    )
    row, = store.summary()
    assert set(row) == {"name", "status", "checked", "id"}
    assert re.fullmatch(r"smb-[a-f0-9]{64}", row["id"])
    assert row["id"] == verified.target_id
    assert "fixture-secret" not in str(row)

    renamed = store.rename_direct(verified, "Fixture media")
    assert renamed.target_id == verified.target_id
    failed = store.save(
        renamed, "read_failed", expected=renamed
    )
    assert failed.target_id == ""
    assert set(store.summary()[0]) == {"name", "status", "checked"}

    reverified = store.save(
        failed,
        "verified",
        ("fixture-user-2", "fixture-secret-2"),
        expected=failed,
    )
    assert reverified.target_id != verified.target_id
    store.forget(reverified)
    assert store.summary() == []


def test_tls_profile_summary_keeps_exact_legacy_three_fields():
    store = ProfileStore(Vault())
    profile = Profile.from_input(
        "Pinned TLS",
        r"\\fixture-nas.example.test\media\temporary",
        "8445",
        "ab" * 32,
    )
    draft = store.save(profile)
    store.save(
        draft,
        "verified",
        ("fixture-user", "fixture-secret"),
        expected=draft,
    )
    row, = store.summary()
    assert set(row) == {"name", "status", "checked"}


@pytest.mark.parametrize(
    "value",
    (
        r"\\fixture-nas.example.test\ADMIN$",
        r"\\fixture-nas.example.test\media\..",
        r"\\fixture-nas.example.test:445\media",
    ),
)
def test_direct_profile_never_accepts_windows_special_shares_or_ports(value):
    with pytest.raises(ValueError):
        Profile.direct(value)


def test_verify_result_exposes_specific_write_failure_codes():
    assert VerifyResult.CREATE_FAILED.value == "create_failed"
    assert VerifyResult.FLUSH_FAILED.value == "flush_failed"
    assert VerifyResult.READ_FAILED.value == "read_failed"
    assert VerifyResult.DFS_UNSUPPORTED.value == "dfs_unsupported"
    assert VerifyResult.ENCRYPTION_FAILED.value == "encryption_failed"
    assert SmbProbeStatus.CREATE_FAILED.value == "create_failed"
    assert SmbProbeStatus.FLUSH_FAILED.value == "flush_failed"
    assert SmbProbeStatus.READ_FAILED.value == "read_failed"
    assert SmbProbeStatus.DFS_UNSUPPORTED.value == "dfs_unsupported"
    assert SmbProbeStatus.ENCRYPTION_FAILED.value == "encryption_failed"


def test_direct_session_contract_uses_only_the_confirmed_target():
    from tvd_smb_supervised import DIRECT_SMB_ID, DirectNativeProbeSession

    target = parse_smb_target(r"\\fixture-nas.example.test\media")
    session = DirectNativeProbeSession(target)
    try:
        assert session.port == 445
        assert session.approval.target == target
        assert session.approval.identity_ref == DIRECT_SMB_ID
    finally:
        session.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_foreground_navigation_accepts_only_one_parseable_local_target():
    from wv2_app import _SMB_DIRECT_NAV, _direct_smb_target

    unc = r"\\fixture-nas.example.test\media"
    assert _direct_smb_target(_SMB_DIRECT_NAV + quote(unc, safe="")).unc == unc
    for bad in (
        "",
        "%FF",
        "%5",
        "https://fixture.invalid/",
        quote(r"\\fixture.invalid\share\..", safe=""),
        quote(unc, safe="") + "?password=not-accepted",
        "a" * 5000,
    ):
        assert _direct_smb_target(_SMB_DIRECT_NAV + bad) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_webview_direct_navigation_needs_foreground_gesture(monkeypatch):
    import wv2_app

    unc = r"\\fixture-nas.example.test\media"
    uri = wv2_app._SMB_DIRECT_NAV + quote(unc, safe="")
    sender = object()
    posts = []
    opened = []
    host = SimpleNamespace(
        post_desktop_action=lambda callback: posts.append(callback),
        open_smb_panel=lambda **kwargs: opened.append(kwargs),
    )
    view = object.__new__(wv2_app._WindowView)
    view.win = SimpleNamespace(host_app=host)
    view.webview = sender
    monkeypatch.setattr(view, "_smb_page_active", lambda: True)
    monkeypatch.setattr(wv2_app, "_wv_string", lambda *_args: uri)

    def navigate(*, gesture, redirect):
        def fake_com(_args, slot, _types, values):
            if slot == 8:
                return wv2_app.S_OK
            if slot == 4:
                values[0]._obj.value = int(gesture)
                return wv2_app.S_OK
            if slot == 5:
                values[0]._obj.value = int(redirect)
                return wv2_app.S_OK
            return wv2_app.E_UNEXPECTED

        monkeypatch.setattr(wv2_app, "com_call", fake_com)
        assert view._on_navigation(sender, object()) == wv2_app.S_OK

    navigate(gesture=False, redirect=False)
    assert posts == []
    navigate(gesture=True, redirect=True)
    assert posts == []
    monkeypatch.setattr(wv2_app, "_wv_string", lambda *_args: uri + "?password=x")
    navigate(gesture=True, redirect=False)
    assert posts == []

    monkeypatch.setattr(wv2_app, "_wv_string", lambda *_args: uri)
    navigate(gesture=True, redirect=False)
    assert len(posts) == 1
    posts[0]()
    assert opened == [{"direct_target": parse_smb_target(unc), "language": "zh-CN", "theme": "dark"}]
    posts.clear()
    for suffix in ("/locale/fr", "?password=x/locale/en", "/locale/en/locale/ja"):
        monkeypatch.setattr(wv2_app, "_wv_string", lambda *_args, suffix=suffix: uri + suffix)
        navigate(gesture=True, redirect=False)
        assert posts == []
    for language in ("en", "ja", "zh-CN"):
        monkeypatch.setattr(wv2_app, "_wv_string", lambda *_args, language=language: uri + "/locale/" + language)
        navigate(gesture=False, redirect=False)
        assert posts == []
        navigate(gesture=True, redirect=False)
        assert len(posts) == 1
        posts.pop()()
        assert opened[-1] == {"direct_target": parse_smb_target(unc), "language": language, "theme": "dark"}


def test_native_confirmation_precedes_session_and_password_use(smb_desktop):
    from tvd_smb_direct_panel import DirectCredentialsPanel

    created = []

    class Session:
        def __init__(self, target):
            self.approval = object()
            self.verify = Future()
            self.result = Future()
            self.failure = "protocol"
            self.calls = []
            self.closed = False
            created.append((target, self))

        def verify_peer(self, approval):
            assert approval is self.approval
            return self.verify

        def live(self):
            return not self.closed

        def connect_and_verify(self, approval, account, password):
            assert approval is self.approval
            self.calls.append((account, password))
            return self.result

        def close(self):
            self.closed = True

    target = parse_smb_target(r"\\fixture-nas.example.test\media")
    store = ProfileStore(Vault())
    panel = DirectCredentialsPanel(
        smb_desktop, store, target, factory=Session
    )
    panel.pack()
    try:
        assert created == []
        assert panel.password.instate(["disabled"])
        panel.confirm_target()
        assert len(created) == 1 and created[0][0] == target
        session = created[0][1]
        assert panel.password.instate(["disabled"])

        session.verify.set_result(True)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        assert panel.pending is None
        assert not panel.password.instate(["disabled"])

        panel.domain.insert(0, "WORKGROUP")
        panel.account.insert(0, "fixture-user")
        panel.password.insert(0, "fixture-password")
        panel.submit()
        assert session.calls == [
            (r"WORKGROUP\fixture-user", "fixture-password")
        ]
        assert panel.password.get() == ""
        assert panel.password.instate(["disabled"])

        session.result.set_result(VerifyResult.VERIFIED)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        row, = store.summary()
        assert row["status"] == "verified"
        assert re.fullmatch(r"smb-[a-f0-9]{64}", row["id"])
        assert "fixture-password" not in str(store.summary())
    finally:
        panel.destroy()
    assert session.closed


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_expired_direct_session_immediately_clears_and_disables_inputs(
    smb_desktop,
):
    from tvd_smb_direct_panel import DirectCredentialsPanel

    class Session:
        def __init__(self, target):
            self.approval = object()
            self.verify = Future()
            self.result = Future()
            self.failure = "unavailable"
            self.available = True
            self.closed = False

        def verify_peer(self, approval):
            return self.verify

        def live(self):
            return self.available and not self.closed

        def connect_and_verify(self, approval, account, password):
            return self.result

        def close(self):
            self.closed = True

    store = ProfileStore(Vault())
    panel = DirectCredentialsPanel(
        smb_desktop,
        store,
        parse_smb_target(r"\\fixture-nas.example.test\media"),
        factory=Session,
    )
    panel.pack()
    try:
        panel.confirm_target()
        session = panel.session
        session.verify.set_result(True)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        panel.domain.insert(0, "WORKGROUP")
        panel.account.insert(0, "fixture-user")
        panel.password.insert(0, "fixture-password")

        session.available = False
        panel.check_live()

        assert panel.session is None
        assert session.closed
        assert panel.domain.get() == ""
        assert panel.account.get() == ""
        assert panel.password.get() == ""
        assert panel.domain.instate(["disabled"])
        assert panel.account.instate(["disabled"])
        assert panel.password.instate(["disabled"])
        assert panel.connect.instate(["disabled"])
        row, = store.summary()
        assert row["status"] == "unavailable"
        assert "id" not in row
    finally:
        panel.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_submit_rechecks_live_session_before_reading_credentials(smb_desktop):
    from tvd_smb_direct_panel import DirectCredentialsPanel

    class Session:
        def __init__(self, target):
            self.approval = object()
            self.verify = Future()
            self.result = Future()
            self.failure = "unavailable"
            self.available = True
            self.connect_calls = 0
            self.closed = False

        def verify_peer(self, approval):
            return self.verify

        def live(self):
            return self.available and not self.closed

        def connect_and_verify(self, approval, account, password):
            self.connect_calls += 1
            return self.result

        def close(self):
            self.closed = True

    store = ProfileStore(Vault())
    panel = DirectCredentialsPanel(
        smb_desktop,
        store,
        parse_smb_target(r"\\fixture-nas.example.test\media"),
        factory=Session,
    )
    panel.pack()
    try:
        panel.confirm_target()
        session = panel.session
        session.verify.set_result(True)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        panel.account.insert(0, "fixture-user")
        panel.password.insert(0, "fixture-password")
        session.available = False

        panel.submit()

        assert session.connect_calls == 0
        assert session.closed
        assert panel.session is None
        assert panel.account.get() == panel.password.get() == ""
        assert panel.password.instate(["disabled"])
        assert store.profiles()[panel.interim.alias].state == "unavailable"
    finally:
        panel.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_destroy_cancels_pending_and_clears_native_credentials(smb_desktop):
    from tvd_smb_direct_panel import DirectCredentialsPanel

    class Session:
        def __init__(self, target):
            self.approval = object()
            self.verify = Future()
            self.result = Future()
            self.failure = "unavailable"
            self.closed = False

        def verify_peer(self, approval):
            return self.verify

        def live(self):
            return not self.closed

        def connect_and_verify(self, approval, account, password):
            return self.result

        def close(self):
            self.closed = True

    vault = Vault()
    panel = DirectCredentialsPanel(
        smb_desktop,
        ProfileStore(vault),
        parse_smb_target(r"\\fixture-nas.example.test\media"),
        factory=Session,
    )
    panel.pack()
    panel.confirm_target()
    session = panel.session
    session.verify.set_result(True)
    panel.after_cancel(panel.timer)
    panel.timer = None
    panel._poll()
    panel.domain.insert(0, "WORKGROUP")
    panel.account.insert(0, "fixture-user")
    panel.password.insert(0, "fixture-password")
    panel.submit()
    pending = panel.pending
    assert pending is not None
    cleared = []
    for name, field in (
        ("domain", panel.domain),
        ("account", panel.account),
        ("password", panel.password),
    ):
        original = field.delete

        def tracked(*args, _name=name, _delete=original):
            cleared.append(_name)
            return _delete(*args)

        field.delete = tracked

    panel.destroy()

    assert pending.cancelled()
    assert session.closed
    assert panel.session is None
    assert panel.pending is None
    assert panel.timer is None
    assert panel.secret is None
    assert set(cleared) == {"domain", "account", "password"}
    assert "fixture-password" not in str(vault.records)


@pytest.mark.parametrize(
    "outcome",
    (
        VerifyResult.AUTH_FAILED,
        VerifyResult.PERMISSION,
        VerifyResult.PATH,
        VerifyResult.CREATE_FAILED,
        VerifyResult.FLUSH_FAILED,
        VerifyResult.READ_FAILED,
        VerifyResult.DFS_UNSUPPORTED,
        VerifyResult.ENCRYPTION_FAILED,
    ),
)
def test_direct_failure_results_are_saved_without_credentials(
    smb_desktop, outcome
):
    from tvd_smb_direct_panel import DirectCredentialsPanel

    class Session:
        def __init__(self, target):
            self.approval = object()
            self.verify = Future()
            self.result = Future()
            self.failure = "unavailable"
            self.closed = False

        def verify_peer(self, approval):
            return self.verify

        def live(self):
            return not self.closed

        def connect_and_verify(self, approval, account, password):
            return self.result

        def close(self):
            self.closed = True

    store = ProfileStore(Vault())
    panel = DirectCredentialsPanel(
        smb_desktop,
        store,
        parse_smb_target(r"\\fixture-nas.example.test\media"),
        factory=Session,
    )
    panel.pack()
    try:
        panel.confirm_target()
        session = panel.session
        session.verify.set_result(True)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        panel.account.insert(0, "fixture-user")
        panel.password.insert(0, "fixture-password")
        panel.submit()
        session.result.set_result(outcome)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        row, = store.summary()
        assert row["status"] == outcome.value
        assert "id" not in row
        assert panel.secret is None
        assert not any(
            "fixture-password" in str(value)
            for value in store.vault.records.values()
        )
    finally:
        panel.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_direct_never_reports_tls_identity_change(smb_desktop):
    from tvd_smb_direct_panel import DirectCredentialsPanel

    class Session:
        def __init__(self, target):
            self.approval = object()
            self.verify = Future()
            self.result = Future()
            self.failure = "identity"
            self.closed = False

        def verify_peer(self, approval):
            return self.verify

        def live(self):
            return not self.closed

        def connect_and_verify(self, approval, account, password):
            return self.result

        def close(self):
            self.closed = True

    store = ProfileStore(Vault())
    panel = DirectCredentialsPanel(
        smb_desktop,
        store,
        parse_smb_target(r"\\fixture-nas.example.test\media"),
        factory=Session,
    )
    panel.pack()
    try:
        panel.confirm_target()
        session = panel.session
        session.verify.set_result(True)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        panel.account.insert(0, "fixture-user")
        panel.password.insert(0, "fixture-password")
        panel.submit()
        session.result.set_result(VerifyResult.TRUST_CHANGED)
        panel.after_cancel(panel.timer)
        panel.timer = None
        panel._poll()
        row, = store.summary()
        assert row["status"] == "protocol"
        assert "身份已变化" not in panel.status.get()
    finally:
        panel.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_tls_manager_marks_direct_profile_without_certificate_flow(smb_desktop):
    from tvd_smb_profile_panel import ProfilePanel

    store = ProfileStore(Vault())
    direct = store.save(
        Profile.direct(r"\\fixture-nas.example.test\media")
    )
    panel = ProfilePanel(
        smb_desktop,
        store,
        factory=lambda *args: pytest.fail("direct must not create TLS session"),
    )
    try:
        panel.refresh(direct.alias)
        panel.selector.current(1)
        panel.choose()
        assert panel.labels[5].cget("text") == "连接模式"
        assert "无证书指纹" in panel.inputs[5][0].get()
        assert panel.inputs[4][1].instate(["disabled"])
        assert panel.inputs[5][1].instate(["disabled"])
        assert panel.actions[1].instate(["disabled"])
        panel.verify()
        assert "TLS 管理窗口" in panel.status.get()
    finally:
        panel.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")
def test_direct_profile_can_be_removed_from_tls_manager(
    smb_desktop, monkeypatch
):
    from tvd_smb_profile_panel import ProfilePanel

    store = ProfileStore(Vault())
    direct = store.save(
        Profile.direct(r"\\fixture-nas.example.test\media"),
        "verified",
        ("fixture-user", "fixture-password"),
    )
    panel = ProfilePanel(
        smb_desktop,
        store,
        factory=lambda *args: pytest.fail("direct must not create TLS session"),
    )
    try:
        panel.refresh(direct.alias)
        panel.selector.current(1)
        panel.choose()
        assert not panel.actions[2].instate(["disabled"])
        monkeypatch.setattr(
            "tvd_smb_profile_panel.messagebox.askyesno",
            lambda *args, **kwargs: True,
        )

        panel.forget()

        assert store.summary() == []
        assert store.vault.load(direct.binding) is None
        assert panel.rows == {}
        assert panel.actions[2].instate(["disabled"])
    finally:
        panel.destroy()

def test_native_style_dark_light_and_hidden_root(smb_desktop):
    from tkinter import ttk
    from tvd_smb_ui_style import install_native_style, palette
    for theme in ("dark", "light"):
        # Each app dialog uses its own new Tk instance. Test the real ttk elements, not screenshots.
        import tkinter as tk
        root=tk.Tk()
        root.withdraw()
        try:
            style=install_native_style(root, theme)
            entry=ttk.Entry(root)
            button=ttk.Button(root,style="TVD.Primary.TButton",text="Confirm")
            entry.pack();button.pack()
            root.update_idletasks()
            assert root.state()=="withdrawn"
            assert style.lookup("TEntry","fieldbackground")==palette(theme)["field"]
            assert len(root._tvd_smb_style_images)==3
            assert entry.winfo_reqheight()>=28 and button.winfo_reqheight()>=30
            entry.insert(0,"sample");assert entry.get()=="sample"
        finally:
            root.destroy()
