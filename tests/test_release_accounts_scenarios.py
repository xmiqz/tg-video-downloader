"""Isolated behavior tests for the standalone Telegram account service."""
from __future__ import annotations

import asyncio
import dataclasses
import os
from dataclasses import fields
from types import SimpleNamespace

import pytest
from telethon.errors import SessionPasswordNeededError

import tvd_accounts as accounts


MAIN = accounts.ACCT_MAIN
ALT = accounts.ACCT_ALT


class FakeFlood(Exception):
    def __init__(self, seconds=5):
        super().__init__("flood")
        self.seconds = seconds


class PrivateChannel(Exception):
    pass


class FakeClient:
    def __init__(self, *, authorized=True, connect_error=None,
                 auth_error=None, send_error=None, code_result="sent",
                 sign_in_results=(), me=None, disconnect_error=None):
        self.authorized = authorized
        self.connect_error = connect_error
        self.auth_error = auth_error
        self.send_error = send_error
        self.code_result = code_result
        self.sign_in_results = list(sign_in_results)
        self.me = me or SimpleNamespace(
            first_name="Alt", username="alt_user", phone="+8613900000000")
        self.disconnect_error = disconnect_error
        self.calls = []
        self.session = SimpleNamespace(dc_id=4)

    async def connect(self):
        self.calls.append(("connect",))
        if self.connect_error is not None:
            raise self.connect_error

    async def is_user_authorized(self):
        self.calls.append(("is_user_authorized",))
        if self.auth_error is not None:
            raise self.auth_error
        return self.authorized

    async def send_code_request(self, phone):
        self.calls.append(("send_code_request", phone))
        if self.send_error is not None:
            raise self.send_error
        return self.code_result

    async def sign_in(self, **kwargs):
        self.calls.append(("sign_in", kwargs))
        result = self.sign_in_results.pop(0) if self.sign_in_results else None
        if isinstance(result, BaseException):
            raise result
        return result

    async def get_me(self):
        self.calls.append(("get_me",))
        if isinstance(self.me, BaseException):
            raise self.me
        return self.me

    async def disconnect(self):
        self.calls.append(("disconnect",))
        if self.disconnect_error is not None:
            raise self.disconnect_error

    async def download_media(self, msg, *args, **kwargs):
        self.calls.append(("download_media", msg))
        return "saved"

    async def get_messages(self, ent, ids=None):
        self.calls.append(("get_messages", ent, ids))
        return ["message"]


class PoolHarness:
    def __init__(self, tmp_path, *, alt_configured=False, any_active=False,
                 policy=None, validate_phone=lambda phone: ""):
        self.tmp_path = tmp_path
        self.alt_path = tmp_path / "alt"
        self.main_path = tmp_path / "main"
        self.alt_files = [
            str(self.alt_path) + suffix
            for suffix in (".session", ".session-journal", ".json", ".sqlite")
        ]
        self.calls = []
        self.any_active = any_active
        self.phone_error = validate_phone
        self.config = {}
        defaults = {
            "load_policy": lambda: {},
            "alt_configured": lambda: alt_configured,
            "session_path": lambda acct: str(
                self.main_path if acct == MAIN else self.alt_path),
            "load_config": lambda: self.config,
            "telegram_client": self._unexpected,
            "ask": self._unexpected,
            "sent_code_delivery": lambda info: f"delivered:{info}",
            "sent_code_hint": lambda info: str(info),
            "paint": lambda text, colour: text,
            "prompt_manual_api": self._unexpected,
            "validate_phone": lambda phone: self.phone_error(phone),
            "save_add_alt": lambda: self.calls.append("save_add"),
            "save_remove_alt": lambda: self.calls.append("save_remove"),
            "any_active": lambda: self.any_active,
            "alt_session_files": lambda: list(self.alt_files),
            "warm_sleep": self._unexpected,
            "warm_log": lambda line: self.calls.append(("log", line)),
            "classify_error": lambda exc: "transient",
            "human_speed": lambda bps: f"{bps}B/s",
            "client_factory": lambda: None,
            "builtin_api_id": lambda: 1,
            "builtin_api_hash": lambda: "hash",
            "yellow": lambda: "yellow",
            "main_session_path": lambda: str(self.main_path),
            "hint_min_interval": lambda: 0,
            "cooldown_max": lambda: 120,
            "warm_poll_sec": lambda: 60,
            "warm_hard_fail_max": lambda: 2,
            "warm_unhealthy_backoff": lambda: 300,
            "warm_transient_backoff": lambda: 30,
            "warm_transient_backoff_max": lambda: 300,
        }
        for field in fields(accounts.AccountDependencies):
            defaults.setdefault(field.name, self._unexpected)
        deps = accounts.AccountDependencies(**defaults)
        self.pool = accounts.AccountPool(
            client_factory=self._factory, policy=policy, deps=deps)

    def _unexpected(self, *args, **kwargs):
        raise AssertionError(f"unexpected dependency call: {args!r}")

    def _factory(self, path, api_id, api_hash):
        self.calls.append(("factory", path, api_id, api_hash))
        return self.next_client

    @property
    def next_client(self):
        return self._next_client

    @next_client.setter
    def next_client(self, value):
        self._next_client = value

    def make_session(self, exists=True):
        path = self.alt_files[0]
        if exists:
            self.alt_path.parent.mkdir(parents=True, exist_ok=True)
            open(path, "wb").close()
        elif os.path.exists(path):
            os.remove(path)
        return path

    def logs(self):
        return [line for kind, line in self.calls if kind == "log"]

    def replace_deps(self, **overrides):
        self.pool._deps = dataclasses.replace(self.pool._deps, **overrides)
        return self.pool._deps


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def harness(tmp_path):
    return PoolHarness(tmp_path)


