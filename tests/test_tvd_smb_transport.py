from __future__ import annotations

from contextlib import contextmanager
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

import tvd_smb_transport as transport
from tvd_smb import SmbProbeStatus, parse_smb_target
from tvd_smb_registry import SmbDestinationRegistry

A = "smb-" + "a" * 32
B = "smb-" + "b" * 32
ONE = parse_smb_target(r"\\test-a.example.test\Media\Movies\QA")
TWO = parse_smb_target(r"\\test-b.example.test\Share")
PROBE = ".tvd-probe-" + "a" * 32 + ".tmp"
OTHER = ".tvd-probe-" + "b" * 32 + ".tmp"


@pytest.fixture
def scratch():
    with TemporaryDirectory() as root:
        yield Path(root)


class MemoryManagedTransport:
    """Negotiation and deadlines are simulated; byte I/O stays in scratch."""

    def __init__(self, scratch, **attributes):
        self.scratch = scratch
        self.actions = []
        self.attributes = attributes

    @contextmanager
    def credentials(self, destination_id, *, deadline):
        self.actions.append(("credentials", destination_id))
        try:
            yield transport.SmbCredentials("test-user", "offline-value")
        finally:
            self.actions.append("credentials_closed")

    @contextmanager
    def dial(self, host, share, credentials, *, policy, deadline, cleanup_deadline):
        assert credentials.username == "test-user" and credentials.password == "offline-value"
        assert "offline-value" not in repr(credentials)
        assert policy.port == 445 and policy.minimum_dialect >= 0x0300
        assert policy.require_signing and policy.require_encryption
        assert not (policy.allow_implicit_auth or policy.allow_guest or policy.allow_redirects)
        assert policy.max_attempts == 1 and cleanup_deadline == deadline + 2.0
        self.actions.append(("dial", host, share))
        self.host, self.share = host, share
        self.dialect = 0x0311
        self.encrypted, self.explicit_auth, self.signing_required = True, True, True
        self.guest, self.redirected = False, False
        for key, value in self.attributes.items():
            setattr(self, key, value)
        try:
            yield self
        finally:
            self.actions.append("disconnect")

    @contextmanager
    def open_directory(self, components, *, deadline, no_reparse):
        assert no_reparse
        self.actions.append(("directory", components))
        try:
            yield self
        finally:
            self.actions.append("directory_closed")

    def create_exclusive(self, name, *, deadline):
        self.actions.append(("create", name, deadline))
        return (self.scratch / name).open("xb")

    def read_prefix(self, name, limit, *, deadline):
        self.actions.append(("read", name, deadline))
        with (self.scratch / name).open("rb") as file:
            return file.read(limit)

    def remove(self, name, *, deadline):
        self.actions.append(("remove", name, deadline))
        (self.scratch / name).unlink()


def connector(fake, *, credentials=None):
    return transport.ScopedSmb3Connector(
        {A: ONE, B: TWO}, credentials=credentials or fake.credentials, dial=fake.dial,
    )


def test_registry_uses_fresh_scope_and_owner_credential_lease(scratch):
    fake = MemoryManagedTransport(scratch)
    registry = SmbDestinationRegistry([
        {"id": A, "label": "First", "unc": ONE.unc},
        {"id": B, "label": "Second", "unc": TWO.unc},
    ])
    scoped = connector(fake)
    assert registry.probe(A, scoped) is SmbProbeStatus.WRITABLE
    assert registry.probe(B, scoped) is SmbProbeStatus.WRITABLE
    assert fake.actions[:4] == [
        ("credentials", A), ("dial", ONE.host, ONE.share),
        "credentials_closed", ("directory", ONE.directories),
    ]
    assert ("credentials", B) in fake.actions and ("dial", TWO.host, TWO.share) in fake.actions
    assert fake.actions.count("directory_closed") == fake.actions.count("disconnect") == 2
    assert list(scratch.iterdir()) == []


