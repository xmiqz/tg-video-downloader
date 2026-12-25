from pathlib import Path
from types import ModuleType
import os
import sys

import pytest

from tvd_smb_profiles import Profile, ProfileStore
from tvd_smb_task_delivery import (
    is_local_folder,
    resolve_delivery,
    validate_destination,
)


CHANNEL = "channel"
_MISSING = object()


class Vault:
    def __init__(self):
        self.records = {}
        self.loads = []

    def load(self, binding):
        self.loads.append(binding)
        return self.records.get(binding)

    def store(self, binding, *payload):
        self.records[binding] = tuple(payload)

    def delete(self, binding):
        self.records.pop(binding, None)


def store_with_profile():
    store = ProfileStore(Vault())
    draft = store.save(
        Profile.direct(r"\\fixture.invalid\share", "Fixture SMB"),
        expected=None,
    )
    profile = store.save(
        draft,
        "verified",
        ("fixture-user", "fixture-secret"),
        expected=draft,
    )
    return store, profile


def destination(profile, subdir=r"batch\one"):
    return {"kind": "smb", "id": profile.target_id, "subdir": subdir}


def local_task(tmp_path, *, name="fixture.mp4", source=True, smb=_MISSING):
    value = {
        "id": "fixture-task",
        "folder": str(tmp_path),
        "items": [{
            "msg": 17,
            "src": CHANNEL,
            "name": name,
            "size": 7,
            "status": "done",
        }],
    }
    if smb is not _MISSING:
        value["smb_destination"] = smb
    if source:
        (tmp_path / name).write_bytes(b"fixture")
    return value


def item(task):
    return dict(task["items"][0])


@pytest.fixture
def transport(monkeypatch):
    module = ModuleType("tvd_smb_direct_delivery")
    calls = []

    def deliver(profile, credentials, subdir, source, final, cancelled):
        calls.append((profile, credentials, subdir, source, final, cancelled))
        return True

    module.deliver = deliver
    monkeypatch.setitem(sys.modules, "tvd_smb_direct_delivery", module)
    return calls


def test_profile_target_id_is_authoritative_and_64_hex():
    store, profile = store_with_profile()
    assert profile.is_direct is True
    assert len(profile.target_id) == 68
    assert profile.target_id.startswith("smb-")
    normalized = validate_destination(store, destination(profile))
    assert normalized == {
        "kind": "smb",
        "id": profile.target_id,
        "subdir": "batch/one",
    }


@pytest.mark.parametrize(
    "value",
    [
        None,
        "smb",
        {},
        {"kind": "smb", "id": "smb-" + "a" * 64},
        {"kind": "local", "id": "smb-" + "a" * 64, "subdir": ""},
        {"kind": "smb", "id": "smb-" + "a" * 64, "subdir": "", "path": "extra"},
        {"kind": "smb", "id": "smb-" + "A" * 64, "subdir": ""},
        {"kind": "smb", "id": "smb-" + "a" * 63, "subdir": ""},
    ],
)
def test_destination_requires_exact_complete_shape(value):
    store, _profile = store_with_profile()
    with pytest.raises(ValueError, match="^invalid_smb_destination$"):
        validate_destination(store, value)


@pytest.mark.parametrize(
    "subdir",
    [
        "/absolute",
        "trailing/",
        "double//segment",
        ".",
        "..",
        "folder/../outside",
        "C:relative",
        "CON",
        "folder/LPT1.txt",
        "folder/name.",
        "folder/name ",
        "folder/bad?name",
        "folder/\x00name",
    ],
)
def test_destination_rejects_unsafe_or_unnormalized_subdir(subdir):
    store, profile = store_with_profile()
    with pytest.raises(ValueError, match="^invalid_smb_subdir$"):
        validate_destination(store, {
            "kind": "smb",
            "id": profile.target_id,
            "subdir": subdir,
        })


def test_unverified_and_tls_profiles_have_no_selectable_destination():
    store = ProfileStore(Vault())
    draft = store.save(
        Profile.direct(r"\\fixture.invalid\share", "Draft"),
        expected=None,
    )
    assert draft.target_id == ""
    verified = store.save(
        draft,
        "verified",
        ("fixture-user", "fixture-secret"),
        expected=draft,
    )
    invalidated = store.save(verified, "auth_failed", expected=verified)
    assert invalidated.target_id == ""

    tls = store.save(
        Profile.from_input(
            "TLS",
            r"\\fixture.invalid\share\folder",
            "8445",
            "ab" * 32,
        ),
        "verified",
        ("fixture-user", "fixture-secret"),
    )
    assert tls.target_id == ""
    for target_id in ("", invalidated.target_id, tls.target_id):
        with pytest.raises(
            ValueError,
            match="^(invalid_smb_destination|unknown_smb_destination)$",
        ):
            validate_destination(store, {
                "kind": "smb",
                "id": target_id,
                "subdir": "",
            })


