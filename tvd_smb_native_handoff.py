"""Trusted desktop handoff; never called from a generic web request.

The desktop caller supplies a short-lived one-use authorization store and an
already validated target. This module carries no credential data or request URL.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class PromptScope:
    owner: str
    target_id: str


class PromptPermitStore(Protocol):
    def can_claim(self, scope: PromptScope, permit_ref: object) -> bool: ...
    def claim_once(self, scope: PromptScope, permit_ref: object) -> bool: ...


def offer_smb_prompt(*, host, permits: PromptPermitStore, scope: PromptScope, permit_ref: object, show_prompt) -> bool:
    """Offer only a trusted callback; acquire permission on the UI thread."""
    if not scope.owner or not scope.target_id or permit_ref is None or not permits.can_claim(scope, permit_ref):
        return False

    def dispatch():
        if permits.claim_once(scope, permit_ref):
            show_prompt(scope)

    return host.post_desktop_action(dispatch)