def test_cleanup_deadline_is_stable_at_floating_point_boundary(scratch, monkeypatch):
    # Crossing a binary exponent boundary can round deadline + 2.0. The
    # transport's deadline semantics are additive, not exact subtraction.
    deadline = math.nextafter(64.0, -math.inf)
    assert (deadline + 2.0) - deadline != 2.0
    monkeypatch.setattr(transport.time, "monotonic",
                        lambda: deadline - 8.0)
    fake = MemoryManagedTransport(scratch)
    registry = SmbDestinationRegistry([
        {"id": A, "label": "First", "unc": ONE.unc},
    ])
    assert registry.probe(A, connector(fake)) is SmbProbeStatus.WRITABLE
    assert fake.actions[-2:] == ["directory_closed", "disconnect"]
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("attribute,value", [
    ("dialect", 0x0210), ("encrypted", False), ("signing_required", False), ("guest", True),
    ("explicit_auth", False), ("redirected", True),
    ("host", "not-approved.example.test"), ("share", "different"),
])
def test_negotiation_security_fails_closed_before_directory_io(scratch, attribute, value):
    fake = MemoryManagedTransport(scratch, **{attribute: value})
    with pytest.raises(OSError, match="^smb_transport_failed$"), connector(fake)(A, ONE):
        pytest.fail("Unexpected session")
    assert not any(isinstance(action, tuple) and action[0] == "directory" for action in fake.actions)
    assert fake.actions[-1] == "disconnect"
    assert list(scratch.iterdir()) == []


def test_target_cannot_be_rebound_or_vault_looked_up_with_wrong_id(scratch):
    fake = MemoryManagedTransport(scratch)
    scoped = connector(fake)
    for destination_id, target in ((A, TWO), (B, ONE), ("unknown", ONE)):
        with pytest.raises(OSError, match="^unapproved_smb_destination$"), scoped(destination_id, target):
            pytest.fail("Unexpected session")
    assert fake.actions == []


def test_no_implicit_or_empty_credentials_and_vault_error_redaction(scratch):
    fake = MemoryManagedTransport(scratch)

    @contextmanager
    def empty(_, *, deadline):
        yield transport.SmbCredentials("test", "")

    @contextmanager
    def raises(_, *, deadline):
        raise RuntimeError("do not report this credential")
        yield

    for provider in (empty, raises):
        with pytest.raises(OSError, match="^smb_transport_failed$") as error:
            with connector(fake, credentials=provider)(A, ONE):
                pytest.fail("Unexpected session")
        assert error.value.__suppress_context__
    assert fake.actions == []


def test_probe_scope_disallows_paths_other_files_and_use_after_close(scratch):
    fake = MemoryManagedTransport(scratch)
    with connector(fake)(A, ONE) as access:
        with pytest.raises(OSError):
            with access.create_exclusive(".." + "\\media.video"):
                pytest.fail("Unexpected write")
        with access.create_exclusive(PROBE) as stream:
            stream.write(b"ok")
        for name in ("existing.mp4", OTHER):
            with pytest.raises(OSError):
                access.remove(name)
            with pytest.raises(OSError):
                access.read_prefix(name, 2)
        with pytest.raises(OSError):
            access.read_prefix(PROBE, 18)
        assert access.read_prefix(PROBE, 2) == b"ok"
        access.remove(PROBE)
        with pytest.raises(OSError), access.create_exclusive(OTHER):
            pytest.fail("Unexpected repeated write")
    with pytest.raises(OSError):
        access.remove(PROBE)
    assert not list(scratch.iterdir())


def test_operation_deadline_and_bounded_cleanup_are_separate(scratch, monkeypatch):
    ticks = [100.0]
    monkeypatch.setattr(transport.time, "monotonic", lambda: ticks[-1])
    fake = MemoryManagedTransport(scratch)
    with connector(fake)(A, ONE) as access:
        with access.create_exclusive(PROBE) as stream:
            stream.write(b"ok")
        ticks.append(108.1)
        with pytest.raises(TimeoutError):
            access.read_prefix(PROBE, 2)
        access.remove(PROBE)
    assert ("create", PROBE, 108) in fake.actions
    assert ("remove", PROBE, 110) in fake.actions
    assert not list(scratch.iterdir())



def test_vault_timeout_does_not_dial(scratch, monkeypatch):
    ticks = [100.0]
    monkeypatch.setattr(transport.time, "monotonic", lambda: ticks[-1])
    fake = MemoryManagedTransport(scratch)

    @contextmanager
    def delayed(_, *, deadline):
        assert deadline == 108.0
        ticks.append(108.1)
        yield transport.SmbCredentials("test", "offline")

    with pytest.raises(OSError, match="^smb_transport_failed$"), connector(fake, credentials=delayed)(A, ONE):
        pytest.fail("Unexpected session")
    assert fake.actions == []
