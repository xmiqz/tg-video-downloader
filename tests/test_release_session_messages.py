"""Offline release coverage for session controls and Telegram message refresh."""
import asyncio
import collections
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import tvd_messages as messages
from tvd_download_errors import DeterministicDownloadError
from tvd_session import BreakerPolicy, DownloadSession, SessionHooks


CHANNEL = "channel"
COMMENT = "comment"


def _find_item(task, key):
    source, mid = key
    return next(
        (
            item
            for item in task["items"]
            if item.get("src", CHANNEL) == source and item["msg"] == mid
        ),
        None,
    )


def _counts(task):
    finished = sum(
        item["status"] in {"done", "exists", "skipped"}
        for item in task["items"]
    )
    return {"total": len(task["items"]), "finished": finished}


class _Monitor:
    def __init__(self):
        self.restart = AsyncMock()
        self.remove = AsyncMock()
        self.fill = AsyncMock()
        self.set_phase = AsyncMock()
        self.phase_detail = ""

    def snapshot_json(self):
        return {"phase": "downloading", "phase_detail": self.phase_detail}


def _session(*, items=None, monitor=None, save_task=None, loop=None):
    task = {
        "id": "fixture-task",
        "channel": "fixture-channel",
        "items": list(
            items
            or [
                {"msg": 1, "src": CHANNEL, "status": "failed", "size": 8},
                {"msg": 2, "src": CHANNEL, "status": "pending", "size": 8},
            ]
        ),
    }
    mon = monitor or _Monitor()
    saved = []
    hooks = SessionHooks(
        find_item=_find_item,
        save_task=save_task or (lambda task, **kwargs: saved.append(task)),
        item_key=lambda item: (item.get("src", CHANNEL), item["msg"]),
        task_counts=_counts,
        retry_log=lambda *_: None,
        breaker_sleep=AsyncMock(),
    )
    policy = BreakerPolicy(
        window_seconds=120,
        threshold=3,
        max_rounds=2,
        delays=(5, 10),
    )
    session = DownloadSession(
        task,
        mon,
        loop or asyncio.get_running_loop(),
        policy=lambda: policy,
        hooks=hooks,
    )
    session.resume_q = collections.deque()
    session.queue = collections.deque()
    session.wake = asyncio.Event()
    return session, mon, saved


class _Ctl:
    def __init__(self):
        self.skip = asyncio.Event()
        self.pause = asyncio.Event()
        self.cancel = asyncio.Event()


def test_request_actions_route_to_controls_paused_and_queued_items():
    async def run():
        session, _, _ = _session()
        active = _Ctl()
        paused = {"msg": 3, "src": CHANNEL, "size": 8}
        session.ctls[(CHANNEL, 1)] = active
        session.paused[(CHANNEL, 3)] = paused
        resumes = []
        removals = []
        session._begin_resume = resumes.append
        session._begin_remove = removals.append

        session._apply("skip", [(CHANNEL, 1)])
        session._apply("pause", [(CHANNEL, 1)])
        session._apply("remove", [(CHANNEL, 1)])
        assert active.skip.is_set()
        assert active.pause.is_set()
        assert active.cancel.is_set()

        session._apply("resume", [(CHANNEL, 3)])
        assert resumes == [(CHANNEL, 3)]
        assert (CHANNEL, 3) in session.paused

        session._apply("skip", [(CHANNEL, 9)])
        session._apply("pause", [(CHANNEL, 9)])
        assert session._want[(CHANNEL, 9)] == "pause"
        session._apply("remove", [(CHANNEL, 9)])
        assert session._want[(CHANNEL, 9)] == "remove"
        assert removals == [(CHANNEL, 9)]
        session._apply("resume", [(CHANNEL, 2)])
        assert resumes[-1] == (CHANNEL, 2)

    asyncio.run(run())