def test_client_view_iter_download_passes_chunks_and_classifies_errors(harness):
    pool = harness.pool
    pool.note_flood = lambda acct, seconds: harness.calls.append(
        ("flood", acct, seconds))

    class StreamingClient:
        def __init__(self, events):
            self.events = events

        def iter_download(self, media, *args, **kwargs):
            assert (media, args, kwargs) == ("media", (1,), {"offset": 2})

            async def stream():
                for event in self.events:
                    if isinstance(event, BaseException):
                        raise event
                    yield event

            return stream()

    async def collect(events, *, deny=False, acct=ALT):
        view = accounts._ClientView(
            StreamingClient(events), pool, acct, deny,
            flood_error=lambda: FakeFlood,
            private_names=lambda: {"PrivateChannel"})
        return [chunk async for chunk in view.iter_download(
            "media", 1, offset=2)]

    assert run(collect([b"a", b"b"])) == [b"a", b"b"]
    with pytest.raises(FakeFlood):
        run(collect([b"a", FakeFlood(9)]))
    assert harness.calls[-1] == ("flood", ALT, 9)
    with pytest.raises(PrivateChannel):
        run(collect([PrivateChannel()], acct=MAIN))
    with pytest.raises(accounts.AccountDenied):
        run(collect([PrivateChannel()], deny=True))


def test_client_view_proxies_unwrapped_methods_and_flood_on_media(harness):
    client = FakeClient()
    view = accounts._ClientView(
        client, harness.pool, ALT,
        flood_error=lambda: FakeFlood,
        private_names=lambda: ())
    assert view.session.dc_id == 4
    assert run(view.download_media("msg")) == "saved"
    assert run(view.get_messages("entity", ids=3)) == ["message"]


def test_add_start_rejects_bad_input_before_creating_client(harness):
    def invalid(phone):
        return "invalid" if phone == "bad" else ""

    harness.phone_error = invalid
    pool = harness.pool
    with pytest.raises(ValueError, match="invalid"):
        run(pool.add_start(ALT, "bad"))
    with pytest.raises(ValueError, match="仅 alt1"):
        run(pool.add_start("main", "+8613900000000"))
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    with pytest.raises(RuntimeError, match="正在添加"):
        run(pool.add_start(ALT, "+8613900000000"))
    pool._adding.clear()
    pool._alt_cfg = True
    with pytest.raises(RuntimeError, match="已存在"):
        run(pool.add_start(ALT, "+8613900000000"))
    assert not any(call[0] == "factory" for call in harness.calls)


def test_add_start_authorized_finishes_and_records_identity(harness):
    client = FakeClient(authorized=True)
    harness.next_client = client
    pool = harness.pool
    assert run(pool.add_start(ALT, "+8613900000000")) == "ready"
    assert pool.clients[ALT] is client
    assert pool.state[ALT] == "ready"
    assert pool._alt_cfg is True
    assert pool._alt_phone == "+8613900000000"
    assert pool.me_cache[ALT] == {
        "name": "Alt", "username": "alt_user", "phone": "+8613900000000"}
    assert harness.calls[-1] == "save_add"
    assert client.calls == [
        ("connect",), ("is_user_authorized",), ("get_me",)]


def test_add_start_unauthorized_sends_code_and_keeps_pending(harness):
    client = FakeClient(authorized=False, code_result="app-code")
    harness.next_client = client
    pool = harness.pool
    result = run(pool.add_start(ALT, "+8613900000000"))
    assert result == {"stage": "need_code", "delivery_info": "delivered:app-code"}
    assert pool._adding[ALT] == {
        "client": client, "phone": "+8613900000000"}
    assert pool.state[ALT] == "adding"
    assert ("send_code_request", "+8613900000000") in client.calls


def test_add_start_connect_failure_cleans_half_built_client(harness):
    client = FakeClient(connect_error=ConnectionError("offline"))
    harness.next_client = client
    harness.make_session(exists=True)
    pool = harness.pool
    with pytest.raises(ConnectionError, match="offline"):
        run(pool.add_start(ALT, "+8613900000000"))
    assert ALT not in pool._adding
    assert pool.state[ALT] == "has_session"
    assert client.calls == [("connect",), ("disconnect",)]


def test_add_start_send_code_failure_keeps_pending_for_retry(harness):
    client = FakeClient(authorized=False, send_error=RuntimeError("sent"))
    harness.next_client = client
    pool = harness.pool
    with pytest.raises(RuntimeError, match="sent"):
        run(pool.add_start(ALT, "+8613900000000"))
    assert pool._adding[ALT]["client"] is client
    assert pool.state[ALT] == "adding"
    assert ("disconnect",) not in client.calls


