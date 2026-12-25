import json

from tvd_smb_profiles import Profile, ProfileStore

import gui


class Vault:
    def __init__(self):
        self.entries = {}

    def load(self, binding):
        return self.entries.get(binding)

    def store(self, binding, account, secret):
        self.entries[binding] = (account, secret)

    def delete(self, binding):
        self.entries.pop(binding, None)


def api_for(profiles):
    api = object.__new__(gui.Api)
    api.cfg = {}
    api.allowed_roots = []
    api.runtime_mode = "desktop"
    api._desktop_smb_profiles = profiles
    return api


def test_settings_summary_redacts_profiles_and_only_exposes_verified_direct_id():
    store = ProfileStore(Vault())
    direct = Profile.direct(r"\\fixture.test\fixture-share\folder", "Fixture direct")
    saved = store.save(direct)
    row, = api_for(store).get_settings()["smb_profiles"]
    assert row == {
        "name": "Fixture direct",
        "status": "saved",
        "checked": "",
    }

    verified = store.save(
        saved, "verified", ("fixture-account", object()), expected=saved)
    row, = api_for(store).get_settings()["smb_profiles"]
    assert row["id"] and row["id"] == verified.target_id
    assert set(row) == {"name", "status", "checked", "id"}

    failed = store.save(verified, "auth_failed", expected=verified)
    row, = api_for(store).get_settings()["smb_profiles"]
    assert row["status"] == "auth_failed" and row.get("id", "") == ""

    payload = json.dumps(
        api_for(store).get_settings()["smb_profiles"], ensure_ascii=False)
    for value in ("fixture.test", "fixture-share", "folder", "fixture-account"):
        assert value not in payload


def test_settings_never_turns_a_verified_tls_profile_into_a_destination_id():
    store = ProfileStore(Vault())
    profile = Profile.from_input(
        "Fixture TLS", r"\\fixture.test\fixture-share\folder", "8445", "ab" * 32)
    store.save(profile, "verified", ("fixture-account", object()))

    row, = api_for(store).get_settings()["smb_profiles"]
    assert row["status"] == "verified"
    assert row.get("id", "") == ""


def test_settings_returns_only_the_profile_store_redacted_summary():
    class Profiles:
        def summary(self):
            return [{
                "name": "Fixture",
                "status": "verified",
                "checked": "2026-12-13T00:00:00+00:00",
            }]

    row, = api_for(Profiles()).get_settings()["smb_profiles"]
    assert row == {
        "name": "Fixture",
        "status": "verified",
        "checked": "2026-12-13T00:00:00+00:00",
    }


def test_settings_store_itself_fails_closed_when_profile_summary_fails():
    class FailingVault(Vault):
        def load(self, binding):
            raise OSError("fixture storage unavailable")

    store = ProfileStore(FailingVault())
    assert api_for(store).get_settings()["smb_profiles"] == [{
        "name": "SMB",
        "status": "storage_error",
        "checked": "",
    }]
