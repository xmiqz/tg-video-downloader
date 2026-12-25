from types import SimpleNamespace

import pytest

from tvd_accounts import AccountPool


@pytest.mark.parametrize("state, dc, expected", [
    ("ready", 5, 5),
    ("ready", True, None),
    ("ready", -2, None),
    ("has_session", 5, None),
    ("ready", None, None),
])
def test_account_snapshot_exposes_only_ready_numeric_session_dc(state, dc, expected):
    handle = SimpleNamespace(
        clients={"main": SimpleNamespace(session=SimpleNamespace(
            dc_id=dc, server_address="example.invalid", auth_key="not-for-display",
        ))},
        _t59_marks=lambda acct, row: row,
    )
    result = AccountPool._snapshot_account_row(handle, "main", {"state": state})
    assert result.get("session_dc") == expected
    assert set(result) == ({"state", "session_dc"} if expected else {"state"})


def test_file_dc_snapshot_is_public_metadata_scoped_and_replaced():
    import asyncio
    import json
    import tg_video_dl as core

    planned = [
        {"mid": 1, "src": core.SRC_CHANNEL, "size": 10, "name": "a.mp4"},
        {"mid": 1, "src": core.SRC_COMMENT, "size": 10, "name": "b.mp4"},
    ]
    mon = core.Monitor(planned, 2, "file DC", vt=False)

    async def run():
        assert all("file_dc" not in item for item in mon.snapshot_json()["items"])
        def record(src, document):
            msg = SimpleNamespace(id=1, date=None, message="", document=document)
            return {"msg": msg, "src": src, "size": 10}

        await mon.fill(record(core.SRC_CHANNEL, SimpleNamespace(
            dc_id=4, access_hash="private-access", file_reference=b"private-ref")))
        await mon.fill(record(core.SRC_COMMENT, SimpleNamespace(dc_id=7)))
        state = mon.snapshot_json()
        assert [item["file_dc"] for item in state["items"]] == [4, 7]
        assert "private-access" not in json.dumps(state)
        assert "private-ref" not in json.dumps(state)
        await mon.fill(record(core.SRC_CHANNEL, SimpleNamespace(dc_id=9)))
        assert [item["file_dc"] for item in mon.snapshot_json()["items"]] == [9, 7]
        for doc in [SimpleNamespace(dc_id=v) for v in (True, 0, -1, "2", 2.5, 2**53, None)] + [None]:
            await mon.fill(record(core.SRC_CHANNEL, doc))
            refreshed = mon.snapshot_json()["items"]
            assert "file_dc" not in refreshed[0]
            assert refreshed[1]["file_dc"] == 7
        assert all("file_dc" not in item for item in planned)

    asyncio.run(run())