def test_request_and_abort_ignore_closed_loop_and_signal_open_loop():
    closed = SimpleNamespace(
        is_closed=lambda: True,
        call_soon_threadsafe=lambda *args: pytest.fail("closed loop used"),
    )
    session = DownloadSession.__new__(DownloadSession)
    session.loop = closed
    session.abort = asyncio.Event()
    session.wake = asyncio.Event()
    session.request("pause", [(CHANNEL, 1)])
    session.request_abort()

    calls = []
    open_loop = SimpleNamespace(
        is_closed=lambda: False,
        call_soon_threadsafe=lambda callback, *args: calls.append((callback, args)),
    )
    session.loop = open_loop
    session.request("pause", ((CHANNEL, 2),))
    session.request_abort()
    assert calls[0][0] == session._apply
    assert calls[0][1] == ("pause", [(CHANNEL, 2)])
    assert calls[1][0] == session._do_abort
    session._do_abort()
    assert session.abort.is_set()
    assert session.wake.is_set()


def test_resume_updates_failed_item_and_restores_simple_or_parallel_mode():
    async def run():
        session, mon, saved = _session()
        simple = {"msg": 1, "src": CHANNEL, "size": 8}
        parallel = {"msg": 2, "src": CHANNEL, "size": 5 * 1024 * 1024}
        session.paused[(CHANNEL, 1)] = simple
        session.paused[(CHANNEL, 2)] = parallel
        session._want[(CHANNEL, 1)] = "pause"
        session._want[(CHANNEL, 2)] = "pause"

        session._begin_resume((CHANNEL, 1))
        session._begin_resume((CHANNEL, 2))
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert session.task["items"][0]["status"] == "pending"
        assert session._want == {}
        assert [call.kwargs["keep_done"] for call in mon.restart.await_args_list] == [
            False,
            True,
        ]
        assert list(session.resume_q) == [simple, parallel]
        assert saved and session.wake.is_set()

    asyncio.run(run())


def test_resume_missing_record_is_noop_and_tail_appends_to_main_queue():
    async def run():
        session, mon, _ = _session()
        session._begin_resume((CHANNEL, 404))
        await asyncio.sleep(0)
        mon.restart.assert_not_awaited()

        record = {"msg": 2, "src": CHANNEL, "size": 8, "_mode": "simple"}
        session.records[(CHANNEL, 2)] = record
        session.queue.append({"msg": "already-queued"})
        session._begin_resume((CHANNEL, 2), tail=True)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert list(session.queue) == [{"msg": "already-queued"}, record]
        assert list(session.resume_q) == []

    asyncio.run(run())


def test_remove_prunes_task_item_and_monitor_even_without_manifest_entry():
    async def run():
        session, mon, saved = _session()
        await session._do_remove((CHANNEL, 1))
        assert session.task["items"] == [
            {"msg": 2, "src": CHANNEL, "status": "pending", "size": 8}
        ]
        assert saved == [session.task]
        assert mon.remove.await_args.args == ((CHANNEL, 1),)
        assert session.wake.is_set()

        session.wake.clear()
        await session._do_remove((CHANNEL, 404))
        assert len(session.task["items"]) == 1
        assert len(saved) == 1
        assert mon.remove.await_count == 2
        assert session.wake.is_set()

    asyncio.run(run())


def test_breaker_ignores_non_item_failures_and_records_during_active_wait():
    async def run():
        session, mon, _ = _session()
        assert session.note_item_failure(
            (CHANNEL, 1),
            {"msg": 1},
            {"retryable": False, "scope": "item"},
        ) is False
        assert session.note_item_failure(
            (CHANNEL, 1),
            {"msg": 1},
            {"retryable": True, "scope": "task"},
        ) is False

        session.breaker_until = time.monotonic() + 30
        first = {"msg": 1, "src": CHANNEL, "size": 8}
        duplicate = dict(first)
        assert session.note_item_failure(
            (CHANNEL, 1),
            first,
            {"retryable": True, "scope": "item", "code": "network"},
        ) is True
        assert session.note_item_failure(
            (CHANNEL, 1),
            duplicate,
            {"retryable": True, "scope": "item", "code": "network"},
        ) is True
        await asyncio.sleep(0)
        assert list(session.breaker_hold) == [first, duplicate]
        assert mon.restart.await_count == 2

    asyncio.run(run())


