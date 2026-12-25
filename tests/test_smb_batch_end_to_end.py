"""Synthetic end-to-end coverage for one persisted ordinary-SMB batch."""
import asyncio
import copy
from concurrent.futures import Future
from contextlib import contextmanager
import datetime
import hashlib
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

import gui
import tg_video_dl as core
import tvd_smb_direct_delivery as direct_delivery
from tvd_smb_delivery import DeliveryStatus, deliver_staged_file
from tvd_smb_profiles import Profile, ProfileStore
from tvd_smb_task_delivery import (
    resolve_delivery,
    validate_destination,
)


CHANNEL = core.SRC_CHANNEL


class SyntheticVault:
    def __init__(self):
        self.records = {}

    def load(self, key):
        return self.records.get(key)

    def store(self, key, *payload):
        self.records[key] = tuple(payload)

    def delete(self, key):
        self.records.pop(key, None)


class FakeJobs:
    def __init__(self):
        self.created = []
        self.updates = []

    def create(self, kind):
        job_id = f"{kind}-{len(self.created) + 1}"
        self.created.append((job_id, kind))
        return job_id, threading.Event()

    def update(self, job_id, **fields):
        self.updates.append((job_id, fields))


class CompletionJobs(FakeJobs):
    def __init__(self):
        super().__init__()
        self.finished = threading.Event()
        self.states = {}

    def create(self, kind):
        job_id, event = super().create(kind)
        self.states[job_id] = {}
        return job_id, event

    def update(self, job_id, **fields):
        super().update(job_id, **fields)
        state = self.states.setdefault(job_id, {})
        state.update(fields)
        if state.get("state") in {"done", "error", "cancelled"}:
            self.finished.set()


class FakeThread:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    def start(self):
        return None


class FakeSession:
    def __init__(self, task_id):
        self.task_id = task_id
        self.abort = threading.Event()


