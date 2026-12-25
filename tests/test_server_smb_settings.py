from __future__ import annotations

import asyncio
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import httpx
import pytest

from server_app import create_app
from server_config import RuntimeConfig
from test_tvd_smb import LocalProbeSession
from tvd_smb_registry import SmbDestinationRegistry

TOKEN = "test-desktop-bearer"
DESTINATIONS = "/storage/smb/destinations"
PROBE = "/storage/smb/probe"
DESTINATION_ID = "smb-" + "a" * 32
LOCAL_URL = "http://127.0.0.1:8787"
TEST_UNC = r"\\private-test.example.test\media\folder"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeApi:
    pass


@pytest.fixture
def scratch():
    with TemporaryDirectory() as path:
        yield Path(path)


def build_app(scratch, connector=None, *, desktop=True, host="127.0.0.1",
              token=TOKEN, configured=True, auth=None):
    registry = SmbDestinationRegistry([
        {"id": DESTINATION_ID, "label": "Test media", "unc": TEST_UNC},
    ]) if configured else None
    config = RuntimeConfig(data_dir=scratch, host=host, port=8787, desktop_mode=desktop)
    return create_app(
        config, engine=object(), api=FakeApi(), token=token, auth=auth,
        smb_registry=registry, smb_connector=connector,
    )


def request(app, method, path, *, client_ip="127.0.0.1", base_url=LOCAL_URL, **kwargs):
    async def run():
        transport = httpx.ASGITransport(app=app, client=(client_ip, 54400))
        async with httpx.AsyncClient(transport=transport, base_url=base_url) as client:
            return await client.request(method, path, **kwargs)
    return asyncio.run(run())


def test_desktop_same_origin_owner_can_list_and_probe_without_leaking_target(scratch):
    calls = []

    @contextmanager
    def connect(destination_id, target):
        calls.append((destination_id, target.unc))
        yield LocalProbeSession(scratch)
        calls.append("closed")

    app = build_app(scratch, connect)
    headers = {**AUTH, "Origin": LOCAL_URL}
    response = request(app, "GET", DESTINATIONS, headers=headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "ok": True, "can_probe": True,
        "destinations": [{"id": DESTINATION_ID, "label": "Test media"}],
    }
    assert calls == []
    response = request(app, "POST", PROBE, headers=headers, json={"id": DESTINATION_ID})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"ok": True, "status": "writable"}
    assert calls == [(DESTINATION_ID, TEST_UNC), "closed"]
    assert not list(scratch.glob(".tvd-probe-*"))


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Bearer invalid"}, {"Cookie": f"session={TOKEN}"},
    {**AUTH, "Origin": "http://unrelated.example.test"},
    {**AUTH, "Origin": "https://127.0.0.1:8787"},
])
def test_missing_bearer_and_cross_origin_never_list_or_connect(scratch, headers):
    connector = Mock()
    auth = Mock()
    auth.session_valid.return_value = True
    app = build_app(scratch, connector, auth=auth)
    get_response = request(app, "GET", DESTINATIONS, headers=headers)
    post_response = request(app, "POST", PROBE, headers=headers, json={"id": DESTINATION_ID})
    assert get_response.status_code == post_response.status_code == 401
    assert get_response.headers["cache-control"] == "no-store"
    auth.session_valid.assert_not_called()
    connector.assert_not_called()


def test_headless_or_nonlocal_host_or_peer_never_meets_authorization(scratch):
    connector = Mock()
    cases = (
        (build_app(scratch, connector, desktop=False), {}),
        (build_app(scratch, connector, host="0.0.0.0"), {}),
        (build_app(scratch, connector), {"client_ip": "192.0.2.20"}),
        (build_app(scratch, connector), {"base_url": "http://not-local.example.test"}),
    )
    for app, params in cases:
        response = request(app, "POST", PROBE, headers=AUTH, json={"id": DESTINATION_ID}, **params)
        assert response.status_code == 401
    connector.assert_not_called()


def test_no_remote_mutation_or_arbitrary_probe(scratch):
    connector = Mock()
    app = build_app(scratch, connector)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert request(app, method, DESTINATIONS, json={"id": DESTINATION_ID}).status_code == 405
        assert request(app, method, DESTINATIONS, headers=AUTH, json={"id": DESTINATION_ID}).status_code == 405
    for update in ({"id": TEST_UNC}, {"unc": TEST_UNC}, {"id": DESTINATION_ID, "unc": TEST_UNC}):
        blocked = request(app, "POST", PROBE, headers=AUTH, json=update)
        assert blocked.status_code == 400
        assert b"private-test" not in blocked.content
    oversized = request(app, "POST", PROBE, headers=AUTH, json={"id": "x" * 1024})
    assert oversized.status_code == 413
    connector.assert_not_called()


def test_no_config_or_connector_does_not_create_an_implicit_connection(scratch):
    not_configured = build_app(scratch, configured=False)
    assert request(not_configured, "GET", DESTINATIONS, headers=AUTH).status_code == 404
    app = build_app(scratch)
    assert request(app, "GET", DESTINATIONS, headers=AUTH).json()["can_probe"] is False
    assert request(app, "POST", PROBE, headers=AUTH, json={"id": DESTINATION_ID}).status_code == 404


def test_connector_errors_are_sanitized(scratch, caplog):
    def unexpected(*_):
        raise RuntimeError(f"Do not expose the fixture: {TEST_UNC} {TOKEN}")

    app = build_app(scratch, unexpected)
    response = request(app, "POST", PROBE, headers=AUTH, json={"id": DESTINATION_ID})
    assert response.status_code == 500
    assert response.json() == {"ok": False, "error": "smb_probe_failed"}
    assert "private-test" not in caplog.text
    assert TOKEN not in caplog.text
