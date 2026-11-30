"""Unit tests for newly extracted modules without importing the engine."""
import asyncio
from collections import deque
import struct
import threading
from types import SimpleNamespace

import pytest

import tvd_integrity as integrity
import tvd_retry as retry
import tvd_transfer as transfer
import tvd_download as download
import tvd_session as session
import tvd_scheduler as scheduler
import tvd_accounts as accounts
import tvd_search as search
import tvd_messages as messages
import tvd_storage as storage
import tvd_reconcile as reconcile
import tvd_files as files
import tvd_application as application
import tvd_persistence as persistence
import tvd_download_ui as download_ui
from tvd_download_errors import DeterministicDownloadError
import tvd_media as media
import tvd_resume as resume
import tvd_search_filters as filters
import tvd_io


def test_pure_search_filters():
    includes, excludes = filters.parse_keywords("4K，预告片,-广告")
    assert includes == ["4k", "预告片"]
    assert excludes == ["广告"]
    assert filters.kw_match("4K 预告片", includes, excludes)
    assert not filters.kw_match("4K 广告", includes, excludes)
    assert filters.advanced_match("4K Trailer", ["4k", "trailer"], "all", [])
    assert not filters.advanced_match("4K Trailer", ["4k", "movie"], "all", [])
    assert not filters.advanced_match("abc", ["["], "regex", [], "[")
    assert filters._date_in_range(filters._parse_date("2026-01-02"),
                                  filters._parse_date("2026-01-01"),
                                  filters._parse_date("2026-01-03"))


def test_media_faststart_independent(tmp_path):
    def box(kind, data):
        return struct.pack(">I4s", len(data) + 8, kind) + data

    path = tmp_path / "sample.mp4"
    ftyp = box(b"ftyp", b"isom")
    mdat = box(b"mdat", b"video")
    moov = box(b"moov", b"")
    path.write_bytes(ftyp + mdat + moov)
    assert media.faststart_mp4(str(path))
    assert path.read_bytes() == ftyp + moov + mdat
    assert not media.faststart_mp4(str(path))
    assert path.read_bytes() == ftyp + moov + mdat


def test_resume_generation_and_marker_without_engine(tmp_path):
    work = str(tmp_path / "video.dl")
    identity = resume._resume_identity({"id": "t1", "channel": "example"},
                                       123, None, "video.mp4",
                                       default_source="频道")
    ranges = [(0, 4), (4, 4)]
    first = resume.prepare_resume_state(work, ranges, identity, 8, part_size=4)
    marker = work + ".part0.done"
    payload = resume._resume_marker_payload(first, 0, 0, 4)
    resume._write_resume_json(marker, payload)
    assert resume._read_resume_json(marker) == payload
    same = resume.prepare_resume_state(work, ranges, identity, 8, part_size=4)
    assert same == first

    changed = dict(identity, message_id=456)
    new = resume.prepare_resume_state(work, ranges, changed, 8, part_size=4)
    assert new["generation"] != first["generation"]
    assert new["identity"] == changed
    assert resume._read_resume_json(marker) is None
    assert resume._resume_marker_payload(new, 0, 0, 4) != payload


def test_integrity_independent_no_clobber_and_hash(tmp_path):
    final = tmp_path / "video.mp4"
    source = tmp_path / "staging.part"
    final.write_bytes(b"abcd")
    source.write_bytes(b"wxyz")
    assert not integrity._publish_no_replace(source, final)
    assert final.read_bytes() == b"abcd"
    assert source.read_bytes() == b"wxyz"
    item = {"name": final.name, "size": 4,
            "msg": SimpleNamespace(id=7, document=SimpleNamespace(id=9))}
    def identity_for(item, state, target):
        return integrity.download_identity(item, state, target,
                                           default_source="频道")
    identity = identity_for(item, None, final)
    digest = integrity._sha256_file(final)
    assert integrity.write_download_metadata(
        final, identity, digest, publish=integrity._publish_no_replace,
        metadata_paths=integrity._download_meta_paths,
        read_metadata=integrity._read_download_metadata,
        version=integrity.DOWNLOAD_META_VERSION)
    def matches():
        return asyncio.run(integrity.existing_download_matches(
            final, item, None, identity_for=identity_for,
            hash_file=integrity._sha256_file,
            metadata_paths=integrity._download_meta_paths,
            read_metadata=integrity._read_download_metadata))
    assert matches()
    final.write_bytes(b"wxyz")  # same length, different content
    assert not matches()


def test_retry_policy_independent():
    def valid(value):
        return retry.valid_retries(value, minimum=0, maximum=8)
    assert retry.resolve_retries({"params": {"retries": 0}},
                                 {"retries": 5}, valid=valid, default=3) == 0
    assert retry.resolve_retries({"params": {"retries": True}},
                                 {"retries": 5}, valid=valid, default=3) == 5
    assert retry._exec_cap(0) == 1
    assert retry._exec_cap(1) == 2
    assert retry.shard_stall_delay(99, jitter=0, backoff=(1, 3, 6)) == 6
    def classify(exc):
        return retry.classify_download_error(
            exc, control_types=(), control_names=set(),
            deterministic_names=set())
    assert classify(asyncio.CancelledError()) == "control"
    assert classify(DeterministicDownloadError()) == "deterministic"
    assert classify(TimeoutError()) == "transient"