class TelegramFixture:
    def __init__(self, payload):
        self.payload = payload

    async def iter_download(self, media, **kwargs):
        midpoint = max(1, len(self.payload) // 2)
        for chunk in (self.payload[:midpoint], self.payload[midpoint:]):
            if chunk:
                yield chunk


class DiskDirectory:
    def __init__(self, root, *, disconnect=False, cancel_event=None):
        self.root = Path(root)
        self.disconnect = disconnect
        self.cancel_event = cancel_event

    @contextmanager
    def create_exclusive(self, name):
        if self.disconnect:
            raise OSError("synthetic disconnect")
        path = self.root / name
        try:
            handle = path.open("xb")
        except FileExistsError:
            raise
        except OSError:
            raise
        if self.cancel_event is not None:
            self.cancel_event.set()
        try:
            yield handle
        finally:
            handle.close()

    @contextmanager
    def open_read(self, name):
        with (self.root / name).open("rb") as handle:
            yield handle

    def publish_exclusive(self, pending, final):
        source = self.root / pending
        target = self.root / final
        if os.name == "nt":
            os.rename(source, target)
            return
        os.link(source, target)
        source.unlink()

    def remove(self, name):
        (self.root / name).unlink(missing_ok=True)


def _record(mid=101, name="fixture-one.mp4", payload=b"synthetic video bytes"):
    document = SimpleNamespace(
        id=7101,
        size=len(payload),
        attributes=[],
    )
    message = SimpleNamespace(
        id=mid,
        date=datetime.datetime(2026, 12, 13, tzinfo=datetime.timezone.utc),
        message="synthetic fixture",
        document=document,
        media=SimpleNamespace(document=document),
    )
    return {
        "msg": message,
        "doc": message.document,
        "size": len(payload),
        "name": name,
        "text": message.message,
        "src": CHANNEL,
    }


def _verified_store():
    store = ProfileStore(SyntheticVault())
    draft = store.save(
        Profile.direct(
            r"\\fixture-nas.example.test\media",
            "Fixture SMB",
        )
    )
    verified = store.save(
        draft,
        "verified",
        ("fixture-account", "fixture-password"),
        expected=draft,
    )
    return store, verified


def _api(store, captured, monkeypatch):
    api = gui.Api.__new__(gui.Api)
    api.client = object()
    api.cfg = {}
    api.runtime_mode = "desktop"
    api.allowed_roots = ()
    api.push_event = None
    api.data_dir = core.DATA_DIR
    api._preview_lock = threading.Lock()
    api._preview = {(CHANNEL, 101): _record()}
    api._search_previews = {}
    api._search_event_state = {}
    api._search_tasks = {}
    api._scan_tasks = {}
    api._scan_group_tokens = {}
    api._scan_group_locks = {}
    api._scan_group_lock = threading.Lock()
    api._dl_jobs = {}
    api._dl_tasks = {}
    api._dl_lock = threading.Lock()
    api._move_tasks = {}
    api._move_lock = threading.Lock()
    api._pool = SimpleNamespace()
    api._acct_sink = lambda *args: None
    api._desktop_smb_profiles = store
    api.jobs = FakeJobs()
    api.engine = SimpleNamespace(loop=object())
    api._make_dl_phase_cb = lambda task_id: lambda *args: None
    api._start_dl_cancel_watcher = lambda *args: None

    def resolve_runtime_folder(raw, create=True):
        folder = Path(raw).resolve()
        if create:
            folder.mkdir(parents=True, exist_ok=True)
        return folder, ""

    api._resolve_runtime_folder = resolve_runtime_folder

    async def open_session(client, task, planned, parallel, **kwargs):
        captured.append(copy.deepcopy(task))
        return FakeSession(task["id"])

    monkeypatch.setattr(core, "open_download_session", open_session)
    monkeypatch.setattr(gui.threading, "Thread", FakeThread)

    def run_coroutine(coro, loop):
        future = Future()
        future.set_result(asyncio.run(coro))
        return future

    monkeypatch.setattr(
        gui.asyncio, "run_coroutine_threadsafe", run_coroutine
    )
    return api


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    core.configure_data_dir(data_dir)
    task_root = core.TASK_ROOT
    local_root = core.DEFAULT_DOWNLOAD_ROOT
    local_root.mkdir()
    core.reset_persistence()
    try:
        yield task_root, local_root
    finally:
        core.reset_persistence()


def _create_smb_task(api, local_root, destination):
    return api.start_download(
        "fixture-channel",
        "Fixture batch",
        [{"src": CHANNEL, "mid": 101}],
        1,
        folder="",
        job_id="",
        query="",
        name_wide="",
        scan=None,
        destination=destination,
    )


def test_batch_persists_queue_and_survives_restart(
    runtime, monkeypatch
):
    task_root, local_root = runtime
    store, profile = _verified_store()
    destination = {
        "kind": "smb",
        "id": profile.target_id,
        "subdir": "batch\\one",
    }
    assert destination["id"].startswith("smb-")
    assert len(destination["id"]) == 68

    captured = []
    first_api = _api(store, captured, monkeypatch)
    result = _create_smb_task(first_api, local_root, destination)
    assert result["ok"] is True, result

    task_path = task_root / f"{result['task_id']}.json"
    task = json.loads(task_path.read_text(encoding="utf-8"))
    assert task["smb_destination"] == {
        "kind": "smb",
        "id": profile.target_id,
        "subdir": "batch/one",
    }
    assert task["items"][0]["status"] == "pending"
    assert Path(task["folder"]).name == task["id"]
    assert Path(task["folder"]).parent.name == "smb-spool"
    assert local_root not in Path(task["folder"]).parents
    assert captured[-1]["smb_destination"] == task["smb_destination"]

    spool = Path(task["folder"]) / task["items"][0]["name"]
    spool.parent.mkdir(parents=True, exist_ok=True)
    spool.write_bytes(b"synthetic video bytes")

    restarted = _api(store, captured, monkeypatch)
    resumed = restarted.resume_task(result["task_id"])
    assert resumed["ok"] is True, resumed
    after = core.load_task(result["task_id"])
    assert after["items"][0]["status"] == "pending"
    assert after["smb_destination"] == task["smb_destination"]
    assert captured[-1]["smb_destination"] == task["smb_destination"]


def test_delivery_reads_back_sha256_and_cleans_temporary_name(
    runtime, monkeypatch
):
    _, local_root = runtime
    store, profile = _verified_store()
    destination = validate_destination(
        store,
        {
            "kind": "smb",
            "id": profile.target_id,
            "subdir": "batch/one",
        },
    )
    task = {
        "id": "fixture-task",
        "folder": str(local_root),
        "items": [{"msg": 101, "name": "fixture-one.mp4"}],
        "smb_destination": destination,
    }
    source = local_root / "fixture-one.mp4"
    source.write_bytes(b"synthetic video bytes")
    remote = local_root / "remote" / "batch" / "one"
    remote.mkdir(parents=True)
    opened = []

    def synthetic_deliver(
        current_profile, credentials, subdir, source_path, final_name, cancelled
    ):
        assert source_path.name == "fixture-one.mp4"
        opened.append(
            (
                current_profile.target_id,
                credentials,
                subdir,
                Path(source_path).name,
                final_name,
            )
        )
        with Path(source_path).open("rb") as source_handle:
            status = deliver_staged_file(
                DiskDirectory(remote),
                source_handle,
                final_name,
                cancelled=cancelled,
            )
        return status is DeliveryStatus.DELIVERED

    monkeypatch.setattr(direct_delivery, "deliver", synthetic_deliver)
    route = resolve_delivery(store, task)
    assert route(source, task["items"][0], {"session": FakeSession("x")})
    final = remote / "fixture-one.mp4"
    assert hashlib.sha256(final.read_bytes()).digest() == hashlib.sha256(
        source.read_bytes()
    ).digest()
    assert not list(remote.glob(".tvd-delivery-*"))
    assert opened == [
        (
            profile.target_id,
            ("fixture-account", "fixture-password"),
            "batch/one",
            "fixture-one.mp4",
                "fixture-one.mp4",
        )
    ]
    final.unlink()


@pytest.mark.parametrize("failure", ("disconnect", "conflict", "cancel"))
def test_delivery_failures_keep_spool_and_never_report_complete(
    runtime, monkeypatch, failure
):
    _, local_root = runtime
    store, profile = _verified_store()
    task = {
        "id": f"fixture-{failure}",
        "folder": str(local_root),
        "items": [{"msg": 101, "name": "fixture-one.mp4"}],
        "smb_destination": {
            "kind": "smb",
            "id": profile.target_id,
            "subdir": "batch",
        },
    }
    source = local_root / "fixture-one.mp4"
    payload = b"synthetic video bytes"
    source.write_bytes(payload)
    remote = local_root / "remote" / failure
    remote.mkdir(parents=True)
    cancel_event = threading.Event()
    if failure == "conflict":
        (remote / "fixture-one.mp4").write_bytes(b"existing")

    def synthetic_deliver(
        current_profile, credentials, subdir, source_path, final_name, cancelled
    ):
        with Path(source_path).open("rb") as source_handle:
            status = deliver_staged_file(
                DiskDirectory(
                    remote,
                    disconnect=failure == "disconnect",
                    cancel_event=(
                        cancel_event if failure == "cancel" else None
                    ),
                ),
                source_handle,
                final_name,
                cancelled=cancelled,
            )
        return status is DeliveryStatus.DELIVERED

    monkeypatch.setattr(direct_delivery, "deliver", synthetic_deliver)
    route = resolve_delivery(store, task)
    session = FakeSession("x")
    session.abort = cancel_event
    assert route(source, task["items"][0], {"session": session}) is False
    assert source.read_bytes() == payload
    assert not list(remote.glob(".tvd-delivery-*"))
    if failure == "conflict":
        assert (remote / "fixture-one.mp4").read_bytes() == b"existing"
    else:
        assert not (remote / "fixture-one.mp4").exists()


def test_invalidated_profile_blocks_resume_without_promoting_spool(
    runtime, monkeypatch
):
    _, local_root = runtime
    store, profile = _verified_store()
    captured = []
    api = _api(store, captured, monkeypatch)
    result = _create_smb_task(
        api,
        local_root,
        {
            "kind": "smb",
            "id": profile.target_id,
            "subdir": "",
        },
    )
    assert result["ok"] is True
    task = core.load_task(result["task_id"])
    spool = Path(task["folder"]) / task["items"][0]["name"]
    spool.parent.mkdir(parents=True, exist_ok=True)
    spool.write_bytes(b"synthetic video bytes")

    current = store.profiles()["Fixture SMB"]
    invalidated = store.save(current, "auth_failed", expected=current)
    assert invalidated.target_id == ""

    restarted = _api(store, captured, monkeypatch)
    resumed = restarted.resume_task(result["task_id"])
    assert resumed["ok"] is False
    assert "SMB" in resumed["error"]
    after = core.load_task(result["task_id"])
    assert after["items"][0]["status"] == "pending"


def test_scan_batch_rejects_smb_destination_before_task_creation(
    runtime, monkeypatch
):
    task_root, local_root = runtime
    store, profile = _verified_store()
    captured = []
    api = _api(store, captured, monkeypatch)
    result = api.start_download(
        "fixture-channel",
        "Fixture scan",
        [{"src": CHANNEL, "mid": 101}],
        1,
        folder=str(local_root),
        job_id="",
        query="",
        name_wide="",
        scan={"scan_token": "fixture-token", "scan_task_id": "source"},
        destination={
            "kind": "smb",
            "id": profile.target_id,
            "subdir": "",
        },
    )
    assert result == {
        "ok": False,
        "error": "SMB destination is not available for scan-new batches.",
    }
    assert not task_root.exists() or not list(task_root.glob("*.json"))
    assert captured == []


def test_local_batch_keeps_folder_contract_and_existing_promotion(
    runtime, monkeypatch
):
    _, local_root = runtime
    store, _ = _verified_store()
    captured = []
    api = _api(store, captured, monkeypatch)
    result = api.start_download(
        "fixture-channel",
        "Fixture local",
        [{"src": CHANNEL, "mid": 101}],
        1,
        folder=str(local_root),
        job_id="",
        query="",
        name_wide="",
        scan=None,
        destination=None,
    )
    assert result["ok"] is True
    task = core.load_task(result["task_id"])
    assert "smb_destination" not in task
    assert captured[-1]["folder"] == task["folder"]

    existing = Path(task["folder"]) / task["items"][0]["name"]
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"synthetic video bytes")
    stats = api._job_dependencies().reconcile_task(task)
    assert stats["promote"] == 1
    assert task["items"][0]["status"] == "exists"