def test_verify_code_requires_pending_and_handles_two_step(harness):
    pool = harness.pool
    with pytest.raises(RuntimeError, match="不在添加流程"):
        run(pool.add_verify_code(ALT, "123"))
    client = FakeClient(
        sign_in_results=[SessionPasswordNeededError(request=None)])
    pool._adding[ALT] = {"client": client, "phone": "+8613900000000"}
    assert run(pool.add_verify_code(ALT, "123")) == "need_password"
    assert client.calls[-1] == (
        "sign_in", {"phone": "+8613900000000", "code": "123"})


def test_verify_password_finishes_and_persists_once(harness):
    pool = harness.pool
    with pytest.raises(RuntimeError, match="不在添加流程"):
        run(pool.add_verify_password(ALT, "pw"))
    client = FakeClient()
    pool._adding[ALT] = {"client": client, "phone": "+8613900000000"}
    assert run(pool.add_verify_password(ALT, "pw")) == "ready"
    assert pool.clients[ALT] is client
    assert pool.state[ALT] == "ready"
    assert client.calls[-2:] == [
        ("sign_in", {"password": "pw"}), ("get_me",)]
    assert harness.calls.count("save_add") == 1


def test_finish_add_without_me_still_activates_account(harness):
    client = FakeClient(me=RuntimeError("profile unavailable"))
    pool = harness.pool
    pool._adding[ALT] = {"client": client, "phone": "+8613900000000"}
    run(pool._finish_add())
    assert pool.clients[ALT] is client
    assert pool.me_cache[ALT] is None
    assert pool._alt_phone == "+8613900000000"
    assert harness.calls == ["save_add"]


def test_cleanup_add_is_idempotent_and_swallows_disconnect(harness):
    pool = harness.pool
    run(pool._cleanup_add())
    assert ALT not in pool.state
    client = FakeClient(disconnect_error=OSError("already gone"))
    pool._adding[ALT] = {"client": client, "phone": "+8613900000000"}
    run(pool._cleanup_add())
    assert pool._adding == {}
    assert pool.state[ALT] == "logged_out"
    assert pool._alt_phone == ""


def test_remove_account_refuses_main_busy_and_active_downloads(harness):
    pool = harness.pool
    with pytest.raises(ValueError, match="仅支持移除小号"):
        run(pool.remove_account(MAIN))
    harness.any_active = True
    with pytest.raises(accounts.AccountBusy):
        run(pool.remove_account(ALT))
    harness.any_active = False
    pool.busy[ALT] = 1
    with pytest.raises(accounts.AccountBusy):
        run(pool.remove_account(ALT))
    pool.busy[ALT] = 0
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    with pytest.raises(accounts.AccountBusy):
        run(pool.remove_account(ALT))


def test_remove_account_clears_runtime_and_deletes_only_alt_files(harness):
    for path in harness.alt_files:
        open(path, "wb").close()
    main_file = str(harness.main_path) + ".session"
    open(main_file, "wb").close()
    client = FakeClient(disconnect_error=OSError("ignored"))
    pool = harness.pool
    pool.clients[ALT] = client
    pool.state[ALT] = "ready"
    pool._alt_cfg = True
    pool._alt_phone = "+8613900000000"
    pool.me_cache[ALT] = {"name": "Alt"}
    pool.denied_channels[ALT] = {"channel"}
    pool.flood_until[ALT] = 99.0
    pool.busy[ALT] = 0
    pool.slow_since[ALT] = 1.0
    pool.slow_marked[ALT] = True
    pool.slow_strikes[ALT] = 2
    pool.cooldown_until[ALT] = 2.0
    pool.canary[ALT] = True
    pool.canary_ok_since[ALT] = 3.0
    run(pool.remove_account(ALT))
    assert pool.clients.get(ALT) is None
    assert ALT not in pool.state
    assert pool._alt_cfg is False
    assert pool._alt_phone == ""
    assert ALT not in pool.me_cache
    assert ALT not in pool.denied_channels
    assert ALT not in pool.flood_until
    assert ALT not in pool.slow_since
    assert ALT not in pool.slow_marked
    assert ALT not in pool.slow_strikes
    assert ALT not in pool.cooldown_until
    assert ALT not in pool.canary
    assert ALT not in pool.canary_ok_since
    assert all(not os.path.exists(path) for path in harness.alt_files)
    assert os.path.exists(main_file)
    assert harness.calls.count("save_remove") == 1
    assert ("disconnect",) in client.calls


def test_shutdown_alts_keeps_files_and_stops_health_loop(harness):
    session = harness.make_session()
    client = FakeClient(disconnect_error=OSError("ignored"))
    pool = harness.pool
    pool.clients[ALT] = client
    pool.state[ALT] = "ready"
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    pool._alt_phone = "+8613900000000"
    pool.busy[ALT] = 2
    pool.denied_channels[ALT] = {"channel"}
    pool.slow_marked[ALT] = True
    pool.stop_health_loop = lambda: harness.calls.append("stop_health")
    run(pool.shutdown_alts())
    assert harness.calls[0] == "stop_health"
    assert pool.clients.get(ALT) is None
    assert ALT not in pool.state
    assert ALT not in pool._adding
    assert pool._alt_phone == ""
    assert pool.busy[ALT] == 0
    assert pool.denied_channels.get(ALT) is None
    assert os.path.exists(session)
    assert ("disconnect",) in client.calls