def test_transfer_engine_independent(tmp_path, monkeypatch):
    policy = transfer.TransferPolicy(4, 2, 1, 3, 0.01, 10, "频道")

    async def no_postprocess(path):
        return False

    main_thread = threading.get_ident()
    io_threads = []

    def track(fn):
        def wrapped(*args, **kwargs):
            io_threads.append(threading.get_ident())
            return fn(*args, **kwargs)
        return wrapped

    monkeypatch.setattr(transfer, "write_all", track(tvd_io.write_all))
    monkeypatch.setattr(
        transfer, "flush_and_fsync", track(tvd_io.flush_and_fsync))

    hooks = transfer.TransferHooks(
        validate_target=integrity._validate_download_target,
        resume_identity=lambda task, mid, src, name: resume._resume_identity(
            task, mid, src, name, default_source=policy.default_source),
        prepare_resume=track(
            lambda work, ranges, identity, size:
                resume.prepare_resume_state(work, ranges, identity, size,
                                            part_size=policy.part_size)),
        remove_resume_file=resume._remove_resume_file,
        marker_payload=resume._resume_marker_payload,
        read_resume_json=resume._read_resume_json,
        write_resume_json=track(resume._write_resume_json),
        control=lambda ctl, state: ctl.tripped(),
        net_sleep=asyncio.sleep, is_connected=lambda client: True,
        net_log=lambda line: None, shard_wait_for=asyncio.wait_for,
        shard_log=lambda line: None, stall_delay=lambda reset: 0,
        shard_sleep=asyncio.sleep, faststart=no_postprocess,
        publish=track(integrity._publish_no_replace),
        new_temp=integrity._new_simple_download_temp)

    data = b"abcdefgh"

    class Client:
        async def iter_download(self, media, *, offset=0, **kwargs):
            yield data[offset:]

        async def download_media(self, msg, *, file, progress_callback):
            with open(file, "wb") as stream:
                stream.write(data)
            progress_callback(len(data), len(data))

    async def run():
        ctl = SimpleNamespace(tripped=lambda: None)
        msg = SimpleNamespace(id=1, media=object())
        for method, name in ((transfer.parallel_download, "parallel.bin"),
                             (transfer.simple_download, "simple.bin")):
            path = tmp_path / name
            item = {"msg": msg, "size": len(data), "name": name}
            await method(Client(), item, str(path), ctl,
                         policy=policy, hooks=hooks)
            assert path.read_bytes() == data
            assert not (tmp_path / (name + ".dl")).exists()
            # An unrelated destination created before publication survives.
            path.write_bytes(b"existing")
            with pytest.raises(DeterministicDownloadError):
                await method(Client(), item, str(path), ctl,
                             policy=policy, hooks=hooks)
            assert path.read_bytes() == b"existing"

    asyncio.run(run())
    assert io_threads
    assert all(thread_id != main_thread for thread_id in io_threads)


def test_async_file_io_runs_in_worker_and_drains_on_cancel():
    import threading
    from tvd_io import run_blocking

    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def blocking():
        started.set()
        if not release.wait(5):
            raise AssertionError("test did not release worker")
        finished.set()
        return "complete"

    async def run():
        task = asyncio.create_task(run_blocking(blocking))
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()

    asyncio.run(run())


def test_async_file_io_returns_completed_commit_after_cancel():
    import threading
    from tvd_io import run_blocking

    started = threading.Event()
    release = threading.Event()

    def commit():
        started.set()
        if not release.wait(5):
            raise AssertionError("test did not release commit worker")
        return True

    async def run():
        task = asyncio.create_task(
            run_blocking(commit, return_on_cancel_if=lambda result: result is True))
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        assert await task is True

    asyncio.run(run())


def test_async_file_io_cleans_resource_created_during_cancel():
    import threading
    from tvd_io import run_blocking

    started = threading.Event()
    release = threading.Event()
    resource = SimpleNamespace(closed=False)

    def create():
        started.set()
        if not release.wait(5):
            raise AssertionError("test did not release resource creation")
        return resource

    def close(value):
        value.closed = True

    async def run():
        task = asyncio.create_task(
            run_blocking(create, cancel_cleanup=close))
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert resource.closed

    asyncio.run(run())