def test_breaker_activation_skips_restart_errors_and_sets_health():
    async def run():
        session, mon, saved = _session()
        session.health = {
            "code": "old",
            "message": "old",
            "retryable": True,
            "retry_in": 30,
            "attempt": 0,
            "max_attempts": 2,
            "action": "auto_retry",
            "scope": "task",
        }
        logs = []
        session._hooks = SessionHooks(
            find_item=_find_item,
            save_task=lambda task, **kwargs: saved.append(task),
            item_key=lambda item: (item.get("src", CHANNEL), item["msg"]),
            task_counts=_counts,
            retry_log=logs.append,
            breaker_sleep=AsyncMock(),
        )

        async def restart(key, keep_done=True):
            if key[1] == 2:
                raise RuntimeError("monitor disconnected")

        mon.restart = restart
        activated = asyncio.Event()

        async def set_phase(*args, **kwargs):
            activated.set()

        mon.set_phase = set_phase
        records = [
            {"msg": 1, "src": CHANNEL, "size": 8},
            {"msg": 2, "src": CHANNEL, "size": 8},
            {"msg": 3, "src": CHANNEL, "size": 8},
        ]
        session.task["items"][0]["status"] = "failed"
        for record in records[:2]:
            session.recent_failures.append(
                (
                    time.monotonic(),
                    "network",
                    (CHANNEL, record["msg"]),
                    record,
                    {"retryable": True, "scope": "item"},
                )
            )
        assert session.note_item_failure(
            (CHANNEL, 3),
            records[2],
            {"retryable": True, "scope": "item", "code": "network"},
        ) is True
        await asyncio.wait_for(activated.wait(), 1)
        assert logs == ["kind=breaker_restart_skip key=2"]
        assert session.health["code"] == "network"
        assert session.health["action"] == "auto_retry"
        assert saved
        assert session.wake.is_set()

    asyncio.run(run())


def test_breaker_exhaustion_and_success_reset_are_phase_sensitive():
    async def run():
        session, _, _ = _session()
        session.breaker_round = 2
        for mid in (1, 2):
            session.recent_failures.append(
                (
                    time.monotonic(),
                    "network",
                    (CHANNEL, mid),
                    {"msg": mid, "src": CHANNEL, "size": 8},
                    {"retryable": True, "scope": "item"},
                )
            )
        assert session.note_item_failure(
            (CHANNEL, 1),
            {"msg": 1, "src": CHANNEL, "size": 8},
            {"retryable": True, "scope": "item"},
        ) is False
        assert session.health["action"] == "manual_retry"
        assert session.health["code"] == "breaker_exhausted"
        assert session.state()["health"]["retry_in"] == 0

        session.health = {"action": "auto_retry"}
        session.breaker_round = 1
        session.breaker_until = time.monotonic() + 30
        session.note_item_success()
        assert session.health is not None
        assert session.breaker_round == 1

        session.breaker_until = time.monotonic() - 1
        session.note_item_success()
        assert session.health is None
        assert session.breaker_round == 0
        assert not session.recent_failures

    asyncio.run(run())


@pytest.mark.parametrize(
    ("key", "record", "expected"),
    [
        ({"src": COMMENT, "msg": SimpleNamespace(id=7)}, None, (COMMENT, 7)),
        ((CHANNEL, 8), "not-a-record", (CHANNEL, 8)),
        ((CHANNEL, 9), {"src": COMMENT, "msg": SimpleNamespace(id=10)}, (COMMENT, 10)),
        ((CHANNEL, 11), "not-a-record", (CHANNEL, 11)),
    ],
)
def test_hold_key_normalizes_dict_and_record_shapes(key, record, expected):
    assert DownloadSession._hold_key(key, record) == expected


