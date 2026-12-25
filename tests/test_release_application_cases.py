"""Offline application workflows with the real session and queue scheduler."""
import asyncio
from datetime import datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

import tvd_application as app
from tvd_scheduler import schedule
from tvd_session import DownloadSession, SessionHooks


class Unavailable(Exception):
    pass


class Denied(Exception):
    pass


def item_key(item):
    return item.get("src", "feed"), item["msg"]


def counts(task):
    items = task["items"]
    return dict(total=len(items), finished=sum(
        i["status"] in {"done", "exists", "skipped"} for i in items))


class Monitor:
    def __init__(self, planned, parallel, title, vt):
        self.parallel = parallel
        self.entries = [{"total": p["size"]} for p in planned]
        self.order = {(p["src"], p["mid"]): {} for p in planned}
        self.fetch_total = len(planned)
        self.fetched = 0
        self.phases = []
        self.phase_cb = None
        self.fill = AsyncMock()
        self.finish = AsyncMock()
        self.remove = AsyncMock()
        self.restart = AsyncMock()
        self.tick_phase = AsyncMock()
        self.display_loop = AsyncMock()

    async def set_phase(self, phase, detail="", index=0, total=0):
        self.phase = phase
        self.phases.append((phase, detail))
        if self.phase_cb:
            self.phase_cb(phase, detail, index, total)

    async def set_fetch(self, done, total, note, fetching):
        self.fetched = done
        self.fetching = fetching

    def snapshot_json(self):
        return {"phase": self.phase}


class Scenario:
    def __init__(self, folder):
        self.task = dict(id="job", folder=str(folder), channel="feed", items=[])
        self.records = []
        self.client = object()
        self.add(1)
        hooks = SessionHooks(
            find_item=lambda task, key: next(
                (i for i in task["items"] if item_key(i) == key), None),
            save_task=Mock(), item_key=item_key, task_counts=counts,
            retry_log=Mock(), breaker_sleep=AsyncMock(),
        )
        self.deps = app.ApplicationDependencies(
            load_config=Mock(return_value={"retries": 2}),
            yield_config=Mock(return_value={"enabled": False}),
            find_item=hooks.find_item, apply_pending_rename=Mock(),
            save_task=hooks.save_task, enable_vt=Mock(return_value=False),
            key_watch=Mock(), human=str,
            close_session=lambda *args: app.close_session(*args, deps=self.deps),
            reconcile_task=Mock(return_value={"changed": 0}),
            record_key=partial(app.record_key, default_source="feed"),
            pull_records=Mock(side_effect=AssertionError("unexpected fetch")),
            describe_exception=lambda exc, scope: dict(message=str(exc), scope=scope),
            retry_log=hooks.retry_log, item_control=Mock(side_effect=lambda key: object()),
            client_view=Mock(side_effect=lambda raw, *args, **kw: raw),
            refresh_record=AsyncMock(), download_one=AsyncMock(return_value="ok"),
            yield_manager=Mock(), task_counts=counts, paint=Mock(),
            monitor=Monitor, session=partial(DownloadSession, hooks=hooks, policy=None),
            schedule_queue=schedule, translate_keys=AsyncMock(), show_summary=Mock(),
            force_statuses=frozenset({"done", "exists"}), terminal_phases={"done", "error", "aborted"},
            red="", default_source="feed", account_unavailable=Unavailable,
            account_denied=Denied, main_account="main", alt_account="alt",
            account_marks={}, active_sessions={}, moving_tasks=set(),
            tombstones={}, tombstone_ttl=30,
        )

    def add(self, mid, src=None):
        item = dict(msg=mid, name=f"{len(self.records)}.mp4", size=10, status="pending")
        if src:
            item["src"] = src
        self.task["items"].append(item)
        self.records.append(dict(item, msg=SimpleNamespace(id=mid, date=datetime(2024, 1, 2))))

    async def run(self, *, pool=None, lazy=None, gui=True, prepare=None, callback=None):
        deps = self.deps
        planned = app.build_planned(self.task, self.records, lazy, deps=deps)
        sess = self.sess = await app.open_download_session(
            self.client, self.task, planned, 1, pool=pool, phase_cb=callback, deps=deps)
        sess.queue_source = self.records
        if prepare:
            prepare(sess)
        result = await asyncio.wait_for(app.run_download_session(
            self.client, self.task, sess, gui=gui, lazy_statuses=lazy, deps=deps), 3)
        assert not deps.active_sessions
        assert deps.tombstones["job"][0]["phase"] == result["status"]
        deps.save_task.assert_called_with(self.task, force=True)
        assert not sess.ctls
        return result


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "shutil", SimpleNamespace(
        disk_usage=lambda folder: SimpleNamespace(free=10**9)))
    return Scenario(tmp_path)


