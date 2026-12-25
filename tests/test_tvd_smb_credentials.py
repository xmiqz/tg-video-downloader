from __future__ import annotations

from contextlib import contextmanager

import pytest

import tvd_smb_credentials as credentials
from tvd_smb import parse_smb_target
from tvd_smb_transport import SmbCredentials

OWNER_A = "a" * 32
OWNER_B = "b" * 32
TARGET_A = "smb-" + "1" * 32
TARGET_B = "smb-" + "2" * 32
FIRST = parse_smb_target(r"\\fixture.example.test\Share\Movies")
SECOND = parse_smb_target(r"\\fixture.example.test\Share\Elsewhere")
SECRET = "fixture-secret-value-not-an-actual-credential"


class ScratchVault:
    def __init__(self):
        self.accesses = []
        self.releases = []

    @contextmanager
    def read(self, key, *, deadline):
        self.accesses.append((key, deadline))
        try:
            yield SmbCredentials("fixture-user", SECRET)
        finally:
            self.releases.append(key)


@pytest.fixture
def clock(monkeypatch):
    ticks = [100.0]
    monkeypatch.setattr(credentials.time, "monotonic", lambda: ticks[-1])
    return ticks


def provider(vault, owner=OWNER_A, values=None):
    return credentials.OwnerScopedCredentialProvider(
        owner, {TARGET_A: FIRST} if values is None else values, backend=vault.read,
    )


def test_reads_exact_approved_slot_and_releases_without_caching(clock):
    vault = ScratchVault()
    approved = {TARGET_A: FIRST, TARGET_B: SECOND}
    read = provider(vault, values=approved)
    approved[TARGET_A] = SECOND
    assert vault.accesses == []
    for _ in range(2):
        with read(TARGET_A, deadline=108.0) as lease:
            assert lease.username == "fixture-user" and lease.password == SECRET
            assert SECRET not in repr(lease)
    assert len(vault.accesses) == len(vault.releases) == 2
    assert vault.accesses[0] == vault.accesses[1]
    key, deadline = vault.accesses[0]
    assert key.startswith(f"TVD/SMB/v1/{OWNER_A}/{TARGET_A}/")
    assert "fixture.example" not in key and SECRET not in key and deadline == 108.0


def test_owner_id_target_id_and_rebound_unc_are_isolated(clock):
    vault = ScratchVault()
    variants = [
        (provider(vault), TARGET_A),
        (provider(vault, OWNER_B), TARGET_A),
        (provider(vault, values={TARGET_A: SECOND}), TARGET_A),
        (provider(vault, values={TARGET_B: FIRST}), TARGET_B),
    ]
    for read, destination_id in variants:
        with read(destination_id, deadline=108.0):
            pass
    assert len({key for key, _ in vault.accesses}) == 4


@pytest.mark.parametrize("destination_id, deadline", [
    (TARGET_B, 108.0), (FIRST.unc, 108.0), ([], 108.0),
    (TARGET_A, 100.0), (TARGET_A, float("inf")), (TARGET_A, float("nan")),
])
def test_unknown_slot_and_invalid_deadline_never_touch_vault(clock, destination_id, deadline):
    vault = ScratchVault()
    with pytest.raises(OSError, match="^smb_credential_unavailable$"):
        with provider(vault)(destination_id, deadline=deadline):
            pytest.fail("Lease should not be issued")
    assert not vault.accesses


def test_backend_released_if_clock_expires_before_credential_use(clock):
    released = []

    @contextmanager
    def slow(key, *, deadline):
        clock[0] = deadline
        try:
            yield SmbCredentials("fixture-user", SECRET)
        finally:
            released.append(key)

    read = credentials.OwnerScopedCredentialProvider(OWNER_A, {TARGET_A: FIRST}, backend=slow)
    with pytest.raises(OSError, match="^smb_credential_unavailable$"):
        with read(TARGET_A, deadline=108.0):
            pytest.fail("Expired credential must not be delivered")
    assert len(released) == 1


def test_redacts_backend_lookup_and_release_errors(clock, caplog):
    def unavailable(key, *, deadline):
        raise RuntimeError(f"{key} {SECRET}")

    @contextmanager
    def faulty_release(key, *, deadline):
        try:
            yield SmbCredentials("fixture-user", SECRET)
        finally:
            raise RuntimeError(f"{key} {SECRET}")

    for backend in (unavailable, faulty_release):
        read = credentials.OwnerScopedCredentialProvider(OWNER_A, {TARGET_A: FIRST}, backend=backend)
        with pytest.raises(OSError, match="^smb_credential_unavailable$") as failure:
            with read(TARGET_A, deadline=108.0):
                pass
        assert SECRET not in str(failure.value)
        assert OWNER_A not in str(failure.value)
        assert failure.value.__suppress_context__
    assert SECRET not in caplog.text


def test_release_does_not_swallow_or_receive_transport_errors(clock):
    entered = []

    @contextmanager
    def backend(key, *, deadline):
        try:
            yield SmbCredentials("fixture-user", SECRET)
        except Exception:
            pytest.fail("Vault must not see transport exception")
        finally:
            entered.append("released")

    read = credentials.OwnerScopedCredentialProvider(OWNER_A, {TARGET_A: FIRST}, backend=backend)
    with pytest.raises(ValueError, match="transport-failure"):
        with read(TARGET_A, deadline=108.0):
            raise ValueError("transport-failure")
    assert entered == ["released"]



def test_credential_provider_drives_existing_scoped_probe_with_offline_scratch(clock):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from test_tvd_smb_transport import MemoryManagedTransport
    from tvd_smb import SmbProbeStatus
    from tvd_smb_registry import SmbDestinationRegistry
    from tvd_smb_transport import ScopedSmb3Connector

    actions = []

    @contextmanager
    def backend(key, *, deadline):
        actions.append(("open", key, deadline))
        try:
            yield SmbCredentials("test-user", "offline-value")
        finally:
            actions.append("release")

    read = credentials.OwnerScopedCredentialProvider(OWNER_A, {TARGET_A: FIRST}, backend=backend)
    registry = SmbDestinationRegistry([{"id": TARGET_A, "label": "Fixture", "unc": FIRST.unc}])
    with TemporaryDirectory() as directory:
        scratch = Path(directory)
        fake = MemoryManagedTransport(scratch)
        connector = ScopedSmb3Connector({TARGET_A: FIRST}, credentials=read, dial=fake.dial)
        assert registry.probe(TARGET_A, connector) is SmbProbeStatus.WRITABLE
        assert not list(scratch.iterdir())
        assert fake.actions[-1] == "disconnect"
    assert actions[0][0] == "open" and actions[0][2] == 108.0
    assert actions[1] == "release"
