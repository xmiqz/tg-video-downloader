
from concurrent.futures import Future
from dataclasses import replace
import pytest
tk = pytest.importorskip("tkinter")
from tvd_smb import parse_smb_target
from tvd_smb_add_panel import SmbAddPanel, VerifyResult
from tvd_smb_native_add import NativeSmbApproval
from tvd_smb_native_handoff import PromptScope

ADDR=r"\\fixture.test\scratch"
APPROVAL=NativeSmbApproval(PromptScope("owner","smb-"+"1"*32),parse_smb_target(ADDR),"fixture-pin")

def verified_peer(_):
    future=Future()
    future.set_result(True)
    return future

@pytest.fixture
def make(smb_desktop):
    desktop = smb_desktop
    panels=[]
    def mk(lookup,verify,peer=verified_peer):
        p=SmbAddPanel(desktop,approved_for=lookup,connect_and_verify=verify,verify_peer=peer)
        panels.append(p)
        p.pack()
        desktop.update_idletasks()
        assert desktop.state()=="withdrawn"
        return p
    yield mk
    for p in panels:
        p.destroy()

def fill(p):
    p.host_text.set(ADDR)
    p.evaluate_address()
    assert p.connect.instate(["!disabled"])
    p.account.insert(0,"test-account")
    p.password.insert(0,"test-secret")

def test_untrusted_never_reads_credentials(make):
    p=make(lambda _:None,pytest.fail)
    assert p.address.master==p.account.master==p.password.master==p
    assert p.password.cget("show")=="*"
    p.host_text.set(ADDR);p.evaluate_address();p.submit()
    assert p.password.instate(["disabled"])

@pytest.mark.parametrize("result,change",[(VerifyResult.VERIFIED,False),(VerifyResult.WRITE_FAILED,False),(VerifyResult.VERIFIED,True)])
def test_single_submit_and_scoped_completion(make,result,change):
    future=Future();calls=[];approval=[APPROVAL]
    def send(grant,account,password):
        calls.append((grant,account=="test-account",password=="test-secret"))
        return future
    p=make(lambda _:approval[0],send)
    fill(p);p.submit();p.submit()
    assert calls==[(APPROVAL,True,True)]
    assert not p.password.get() and not p.account.get()
    if change: approval[0]=replace(APPROVAL,identity_ref="rotated")
    future.set_result(result)
    p.after_cancel(p._poll_id);p._poll()
    text=p.status.get()
    assert ("read-back and cleanup passed" in text)==(result is VerifyResult.VERIFIED and not change)
    if change: assert "identity changed" in text

def test_changed_target_clears_password(make):
    p=make(lambda _:APPROVAL,pytest.fail)
    fill(p)
    p.host_text.set(ADDR+"\\other")
    p.evaluate_address()
    assert not p.password.get() and p.connect.instate(["disabled"])


@pytest.mark.parametrize("outcome",[None,False,1])
def test_peer_is_required_before_password(make,outcome):
    f=Future()
    p=make(lambda _:APPROVAL,pytest.fail,peer=None if outcome is None else lambda _:f)
    p.host_text.set(ADDR)
    p.evaluate_address()
    assert p.password.instate(["disabled"])
    p.submit()
    if outcome is not None:
        f.set_result(outcome)
        p.after_cancel(p._peer_poll_id)
        p._poll_peer(f,ADDR,APPROVAL)
    assert p.password.instate(["disabled"])


def test_rotated_peer_policy_refuses_delayed_answer(make):
    f=Future()
    a=[APPROVAL]
    p=make(lambda _:a[0],pytest.fail,peer=lambda _:f)
    p.host_text.set(ADDR)
    p.evaluate_address()
    a[0]=replace(APPROVAL,identity_ref="rotated")
    f.set_result(True)
    p.after_cancel(p._peer_poll_id)
    p._poll_peer(f,ADDR,APPROVAL)
    assert p.password.instate(["disabled"])


def test_expiry_revokes_approval_and_clears_fields(make):
    panel = make(lambda _: APPROVAL, pytest.fail)
    fill(panel)
    panel._expire()
    assert panel._grant is None
    assert panel.account.get() == panel.password.get() == ""
    assert panel.password.instate(["disabled"])
    panel.submit()


def test_rechecking_same_address_resets_form_and_waits_for_new_peer(make):
    pending = Future()
    checks = iter([verified_peer(None), pending])
    panel = make(lambda _: APPROVAL, pytest.fail, peer=lambda _: next(checks))
    fill(panel)
    panel.evaluate_address()
    assert panel.password.instate(["disabled"])
    assert panel.account.get() == panel.password.get() == ""
    assert panel._grant is None
    panel.submit()
    panel.host_text.set("")
    assert pending.cancelled()