def test_api_batch_runs_real_queue_worker_through_verified_delivery(
    runtime, monkeypatch
):
    _, local_root = runtime
    store, profile = _verified_store()
    data_dir = core.DATA_DIR
    task_id = "e2e-full-chain"
    spool = data_dir / "smb-spool" / task_id / "fixture-one.mp4"
    payload = b"synthetic video bytes from Telegram"
    remote = local_root / "remote" / "full-chain" / "batch"
    remote.mkdir(parents=True)
    opened = []

    def synthetic_deliver(
        current_profile, credentials, subdir, source_path, final_name, cancelled
    ):
        assert source_path.name == "fixture-one.mp4"
        opened.append(
            (
                current_profile.target_id,
                credentials,
                subdir,
                Path(source_path).name,
                final_name,
            )
        )
        with Path(source_path).open("rb") as source_handle:
            status = deliver_staged_file(
                DiskDirectory(remote),
                source_handle,
                final_name,
                cancelled=cancelled,
            )
        return status is DeliveryStatus.DELIVERED

    monkeypatch.setattr(core, "new_task_id", lambda: task_id)
    monkeypatch.setattr(core, "load_config", lambda: {})
    monkeypatch.setattr(direct_delivery, "deliver", synthetic_deliver)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    try:
        api = gui.Api(SimpleNamespace())
        api.client = TelegramFixture(payload)
        api.cfg = {}
        api.runtime_mode = "desktop"
        api.allowed_roots = ()
        api.push_event = None
        api.data_dir = data_dir
        api._desktop_smb_profiles = store
        api._preview_lock = threading.Lock()
        record = _record(payload=payload)
        api._preview = {(CHANNEL, 101): record}
        api._search_previews = {}
        api._pool = None
        api.engine = SimpleNamespace(loop=loop)
        jobs = CompletionJobs()
        api.jobs = jobs
        api._start_dl_cancel_watcher = lambda *args: None

        result = api.start_download(
            "fixture-channel",
            "Fixture full chain",
            [{"src": CHANNEL, "mid": 101}],
            1,
            folder="",
            job_id="",
            query="",
            name_wide="",
            scan=None,
            destination={
                "kind": "smb",
                "id": profile.target_id,
                "subdir": "batch",
            },
        )
        assert result["ok"] is True, result
        assert jobs.finished.wait(5), jobs.updates
        assert jobs.states[result["job_id"]]["state"] == "done", jobs.updates
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(2)
        loop.close()

    task = core.load_task(task_id)
    assert task["items"][0]["status"] == "done"
    assert task["smb_destination"] == {
        "kind": "smb",
        "id": profile.target_id,
        "subdir": "batch",
    }
    assert spool.read_bytes() == payload
    final = remote / "fixture-one.mp4"
    assert hashlib.sha256(final.read_bytes()).digest() == hashlib.sha256(
        payload
    ).digest()
    assert not list(remote.glob(".tvd-delivery-*"))
    assert opened == [
        (
            profile.target_id,
            ("fixture-account", "fixture-password"),
            "batch",
            "fixture-one.mp4",
            "fixture-one.mp4",
        )
    ]