def test_source_identity_reconciliation_and_transfer_outcomes(case):
    case.add(1, "other")
    case.add(2)
    case.add(3)
    deps = case.deps
    deps.reconcile_task.return_value = dict(changed=2, reset=1, promote=1, markers=1, stale_work=2)
    deps.download_one.side_effect = ["ok", "skip-exists", "skipped", ("fail", "offline")]
    deps.yield_config.return_value = {"enabled": True}
    callback = Mock(side_effect=RuntimeError("observer disconnected"))
    result = asyncio.run(case.run(callback=callback))
    assert result == dict(status="done", error="", counters=dict(ok=1, exists=1, skipped=1, fail=1))
    items = case.task["items"]
    assert [i["status"] for i in items] == ["done", "exists", "skipped", "failed"]
    assert items[-1]["error"] == "offline"
    assert deps.apply_pending_rename.call_args_list == [call(case.task, i) for i in items[:2]]
    assert [c.args[1] for c in callback.call_args_list] == [
        "preparing", "disk_check", "reconciling", "downloading", "done"]
    assert callback.call_args.args[-1]["task_finished"] == 3
    deps.load_config.assert_called_once_with()
    assert all(c.kwargs["state"]["cfg"] is deps.load_config.return_value
               for c in deps.download_one.await_args_list)
    assert deps.yield_manager.return_value.method_calls == [call.start(), call.stop()]


@pytest.mark.parametrize("gui, expected", [(True, "error"), (None, "aborted")])
def test_no_space_closes_before_fetch_or_keyboard(case, monkeypatch, gui, expected):
    monkeypatch.setattr(app.shutil, "disk_usage", lambda folder: SimpleNamespace(free=9))
    answer = Mock(return_value="n")
    monkeypatch.setattr("builtins.input", answer)
    result = asyncio.run(case.run(gui=gui, lazy={"pending"}))
    assert result["status"] == expected
    assert ("磁盘空间不足" in result["error"]) == bool(gui)
    assert answer.call_count == int(gui is None)
    case.deps.key_watch.return_value.start.assert_not_called()
    case.deps.reconcile_task.assert_not_called()
    case.deps.pull_records.assert_not_called()
    case.deps.download_one.assert_not_awaited()


@pytest.mark.parametrize("fail", [False, True])
def test_lazy_fetch_preserves_completed_batch_on_reader_failure(case, fail):
    case.add(2)
    case.task["items"][1]["status"] = "done"

    async def read(client, task, statuses, *, progress, mon):
        progress(1, 1, "batch")
        await asyncio.sleep(0)
        yield case.records[0]
        if fail:
            raise ValueError("bad metadata")

    case.deps.pull_records.side_effect = read
    result = asyncio.run(case.run(lazy={"pending"}))
    assert result["status"] == ("error" if fail else "done")
    assert result["counters"]["ok"] == 1
    assert ("bad metadata" in result["error"]) == fail
    mon = case.sess.mon
    assert not mon.fetching
    assert list(mon.order) == [("feed", 1)]
    mon.tick_phase.assert_awaited_once_with(detail="已取 1/1 条", index=1, total=1)
    assert [p for p, _ in mon.phases][2:4] == ["fetching", "downloading"]
    if fail:
        case.deps.retry_log.assert_called_once_with("kind=feeder_fatal exc=ValueError")


@pytest.mark.parametrize("queued,size,keep", [(True, 10, False), (False, 4194305, True)])
def test_resume_paused_item_before_next_download(case, queued, size, keep):
    key = ("feed", 1)
    case.records[0]["size"] = case.task["items"][0]["size"] = size
    case.add(2)

    def prepare(sess):
        if queued:
            sess._apply("pause", [key])

        async def finish(k, label):
            if label == "已暂停":
                sess.request("resume", [k])

        sess.mon.finish.side_effect = finish

    case.deps.download_one.side_effect = ["ok", "ok"] if queued else ["paused", "ok", "ok"]
    result = asyncio.run(case.run(prepare=prepare))
    assert result["counters"]["ok"] == 2
    case.sess.mon.restart.assert_awaited_once_with(key, keep_done=keep)
    assert not case.sess.paused
    assert [i["status"] for i in case.task["items"]] == ["done", "done"]
    assert [c.args[1]["msg"].id for c in case.deps.download_one.await_args_list] == (
        [1, 2] if queued else [1, 1, 2])