def test_single_item_orchestration_independent(tmp_path):
    class Pause(Exception):
        pass

    class Remove(Exception):
        pass

    class Skip(Exception):
        pass

    target = tmp_path / "video.bin"
    item = {"name": target.name, "size": 4,
            "msg": SimpleNamespace(id=1, document=SimpleNamespace(id=2))}
    calls = []
    waits = []

    async def small(client, item, target, ctl, state):
        calls.append(target)
        if len(calls) == 1:
            raise TimeoutError("transient")
        with open(target, "wb") as stream:
            stream.write(b"abcd")

    async def unexpected(*args, **kwargs):
        raise AssertionError("unexpected path")

    async def sleep(delay):
        waits.append(delay)

    def identity(item, state, target):
        return integrity.download_identity(item, state, target,
                                           default_source="频道")

    async def matches(target, item, state):
        return await integrity.existing_download_matches(
            target, item, state, identity_for=identity,
            hash_file=integrity._sha256_file,
            metadata_paths=integrity._download_meta_paths,
            read_metadata=integrity._read_download_metadata)

    def write_meta(target, identity, digest):
        return integrity.write_download_metadata(
            target, identity, digest, publish=integrity._publish_no_replace,
            metadata_paths=integrity._download_meta_paths,
            read_metadata=integrity._read_download_metadata,
            version=integrity.DOWNLOAD_META_VERSION)

    def describe(exc, **kwargs):
        return retry.describe_exception(exc, unstable_names=set(),
                                        deterministic_names=set(), **kwargs)

    def classify(exc):
        return retry.classify_download_error(
            exc, control_types=(Pause, Remove, Skip), control_names=set(),
            deterministic_names=set())

    policy = download.DownloadPolicy("频道", 3, 32, (3, 6, 12), 12)
    hooks = download.DownloadHooks(
        validate_target=integrity._validate_download_target,
        metadata_paths=integrity._download_meta_paths,
        existing_matches=matches, exec_cap=retry._exec_cap,
        resolve_retries=lambda task, cfg: 2, parallel_download=unexpected,
        simple_download=small, identity=identity,
        hash_file=integrity._sha256_file, write_metadata=write_meta,
        retry_log=lambda line: None, describe_exception=describe,
        refresh_record=unexpected, classify_error=classify,
        retry_sleep=sleep, control=lambda ctl, state: None,
        pause_error=Pause, remove_error=Remove, skip_error=Skip)

    async def run():
        result = await download.download_one(None, item, str(target), None,
                                             policy=policy, hooks=hooks)
        assert result == "ok"
        assert len(calls) == 2
        assert waits == [3]
        assert target.read_bytes() == b"abcd"
        assert await download.download_one(
            None, item, str(target), None, policy=policy,
            hooks=hooks) == "skip-exists"
        assert len(calls) == 2

    asyncio.run(run())


def test_session_abort_wakes_scheduler_independently():
    async def run():
        hooks = session.SessionHooks(
            find_item=lambda *a: None, save_task=lambda *a, **k: None,
            item_key=lambda x: x, task_counts=lambda task: {},
            retry_log=lambda line: None, breaker_sleep=asyncio.sleep)
        policy = lambda: session.BreakerPolicy(120, 3, 3, (20, 45, 90))
        sess = session.DownloadSession({"id": "t"}, None,
                                       asyncio.get_running_loop(),
                                       policy=policy, hooks=hooks)
        sess.wake = asyncio.Event()
        sess.request_abort()
        await asyncio.wait_for(sess.wake.wait(), 1)
        assert sess.abort.is_set()
    asyncio.run(run())


def test_scheduler_priority_and_abort_drain():
    async def run():
        sess = SimpleNamespace(
            abort=asyncio.Event(), tasks={}, breaker_until=0,
            breaker_hold=deque(), resume_q=deque(["priority"]),
            queue=deque(["normal"]), paused={}, wake=asyncio.Event())
        sem = asyncio.Semaphore(1)
        order = []

        async def worker(rec):
            order.append(rec)
            try:
                await asyncio.sleep(0)
            finally:
                sem.release()
                sess.wake.set()

        await asyncio.wait_for(scheduler.schedule(
            sess, sem, worker, feeder_task=None, feeder_done=lambda: True,
            record_key=lambda rec: rec), 2)
        assert order == ["priority", "normal"]

        sess.queue.extend(["running", "waiting"])
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def blocked(rec):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                sem.release()
                stopped.set()
                sess.wake.set()

        task = asyncio.create_task(scheduler.schedule(
            sess, sem, blocked, feeder_task=None, feeder_done=lambda: True,
            record_key=lambda rec: rec))
        await asyncio.wait_for(started.wait(), 1)
        sess.abort.set()
        await asyncio.wait_for(task, 2)
        assert stopped.is_set()
        assert list(sess.queue) == ["waiting"]
        assert all(t.done() for t in sess.tasks.values())
    asyncio.run(run())


def test_account_service_selection_and_client_view_independent(tmp_path):
    from dataclasses import fields

    def unused(*args, **kwargs):
        raise AssertionError("unexpected dependency")

    deps = {f.name: unused for f in fields(accounts.AccountDependencies)}
    deps.update(
        load_policy=lambda: {"slow_bps": 100},
        alt_configured=lambda: False,
        load_config=lambda: {},
        hint_min_interval=lambda: 0,
    )
    pool = accounts.AccountPool(deps=accounts.AccountDependencies(**deps))
    task = {"id": "t", "channel": "example"}
    main, alt = accounts.ACCT_MAIN, accounts.ACCT_ALT
    pool.adopt_main(object())
    assert pool.select(task, ("频道", 1)) == main
    pool.clients[alt] = object()
    pool.state[alt] = "ready"
    pool.note_flood(main, 60)
    assert pool.select(task, ("频道", 2)) == alt
    pool.note_deny(alt, "example")
    assert pool.select(task, ("频道", 3)) == main

    class FakeFlood(Exception):
        seconds = 30

    class ChannelPrivateError(Exception):
        pass

    class Client:
        async def get_messages(self, ent, ids=None):
            if ent == "flood":
                raise FakeFlood()
            raise ChannelPrivateError()

    view = accounts._ClientView(
        Client(), pool, alt, deny_convert=True,
        flood_error=lambda: FakeFlood,
        private_names=lambda: {"ChannelPrivateError"})

    async def run():
        with pytest.raises(FakeFlood):
            await view.get_messages("flood")
        assert pool.flood_until[alt] > 0
        with pytest.raises(accounts.AccountDenied):
            await view.get_messages("private")
        main_view = accounts._ClientView(
            Client(), pool, main, deny_convert=False,
            flood_error=lambda: FakeFlood,
            private_names=lambda: {"ChannelPrivateError"})
        with pytest.raises(ChannelPrivateError):
            await main_view.get_messages("private")

    asyncio.run(run())


