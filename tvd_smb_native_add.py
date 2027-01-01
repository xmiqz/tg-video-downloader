"""Address-first gate for the native Add SMB panel; no WebView credentials."""
from dataclasses import dataclass
from enum import Enum
import re

from tvd_smb import SmbTarget, parse_smb_target
from tvd_smb_native_handoff import PromptScope

_ID = re.compile(r"smb-[a-f0-9]{32}")

@dataclass(frozen=True, slots=True)
class NativeSmbApproval:
    scope: PromptScope
    target: SmbTarget
    identity_ref: str

class NativeAddStatus(str, Enum):
    INVALID_ADDRESS = "invalid_address"
    UNVERIFIED_SHARE = "unverified_share"
    FOREGROUND_REQUIRED = "foreground_required"
    QUEUED = "queued"

def native_smb_approval(address, *, approved_for):
    """Only the main native window can supply this callback and target policy.

    approved_for is a local, nonblocking lookup for the exact canonical UNC.
    Its identity_ref binds the intended verified transport; this step does
    not certify a live peer or consume any SMB credential.
    """
    if type(address) is not str or len(address)>1024:
        return NativeAddStatus.INVALID_ADDRESS, None
    try:
        target=parse_smb_target(address)
    except ValueError:
        return NativeAddStatus.INVALID_ADDRESS, None

    def lookup():
        try:
            v=approved_for(target)
        except (OSError, ValueError):
            return None
        if (type(v) is not NativeSmbApproval or type(v.scope) is not PromptScope
            or v.target!=target or type(v.scope.owner) is not str or not v.scope.owner
            or type(v.scope.target_id) is not str or not _ID.fullmatch(v.scope.target_id)
            or type(v.identity_ref) is not str or not 1<=len(v.identity_ref)<=128):
            return None
        return v

    approved=lookup()
    if approved is None:
        return NativeAddStatus.UNVERIFIED_SHARE, None
    return NativeAddStatus.QUEUED, approved

def offer_native_smb_add(host, address, *, approved_for, show_form):
    status, approved=native_smb_approval(address,approved_for=approved_for)
    if approved is None:
        return status

    def show(scope):
        # An intervening removal, owner change, or transport pin rotation
        # invalidates the one-shot native message, even after it was queued.
        if scope==approved.scope and native_smb_approval(address,approved_for=approved_for)[1]==approved:
            show_form(approved)

    if not host.request_smb_from_native_click(approved.scope,show):
        return NativeAddStatus.FOREGROUND_REQUIRED
    return NativeAddStatus.QUEUED
