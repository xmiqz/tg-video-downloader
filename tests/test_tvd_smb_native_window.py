import sys
import pytest
if sys.platform != "win32":
    pytest.skip("Win32 native window", allow_module_level=True)

from ctypes import byref, wintypes
from threading import get_ident, Thread
import wv2_app as w
from tvd_smb_native_handoff import PromptScope
from tvd_smb_prompt_permits import EphemeralPromptPermits
from tvd_smb_wv2_actions import OneDesktopPrompt

class IsolatedHost(w.NativeHost):
    def __init__(self, hwnd):
        self.hwnd=hwnd
        self._ui_tid=get_ident()
        self._smb_prompt_permits=EphemeralPromptPermits()
        self._smb_prompt_action=OneDesktopPrompt()

    @property
    def main_hwnd(self):
        return self.hwnd

@pytest.fixture
def host():
    # A message-only window never appears or takes real user focus.
    u=w.wn.user32
    hwnd=u.CreateWindowExW(0,"STATIC","TVD isolated hidden QA",0,0,0,0,0,wintypes.HWND(-3),None,None,None)
    assert hwnd
    try: yield IsolatedHost(hwnd)
    finally: u.DestroyWindow(hwnd)

def test_real_system_foreground_denies_invisible_target(host):
    received=[]
    assert w.wn.user32.GetForegroundWindow()!=host.main_hwnd
    assert not host.request_smb_from_native_click(PromptScope("qa","temporary"),received.append)
    assert not received

def test_actual_windows_message_and_exact_one_shot_dispatch(host,monkeypatch):
    from ctypes import c_int
    u=w.wn.user32
    hwnd=host.main_hwnd
    monkeypatch.setattr(u,"GetForegroundWindow",lambda:hwnd)
    # Posting and retrieval are native; only positive focus is injected.
    u.PeekMessageW.argtypes=[w.wn.ctypes.POINTER(wintypes.MSG),wintypes.HWND,wintypes.UINT,wintypes.UINT,wintypes.UINT]
    u.PeekMessageW.restype=wintypes.BOOL
    scope=PromptScope("qa","temporary")
    received=[]
    denied=[]
    thread=Thread(target=lambda:denied.append(host.request_smb_from_native_click(scope,received.append)))
    thread.start();thread.join(timeout=2)
    assert denied==[False]
    assert host.request_smb_from_native_click(scope,received.append)
    msg=wintypes.MSG()
    assert u.PeekMessageW(byref(msg),hwnd,w.WM_UI_SMB_PROMPT,w.WM_UI_SMB_PROMPT,1)
    assert not host.run_smb_desktop_action(hwnd+1,int(msg.lParam))
    assert host.run_smb_desktop_action(hwnd,int(msg.lParam))
    assert not host.run_smb_desktop_action(hwnd,int(msg.lParam))
    assert received==[scope]
    assert host.request_smb_from_native_click(scope,received.append)
    assert u.PeekMessageW(byref(msg),hwnd,w.WM_UI_SMB_PROMPT,w.WM_UI_SMB_PROMPT,1)
    host.clear_smb_desktop_action()
    assert not host.run_smb_desktop_action(hwnd,int(msg.lParam))
    assert received==[scope]
