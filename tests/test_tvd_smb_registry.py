from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest

from test_tvd_smb import LocalProbeSession
from tvd_smb import SmbProbeStatus
from tvd_smb_registry import SmbDestinationRegistry

ID_A = "smb-" + "a" * 32
ID_B = "smb-" + "b" * 32
ID_C = "smb-" + "c" * 32


@pytest.fixture
def scratch():
    with TemporaryDirectory() as directory:
        yield Path(directory)


def record(id=ID_A, label="Test media", unc=r"\\lab.example.test\Media\TVD"):
    return {"id": id, "label": label, "unc": unc}


def test_task_options_do_not_expose_endpoint_and_snapshot_owner_input():
    definition = record()
    registry = SmbDestinationRegistry([definition])
    definition.update(unc=r"\\another.example.test\new", label="Changed")
    (item,) = registry.options()
    assert (item.id, item.label) == (ID_A, "Test media")
    assert not hasattr(item, "unc")
    assert not hasattr(item, "target")


@pytest.mark.parametrize(
    "owner_records,error",
    [
        ([{**record(), "password": "separate-vault-only"}], "invalid_smb_config"),
        ([record(id="not-stable")], "invalid_smb_destination_id"),
        ([record(label=" \t")], "invalid_smb_destination_label"),
        ([record(unc=r"\\lab.example.test\IPC$")], "invalid_smb_share"),
        ([record(), record(unc=r"\\other.example.test\Media")], "duplicate_smb_destination"),
        ([record(), record(ID_B, unc=r"\\LAB.EXAMPLE.TEST\MEDIA\tvd")], "duplicate_smb_destination"),
    ],
)
def test_bad_owner_config_is_rejected(owner_records, error):
    with pytest.raises(ValueError, match=f"^{error}$"):
        SmbDestinationRegistry(owner_records)


def test_config_count_is_bounded():
    records = [record(f"smb-{i:032x}", unc=rf"\\lab.example.test\media{i}") for i in range(33)]
    with pytest.raises(ValueError, match="^invalid_smb_config$"):
        SmbDestinationRegistry(records)


def test_unknown_id_and_raw_unc_do_not_invoke_connector():
    registry = SmbDestinationRegistry([record()])
    connector = Mock()
    for selection in (ID_C, r"\\unknown.example.test\share", {}):
        with pytest.raises(ValueError, match="^unknown_smb_destination$"):
            registry.probe(selection, connector)
    connector.assert_not_called()


def test_explicit_probe_binds_selected_id_only_and_closes_session(scratch):
    registry = SmbDestinationRegistry([record(), record(ID_B, unc=r"\\other.example.test\b")])
    actions = []

    @contextmanager
    def connect(destination_id, target):
        actions.append((destination_id, target.unc))
        try:
            yield LocalProbeSession(scratch)
        finally:
            actions.append("closed")

    assert registry.probe(ID_B, connect) is SmbProbeStatus.WRITABLE
    assert actions == [(ID_B, r"\\other.example.test\b"), "closed"]
    assert list(scratch.iterdir()) == []


def test_runtime_connector_errors_are_redacted(scratch):
    registry = SmbDestinationRegistry([record()])

    @contextmanager
    def cannot_connect(*_):
        raise PermissionError("sensitive path")
        yield

    @contextmanager
    def close_failure(*_):
        yield LocalProbeSession(scratch)
        raise TimeoutError("sensitive host")

    assert registry.probe(ID_A, cannot_connect) is SmbProbeStatus.IO_ERROR
    assert registry.probe(ID_A, close_failure) is SmbProbeStatus.IO_ERROR
    assert list(scratch.iterdir()) == []
