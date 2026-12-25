
from ctypes import byref,wintypes
from dataclasses import replace
from threading import get_ident, Thread

import pytest

import sys
if sys.platform != "win32":
    pytest.skip("Win32 native message loop", allow_module_level=True)

import wv2_app as w
from tvd_smb import parse_smb_target
from tvd_smb_native_add import NativeSmbApproval, NativeAddStatus as Status
from tvd_smb_native_handoff import PromptScope
from tvd_smb_prompt_permits import EphemeralPromptPermits
from tvd_smb_wv2_actions import OneDesktopPrompt

ADDRESS=r"\\fixture.example.test\temporary"
GRANT=NativeSmbApproval(PromptScope("local-owner","smb-"+"4"*32),parse_smb_target(ADDRESS),"qa-test-peer")

class Host(w.NativeHost):
    def __init__(self,hwnd):
        self.hwnd=hwnd; self._ui_tid=get_ident()
        self._smb_prompt_permits=EphemeralPromptPermits()
        self._smb_prompt_action=OneDesktopPrompt()
    @property
    def main_hwnd(self):return self.hwnd

@pytest.fixture
def host():
    u=w.wn.user32
    hwnd=u.CreateWindowExW(0,"STATIC","TVD Add SMB isolated",0,0,0,0,0,wintypes.HWND(-3),None,None,None)
    assert hwnd
    try:yield Host(hwnd)
    finally:u.DestroyWindow(hwnd)

def pop(host):
    u=w.wn.user32
    u.PeekMessageW.argtypes=[w.wn.ctypes.POINTER(wintypes.MSG),wintypes.HWND,wintypes.UINT,wintypes.UINT,wintypes.UINT]
    u.PeekMessageW.restype=wintypes.BOOL
    msg=wintypes.MSG()
    if not u.PeekMessageW(byref(msg),host.hwnd,w.WM_UI_SMB_PROMPT,w.WM_UI_SMB_PROMPT,1):return None
    return int(msg.lParam)

def test_nonforeground_and_worker_decline_before_reading_policy(host,monkeypatch):
    policy=lambda t: pytest.fail("unexpected lookup")
    assert host.request_smb_add_from_native_input(ADDRESS,approved_for=policy,show_form=pytest.fail)==Status.FOREGROUND_REQUIRED
    monkeypatch.setattr(w.wn.user32,"GetForegroundWindow",lambda:host.hwnd)
    verdict=[]
    t=Thread(target=lambda:verdict.append(host.request_smb_add_from_native_input(ADDRESS,approved_for=policy,show_form=pytest.fail)))
    t.start(); t.join(2)
    assert verdict==[Status.FOREGROUND_REQUIRED]
    assert pop(host) is None

def test_bad_unc_and_wrong_target_never_queue(host,monkeypatch):
    monkeypatch.setattr(w.wn.user32,"GetForegroundWindow",lambda:host.hwnd)
    assert host.request_smb_add_from_native_input("C:\\other",approved_for=pytest.fail,show_form=pytest.fail)==Status.INVALID_ADDRESS
    assert host.request_smb_add_from_native_input(ADDRESS+"\\other",approved_for=lambda _:GRANT,show_form=pytest.fail)==Status.UNVERIFIED_SHARE
    assert pop(host) is None

def test_valid_grant_revalidated_and_native_one_shot(host,monkeypatch):
    monkeypatch.setattr(w.wn.user32,"GetForegroundWindow",lambda:host.hwnd)
    calls=[]; lookup=[]
    def policy(target):
        lookup.append(target)
        return GRANT
    assert host.request_smb_add_from_native_input(ADDRESS,approved_for=policy,show_form=calls.append)==Status.QUEUED
    token=pop(host); assert token
    assert calls==[]
    assert host.run_smb_desktop_action(host.hwnd,token)
    assert not host.run_smb_desktop_action(host.hwnd,token)
    assert calls==[GRANT] and lookup==[GRANT.target,GRANT.target]

@pytest.mark.parametrize("after",[None,replace(GRANT,identity_ref="new-pin")])
def test_revoked_or_rotated_after_post_denies_prompt(host,monkeypatch,after):
    monkeypatch.setattr(w.wn.user32,"GetForegroundWindow",lambda:host.hwnd)
    approvals=iter([GRANT,after])
    assert host.request_smb_add_from_native_input(ADDRESS,approved_for=lambda _:next(approvals),show_form=pytest.fail)==Status.QUEUED
    token=pop(host); assert token
    assert host.run_smb_desktop_action(host.hwnd,token)
    assert not host.run_smb_desktop_action(host.hwnd,token)