def test_search_service_collects_stream_independently():
    from dataclasses import fields

    def unused(*args, **kwargs):
        raise AssertionError("unexpected search dependency")

    record = {"msg": SimpleNamespace(id=1), "src": "频道"}
    meta = {"n_small": 0}

    async def stream(client, entity, params, cancel=None):
        yield {"kind": "progress", "scanned": 1}
        yield {"kind": "items", "items": [record]}
        yield {"kind": "done", "records": [record], "meta": meta}

    deps = {field.name: unused for field in fields(search.SearchHooks)}
    deps["search_videos_stream"] = stream
    policy = search.SearchPolicy(5000, 100000, 100, 60, 10, 120,
                                 40, 0.8, "频道", "评论")
    hooks = search.SearchHooks(**deps)
    assert asyncio.run(search.search_videos(
        None, None, {}, policy=policy, hooks=hooks)) == ([record], meta)
    assert search._clip_ref_text("a  b c", max_chars=3) == "a b…"


def test_message_service_refresh_and_persistence_independent():
    class ChannelInvalidError(Exception):
        pass

    class FakeFlood(Exception):
        pass

    old = SimpleNamespace(id=9, document=SimpleNamespace(size=1))
    new = SimpleNamespace(id=9, document=SimpleNamespace(size=7))
    item = {"msg": old, "doc": old.document, "size": 1, "src": "频道"}
    record = dict(item)
    task = {"channel": "example", "items": [{"msg": 9, "size": 1}]}
    persisted = []

    class Client:
        async def get_entity(self, channel):
            return "new-entity"

        async def get_messages(self, entity, ids=None):
            if entity == "stale-entity":
                raise ChannelInvalidError()
            return new

    client = Client()
    sess = SimpleNamespace(task=task, records={("频道", 9): record},
                           entities={(id(client), "频道"): "stale-entity"})
    hooks = messages.MessageHooks(
        get_discuss_entity=None, find_item=lambda task, key: task["items"][0],
        save_task=lambda task, **kw: persisted.append(task["items"][0]["size"]),
        doc_duration=None, pull_records=None)
    result = asyncio.run(messages.refresh_record(
        client, sess, item, hooks=hooks, src_channel="频道",
        src_comment="评论", flood_error=FakeFlood))
    assert result is new
    assert item["msg"] is new and record["msg"] is new
    assert item["size"] == record["size"] == 7
    assert sess.entities[(id(client), "频道")] == "new-entity"
    assert persisted == [7]


def test_storage_service_preserves_corrupt_json_and_restores_backup(tmp_path):
    root = tmp_path / "tasks"
    logs = []
    task = {"id": "one", "title": "中文任务", "items": []}
    exists = lambda tid: storage.task_id_exists(tid, root=root)
    path_for = lambda task: storage.task_file_path(task, root=root)
    assert storage.create_task(task, root=root, exists=exists, log=logs.append)
    assert not storage.create_task(dict(task, title="冲突"), root=root,
                                   exists=exists, log=logs.append)
    path = path_for(task)
    original = path.read_bytes()
    assert "中文任务" in original.decode("utf-8")
    assert b"\n" in original
    assert storage.write_task(dict(task, title="新版"), True, root=root,
                              path_for=path_for, log=logs.append,
                              rotate=storage._bak_rotate)
    bad = b"{invalid"
    path.write_bytes(bad)

    def read_payload(p, expected_id):
        return storage._read_task_payload(p, expected_id, schema_version=1)

    def recover(p, expected_id, reason, detail):
        return storage._recover_task_from_backups(
            p, expected_id, reason, detail, read_payload=read_payload,
            log=logs.append)

    restored = storage.load_task_path(
        path, "one", read_payload=read_payload, recover=recover,
        log=logs.append)
    assert restored == task
    assert path.read_bytes() == original
    preserved = list(root.glob("one.json.corrupt-*"))
    assert len(preserved) == 1 and preserved[0].read_bytes() == bad


