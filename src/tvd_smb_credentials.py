"""Owner- and destination-scoped leases for a future SMB credential vault.

No default backend, OS credential access, secret cache, or persistence is
provided. The trusted runtime must explicitly inject a vault backend.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from contextlib import contextmanager
from types import MappingProxyType
from typing import ContextManager, Iterator, Mapping, Protocol

from tvd_smb import SmbTarget, parse_smb_target
from tvd_smb_transport import SmbCredentials

_OWNER_ID = re.compile(r"[a-f0-9]{32}")
_DESTINATION_ID = re.compile(r"smb-[a-f0-9]{32}")
_PREFIX = "TVD/SMB/v1"
_MAX_DESTINATIONS = 32


class SmbVaultBackend(Protocol):
    """Trusted secure store; only read the exact key within the passed deadline.

    Both entry and release must be bounded, with no fallback to OS defaults.
    The backend owns key provisioning, ACLs, and disposal of its buffers.
    """

    def __call__(self, key: str, /, *, deadline: float) -> ContextManager[SmbCredentials]: ...


def _is_live(deadline: float) -> bool:
    return (
        type(deadline) is float
        and math.isfinite(deadline)
        and time.monotonic() < deadline
    )


class OwnerScopedCredentialProvider:
    """Derive vault references from the local owner and pinned target.

    A reused destination ID cannot read a former target's credential after
    reconfiguration. Nothing is loaded at construction or cached after use.
    """

    def __init__(
        self, owner_id: str, approved_targets: Mapping[str, SmbTarget], *,
        backend: SmbVaultBackend,
    ):
        if (
            not isinstance(owner_id, str)
            or not _OWNER_ID.fullmatch(owner_id)
            or len(approved_targets) > _MAX_DESTINATIONS
        ):
            raise ValueError("invalid_smb_vault_configuration")
        keys: dict[str, str] = {}
        for destination_id, target in approved_targets.items():
            if (
                not isinstance(destination_id, str)
                or not _DESTINATION_ID.fullmatch(destination_id)
                or not isinstance(target, SmbTarget)
                or parse_smb_target(target.unc) != target
            ):
                raise ValueError("invalid_smb_vault_configuration")
            # Bind to the exact configuration, including case-sensitive names.
            target_digest = hashlib.sha256(target.unc.encode("utf-8")).hexdigest()
            keys[destination_id] = f"{_PREFIX}/{owner_id}/{destination_id}/{target_digest}"
        self._keys = MappingProxyType(keys)
        self._backend = backend

    @contextmanager
    def __call__(self, destination_id: str, /, *, deadline: float) -> Iterator[SmbCredentials]:
        key = self._keys.get(destination_id) if isinstance(destination_id, str) else None
        if key is None or not _is_live(deadline):
            raise OSError("smb_credential_unavailable")
        try:
            lease = self._backend(key, deadline=deadline)
        except Exception:
            raise OSError("smb_credential_unavailable") from None
        try:
            # Manage only vault-layer exceptions, not errors from the calling
            # transport. A released lease never becomes a cache.
            with _SafeLease(lease) as credentials:
                if (
                    not _is_live(deadline)
                    or not isinstance(credentials, SmbCredentials)
                    or not isinstance(credentials.username, str)
                    or not credentials.username.strip()
                    or not isinstance(credentials.password, str)
                    or not credentials.password
                ):
                    raise OSError("smb_credential_unavailable")
                yield credentials
        except _VaultFailure:
            raise OSError("smb_credential_unavailable") from None


class _VaultFailure(Exception):
    """Internal marker. Never include raw errors or vault handles."""


class _SafeLease:
    def __init__(self, lease: ContextManager[SmbCredentials]):
        self._lease = lease

    def __enter__(self) -> SmbCredentials:
        try:
            return self._lease.__enter__()
        except Exception:
            raise _VaultFailure from None

    def __exit__(self, kind, value, traceback) -> bool:
        try:
            # Do not forward a transport exception to the vault, which has no
            # role in handling it, and never allow the vault to suppress it.
            self._lease.__exit__(None, None, None)
        except Exception:
            if kind is None:
                raise _VaultFailure from None
        return False
