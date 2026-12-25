from concurrent.futures import ThreadPoolExecutor
import pytest
from tvd_smb_native_handoff import PromptScope, offer_smb_prompt
from tvd_smb_prompt_permits import EphemeralPromptPermits


class Host:
    def __init__(self): self.posts=[]
    def post_desktop_action(self, action):
        self.posts.append(action)
        return True


@pytest.fixture
def fixture():
    now=[10.0]
    perms=EphemeralPromptPermits(clock=lambda:now[0])
    scope=PromptScope("owner-a","smb-target")
    host=Host()
    drawn=[]
    def offer(ref, chosen=scope):
        return offer_smb_prompt(host=host,permits=perms,scope=chosen,permit_ref=ref,show_prompt=drawn.append)
    return now,perms,scope,host,drawn,offer


def test_exact_identity_single_use(fixture):
    now,perms,scope,host,drawn,offer=fixture
    assert perms.issue_from_foreground(scope,foreground=False) is None
    ref=perms.issue_from_foreground(scope,foreground=True)
    assert not offer(object())
    assert not offer(ref,PromptScope("owner-b","smb-target"))
    assert not offer(ref,PromptScope("owner-a","smb-other"))
    assert offer(ref) and offer(ref)
    for callback in host.posts: callback()
    assert drawn==[scope] and not offer(ref)


@pytest.mark.parametrize("expire",[16.0,9.0,float("nan")])
def test_time_rechecked_at_delivery(fixture,expire):
    now,perms,scope,host,drawn,offer=fixture
    ref=perms.issue_from_foreground(scope,foreground=True)
    assert offer(ref)
    now[0]=expire
    host.posts[0]()
    assert drawn==[]


def test_token_replacement_and_logout(fixture):
    _,perms,scope,host,drawn,offer=fixture
    a=perms.issue_from_foreground(scope,foreground=True)
    assert offer(a)
    b=perms.issue_from_foreground(scope,foreground=True)
    assert not perms.revoke(scope,a) and offer(b)
    host.posts[0]()
    perms.clear()
    host.posts[1]()
    assert drawn==[]


def test_atomic_consume_and_close(fixture):
    _,perms,scope,_,_,_=fixture
    ref=perms.issue_from_foreground(scope,foreground=True)
    with ThreadPoolExecutor() as pool:
        receipts=list(pool.map(lambda _:perms.claim_once(scope,ref),range(32)))
    assert receipts.count(True)==1
    new=perms.issue_from_foreground(scope,foreground=True)
    perms.close()
    assert not perms.claim_once(scope,new)
    assert perms.issue_from_foreground(scope,foreground=True) is None