def test_reconcile_service_without_engine(tmp_path):
    media = tmp_path / "one.mp4"
    media.write_bytes(b"1234")
    task = {"id": "one", "folder": str(tmp_path), "items": [
        {"msg": 1, "name": media.name, "status": "pending", "size": 4},
        {"msg": 2, "name": "missing.mp4", "status": "done", "size": 3},
    ]}
    calls = []

    def artifacts(folder, ti, *, finished_ok, task):
        calls.append((ti["msg"], finished_ok))
        return 0, 0, 0, 0

    def run():
        return reconcile.reconcile_task(
            task, part_size=4, done_statuses=("done", "exists"),
            active_statuses=("downloading",),
            promotable_statuses=("pending", "failed", "downloading"),
            reconcile_artifacts=artifacts)

    stats = run()
    assert stats["promote"] == stats["reset"] == 1
    assert [ti["status"] for ti in task["items"]] == ["exists", "pending"]
    assert calls == [(1, True), (2, False)]
    assert run()["changed"] == 0


def test_file_move_service_conflict_and_resume_without_engine(tmp_path):
    import threading

    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "one.mp4").write_bytes(b"1234")
    (dst / "one.mp4").write_bytes(b"X")
    task = {"id": "one", "folder": str(src),
            "items": [{"name": "one.mp4", "size": 4}]}
    saved, moving = [], set()
    lock = threading.Lock()

    def plan(task, path):
        return files.plan_move_files(task, path, norm_dir=files._norm_dir)

    def move():
        return files.change_folder(
            task, str(dst), True, norm_dir=files._norm_dir,
            save_task=lambda task, **kw: saved.append(task["folder"]),
            move_lock=lock, moving_tasks=moving,
            plan_move_files=plan,
            copy_file_chunked=lambda src, dst, cb:
                files.copy_file_chunked(src, dst, cb, chunk_size=2))

    assert not move()["ok"]
    assert task["folder"] == str(src)
    assert (src / "one.mp4").read_bytes() == b"1234"
    assert (dst / "one.mp4").read_bytes() == b"X"
    assert not saved and not moving
    (dst / "one.mp4").unlink()
    assert move()["ok"]
    assert not (src / "one.mp4").exists()
    assert (dst / "one.mp4").read_bytes() == b"1234"
    assert saved == [str(dst)] and not moving


def test_application_registry_lifecycle_without_engine():
    from dataclasses import fields

    def unused(*args, **kwargs):
        raise AssertionError("unexpected application dependency")

    class Monitor:
        def __init__(self, planned, parallel, channel, vt):
            self.phase = None

        async def set_phase(self, phase, detail=""):
            self.phase = phase

    class Session:
        def __init__(self, task, mon, loop):
            self.task = task
            self.task_id = task["id"]
            self.mon = mon

        def state(self):
            return {"task_id": self.task_id, "phase": self.mon.phase}

    active, tombstones, moving, saves = {}, {}, set(), []
    kwargs = {f.name: unused for f in fields(application.ApplicationDependencies)}
    kwargs.update(monitor=Monitor, session=Session, active_sessions=active,
                  tombstones=tombstones, moving_tasks=moving, tombstone_ttl=3,
                  save_task=lambda task, **kw: saves.append((task["id"], kw)),
                  default_source="频道")
    deps = application.ApplicationDependencies(**kwargs)
    task = {"id": "t", "items": [
        {"msg": 1, "name": "one.mp4", "size": 4, "status": "pending"}]}
    plan = application.build_planned(task, None, {"pending"}, deps=deps)
    assert plan[0]["src"] == "频道"

    async def run():
        moving.add("t")
        with pytest.raises(RuntimeError):
            await application.open_download_session(None, task, plan, 1,
                                                    deps=deps)
        moving.clear()
        sess = await application.open_download_session(None, task, plan, 1,
                                                       deps=deps)
        assert active["t"] is sess
        assert application.any_active(deps=deps)
        assert await application.open_download_session(
            None, task, plan, 1, deps=deps) is None
        await application.close_session("t", "done", "", deps=deps)
        assert not application.any_active(deps=deps)
        assert application.active_states(deps=deps) == [
            {"task_id": "t", "phase": "done"}]
        assert saves == [("t", {"force": True})]

    asyncio.run(run())


def test_persistence_writer_instances_and_snapshot_isolation():
    first, second = [], []
    writer = persistence.PersistenceWriter(
        write_one=lambda task, force: first.append(task) or True,
        debounce_secs=lambda: 0.01, max_wait_secs=lambda: 1)
    other = persistence.PersistenceWriter(
        write_one=lambda task, force: second.append(task) or True,
        debounce_secs=lambda: 0.01, max_wait_secs=lambda: 1)
    try:
        task = {"id": "same", "items": [{"size": 1}]}
        assert writer.force(task)
        task["items"][0]["size"] = 2
        assert other.force(task)
        assert first == [{"id": "same", "items": [{"size": 1}]}]
        assert second == [{"id": "same", "items": [{"size": 2}]}]
        assert writer.seq == other.seq == 1
    finally:
        writer.reset()
        other.reset()
    assert not writer.thread.is_alive() and not other.thread.is_alive()


def test_terminal_key_adapter_wakes_abort():
    async def run():
        keys = SimpleNamespace(**{name: asyncio.Event() for name in
                                 ("abort", "skip", "pause", "remove", "resume")})
        sess = SimpleNamespace(abort=asyncio.Event(), wake=asyncio.Event(),
                               ctls={}, paused={})
        keys.abort.set()
        t = asyncio.create_task(download_ui.translate_keys(sess, keys))
        try:
            await asyncio.wait_for(sess.wake.wait(), 1)
            assert sess.abort.is_set() and not keys.abort.is_set()
        finally:
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
    asyncio.run(run())