def test_valid_local_task_is_none_but_incomplete_task_is_not_local(tmp_path):
    store, _profile = store_with_profile()
    assert resolve_delivery(store, local_task(tmp_path)) is None
    for field in ("id", "folder", "items"):
        value = local_task(tmp_path, source=False)
        value.pop(field)
        with pytest.raises(ValueError, match="^invalid_task$"):
            resolve_delivery(store, value)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "not-a-destination",
        {"kind": "smb", "id": "smb-" + "a" * 64},
        {"kind": "smb", "id": "smb-" + "a" * 64, "subdir": "", "scan": True},
    ],
)
def test_present_malformed_destination_never_falls_back_local(tmp_path, value):
    store, _profile = store_with_profile()
    task = local_task(tmp_path, smb=value)
    with pytest.raises(ValueError, match="^invalid_smb_destination$"):
        resolve_delivery(store, task)


def test_scan_origin_cannot_acquire_smb_destination(tmp_path):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    task["params"] = {"scan_task_id": "fixture-source"}
    with pytest.raises(ValueError, match="^scan_destination_not_allowed$"):
        resolve_delivery(store, task)


def test_delivery_reloads_profile_and_raw_tuple_each_time(tmp_path, transport):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    source = tmp_path / "fixture.mp4"
    route = resolve_delivery(store, task)
    store.vault.loads.clear()

    class Message:
        id = 17

    runtime_item = item(task)
    runtime_item["msg"] = Message()
    assert route(source, runtime_item, {}) is True
    assert route(str(source), item(task), {}) is True
    assert len(transport) == 2
    assert len([
        value for value in store.vault.loads if value.startswith("smb-")
    ]) == 2
    for profile_arg, credentials, subdir, passed_source, final, cancel in transport:
        assert profile_arg == profile
        assert type(credentials) is tuple
        assert credentials == ("fixture-user", "fixture-secret")
        assert subdir == "batch/one"
        assert isinstance(passed_source, Path)
        assert passed_source == source.resolve()
        assert final == "fixture.mp4"
        assert callable(cancel)


def test_invalidated_profile_blocks_retry_before_credentials(tmp_path, transport):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    current = store.profiles()["Fixture SMB"]
    store.save(current, "auth_failed", expected=current)

    with pytest.raises(ValueError, match="^(destination_changed|unknown_smb_destination)$"):
        route(tmp_path / "fixture.mp4", item(task), {})
    assert profile.binding not in store.vault.loads
    assert transport == []


@pytest.mark.parametrize(
    "target",
    [
        "fixture.mp4",
        r"\\fixture.invalid\share\fixture.mp4",
        "missing.mp4",
    ],
)
def test_arbitrary_or_missing_source_is_rejected_before_credentials(
    tmp_path, transport, target,
):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    with pytest.raises(ValueError, match="^source_not_registered$"):
        route(target, item(task), {})
    assert profile.binding not in store.vault.loads
    assert transport == []


def test_forged_item_or_session_cannot_escape_task_members(tmp_path, transport):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)

    forged = item(task)
    forged["msg"] = 18
    with pytest.raises(ValueError, match="^source_not_registered$"):
        route(tmp_path / "fixture.mp4", forged, {})

    session_task = {**task, "id": "other-task"}

    class Session:
        task = session_task

    with pytest.raises(ValueError, match="^task_session_changed$"):
        route(tmp_path / "fixture.mp4", item(task), {"session": Session()})
    assert profile.binding not in store.vault.loads
    assert transport == []


def test_cancelled_is_checked_before_vault_and_passed_on_retry(tmp_path, transport):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    store.vault.loads.clear()
    checks = []

    def cancelled():
        checks.append(True)
        return True

    assert route(tmp_path / "fixture.mp4", item(task), {}, cancelled=cancelled) is False
    assert checks == [True]
    assert store.vault.loads == []
    assert transport == []

    assert route(tmp_path / "fixture.mp4", item(task), {}) is True
    passed_cancel = transport[0][5]
    assert passed_cancel() is False


def test_session_abort_is_supported_by_transport_cancelled_callback(tmp_path, transport):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    store.vault.loads.clear()

    class Abort:
        def is_set(self):
            return True

    session_task = task

    class Session:
        task = session_task
        abort = Abort()

    assert route(tmp_path / "fixture.mp4", item(task), {"session": Session()}) is False
    assert store.vault.loads == []
    assert transport == []


def test_direct_transport_must_return_exactly_true(tmp_path, monkeypatch):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    module = ModuleType("tvd_smb_direct_delivery")
    module.deliver = lambda *args: "delivered"
    monkeypatch.setitem(sys.modules, "tvd_smb_direct_delivery", module)
    assert route(tmp_path / "fixture.mp4", item(task), {}) is False


