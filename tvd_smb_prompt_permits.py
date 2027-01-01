"""Ephemeral authorization issued only by a trusted foreground desktop action."""
from dataclasses import dataclass
from math import isfinite
from threading import Lock
from time import monotonic

from tvd_smb_native_handoff import PromptScope


@dataclass(frozen=True, slots=True)
class _Permit:
    scope: PromptScope
    ref: object
    issued: float
    until: float


class EphemeralPromptPermits:
    """Stores at most one pending modal approval. Never stores paths or secrets."""
    def __init__(self, *, clock=monotonic, ttl=6.0):
        if not isfinite(ttl) or not 0<ttl<=30:
            raise ValueError("invalid expiry")
        self._clock=clock
        self._ttl=ttl
        self._lock=Lock()
        self._pending=None
        self._closed=False

    def issue_from_foreground(self, scope: PromptScope, *, foreground: bool):
        """Caller must get foreground state from its trusted native window."""
        if not foreground or type(scope) is not PromptScope or not scope.owner or not scope.target_id:
            return None
        with self._lock:
            if self._closed:
                return None
            now=self._clock()
            if not isfinite(now):
                return None
            ref=object()
            self._pending=_Permit(scope,ref,now,now+self._ttl)
            return ref

    def _can(self, scope, ref):
        permit=self._pending
        if permit is None or self._closed:
            return False
        now=self._clock()
        if not isfinite(now) or not (permit.issued<=now<permit.until):
            self._pending=None
            return False
        return permit.scope==scope and permit.ref is ref

    def can_claim(self, scope, permit_ref):
        with self._lock:
            return self._can(scope,permit_ref)

    def claim_once(self, scope, permit_ref):
        with self._lock:
            if not self._can(scope,permit_ref):
                return False
            self._pending=None
            return True

    def revoke(self, scope, permit_ref):
        with self._lock:
            if self._can(scope,permit_ref):
                self._pending=None
                return True
            return False

    def clear(self):
        """Call from trusted logout or host window loss before presenting."""
        with self._lock:
            self._pending=None

    def close(self):
        with self._lock:
            self._closed=True
            self._pending=None