import tvd_task_application as task_app


def test_task_application_live_and_offline_controls():
    from dataclasses import fields

    def unused(*args, **kwargs):
        raise AssertionError("unexpected task dependency")

    task = {"id": "t", "items": [{"msg": 1, "status": "pending"}]}
    active, calls = {}, []
    kwargs = {field.name: unused for field in fields(task_app.TaskDependencies)}
    kwargs.update(default_source="频道", active_session=active.get,
                  load_one=lambda tid: task if tid == "t" else None,
                  set_item_status=lambda t, k, status:
                      calls.append((k, status)) or True,
                  task_counts=lambda t: {"total": 1, "done": 0})
    deps = task_app.TaskDependencies(**kwargs)
    keys = [{"mid": 1}]
    assert task_app.item_action("t", "skip", keys, deps=deps) == {
        "ok": True, "changed": 1}
    assert calls == [(("频道", 1), "skipped")]
    assert task_app.abort_task("t", deps=deps) == {
        "ok": True, "already_stopped": True}
    active["t"] = SimpleNamespace(
        request=lambda action, keys: calls.append((action, keys)),
        request_abort=lambda: calls.append("abort"))
    assert task_app.item_action("t", "pause", keys, deps=deps) == {"ok": True}
    assert task_app.abort_task("t", deps=deps) == {"ok": True}
    assert calls[-2:] == [("pause", [("频道", 1)]), "abort"]


def test_task_application_edit_fields_syncs_retry_and_preference():
    from dataclasses import fields

    def unused(*args, **kwargs):
        raise AssertionError("unexpected task dependency")

    task = {"id": "t", "params": {}}
    live = SimpleNamespace(task={"id": "t", "params": {}})
    saves = []
    kwargs = {field.name: unused for field in fields(task_app.TaskDependencies)}
    kwargs.update(active_session=lambda tid: live,
                  save_task=lambda t, **kw: saves.append(dict(t["params"])))
    deps = task_app.TaskDependencies(**kwargs)
    assert task_app.edit_task_fields(
        "t", {"acct_pref": "alt1", "retries": 2}, task, deps=deps) is None
    assert task["params"] == live.task["params"] == {
        "acct_pref": "alt1", "retries": 2}
    assert not task_app.edit_task_fields(
        "t", {"retries": True}, task, deps=deps)["ok"]
    assert task_app.edit_task_fields(
        "t", {"acct_pref": "auto", "retries": None}, task, deps=deps) is None
    assert task["params"] == live.task["params"] == {}
    assert saves[-1] == {}


def test_remove_task_media_only_selected_artifacts(tmp_path):
    selected = ["a.mp4", "a.mp4.dl", "a.mp4.dl.meta",
                "a.mp4.dl.part0.done"]
    other = ["b.mp4", "b.mp4.dl", "a.mp4.other"]
    for name in selected + other:
        (tmp_path / name).write_bytes(b"x")
    task = {"folder": str(tmp_path),
            "items": [{"msg": 1, "name": "a.mp4"},
                      {"msg": 2, "name": "b.mp4"}]}
    calls = []
    assert files.remove_task_media(
        task, {1}, item_key=lambda ti: ti["msg"],
        remove_items=lambda t, keys: calls.append(keys) or 1) == 1
    assert calls == [{1}]
    assert all(not (tmp_path / name).exists() for name in selected)
    assert all((tmp_path / name).exists() for name in other)


def test_scan_job_application_deduplicates_and_commits_before_terminal():
    from dataclasses import fields
    from threading import Event
    import tvd_job_application as jobs

    def unused(*args, **kwargs):
        raise AssertionError("unexpected job dependency")

    task = {"id": "t", "channel": "channel", "items": [
        {"msg": 1, "src": "频道", "name": "old.mp4", "size": 3}]}
    record = lambda mid, name: {
        "msg": SimpleNamespace(id=mid), "src": "频道",
        "name": name, "size": 3}
    old, new, duplicate = (record(1, "old.mp4"),
                           record(2, "new.mp4"), record(3, "new.mp4"))
    events = []

    class Registry:
        def update(self, jid, **fields):
            events.append(("job", fields))

    class Client:
        async def get_entity(self, channel):
            assert channel == "channel"
            return channel

    async def stream(client, entity, params, cancel=None):
        yield {"kind": "items", "items": [old, new, duplicate]}
        yield {"kind": "done", "records": [old, new, duplicate], "meta": {}}

    def append(t, records):
        for r in records:
            t["items"].append({"msg": r["msg"].id, "src": r["src"],
                               "name": r["name"], "size": r["size"]})
        events.append(("append", len(records)))
        return len(records)

    kwargs = {f.name: unused for f in fields(jobs.JobDependencies)}
    kwargs.update(jobs=Registry(), client=lambda: Client(),
                  load_task=lambda tid: task, search_videos_stream=stream,
                  default_source="频道", item_key=lambda ti: (ti["src"], ti["msg"]),
                  append_records=append,
                  save_task=lambda t: events.append(("save", t["last_msg_id"])),
                  search_push=lambda jid, data: events.append(("push", data)),
                  first_items=1, first_secs=2, interval=0.5, delta_items=40)
    deps = jobs.JobDependencies(**kwargs)
    asyncio.run(jobs.scan_coro("j", Event(), "t", {}, deps=deps))
    assert [ti["msg"] for ti in task["items"]] == [1, 2]
    assert task["last_msg_id"] == 3
    final = [data for kind, data in events
             if kind == "push" and data.get("final")][0]
    assert final["meta"]["added"] == 1
    assert final["meta"]["skipped_dup"] == 2
    assert events[-1][0] == "job" and events[-1][1]["state"] == "done"
    assert events[-2][0] == "push" and events[-2][1]["final"]