@pytest.mark.parametrize("reason", ["unavailable", "denied", "both_denied"])
def test_account_fallback_once_and_balanced_busy_slots(case, reason):
    pool = Mock()
    pool.select.return_value = "alt"
    alt = object()
    pool.aclient = AsyncMock(return_value=alt)
    deps = case.deps
    if reason == "unavailable":
        pool.aclient.side_effect = Unavailable()
    else:
        deps.refresh_record.side_effect = ValueError("stale")
        deps.download_one.side_effect = [Denied(), Denied() if reason == "both_denied" else "ok"]
    result = asyncio.run(case.run(pool=pool))
    pool.start_sampler.assert_called_once_with(case.sess)
    pool.stop_sampler.assert_called_once_with()
    item = case.task["items"][0]
    assert "acct" not in item
    assert case.sess.mon.order[("feed", 1)]["acct"] == "main"
    assert item["status"] == ("failed" if reason == "both_denied" else "done")
    assert result["counters"]["fail"] == int(reason == "both_denied")
    clients = [case.client] if reason == "unavailable" else [alt, case.client]
    assert [c.args[0] for c in deps.download_one.await_args_list] == clients
    assert pool.busy_add.call_args_list == pool.busy_sub.call_args_list == (
        [call("main")] if reason == "unavailable" else [call("alt"), call("main")])
    if reason == "unavailable":
        pool.note_deny.assert_not_called()
        deps.refresh_record.assert_not_awaited()
    else:
        pool.note_deny.assert_called_once_with("alt", "feed", 1)
        assert [c.args[0] for c in deps.refresh_record.await_args_list] == clients


def test_queued_skip_and_removal_do_not_transfer(case):
    case.add(2)
    case.add(3)

    def prepare(sess):
        sess._apply("skip", [("feed", 1)])
        sess._apply("remove", [("feed", 2)])

    case.deps.download_one.return_value = "removed"
    result = asyncio.run(case.run(prepare=prepare))
    assert result["counters"] == dict(ok=0, skipped=1, exists=0, fail=0)
    assert [(i["msg"], i["status"]) for i in case.task["items"]] == [(1, "skipped")]
    case.deps.download_one.assert_awaited_once()
    assert case.deps.download_one.await_args.args[1]["msg"].id == 3


def test_late_success_cannot_replace_manual_skip_or_rename(case):
    item = case.task["items"][0]
    item["status"] = "skipped"
    assert not app.persist_download_item(case.task, ("feed", 1), "done", deps=case.deps)
    assert not app.persist_download_item(case.task, ("feed", 9), "done", deps=case.deps)
    assert item["status"] == "skipped"
    case.deps.save_task.assert_not_called()
    case.deps.apply_pending_rename.assert_not_called()
    case.deps.retry_log.assert_called_once()


def test_remote_delivery_failure_propagates_to_session(case):
    from dataclasses import replace

    case.deps = replace(case.deps, requires_remote_delivery=True)
    case.deps.download_one.return_value = ("fail", "delivery failed", {"retryable": False})
    result = asyncio.run(case.run())
    assert result["status"] == "error"
    assert "SMB" in result["error"]
    assert result["counters"]["fail"] == 1
    assert case.task["items"][0]["error"] == "delivery failed"


def test_smb_success_keeps_registered_rename_without_local_spool_rename(case):
    item = case.task["items"][0]
    item["rename"] = "final-shared-name.mp4"
    case.task["smb_destination"] = {
        "kind": "smb",
        "id": "smb-" + "a" * 64,
        "subdir": "",
    }

    assert app.persist_download_item(
        case.task, ("feed", 1), "done", deps=case.deps
    )
    assert item["status"] == "done"
    assert item["name"] == "0.mp4"
    assert item["rename"] == "final-shared-name.mp4"
    case.deps.apply_pending_rename.assert_not_called()


def test_first_worker_exception_survives_later_errors(case):
    case.add(2)
    case.deps.download_one.side_effect = [ValueError("first"), RuntimeError("second")]
    result = asyncio.run(case.run())
    assert case.deps.download_one.await_count == 2
    assert result["status"] == "error"
    assert result["error"] == "first"
    assert all(i["status"] == "pending" for i in case.task["items"])


def test_abort_cancels_inflight_worker_and_reader(case):
    stopped = set()

    async def read(*args, **kwargs):
        try:
            yield case.records[0]
            await asyncio.Event().wait()
        finally:
            stopped.add("reader")

    async def transfer(*args, state):
        try:
            state["session"].request_abort()
            await asyncio.Event().wait()
        finally:
            stopped.add("worker")

    case.deps.pull_records.side_effect = read
    case.deps.download_one.side_effect = transfer
    result = asyncio.run(case.run(lazy={"pending"}))
    assert result["status"] == "aborted"
    assert stopped == {"reader", "worker"}
    assert not case.sess.mon.fetching
    assert case.task["items"][0]["status"] == "pending"
    assert not any(result["counters"].values())