def test_shutdown_main_and_reset_alt_runtime_clear_disjoint_state(harness):
    pool = harness.pool
    pool.clients[MAIN] = object()
    pool.state[MAIN] = "ready"
    pool.me_cache[MAIN] = {"name": "Main"}
    pool.clients[ALT] = object()
    pool.state[ALT] = "ready"
    pool._alt_cfg = True
    pool._alt_phone = "+8613900000000"
    pool.me_cache[ALT] = {"name": "Alt"}
    pool.busy[ALT] = 3
    pool.slow_since[ALT] = 1.0
    pool.shutdown_main_state()
    assert pool.clients[MAIN] is None
    assert MAIN not in pool.state
    assert MAIN not in pool.me_cache
    assert pool.clients[ALT] is not None
    pool.reset_alt_runtime()
    assert pool.clients.get(ALT) is None
    assert ALT not in pool.state
    assert pool._alt_cfg is False
    assert pool._alt_phone == ""
    assert ALT not in pool.me_cache
    assert pool.busy[ALT] == 0
    assert ALT not in pool.slow_since


def test_aclient_returns_adopted_main_and_rejects_missing_main(harness):
    pool = harness.pool
    main = object()
    pool.adopt_main(main)
    assert run(pool.aclient(MAIN)) is main
    pool.shutdown_main_state()
    with pytest.raises(accounts.AccountUnavailable, match="主号未接入"):
        run(pool.aclient(MAIN))


def test_aclient_alt_requires_session_and_skips_adding(harness):
    pool = harness.pool
    with pytest.raises(accounts.AccountUnavailable, match="无会话文件"):
        run(pool.aclient(ALT))
    assert pool.state[ALT] == "logged_out"
    harness.make_session()
    pool.state[ALT] = "adding"
    with pytest.raises(accounts.AccountUnavailable, match="正在添加"):
        run(pool.aclient(ALT))
    assert not any(call[0] == "factory" for call in harness.calls)


def test_aclient_alt_connects_once_and_reuses_ready_client(harness):
    harness.make_session()
    client = FakeClient(authorized=True)
    harness.next_client = client
    pool = harness.pool
    assert run(pool.aclient(ALT)) is client
    assert run(pool.aclient(ALT)) is client
    assert pool.state[ALT] == "ready"
    assert client.calls == [("connect",), ("is_user_authorized",)]
    assert sum(call[0] == "factory" for call in harness.calls) == 1


def test_aclient_alt_unauthorized_and_connect_failure_mark_error(harness):
    harness.make_session()
    unauthorized = FakeClient(authorized=False)
    harness.next_client = unauthorized
    pool = harness.pool
    with pytest.raises(accounts.AccountUnavailable, match="未授权"):
        run(pool.aclient(ALT))
    assert pool.state[ALT] == "error"
    pool.state.pop(ALT)
    broken = FakeClient(connect_error=ConnectionError("offline"))
    harness.next_client = broken
    with pytest.raises(accounts.AccountUnavailable, match="ConnectionError"):
        run(pool.aclient(ALT))
    assert pool.state[ALT] == "error"
    assert ("disconnect",) in broken.calls


def test_warm_once_guards_preconditions_without_factory(harness):
    pool = harness.pool
    assert run(pool._warm_once()) == (False, None)
    harness.make_session()
    pool._warm_inflight = True
    assert run(pool._warm_once()) == (False, None)
    pool._warm_inflight = False
    harness.config = {"accounts": [{"id": ALT, "phone_invalid": True}]}
    assert run(pool._warm_once()) == (False, None)
    harness.config = {}
    pool.clients[ALT] = object()
    assert run(pool._warm_once()) == (False, None)
    pool.clients[ALT] = None
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    assert run(pool._warm_once()) == (False, None)
    assert not any(call[0] == "factory" for call in harness.calls)


def test_warm_once_success_caches_me_and_backfills_phone(harness):
    harness.pool._alt_cfg = True
    harness.make_session()
    client = FakeClient(authorized=True)
    harness.next_client = client
    pool = harness.pool
    assert run(pool._warm_once()) == (True, None)
    assert pool.clients[ALT] is client
    assert pool.state[ALT] == "ready"
    assert pool.me_cache[ALT]["phone"] == "+8613900000000"
    assert pool._alt_phone == "+8613900000000"
    assert pool._warm_inflight is False


def test_warm_once_unauthorized_and_connect_error_return_exception(harness):
    harness.pool._alt_cfg = True
    harness.make_session()
    unauthorized = FakeClient(authorized=False)
    harness.next_client = unauthorized
    pool = harness.pool
    ok, exc = run(pool._warm_once())
    assert ok is False and isinstance(exc, RuntimeError)
    assert pool.state.get(ALT) != "ready"
    assert ("disconnect",) in unauthorized.calls
    broken = FakeClient(connect_error=ConnectionError("offline"))
    harness.next_client = broken
    ok, exc = run(pool._warm_once())
    assert ok is False and isinstance(exc, ConnectionError)
    assert ("disconnect",) in broken.calls
    assert pool._warm_inflight is False


