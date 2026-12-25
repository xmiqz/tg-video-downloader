import sys
from types import SimpleNamespace

import pytest

if sys.platform != "win32":
    pytest.skip("Windows WebView2 host", allow_module_level=True)

import wv2_app as w


@pytest.fixture
def nav(monkeypatch):
    page = "http://127.0.0.1:43001/"
    state = SimpleNamespace(uri="about:blank#tvd-add-smb", source=page, gesture=1,
                            redirect=0, foreground=7, queued=[], opened=[], cancelled=[])
    app = SimpleNamespace(_ui_tid=w.threading_get_ident(),
                          post_desktop_action=state.queued.append,
                          open_smb_panel=lambda **_: state.opened.append(True))
    app._main_window = SimpleNamespace(host_app=app, is_aux=False, hwnd=7, url=page+"#fixture")
    view = w._WindowView(app._main_window)
    view.webview = 0x100000001
    state.view = view
    monkeypatch.setattr(w.wn.user32, "GetForegroundWindow", lambda: state.foreground)

    def string(ptr, slot):
        return {(2, 3): state.uri, (view.webview, 4): state.source}[ptr, slot]

    def call(ptr, slot, types, args):
        assert ptr == 2
        if slot == 8:
            state.cancelled.append(args[0].value)
        else:
            args[0]._obj.value = {4: state.gesture, 5: state.redirect}[slot]
        return w.S_OK

    monkeypatch.setattr(w, "_wv_string", string)
    monkeypatch.setattr(w, "com_call", call)
    return state


def test_main_gesture_queues_only_no_argument_action(nav):
    handler = w._CompletedHandler(w._NAV_IID, nav.view._on_navigation)
    try:
        assert w._NAV_VTBL.Invoke(handler.as_ptr(), nav.view.webview, 2) == 0
        assert nav.cancelled == [1] and not nav.opened
        nav.queued.pop()()
        assert nav.opened == [True]
    finally:
        w._HANDLER_LIVE.pop(w.ctypes.addressof(handler))


@pytest.mark.parametrize("field,value", [
    ("gesture", 0), ("redirect", 1), ("foreground", 8),
    ("source", "http://127.0.0.1:43002/"), ("source", "https://example.test/"),
    ("source", "http://127.0.0.1:43001/taskedit.html"),
    ("uri", "about:blank#tvd-add-smb?target=fixture"),
    ("uri", "about:blank#tvd-add-smb&password=fixture"),
    ("uri", "http://127.0.0.1:43001/open_smb_panel"),
])
def test_rejected_navigation(nav, field, value):
    setattr(nav, field, value)
    nav.view._on_navigation(nav.view.webview, 2)
    assert not nav.queued and not nav.opened


@pytest.mark.parametrize("change", ["foreground", "source", "closed", "aux"])
def test_recheck_at_dispatch(nav, change):
    nav.view._on_navigation(nav.view.webview, 2)
    if change == "closed":
        nav.view.closed = True
    elif change == "aux":
        nav.view.win.is_aux = True
    else:
        setattr(nav, change, None if change == "foreground" else "https://example.test/")
    nav.queued.pop()()
    assert not nav.opened