def test_await_breaker_aborts_before_wait_and_during_wait():
    async def run():
        session, mon, _ = _session()
        session.breaker_until = time.monotonic() + 30
        session.abort.set()
        assert await session.await_breaker() is False

        session.abort.clear()
        sleep_started = asyncio.Event()
        sleeper = AsyncMock()

        async def wait_for_abort(delay):
            sleep_started.set()
            await session.abort.wait()

        session._hooks = SessionHooks(
            find_item=_find_item,
            save_task=lambda *args, **kwargs: None,
            item_key=lambda item: (item.get("src", CHANNEL), item["msg"]),
            task_counts=_counts,
            retry_log=lambda *_: None,
            breaker_sleep=wait_for_abort,
        )
        waiter = asyncio.create_task(session.await_breaker())
        await sleep_started.wait()
        session.abort.set()
        assert await asyncio.wait_for(waiter, 1) is False
        sleeper.assert_not_awaited()
        mon.set_phase.assert_not_awaited()

    asyncio.run(run())


def test_await_breaker_restores_held_records_in_original_order():
    async def run():
        session, mon, saved = _session()
        first = {"msg": 1, "src": CHANNEL, "size": 8}
        second = {"msg": 2, "src": CHANNEL, "size": 8}
        session.breaker_until = time.monotonic() + 1
        session.breaker_hold.extend([first, second])
        session.health = {"action": "auto_retry"}

        async def finish_wait(delay):
            session.breaker_until = 0.0

        session._hooks = SessionHooks(
            find_item=_find_item,
            save_task=lambda task, **kwargs: saved.append(task),
            item_key=lambda item: (item.get("src", CHANNEL), item["msg"]),
            task_counts=_counts,
            retry_log=lambda *_: None,
            breaker_sleep=finish_wait,
        )
        assert await session.await_breaker() is True
        assert list(session.resume_q) == [first, second]
        assert session.health is None
        assert saved == [session.task]
        mon.set_phase.assert_awaited_once_with("downloading", "连接恢复，继续下载")
        assert session.wake.is_set()

    asyncio.run(run())


def test_await_breaker_uses_recent_failure_fallback_without_hold():
    async def run():
        session, mon, _ = _session()
        tuple_record = {"msg": 1, "src": CHANNEL, "size": 8}
        tuple_key = (CHANNEL, 2)
        session.breaker_until = time.monotonic() + 1
        session.recent_failures.extend(
            [
                (
                    time.monotonic(),
                    "network",
                    (CHANNEL, 1),
                    tuple_record,
                    {"retryable": True, "scope": "item"},
                ),
                (
                    time.monotonic(),
                    "network",
                    tuple_key,
                    "not-a-record",
                    {"retryable": True, "scope": "item"},
                ),
            ]
        )

        async def finish_wait(delay):
            session.breaker_until = 0.0

        session._hooks = SessionHooks(
            find_item=_find_item,
            save_task=lambda *args, **kwargs: None,
            item_key=lambda item: (item.get("src", CHANNEL), item["msg"]),
            task_counts=_counts,
            retry_log=lambda *_: None,
            breaker_sleep=finish_wait,
        )
        assert await session.await_breaker() is True
        assert list(session.resume_q) == [tuple_record, tuple_key]
        mon.set_phase.assert_awaited_once()

    asyncio.run(run())


class _Message:
    def __init__(self, mid, *, size=16, text="", duration=0):
        self.id = mid
        self.document = SimpleNamespace(size=size) if size is not None else None
        self.message = text
        self.duration = duration


def _message_hooks(*, find_item=None, save_task=None, discuss=None, duration=None):
    return messages.MessageHooks(
        get_discuss_entity=discuss,
        find_item=find_item,
        save_task=save_task or (lambda *args, **kwargs: None),
        doc_duration=duration,
        pull_records=None,
    )


