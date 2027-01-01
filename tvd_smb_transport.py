"""Transport policy for explicit, owner-approved SMB3 write probes.

No default dialer, OS network redirector, global cache, or credential store.
Implementations of the injected transport are trusted to enforce the requested
identity, redirect, authentication, and time constraints *before* network I/O.
"""

from __future__ import annotations

import re
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import BinaryIO, ContextManager, Iterator, Mapping, Protocol

from tvd_smb import SmbProbeSession, SmbTarget, parse_smb_target

_DIALECTS = {0x0300, 0x0302, 0x0311}
_DESTINATION_ID = re.compile(r"smb-[a-f0-9]{32}")
_PROBE_NAME = re.compile(r"\.tvd-probe-[a-f0-9]{32}\.tmp")
_OPERATION_SECONDS = 8.0
_CLEANUP_SECONDS = 2.0


@dataclass(frozen=True, repr=False)
class SmbCredentials:
    username: str
    password: str

    def __repr__(self) -> str:
        return "<SMB credentials redacted>"


@dataclass(frozen=True)
class Smb3Policy:
    """Consistent policy for every operation on one fresh session."""

    port: int = 445
    minimum_dialect: int = 0x0300
    require_signing: bool = True
    require_encryption: bool = True
    allow_implicit_auth: bool = False
    allow_guest: bool = False
    allow_redirects: bool = False
    max_attempts: int = 1


class SmbCredentialProvider(Protocol):
    """Credential-vault lease; the provider owns bounded reads and release."""

    def __call__(
        self, destination_id: str, /, *, deadline: float
    ) -> ContextManager[SmbCredentials]: ...


class SmbProbeDirectory(Protocol):
    """Handle independently bound to the approved directory without link/reparse traversal."""

    def create_exclusive(self, name: str, *, deadline: float) -> ContextManager[BinaryIO]: ...
    def read_prefix(self, name: str, limit: int, *, deadline: float) -> bytes: ...
    def remove(self, name: str, *, deadline: float) -> None: ...


class Smb3Tree(Protocol):
    host: str
    share: str
    dialect: int
    encrypted: bool
    signing_required: bool
    guest: bool
    explicit_auth: bool
    redirected: bool

    def open_directory(
        self, components: tuple[str, ...], *, deadline: float, no_reparse: bool
    ) -> ContextManager[SmbProbeDirectory]: ...


class Smb3Dialer(Protocol):
    """Fresh connection per call.

    Honor operation deadlines including file write/flush and bound teardown.
    Verify server identity under owner policy before credentials are sent.
    Do not retain credentials and never reuse a session for another target.
    """

    def __call__(
        self, host: str, share: str, credentials: SmbCredentials, /, *,
        policy: Smb3Policy, deadline: float, cleanup_deadline: float,
    ) -> ContextManager[Smb3Tree]: ...


def _before(deadline: float) -> float:
    if time.monotonic() >= deadline:
        raise TimeoutError("smb_deadline")
    return deadline


class _ScopedProbe:
    def __init__(self, directory: SmbProbeDirectory, deadline: float, cleanup: float):
        self._directory = directory
        self._deadline = deadline
        self._cleanup = cleanup
        self._active = True
        self._owned: str | None = None
        self._attempted = False

    def _validate_name(self, name: str) -> None:
        if not self._active or not isinstance(name, str) or not _PROBE_NAME.fullmatch(name):
            raise OSError("invalid_smb_probe_scope")

    @contextmanager
    def create_exclusive(self, name: str) -> Iterator[BinaryIO]:
        self._validate_name(name)
        if self._attempted:
            raise OSError("smb_probe_file_already_attempted")
        self._attempted = True
        with self._directory.create_exclusive(name, deadline=_before(self._deadline)) as file:
            self._owned = name
            yield file

    def read_prefix(self, name: str, limit: int) -> bytes:
        self._validate_name(name)
        if name != self._owned or type(limit) is not int or not 1 <= limit <= 17:
            raise OSError("invalid_smb_probe_size")
        return self._directory.read_prefix(name, limit, deadline=_before(self._deadline))

    def remove(self, name: str) -> None:
        self._validate_name(name)
        if name != self._owned:
            raise OSError("smb_probe_file_not_owned")
        self._directory.remove(name, deadline=_before(self._cleanup))
        self._owned = None

    def close(self) -> None:
        self._active = False


class ScopedSmb3Connector:
    """SmbConnector implementation whose power is restricted to approved IDs."""

    def __init__(
        self, approved_targets: Mapping[str, SmbTarget], *,
        credentials: SmbCredentialProvider, dial: Smb3Dialer,
    ):
        approved: dict[str, SmbTarget] = {}
        for destination_id, target in approved_targets.items():
            if (
                not isinstance(destination_id, str)
                or not _DESTINATION_ID.fullmatch(destination_id)
                or not isinstance(target, SmbTarget)
                or parse_smb_target(target.unc) != target
            ):
                raise ValueError("invalid_smb_approved_destination")
            approved[destination_id] = target
        self._approved = MappingProxyType(approved)
        self._credentials = credentials
        self._dial = dial

    @contextmanager
    def __call__(self, destination_id: str, target: SmbTarget, /) -> Iterator[SmbProbeSession]:
        if (
            not isinstance(destination_id, str)
            or not isinstance(target, SmbTarget)
            or self._approved.get(destination_id) != target
        ):
            raise OSError("unapproved_smb_destination")
        deadline = time.monotonic() + _OPERATION_SECONDS
        cleanup = deadline + _CLEANUP_SECONDS
        try:
            with ExitStack() as session:
                with self._credentials(destination_id, deadline=_before(deadline)) as credentials:
                    if (
                        not isinstance(credentials, SmbCredentials)
                        or not isinstance(credentials.username, str)
                        or not credentials.username.strip()
                        or not isinstance(credentials.password, str)
                        or not credentials.password
                    ):
                        raise OSError("explicit_smb_credentials_required")
                    tree = session.enter_context(self._dial(
                        target.host, target.share, credentials, policy=Smb3Policy(),
                        deadline=_before(deadline), cleanup_deadline=cleanup,
                    ))
                del credentials
                if (
                    tree.host.casefold() != target.host.casefold()
                    or tree.share.casefold() != target.share.casefold()
                    or tree.dialect not in _DIALECTS
                    or tree.encrypted is not True
                    or tree.signing_required is not True
                    or tree.guest is not False
                    or tree.explicit_auth is not True
                    or tree.redirected is not False
                ):
                    raise OSError("smb_security_negotiation_failed")
                directory = session.enter_context(tree.open_directory(
                    target.directories, deadline=_before(deadline), no_reparse=True
                ))
                access = _ScopedProbe(directory, deadline, cleanup)
                try:
                    yield access
                finally:
                    access.close()
        except Exception:
            # The injected transport/provider may report sensitive values.
            raise OSError("smb_transport_failed") from None