def test_is_local_folder_rejects_unc_missing_and_mapped(monkeypatch, tmp_path):
    assert is_local_folder(tmp_path) is True
    assert is_local_folder(tmp_path / "missing") is False
    for value in (
        r"\\fixture.invalid\share",
        "//fixture.invalid/share",
        r"\\?\UNC\fixture.invalid\share",
        "",
        None,
    ):
        assert is_local_folder(value) is False

    if os.name == "nt":
        import tvd_smb_task_delivery as delivery

        monkeypatch.setattr(delivery, "_windows_drive_type", lambda root: 4)
        assert is_local_folder(r"Z:\Videos") is False


def test_registered_rename_is_remote_final_while_original_name_is_spool(
    tmp_path, transport,
):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    task["items"][0]["rename"] = "Final shared name.mp4"
    route = resolve_delivery(store, task)

    assert route(tmp_path / "fixture.mp4", item(task), {}) is True
    _profile, _credentials, _subdir, source, final, _cancel = transport[0]
    assert source == (tmp_path / "fixture.mp4").resolve()
    assert source.name == "fixture.mp4"
    assert final == "Final shared name.mp4"


@pytest.mark.parametrize(
    "rename",
    [
        "../outside.mp4",
        r"folder\\outside.mp4",
        "/absolute.mp4",
        r"\\fixture.invalid\\share\\outside.mp4",
        "CON",
        "trailing.",
        "bad?.mp4",
        "",
    ],
)
def test_forged_or_invalid_registered_rename_fails_closed(
    tmp_path, transport, rename,
):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    task["items"][0]["rename"] = rename
    expected = "invalid_task"
    with pytest.raises(ValueError, match=f"^{expected}$"):
        route = resolve_delivery(store, task)
        if callable(route):
            route(tmp_path / "fixture.mp4", item(task), {})
    assert profile.binding not in store.vault.loads
    assert transport == []


def test_runtime_item_name_must_still_match_registered_spool_name(
    tmp_path, transport,
):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    task["items"][0]["rename"] = "Final shared name.mp4"
    route = resolve_delivery(store, task)
    forged = item(task)
    forged["name"] = "Final shared name.mp4"
    with pytest.raises(ValueError, match="^source_not_registered$"):
        route(tmp_path / "fixture.mp4", forged, {})
    assert profile.binding not in store.vault.loads
    assert transport == []


def test_remote_conflict_returns_false_without_overwrite(tmp_path, monkeypatch):
    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    task["items"][0]["rename"] = "Final shared name.mp4"
    route = resolve_delivery(store, task)
    module = ModuleType("tvd_smb_direct_delivery")
    existing = []

    def deliver(profile, credentials, subdir, source, final, cancelled):
        existing.append(final)
        return False

    module.deliver = deliver
    monkeypatch.setitem(sys.modules, "tvd_smb_direct_delivery", module)
    assert route(tmp_path / "fixture.mp4", item(task), {}) is False
    assert existing == ["Final shared name.mp4"]
    assert (tmp_path / "fixture.mp4").read_bytes() == b"fixture"


def test_transport_cancel_callback_checks_binding_without_vault_reads_per_block(
    tmp_path, transport, monkeypatch,
):
    import tvd_smb_task_delivery as delivery

    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    assert route(tmp_path / "fixture.mp4", item(task), {}) is True
    cancel = transport[0][5]
    vault_reads = len(store.vault.loads)
    profile_reads = []
    original_profiles = store.profiles

    def profiles():
        profile_reads.append(True)
        return original_profiles()

    monkeypatch.setattr(store, "profiles", profiles)
    monkeypatch.setattr(delivery, "_BINDING_CHECK_SECONDS", 3600.0)
    for _ in range(10_000):
        assert cancel() is False
    assert len(store.vault.loads) == vault_reads
    assert profile_reads == []
    assert "fixture-secret" not in repr(cancel)
    assert "fixture-secret" not in repr(profile)


def test_transport_cancel_observes_removed_or_replaced_binding(
    tmp_path, transport, monkeypatch,
):
    import tvd_smb_task_delivery as delivery

    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    assert route(tmp_path / "fixture.mp4", item(task), {}) is True
    cancel = transport[0][5]
    monkeypatch.setattr(delivery, "_BINDING_CHECK_SECONDS", 0.0)

    current = store.profiles()["Fixture SMB"]
    store.save(current, "auth_failed", expected=current)
    assert cancel() is True

    store, profile = store_with_profile()
    task = local_task(tmp_path, smb=destination(profile))
    route = resolve_delivery(store, task)
    assert route(tmp_path / "fixture.mp4", item(task), {}) is True
    cancel = transport[-1][5]
    store.vault.records.clear()
    assert cancel() is True