def test_search_job_flood_wait_cancel_without_ui():
    from threading import Event
    import tvd_job_application as jobs

    ev = Event()
    ev.set()
    updates = []
    deps = SimpleNamespace(jobs=SimpleNamespace(
        update=lambda jid, **kw: updates.append((jid, kw))))
    assert jobs.search_flood_wait("j", ev, 60, deps=deps) is False
    assert updates == [("j", {"state": "cancelled"})]


def test_job_resume_validates_flags_before_network():
    import tvd_job_application as jobs

    def unexpected():
        raise AssertionError("invalid flags must not access network")

    deps = SimpleNamespace(client=unexpected)
    assert not jobs.resume_task("t", only_failed=1, deps=deps)["ok"]
    assert not jobs.resume_task("t", only_failed=True,
                                only_skipped=True, deps=deps)["ok"]
    assert jobs.resume_task(
        "t", deps=SimpleNamespace(client=lambda: None)) == {
            "ok": False, "need_login": True}


def test_config_service_legacy_layout_and_relocation(tmp_path):
    import json
    import tvd_config as config

    app = tmp_path / "app"
    app.mkdir()
    data = app / "data"
    tasks = data / "tasks"
    root = data / "downloads"
    path = data / "tg_config.json"
    (app / "tg_config.json").write_text('{"title": "中文"}', encoding="utf-8")
    (app / "tg_session.session").write_bytes(b"fixture")
    calls = []
    load = lambda: config.load_config(config_path=path)
    config.ensure_dirs_and_migrate(
        app_dir=app, data_dir=data, data_dir_name="data", config_path=path,
        default_root=root, task_root=tasks,
        reconcile_session_promotion=lambda: calls.append("session"),
        reconcile_phones=lambda cfg: calls.append(cfg["title"]),
        load_config=load, relocate_imported_tasks=lambda: calls.append("relocate"))
    assert calls == ["session", "中文", "relocate"]
    assert (data / "tg_session.session").read_bytes() == b"fixture"
    assert (app / "tg_session.session").read_bytes() == b"fixture"
    config.save_config({"title": "更新"}, data_dir=data, config_path=path)
    assert load() == {"title": "更新"}
    old = str(tmp_path / "missing" / "channel")
    task = {"id": "one", "folder": old, "items": []}
    manifest = tasks / "one.json"
    manifest.write_text(json.dumps(task), encoding="utf-8")

    def save(value, *, force):
        assert force
        manifest.write_text(json.dumps(value), encoding="utf-8")
        return True

    def relocate():
        return config.relocate_imported_tasks(
            task_root=tasks, load_config=load,
            get_download_root=lambda cfg: root, save_task=save)

    assert relocate() == [("one", old, str(root / "channel"))]
    assert relocate() == []


def test_login_authorization_probe_does_not_send_code():
    import telegram_login

    class Client:
        async def connect(self):
            pass

        async def is_user_authorized(self):
            return False

    assert asyncio.run(telegram_login.probe_authorization(Client())) == "need_phone"
    exc = type("FloodWaitError", (Exception,), {"seconds": 12})()
    result = telegram_login.map_send_code_exc(exc, is_net_exc=telegram_login.is_net_exc)
    assert result["code"] == "flood_wait" and result["retry_after"] == 12


def test_terminal_task_application_prepares_first_batch(tmp_path):
    import tvd_task_application as app

    todo = [{"msg": SimpleNamespace(id=1)}, {"msg": SimpleNamespace(id=2)}]
    saved = []

    def build(channel, title, params, folder, items):
        assert params["parallel"] == 2
        return [{"id": str(it["msg"]), "folder": folder, "items": [it]}
                for it in items]

    tasks, first = app.prepare_terminal_tasks(
        "channel", "title", {}, todo, 2, root=tmp_path,
        safe_name=lambda title, channel: title,
        make_task_item=lambda rec: {"msg": rec["msg"].id},
        build_task_dicts=build,
        create_task=lambda task: saved.append(task["id"]) or True,
        delete_task=lambda task: True)
    assert len(tasks) == 2 and first == todo[:1]
    assert saved == ["1", "2"]
    assert (tmp_path / "title").is_dir()


def test_typed_item_transitions_preserve_wire_format():
    import json
    from tvd_models import ItemStatus, transition_item

    item = {"msg": 1, "name": "中文.mp4", "size": 4, "status": "pending"}
    transition_item(item, ItemStatus.DONE, cause="download")
    assert type(item["status"]) is str
    assert json.loads(json.dumps(item)) == item
    with pytest.raises(ValueError):
        transition_item(item, "paused", cause="download")
    with pytest.raises(ValueError):
        transition_item(item, "failed", cause="manual")
    assert item["status"] == "done"
    transition_item(item, "pending", cause="manual")
    assert item["status"] == "pending"