@pytest.mark.parametrize(
    ("channel", "expected"),
    [
        ("https://t.me/example/77?single", "example"),
        ("@example/77", "example"),
        ("https://t.me/c/123/77", "https://t.me/c/123/77"),
    ],
)
def test_saved_channel_peer_normalizes_only_public_message_links(channel, expected):
    assert messages._saved_channel_peer(channel) == expected


def test_refresh_record_rejects_unknown_source_before_network():
    async def run():
        client = SimpleNamespace(
            get_entity=AsyncMock(),
            get_messages=AsyncMock(),
        )
        item = {"msg": _Message(1), "src": "foreign", "size": 1}
        with pytest.raises(DeterministicDownloadError, match="未知消息来源"):
            await messages.refresh_record(
                client,
                SimpleNamespace(task={"channel": "fixture"}, entities={}, records={}),
                item,
                hooks=_message_hooks(),
                src_channel=CHANNEL,
                src_comment=COMMENT,
                flood_error=TimeoutError,
            )
        client.get_entity.assert_not_awaited()
        client.get_messages.assert_not_awaited()

    asyncio.run(run())


def test_refresh_record_comment_resolution_handles_missing_group():
    async def run():
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(),
        )
        item = {"msg": _Message(3), "src": COMMENT, "size": 1}
        with pytest.raises(DeterministicDownloadError, match="评论组不可用"):
            await messages.refresh_record(
                client,
                SimpleNamespace(task={"channel": "fixture"}, entities={}, records={}),
                item,
                hooks=_message_hooks(discuss=AsyncMock(return_value=None)),
                src_channel=CHANNEL,
                src_comment=COMMENT,
                flood_error=TimeoutError,
            )
        client.get_messages.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("returned", [None, [], [_Message(4, size=None)]])
def test_refresh_record_rejects_missing_or_deleted_message(returned):
    async def run():
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(return_value=returned),
        )
        item = {"msg": _Message(4), "src": CHANNEL, "size": 1}
        with pytest.raises(DeterministicDownloadError, match="消息已删除或无文档"):
            await messages.refresh_record(
                client,
                SimpleNamespace(task={"channel": "fixture"}, entities={}, records={}),
                item,
                hooks=_message_hooks(),
                src_channel=CHANNEL,
                src_comment=COMMENT,
                flood_error=TimeoutError,
            )

    asyncio.run(run())


def test_refresh_record_propagates_unrelated_network_error():
    async def run():
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(side_effect=OSError("offline")),
        )
        with pytest.raises(OSError, match="offline"):
            await messages.refresh_record(
                client,
                SimpleNamespace(task={"channel": "fixture"}, entities={}, records={}),
                {"msg": _Message(5), "src": CHANNEL, "size": 1},
                hooks=_message_hooks(),
                src_channel=CHANNEL,
                src_comment=COMMENT,
                flood_error=TimeoutError,
            )

    asyncio.run(run())


def test_refresh_record_comment_and_entity_cache_retry_updates_references():
    async def run():
        class ChannelInvalidError(Exception):
            pass

        raw_client = object()
        client = SimpleNamespace(
            _client=raw_client,
            get_entity=AsyncMock(side_effect=["channel-entity", "channel-entity-2"]),
            get_messages=AsyncMock(
                side_effect=[ChannelInvalidError("stale"), [_Message(6, size=32)]]
            ),
        )
        discuss = AsyncMock(return_value="discuss-entity")
        old = _Message(6, size=8)
        item = {"msg": old, "doc": old.document, "size": 8, "src": COMMENT}
        record = dict(item)
        task_item = {"msg": 6, "src": COMMENT, "size": 8, "status": "pending"}
        task = {"channel": "fixture", "items": [task_item]}
        mon = SimpleNamespace(fill=AsyncMock())
        sess = SimpleNamespace(
            task=task,
            records={(COMMENT, 6): record},
            entities={(id(raw_client), COMMENT): "stale-entity"},
            mon=mon,
        )
        saves = []
        result = await messages.refresh_record(
            client,
            sess,
            item,
            hooks=_message_hooks(
                find_item=lambda task, key: task_item,
                save_task=lambda task: saves.append(task),
                discuss=discuss,
            ),
            src_channel=CHANNEL,
            src_comment=COMMENT,
            flood_error=TimeoutError,
        )
        assert result.id == 6
        assert item["size"] == record["size"] == task_item["size"] == 32
        assert item["msg"] is result
        assert record["msg"] is result
        assert sess.entities[(id(raw_client), COMMENT)] == "discuss-entity"
        assert discuss.await_args.args[1] == "channel-entity"
        mon.fill.assert_awaited_once_with(item)
        assert saves == [task]

    asyncio.run(run())