def test_warm_once_tolerates_missing_profile(harness):
    harness.pool._alt_cfg = True
    harness.make_session()
    client = FakeClient(me=RuntimeError("profile unavailable"))
    harness.next_client = client
    pool = harness.pool
    assert run(pool._warm_once()) == (True, None)
    assert pool.clients[ALT] is client
    assert pool.me_cache[ALT] is None


def test_warm_tick_skips_pending_or_scheduled_accounts(harness):
    pool = harness.pool
    pool._alt_cfg = True
    harness.make_session()
    calls = []

    async def warm_once():
        calls.append("warm")
        return True, None

    pool._warm_once = warm_once
    run(pool._warm_tick())
    assert calls == ["warm"]
    pool.warm_state[ALT] = {"probe_due": float("inf")}
    run(pool._warm_tick())
    assert calls == ["warm"]
    pool.warm_state.clear()
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    run(pool._warm_tick())
    assert calls == ["warm"]
    pool._adding.clear()
    pool.clients[ALT] = object()
    run(pool._warm_tick())
    assert calls == ["warm"]
    pool.clients[ALT] = None
    harness.config = {"accounts": [{"id": ALT, "phone_invalid": True}]}
    run(pool._warm_tick())
    assert calls == ["warm"]


def test_warm_tick_recovers_on_success_and_records_failure(harness):
    pool = harness.pool
    pool._alt_cfg = True
    harness.make_session()
    pool.warm_state[ALT] = {
        "mode": "backoff", "hard_fail": 1, "tries": 2,
        "probe_due": 0.0, "until": 1.0}

    async def success():
        return True, None

    pool._warm_once = success
    run(pool._warm_tick())
    assert pool.warm_state[ALT]["mode"] == "idle"
    assert pool.warm_state[ALT]["hard_fail"] == 0
    assert harness.logs()[-1].startswith(
        f"id={ALT} event=recover from=backoff")
    pool.warm_state[ALT].update(
        mode="backoff", probe_due=0.0, until=1.0)

    async def failure():
        return False, FakeFlood(7)

    harness.replace_deps(classify_error=lambda exc: "flood")
    pool._warm_once = failure
    run(pool._warm_tick())
    assert pool.warm_state[ALT]["mode"] == "flood_wait"


def test_health_loop_runs_bounded_ticks_and_stops_cleanly(harness):
    pool = harness.pool
    ticks = []
    sleeps = 0

    async def sleep(_delay):
        nonlocal sleeps
        ticks.append("sleep")
        sleeps += 1
        if sleeps == 2:
            pool._health_stop = True

    async def tick():
        ticks.append("tick")

    harness.replace_deps(warm_sleep=sleep)
    pool._warm_tick = tick
    run(pool._health_loop())
    assert ticks == ["sleep", "tick", "sleep"]
    assert harness.logs()[-1] == f"loop=exit id={ALT} ticks=1"


def test_health_loop_swallows_tick_errors(harness):
    pool = harness.pool
    calls = []
    sleeps = 0

    async def sleep(_delay):
        nonlocal sleeps
        calls.append("sleep")
        sleeps += 1
        if sleeps == 2:
            pool._health_stop = True

    async def tick():
        calls.append("tick")
        raise RuntimeError("transient")

    harness.replace_deps(warm_sleep=sleep)
    pool._warm_tick = tick
    run(pool._health_loop())
    assert calls == ["sleep", "tick", "sleep"]
    assert harness.logs()[-1].endswith("ticks=1")


def test_health_loop_start_and_stop_are_idempotent(harness, monkeypatch):
    pool = harness.pool
    created = []

    def ensure_future(coro):
        task = SimpleNamespace(done=lambda: False, cancel=lambda: created.append(
            "cancelled"))
        coro.close()
        created.append(task)
        return task

    monkeypatch.setattr(accounts.asyncio, "ensure_future", ensure_future)
    pool.start_health_loop()
    first = pool._health_task
    pool.start_health_loop()
    assert pool._health_task is first
    pool.stop_health_loop()
    assert pool._health_task is None
    assert pool._health_stop is True
    assert created[-1] == "cancelled"
    pool.stop_health_loop()


def test_warm_classify_and_backoff_sequence(harness):
    pool = harness.pool
    harness.replace_deps(classify_error=lambda exc: str(exc))
    assert pool._warm_classify(FakeFlood()) == "flood"
    assert pool._warm_classify(RuntimeError("deterministic")) == "deterministic"
    assert pool._warm_classify(RuntimeError("flood")) == "flood"
    assert [pool._warm_backoff_delay(n) for n in (1, 2, 3, 4)] == [
        30, 60, 120, 300]


def test_warm_backoff_delay_caps_each_early_try(harness):
    pool = harness.pool
    pool.policy = {"warm_transient_backoff_sec": 200}
    harness.replace_deps(warm_transient_backoff_max=lambda: 250)
    assert pool._warm_backoff_delay(1) == 200
    assert pool._warm_backoff_delay(2) == 250
    assert pool._warm_backoff_delay(3) == 250
    assert pool._warm_backoff_delay(9) == 250


@pytest.mark.parametrize("seconds, expected", [(0, 1), (-5, 1), (12, 12)])
def test_warm_fail_flood_schedules_probe_and_minimum_wait(
        harness, seconds, expected):
    pool = harness.pool
    harness.replace_deps(classify_error=lambda exc: "flood")
    pool._warm_fail(FakeFlood(seconds))
    state = pool.warm_state[ALT]
    assert state["mode"] == "flood_wait"
    assert state["probe_due"] == state["until"]
    assert harness.logs()[-1] == (
        f"id={ALT} event=flood wait={expected}")


