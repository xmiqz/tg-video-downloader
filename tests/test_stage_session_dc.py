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