def test_refresh_record_same_record_and_unchanged_size_do_not_duplicate_saves():
    async def run():
        new = _Message(7, size=16)
        item = {"msg": _Message(7, size=4), "size": 4, "src": CHANNEL}
        task_item = {"msg": 7, "src": CHANNEL, "size": 16, "status": "pending"}
        task = {"channel": "fixture", "items": [task_item]}
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(return_value=[new]),
        )
        saves = []
        sess = SimpleNamespace(
            task=task,
            records={(CHANNEL, 7): item},
            entities={(id(client), CHANNEL): "channel-entity"},
            mon=None,
        )
        await messages.refresh_record(
            client,
            sess,
            item,
            hooks=_message_hooks(
                find_item=lambda task, key: task_item,
                save_task=lambda task: saves.append(task),
            ),
            src_channel=CHANNEL,
            src_comment=COMMENT,
            flood_error=TimeoutError,
        )
        assert item["msg"] is new
        assert item["size"] == 16
        assert saves == []

    asyncio.run(run())


def test_enrich_task_items_batches_channel_and_comment_and_persists_changes():
    async def run():
        channel_messages = {
            1: _Message(1, text="first", duration=12),
            2: _Message(2),
        }
        comment_messages = {
            3: _Message(3, size=32, text="comment", duration=34),
        }

        class Client:
            def __init__(self):
                self.calls = []

            async def get_entity(self, peer):
                assert peer == "fixture"
                return "channel-entity"

            async def get_messages(self, entity, ids):
                self.calls.append((entity, ids))
                source = channel_messages if entity == "channel-entity" else comment_messages
                return [source.get(mid) for mid in ids]

        task = {
            "channel": "@fixture/1",
            "items": [
                {"msg": 1, "src": "", "text": ""},
                {"msg": 2, "src": CHANNEL, "text": "already"},
                {"msg": 3, "src": COMMENT},
                {"msg": 4, "src": "foreign", "text": ""},
            ],
        }
        client = Client()
        saves = []
        hooks = _message_hooks(
            save_task=lambda task, **kwargs: saves.append((task, kwargs)),
            discuss=AsyncMock(return_value="discuss-entity"),
            duration=lambda doc: 12 if doc.size == 16 else 34,
        )
        await messages.enrich_task_items(
            client,
            task,
            hooks=hooks,
            src_channel=CHANNEL,
            src_comment=COMMENT,
            flood_error=TimeoutError,
        )
        assert client.calls == [
            ("channel-entity", [1, 2]),
            ("discuss-entity", [3]),
        ]
        assert task["items"][0]["text"] == "first"
        assert task["items"][0]["duration"] == 12
        assert task["items"][1]["text"] == "already"
        assert task["items"][1]["duration"] == 12
        assert task["items"][2]["text"] == "comment"
        assert task["items"][2]["duration"] == 34
        assert saves == [(task, {"force": True})]

    asyncio.run(run())