def test_warm_fail_deterministic_marks_unhealthy_at_limit(harness):
    pool = harness.pool
    pool.policy = {"warm_hard_fail_max": 2, "warm_unhealthy_backoff_sec": 90}
    harness.replace_deps(classify_error=lambda exc: "deterministic")
    pool._warm_fail(RuntimeError("bad"))
    assert pool.warm_state[ALT]["mode"] == "backoff"
    assert pool.warm_state[ALT]["hard_fail"] == 1
    assert harness.logs()[-1] == (
        f"id={ALT} event=probe outcome=fail kind=deterministic hard_fail=1")
    pool._warm_fail(RuntimeError("bad"))
    assert pool.warm_state[ALT]["mode"] == "unhealthy"
    assert pool.warm_state[ALT]["hard_fail"] == 2
    assert harness.logs()[-1] == (
        f"id={ALT} event=unhealthy hard_fail=2 backoff=90")


def test_warm_fail_transient_uses_exponential_backoff(harness):
    pool = harness.pool
    harness.replace_deps(classify_error=lambda exc: "transient")
    pool._warm_fail(RuntimeError("flaky"))
    assert pool.warm_state[ALT]["tries"] == 1
    assert pool.warm_state[ALT]["mode"] == "backoff"
    assert harness.logs()[-1] == (
        f"id={ALT} event=backoff delay=30 tries=1")
    pool._warm_fail(RuntimeError("flaky"))
    assert pool.warm_state[ALT]["tries"] == 2
    assert harness.logs()[-1] == (
        f"id={ALT} event=backoff delay=60 tries=2")


def test_warm_recover_resets_all_counters_and_logs_previous_mode(harness):
    pool = harness.pool
    pool.warm_state[ALT] = {
        "mode": "unhealthy", "hard_fail": 3, "tries": 4,
        "probe_due": 9.0, "until": 9.0}
    pool._warm_recover()
    assert pool.warm_state[ALT] == {
        "mode": "idle", "hard_fail": 0, "tries": 0,
        "probe_due": 0.0, "until": 0.0}
    assert harness.logs()[-1] == (
        f"id={ALT} event=recover from=unhealthy")


def test_slow_state_machine_marks_then_recovers(harness, monkeypatch):
    policy = {
        "slow_bps": 100, "slow_win_sec": 3, "cooldown_sec": 10,
        "warm_poll_sec": 60}
    pool = PoolHarness(
        harness.tmp_path, policy=policy,
        validate_phone=lambda phone: "").pool
    now = [100.0]
    monkeypatch.setattr(accounts.time, "monotonic", lambda: now[0])
    pool._slow_feed(ALT, 99, 1.0, now[0])
    assert ALT not in pool.slow_since
    pool._slow_feed(ALT, 99, 3.0, now[0])
    assert pool.slow_since[ALT] == 100.0
    now[0] = 102.0
    pool._slow_feed(ALT, 99, 3.0, now[0])
    assert ALT not in pool.slow_marked
    now[0] = 103.0
    pool._slow_feed(ALT, 99, 3.0, now[0])
    assert pool.slow_marked[ALT] is True
    assert pool.slow_strikes[ALT] == 1
    assert pool.cooldown_until[ALT] == 113.0
    pool._slow_feed(ALT, 50, 3.0, 104.0)
    assert pool.slow_strikes[ALT] == 1
    assert pool.canary.get(ALT) is None
    pool.canary[ALT] = True
    pool._slow_feed(ALT, 50, 3.0, 114.0)
    assert pool.slow_strikes[ALT] == 2
    assert pool.cooldown_until[ALT] == 134.0
    pool.canary[ALT] = True
    pool._slow_feed(ALT, 200, 3.0, 120.0)
    assert pool.canary_ok_since[ALT] == 120.0
    pool._slow_feed(ALT, 200, 3.0, 123.0)
    assert ALT not in pool.slow_marked
    assert ALT not in pool.canary
    assert ALT not in pool.slow_strikes


def test_slow_strike_cooldown_is_capped(harness, monkeypatch):
    policy = {
        "slow_bps": 100, "slow_win_sec": 3, "cooldown_sec": 10,
        "warm_poll_sec": 60}
    pool = PoolHarness(harness.tmp_path, policy=policy).pool
    now = [10.0]
    monkeypatch.setattr(accounts.time, "monotonic", lambda: now[0])
    pool.slow_strikes[ALT] = 9
    assert pool._strike(ALT, now[0]) == 120
    assert pool.cooldown_until[ALT] == 130.0
    assert pool.slow_marked[ALT] is True