def test_shared_final_name_uses_rename_but_spool_keeps_registered_original(
    runtime, monkeypatch
):
    _, local_root = runtime
    store, profile = _verified_store()
    data_dir = core.DATA_DIR
    task_id = "e2e-rename"
    spool = data_dir / "smb-spool" / task_id / "fixture-one.mp4"
    payload = b"synthetic renamed delivery"
    remote = local_root / "remote" / "rename"
    remote.mkdir(parents=True)
    calls = []

    def synthetic_deliver(
        current_profile, credentials, subdir, source_path, final_name, cancelled
    ):
        calls.append((Path(source_path).name, final_name))
        with Path(source_path).open("rb") as source_handle:
            status = deliver_staged_file(
                DiskDirectory(remote),
                source_handle,
                final_name,
                cancelled=cancelled,
            )
        return status is DeliveryStatus.DELIVERED

    monkeypatch.setattr(core, "new_task_id", lambda: task_id)
    monkeypatch.setattr(core, "load_config", lambda: {})
    monkeypatch.setattr(direct_delivery, "deliver", synthetic_deliver)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    try:
        api = gui.Api(SimpleNamespace())
        api.client = TelegramFixture(payload)
        api.cfg = {}
        api.runtime_mode = "desktop"
        api.allowed_roots = ()
        api.push_event = None
        api.data_dir = data_dir
        api._desktop_smb_profiles = store
        api._preview_lock = threading.Lock()
        record = _record(payload=payload)
        api._preview = {(CHANNEL, 101): record}
        api._search_previews = {}
        api._pool = None
        api.engine = SimpleNamespace(loop=loop)
        jobs = CompletionJobs()
        api.jobs = jobs
        api._start_dl_cancel_watcher = lambda *args: None

        result = api.start_download(
            "fixture-channel",
            "Fixture rename",
            [{
                "src": CHANNEL,
                "mid": 101,
                "rename": "Final shared name.mp4",
            }],
            1,
            folder="",
            job_id="",
            query="",
            name_wide="",
            scan=None,
            destination={
                "kind": "smb",
                "id": profile.target_id,
                "subdir": "",
            },
        )
        assert result["ok"] is True, result
        assert jobs.finished.wait(5), jobs.updates
        assert jobs.states[result["job_id"]]["state"] == "done", jobs.updates
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(2)
        loop.close()

    task = core.load_task(task_id)
    item = task["items"][0]
    assert (item["src"], item["msg"]) == (CHANNEL, 101)
    assert item["name"] == "fixture-one.mp4"
    assert item.get("rename") == "Final shared name.mp4"
    assert item["status"] == "done"
    assert spool.read_bytes() == payload
    final = remote / "Final shared name.mp4"
    assert final.read_bytes() == payload
    assert not (remote / "fixture-one.mp4").exists()
    assert not list(remote.glob(".tvd-delivery-*"))
    assert calls == [("fixture-one.mp4", "Final shared name.mp4")]