def test_enrich_task_items_skips_unavailable_comment_group_and_no_change_save():
    async def run():
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(
                return_value=[None, _Message(1, size=None, text="", duration=0)]
            ),
        )
        task = {
            "channel": "fixture",
            "items": [
                {"msg": 1, "src": CHANNEL, "text": "present"},
                {"msg": 2, "src": COMMENT},
            ],
        }
        saves = []
        await messages.enrich_task_items(
            client,
            task,
            hooks=_message_hooks(
                save_task=lambda *args, **kwargs: saves.append(True),
                discuss=AsyncMock(return_value=None),
                duration=lambda doc: pytest.fail("no document"),
            ),
            src_channel=CHANNEL,
            src_comment=COMMENT,
            flood_error=TimeoutError,
        )
        assert saves == []
        assert task["items"] == [
            {"msg": 1, "src": CHANNEL, "text": "present"},
            {"msg": 2, "src": COMMENT},
        ]

    asyncio.run(run())


def test_pull_records_rejects_unknown_sources_and_reports_progress():
    async def run():
        class Client:
            async def get_entity(self, peer):
                return "channel-entity"

            async def get_messages(self, entity, ids):
                return [
                    _Message(mid, size=mid * 2)
                    for mid in ids
                    if mid != 2
                ]

        task = {
            "channel": "fixture",
            "items": [
                {"msg": 1, "src": "", "name": "one", "size": 1, "status": "pending"},
                {"msg": 2, "src": CHANNEL, "name": "two", "size": 1, "status": "pending"},
                {"msg": 3, "src": "foreign", "name": "three", "size": 1, "status": "pending"},
                {"msg": 4, "src": "foreign", "name": "four", "size": 1, "status": "done"},
            ],
        }
        notes, saves = [], []
        hooks = _message_hooks(save_task=lambda *args, **kwargs: saves.append(True))
        rows = [
            row
            async for row in messages.pull_records(
                Client(),
                task,
                ("pending",),
                progress=lambda *args: notes.append(args),
                hooks=hooks,
                src_channel=CHANNEL,
                src_comment=COMMENT,
                flood_error=TimeoutError,
            )
        ]
        assert [row["msg"].id for row in rows] == [1]
        assert rows[0]["size"] == 2
        assert task["items"][0]["src"] == CHANNEL
        assert task["items"][1]["status"] == "failed"
        assert task["items"][2]["status"] == "failed"
        assert task["items"][3]["status"] == "done"
        assert "未知消息来源" in task["items"][2]["error"]
        assert notes[0] == (1, 3, "已拒绝未知消息来源条目")
        assert notes[-1] == (3, 3)
        assert saves

    asyncio.run(run())


def test_pull_records_retries_network_failures_and_uses_monitor_for_flood():
    async def run():
        class Limited(Exception):
            seconds = 4

        row = _Message(1, size=8)
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(side_effect=[TimeoutError("offline"), Limited(), [row]]),
        )
        mon = SimpleNamespace(enter_flood=AsyncMock())
        notes, sleeps = [], []
        original_sleep = messages.asyncio.sleep

        async def fake_sleep(delay):
            sleeps.append(delay)

        messages.asyncio.sleep = fake_sleep
        try:
            task = {
                "channel": "fixture",
                "items": [
                    {"msg": 1, "src": CHANNEL, "name": "one", "size": 1, "status": "pending"}
                ],
            }
            rows = [
                item
                async for item in messages.pull_records(
                    client,
                    task,
                    ("pending",),
                    progress=lambda *args: notes.append(args),
                    mon=mon,
                    hooks=_message_hooks(),
                    src_channel=CHANNEL,
                    src_comment=COMMENT,
                    flood_error=Limited,
                )
            ]
        finally:
            messages.asyncio.sleep = original_sleep
        assert [item["msg"].id for item in rows] == [1]
        assert sleeps == [2]
        mon.enter_flood.assert_awaited_once_with(4, "fetching")
        assert any("服务器限流" in note[2] for note in notes)

    asyncio.run(run())