def test_sampler_accumulates_deltas_and_skips_idle_entries(harness, monkeypatch):
    class FakeMonitor:
        def __init__(self):
            self.entries = []

    monitor = FakeMonitor()
    pool = harness.pool
    feeds = []
    pool._slow_feed = lambda acct, speed, cover, now: feeds.append(
        (acct, speed, cover))
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == 1:
            monitor.entries[:] = [
                {"acct": ALT, "key": "a", "done": 10, "status": "下载中"},
                {"acct": MAIN, "key": "m", "done": 0, "status": "下载中"},
            ]
        elif len(sleeps) == 2:
            monitor.entries[:] = [
                {"acct": ALT, "key": "a", "done": 14, "status": "下载中"},
                {"acct": ALT, "key": "b", "done": 8, "status": "完成"},
            ]
        elif len(sleeps) == 3:
            monitor.entries[:] = []
        elif len(sleeps) == 4:
            raise asyncio.CancelledError

    monkeypatch.setattr(accounts.asyncio, "sleep", fake_sleep)
    sess = SimpleNamespace(mon=monitor)

    async def exercise():
        task = pool.start_sampler(sess)
        with pytest.raises(asyncio.CancelledError):
            await task

    run(exercise())
    assert feeds == [
        (MAIN, 0.0, 1.0), (ALT, 0.0, 1.0), (ALT, 4.0, 2.0)]


def test_stop_sampler_cancels_and_is_idempotent(harness):
    pool = harness.pool
    cancelled = []
    pool._sampler = SimpleNamespace(cancel=lambda: cancelled.append(True))
    pool.stop_sampler()
    assert cancelled == [True]
    assert pool._sampler is None
    pool.stop_sampler()


def _alt_ready_pool(harness):
    pool = harness.pool
    pool.clients[ALT] = object()
    pool.state[ALT] = "ready"
    return pool


def test_select_prefers_main_without_alt_and_honours_invalid_preference(harness):
    pool = harness.pool
    assert pool.select({"id": "t"}, ("src", 1)) == MAIN
    pool._alt_cfg = True
    harness.make_session()
    assert pool.select({"id": "t", "params": {"acct_pref": "main"}},
                       ("src", 2)) == MAIN
    assert pool.select({"id": "t", "params": {"acct_pref": "bogus"}},
                       ("src", 3)) == MAIN


def test_select_alt_preference_falls_back_with_alt_filter_reason(harness):
    pool = _alt_ready_pool(harness)
    pool.note_deny(ALT, "blocked")
    task = {"id": "t", "channel": "blocked",
            "params": {"acct_pref": "alt1"}}
    assert pool.select(task, ("src", 1)) == MAIN


def test_select_sticky_and_busy_balancing(harness):
    pool = _alt_ready_pool(harness)
    task = {"id": "t", "channel": "ok"}
    assert pool.select(task, ("src", 1), sticky_acct=ALT) == ALT
    pool.busy[MAIN] = 2
    pool.busy[ALT] = 0
    assert pool.select(task, ("src", 2)) == ALT
    pool.busy[ALT] = 2
    assert pool.select(task, ("src", 3)) == MAIN


def test_select_main_flood_reroutes_and_hint_is_debounced(harness):
    pool = _alt_ready_pool(harness)
    events = []
    pool.event_cb = lambda name, payload: events.append((name, payload))
    harness.replace_deps(hint_min_interval=lambda: 30)
    pool.flood_until[MAIN] = accounts.time.monotonic() + 60
    task = {"id": "task-1", "channel": "ok"}
    assert pool.select(task, ("src", 1)) == ALT
    assert pool.select(task, ("src", 2)) == ALT
    assert len(events) == 1
    assert events[0][1]["data"]["reason"] == "flood_wait"
    assert events[0][1]["data"]["from_acct"] == MAIN
    assert events[0][1]["data"]["to_acct"] == ALT
    assert events[0][1]["data"]["has_alt"] is True


def test_select_without_usable_alt_reports_no_alt_hint(harness):
    pool = harness.pool
    events = []
    pool.event_cb = lambda name, payload: events.append((name, payload))
    pool.flood_until[MAIN] = accounts.time.monotonic() + 60
    assert pool.select({"id": "task"}, ("src", 1)) == MAIN
    assert events[0][1]["data"]["to_acct"] is None
    assert events[0][1]["data"]["has_alt"] is False


def test_select_uses_canary_before_busy_balancing(harness):
    pool = _alt_ready_pool(harness)
    pool.slow_marked[MAIN] = True
    pool.cooldown_until[MAIN] = 0.0
    pool.busy[MAIN] = 9
    pool.busy[ALT] = 0
    assert pool.select({"id": "t"}, ("src", 1)) == MAIN
    assert pool.canary[MAIN] is True
    assert pool.select({"id": "t"}, ("src", 2)) == ALT


def test_select_alt_canary_and_alt_ready_with_flood_main(harness):
    pool = _alt_ready_pool(harness)
    pool.slow_marked[ALT] = True
    pool.cooldown_until[ALT] = 0.0
    assert pool.select({"id": "t"}, ("src", 1)) == ALT
    assert pool.canary[ALT] is True
    pool.canary.clear()
    pool.slow_marked.clear()
    pool.flood_until[MAIN] = accounts.time.monotonic() + 60
    assert pool.select({"id": "t"}, ("src", 2)) == ALT


def test_select_denies_alt_on_channel_but_main_is_never_denied(
        harness, monkeypatch, capsys):
    printed = []
    pool = _alt_ready_pool(harness)
    pool.denied_channels[ALT] = {"private"}
    pool.denied_channels[MAIN] = {"private"}
    task = {"id": "t", "channel": "private"}
    assert pool.select(task, ("src", 1)) == MAIN
    pool.note_deny(ALT, "private", item_msg=7)
    assert "private" in pool.denied_channels[ALT]
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert line.startswith("[acct] [小] 无该频道权限")
    assert "#7" in line