def test_pending_rename_is_local_only_and_smb_keeps_spool_original(tmp_path):
    task = {
        "id": "smb-task",
        "folder": str(tmp_path),
        "smb_destination": {"kind": "smb", "id": "fixture", "subdir": ""},
    }
    item = {
        "msg": 101,
        "name": "fixture-one.mp4",
        "rename": "Final shared name.mp4",
    }
    (tmp_path / "fixture-one.mp4").write_bytes(b"synthetic")
    assert core.apply_pending_rename(task, item) is False
    assert item["name"] == "fixture-one.mp4"
    assert (tmp_path / "fixture-one.mp4").is_file()

def test_scan_existing_smb_inherits_same_destination_and_deduplicates(runtime,monkeypatch):
    _, local_root=runtime
    store, profile=_verified_store()
    captured=[]
    api=_api(store,captured,monkeypatch)
    dest={"kind":"smb","id":profile.target_id,"subdir":"batch"}
    created=_create_smb_task(api,local_root,dest)
    assert created["ok"],created
    source=core.load_task(created["task_id"])
    pre=api.scan_prefill(source["id"])
    assert pre["ok"],pre
    api._preview={(CHANNEL,101):_record(),(CHANNEL,102):_record(102,"fixture-two.mp4")}
    scan={"scan_task_id":source["id"],"scan_token":pre["token"],"params":pre["params"]}
    result=api.start_download("fixture-channel",pre["title"],
        [{"src":CHANNEL,"mid":101},{"src":CHANNEL,"mid":102}],1,
        folder=pre["folder"],scan=scan)
    assert result["ok"],result
    assert result["skipped_in_task"]==1
    child=core.load_task(result["task_id"])
    assert child["smb_destination"]==source["smb_destination"]==dest
    assert child["folder"]!=source["folder"]
    assert child["params"]["scan_task_id"]==source["id"]
    assert "scan_token" not in child["params"]
    # Simulate restart and deliver bytes through the same scoped route to an
    # isolated filesystem fixture; no live SMB server or Telegram is contacted.
    reloaded=core.load_task(child["id"])
    route=resolve_delivery(store,reloaded,source_loader=core.load_task)
    item=reloaded["items"][0]
    spool=Path(reloaded["folder"])/item["name"]
    payload=b"synthetic inherited scan payload"
    spool.write_bytes(payload)
    remote=local_root/"inherited-remote"
    remote.mkdir()
    def synthetic_deliver(current_profile,credentials,subdir,source_path,final_name,cancelled):
        assert current_profile.target_id==profile.target_id
        assert subdir=="batch"
        with Path(source_path).open("rb") as handle:
            return deliver_staged_file(DiskDirectory(remote),handle,final_name,cancelled=cancelled) is DeliveryStatus.DELIVERED
    monkeypatch.setattr(direct_delivery,"deliver",synthetic_deliver)
    assert route(spool,item,{"session":FakeSession(child["id"])})
    final=remote/item["name"]
    assert hashlib.sha256(final.read_bytes()).digest()==hashlib.sha256(payload).digest()
    assert not list(remote.glob(".tvd-delivery-*"))
    assert core.scan_group_info(source)["watermark_id"]==102
    assert core.load_task(source["id"])["items"]==source["items"]
    tampered=copy.deepcopy(child)
    tampered["smb_destination"]["subdir"]="other"
    with pytest.raises(ValueError,match="scan_destination_not_allowed"):
        resolve_delivery(store,tampered,source_loader=core.load_task)
    with pytest.raises(ValueError,match="scan_destination_not_allowed"):
        resolve_delivery(store,child,source_loader=lambda _id:None)


def test_smb_scan_requires_live_source_group_token(runtime,monkeypatch):
    _, local_root=runtime
    store, profile=_verified_store()
    captured=[]
    api=_api(store,captured,monkeypatch)
    result=_create_smb_task(api,local_root,{"kind":"smb","id":profile.target_id,"subdir":""})
    assert result["ok"]
    api._preview={(CHANNEL,102):_record(102,"fixture-two.mp4")}
    no_token=api.start_download("fixture-channel","scan",[{"src":CHANNEL,"mid":102}],1,
        scan={"scan_task_id":result["task_id"],"params":{}})
    assert no_token["ok"] is False
    assert len(captured)==1