def test_pull_records_comment_batch_handles_retry_and_deleted_message():
    async def run():
        class Limited(Exception):
            seconds = 3

        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(
                side_effect=[
                    Limited(),
                    [_Message(2, size=9), _Message(3, size=7)],
                ]
            ),
        )
        mon = SimpleNamespace(enter_flood=AsyncMock())
        notes, saves = [], []
        task = {
            "channel": "fixture",
            "items": [
                {"msg": 2, "src": COMMENT, "name": "two", "size": 1, "status": "failed"},
                {"msg": 3, "src": COMMENT, "name": "three", "size": 1, "status": "skipped"},
                {"msg": 4, "src": COMMENT, "name": "four", "size": 1, "status": "pending"},
            ],
        }
        rows = [
            row
            async for row in messages.pull_records(
                client,
                task,
                ("failed", "skipped", "pending"),
                progress=lambda *args: notes.append(args),
                mon=mon,
                hooks=_message_hooks(
                    save_task=lambda *args, **kwargs: saves.append(True),
                    discuss=AsyncMock(return_value="discuss-entity"),
                ),
                src_channel=CHANNEL,
                src_comment=COMMENT,
                flood_error=Limited,
            )
        ]
        assert [row["msg"].id for row in rows] == [2, 3]
        assert [item["status"] for item in task["items"]] == [
            "pending",
            "pending",
            "failed",
        ]
        assert "error" not in task["items"][0]
        assert "error" not in task["items"][1]
        assert task["items"][2]["error"] == "消息已删除或无权访问"
        assert mon.enter_flood.await_args.args == (3, "fetching")
        assert saves
        assert notes[0][:2] == (0, 3)
        assert notes[-1][:2] == (3, 3)

    asyncio.run(run())


def test_pull_records_bounded_flood_and_network_retry_limits(monkeypatch):
    async def run():
        class Limited(Exception):
            seconds = 1

        waits = []

        async def no_wait(delay):
            waits.append(delay)

        monkeypatch.setattr(messages.asyncio, "sleep", no_wait)
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(side_effect=Limited()),
        )
        task = {
            "channel": "fixture",
            "items": [
                {"msg": 1, "src": CHANNEL, "name": "one", "size": 1, "status": "pending"}
            ],
        }
        with pytest.raises(Limited):
            [
                row
                async for row in messages.pull_records(
                    client,
                    task,
                    ("pending",),
                    hooks=_message_hooks(),
                    src_channel=CHANNEL,
                    src_comment=COMMENT,
                    flood_error=Limited,
                )
            ]
        assert client.get_messages.await_count == 5
        assert waits == [2, 2, 2, 2]

        waits.clear()
        client = SimpleNamespace(
            get_entity=AsyncMock(return_value="channel-entity"),
            get_messages=AsyncMock(side_effect=TimeoutError("offline")),
        )
        with pytest.raises(TimeoutError, match="offline"):
            [
                row
                async for row in messages.pull_records(
                    client,
                    task,
                    ("pending",),
                    hooks=_message_hooks(),
                    src_channel=CHANNEL,
                    src_comment=COMMENT,
                    flood_error=Limited,
                )
            ]
        assert client.get_messages.await_count == 4
        assert waits == [2, 4, 6]

    asyncio.run(run())


def test_fetch_records_delegates_to_hook_generator():
    async def run():
        record = {"msg": _Message(1)}

        async def pull(client, task, statuses):
            assert client == "client"
            assert statuses == ("pending",)
            yield record

        hooks = messages.MessageHooks(
            get_discuss_entity=None,
            find_item=None,
            save_task=None,
            doc_duration=None,
            pull_records=pull,
        )
        result = await messages.fetch_records(
            "client",
            {"items": []},
            ("pending",),
            hooks=hooks,
            src_channel=CHANNEL,
            src_comment=COMMENT,
            flood_error=TimeoutError,
        )
        assert result == [record]

    asyncio.run(run())