def test_select_invalid_alt_phone_is_excluded(harness):
    pool = _alt_ready_pool(harness)
    harness.config = {"accounts": [{"id": ALT, "phone_invalid": True}]}
    assert pool.select({"id": "t"}, ("src", 1)) == MAIN
    assert pool.select({"id": "t", "params": {"acct_pref": "alt1"}},
                       ("src", 2)) == MAIN


def test_snapshot_reports_states_flags_marks_and_dc(harness):
    pool = harness.pool
    main_client = FakeClient()
    pool.adopt_main(main_client)
    rows = pool.snapshot()
    assert [row["id"] for row in rows] == [MAIN]
    assert rows[0]["state"] == "ready"
    assert rows[0]["session_dc"] == 4
    assert rows[0]["flag"] == "ok"
    assert rows[0]["flood_remain"] == 0
    harness.make_session()
    pool.state[ALT] = "ready"
    pool.clients[ALT] = FakeClient()
    pool._alt_phone = "+8613900000000"
    pool.me_cache[ALT] = {"name": "Alt"}
    pool.busy[ALT] = 2
    pool.flood_until[ALT] = accounts.time.monotonic() + 5.0
    pool.warm_state[ALT] = {"mode": "unhealthy"}
    harness.config = {"accounts": [{"id": ALT, "phone_invalid": True}]}
    rows = pool.snapshot()
    alt = rows[1]
    assert alt["state"] == "ready"
    assert alt["phone"] == "+8613900000000"
    assert alt["busy"] == 2
    assert alt["flag"] == "flood"
    assert 1 <= alt["flood_remain"] <= 5
    assert alt["phone_invalid"] is True
    assert alt["health"] == "unhealthy"


def test_snapshot_includes_adding_alt_and_falls_back_to_session_file(harness):
    pool = harness.pool
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    rows = pool.snapshot()
    assert rows[1]["state"] == "adding"
    pool._adding.clear()
    pool.state.pop(ALT, None)
    pool._alt_cfg = True
    harness.make_session()
    rows = pool.snapshot()
    assert rows[1]["state"] == "has_session"
    assert rows[1]["flag"] == "ok"
    os.remove(harness.alt_files[0])
    rows = pool.snapshot()
    assert [row["id"] for row in rows] == [MAIN]
    pool.clients[ALT] = object()
    pool.state[ALT] = "ready"
    pool.denied_channels[ALT] = {"private"}
    harness.make_session()
    rows = pool.snapshot()
    assert rows[1]["flag"] == "denied"


def test_snapshot_main_session_fallback_and_slow_flag(harness):
    pool = harness.pool
    rows = pool.snapshot()
    assert rows[0]["state"] == "logged_out"
    open(str(harness.main_path) + ".session", "wb").close()
    rows = pool.snapshot()
    assert rows[0]["state"] == "has_session"
    pool.slow_marked[MAIN] = True
    assert pool.snapshot()[0]["flag"] == "slow"


def test_busy_accounting_and_alt_helpers(harness):
    pool = harness.pool
    pool.busy_add(ALT)
    pool.busy_add(ALT)
    assert pool.busy_snapshot()[ALT] == 2
    pool.busy_sub(ALT)
    assert pool.busy_snapshot()[ALT] == 1
    pool.busy_sub(ALT)
    pool.busy_sub(ALT)
    assert pool.busy_snapshot()[ALT] == 0
    assert pool.alt_adding() is False
    assert pool.alt_ready_or_adding() is False
    pool._alt_cfg = True
    harness.make_session()
    assert pool.alt_ready_or_adding() is True
    pool._adding[ALT] = {"client": object(), "phone": "x"}
    assert pool.alt_adding() is True
    assert pool.alt_ready_or_adding() is True


def test_emit_ignores_callback_failures_and_acct_hint_shapes_payload(harness):
    pool = harness.pool
    pool.event_cb = lambda name, payload: (_ for _ in ()).throw(
        RuntimeError("listener down"))
    pool.emit("acct_hint", {"bad": True})
    events = []
    pool.event_cb = lambda name, payload: events.append((name, payload))
    pool._seq = 7
    pool.acct_hint({"id": "task"}, "slow", MAIN, None,
                   item_msg=3, has_alt=False)
    assert events == [("acct_hint", {
        "task_id": "task",
        "data": {
            "reason": "slow", "from_acct": MAIN, "to_acct": None,
            "item_msg": 3, "has_alt": False,
            "hint": "当前账号下载较慢（服务器限速），登录小号可自动分流提速",
            "seq": 7,
        },
    })]
    pool.acct_hint(None, "slow", MAIN, None, has_alt=False)
    assert events[-1][1]["task_id"] == ""


def test_note_flood_keeps_later_deadline(harness):
    pool = harness.pool
    pool.note_flood(ALT, 10)
    first = pool.flood_until[ALT]
    pool.note_flood(ALT, 1)
    assert pool.flood_until[ALT] == first
    pool.note_flood(ALT, 20)
    assert pool.flood_until[ALT] > first