def test_typed_storage_rejects_unknown_status_without_rewriting(tmp_path):
    import json

    path = tmp_path / "one.json"
    item = {"msg": 1, "name": "中文.mp4", "size": 0, "status": "downloading"}
    task = {"id": "one", "items": [item], "future_metadata": {"x": 1}}
    raw = json.dumps(task, ensure_ascii=False).encode("utf-8")
    path.write_bytes(raw)
    result, reason, detail, _ = storage._read_task_payload(
        path, "one", schema_version=1)
    assert result == task and reason is None
    assert path.read_bytes() == raw
    item["status"] = "invented"
    raw = json.dumps(task, ensure_ascii=False).encode("utf-8")
    path.write_bytes(raw)
    result, reason, detail, _ = storage._read_task_payload(
        path, "one", schema_version=1)
    assert result is None and reason == "invalid_item"
    assert "status" in detail and path.read_bytes() == raw


def test_typed_phase_table_rejects_terminal_and_unknown_edges():
    from tvd_models import SessionPhase, phase_transition_ok

    assert phase_transition_ok(SessionPhase.PREPARING, SessionPhase.DISK_CHECK)
    assert phase_transition_ok("downloading", "flood_wait")
    assert not phase_transition_ok("done", "downloading")
    assert not phase_transition_ok("preparing", "done")
    assert not phase_transition_ok("invalid", "downloading")


def test_typed_transition_policy_checks_source_and_cause():
    from tvd_models import transition_item

    item = {"msg": 1, "name": "one.mp4", "size": 1, "status": "pending"}
    transition_item(item, "done", cause="download")
    assert item["status"] == "done"
    with pytest.raises(ValueError):
        transition_item(item, "exists", cause="download")
    assert item["status"] == "done"

    transition_item(item, "skipped", cause="manual")
    with pytest.raises(ValueError):
        transition_item(item, "done", cause="download")
    assert item["status"] == "skipped"
    with pytest.raises(ValueError):
        transition_item(item, "pending", cause="reconcile")
    transition_item(item, "pending", cause="fetch")
    assert item["status"] == "pending"


def test_task_validator_preserves_legacy_optional_and_unknown_fields():
    from tvd_models import validate_task

    legacy = {
        "id": "20261026_090449",
        "items": [],
        "future_metadata": {"preserve": True},
    }
    assert validate_task(legacy) is None
    assert "id" in validate_task({"id": "../escape", "items": []})
    assert "params" in validate_task({
        "id": "safe", "items": [], "params": [],
    })
    assert "last_msg_id" in validate_task({
        "id": "safe", "items": [], "last_msg_id": True,
    })


def test_storage_write_validation_precedes_path_and_backup_mutation(tmp_path):
    import tvd_storage as storage

    root = tmp_path / "tasks"
    logs = []
    valid = {"id": "one", "items": []}
    exists = lambda tid: storage.task_id_exists(tid, root=root)
    path_for = lambda task: storage.task_file_path(task, root=root)
    assert storage.create_task(valid, root=root, exists=exists, log=logs.append)
    original = (root / "one.json").read_bytes()

    invalid = {
        "id": "one",
        "items": [{"msg": 1, "name": "one.mp4", "size": 1,
                   "status": "unknown"}],
    }
    path_calls = []
    assert not storage.write_task(
        invalid, True, root=root,
        path_for=lambda task: path_calls.append(task) or path_for(task),
        log=logs.append, rotate=storage._bak_rotate,
    )
    assert path_calls == []
    assert (root / "one.json").read_bytes() == original
    assert not (root / "one.json.bak1").exists()
    assert any("validation_error" in line for line in logs)


def test_storage_create_rejects_unsafe_id_and_malformed_header(tmp_path):
    import tvd_storage as storage

    root = tmp_path / "tasks"
    logs = []
    exists = lambda tid: storage.task_id_exists(tid, root=root)
    assert not storage.create_task(
        {"id": "../escape", "items": []},
        root=root, exists=exists, log=logs.append,
    )
    assert not storage.create_task(
        {"id": "safe", "items": [], "params": []},
        root=root, exists=exists, log=logs.append,
    )
    assert not root.exists()



def test_download_persist_ignores_stale_completion_after_manual_skip():
    from types import SimpleNamespace
    from tvd_application import persist_download_item

    item = {
        "msg": 1, "name": "one.mp4", "size": 1, "status": "skipped",
    }
    task = {"id": "one", "items": [item]}
    saved = []
    renamed = []
    logs = []
    deps = SimpleNamespace(
        find_item=lambda _task, _key: item,
        retry_log=logs.append,
        apply_pending_rename=lambda *_args: renamed.append(True),
        save_task=lambda *_args, **_kwargs: saved.append(True),
        force_statuses=frozenset({"done", "exists", "failed", "skipped"}),
    )

    assert not persist_download_item(
        task, ("channel", 1), "done", deps=deps)
    assert item["status"] == "skipped"
    assert saved == [] and renamed == []
    assert logs and "status_transition_rejected" in logs[0]
