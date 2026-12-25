import asyncio
import pathlib
import sys
import threading
from types import SimpleNamespace
from types import ModuleType
from unittest.mock import Mock

import pytest

import tg_video_dl as core
import gui
import tvd_job_application as jobs
import tvd_models
import tvd_smb_task_delivery as task_delivery


TARGET_ID = "smb-" + "a" * 64
RAW_DESTINATION = {"kind": "smb", "id": TARGET_ID, "subdir": "batch\\one"}
NORMALIZED = {"kind": "smb", "id": TARGET_ID, "subdir": "batch/one"}


class FakeThread:
    def __init__(self, target=None, args=(), **_kwargs):
        self.target = target
        self.args = args

    def start(self):
        self.target(*self.args)


class FakeFuture:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


class FakeJobs:
    def __init__(self):
        self.updates = []

    def create(self, kind):
        assert kind == "download"
        return "job-1", threading.Event()

    def update(self, job_id, **fields):
        self.updates.append((job_id, fields))


def fake_planner(task, todo, statuses=None):
    if statuses is None:
        return []
    return [{"mid": item["msg"], "src": item["src"], "size": item["size"],
             "name": item["name"], "date": ""}
            for item in task["items"] if item["status"] in statuses]


def build_task_dicts(channel, title, params, folder, items):
    return [{
        "id": "task-a",
        "created": "2026-12-13 10:00:00",
        "channel": channel,
        "channel_title": title,
        "params": dict(params),
        "folder": folder,
        "items": [dict(item) for item in items],
    }]


def make_item(record):
    msg = record["msg"]
    return {"msg": msg.id, "size": record["size"], "name": record["name"],
            "date": "2026-12-13", "status": "pending",
            "src": record.get("src", "channel")}


def deps_for(tmp_path, *, validator=None, store=None, task=None):
    data = tmp_path / "data"
    downloads = data / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    calls = []
    created = []
    opened = []
    workers = []
    reconcile = []
    folder_resolutions = []
    delivered = Mock(return_value=True)

    def default_validator(destination):
        calls.append(("validate", destination))
        return NORMALIZED

    def resolve_runtime_folder(raw, *, create=False):
        folder_resolutions.append((str(raw), create))
        path = pathlib.Path(raw)
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path, ""

    def create_task(value):
        created.append(value)
        return True

    def open_session(client, value, planned, parallel, **_kwargs):
        calls.append(("open", value["id"]))
        opened.append((value, planned, parallel))
        session = SimpleNamespace(
            task=value, task_id=value["id"], queue_source=[],
            request_abort=Mock(), smb_delivery=None)
        return session

    def worker(job_id, cancel_event, task_id, value, sess, statuses):
        workers.append((job_id, task_id, value, sess, statuses))

    deps = SimpleNamespace(
        preview_lock=threading.Lock(),
        search_previews={},
        preview=lambda: {},
        default_source="channel",
        validate_smb_destination=validator or default_validator,
        smb_store=store,
        data_dir=data,
        runtime_mode="desktop",
        validate_custom_folder=lambda raw: calls.append(
            ("custom_folder", raw)) or raw,
        default_download_root=downloads,
        config=lambda: {"download_root": str(downloads)},
        resolve_runtime_folder=resolve_runtime_folder,
        make_task_item=make_item,
        build_task_dicts=build_task_dicts,
        create_task=create_task,
        delete_task=lambda value: True,
        build_planned=fake_planner,
        is_task_moving=lambda _task_id: False,
        client=lambda: object(),
        jobs=FakeJobs(),
        phase_text=lambda phase: phase,
        make_dl_phase_cb=lambda _task_id: None,
        open_download_session=open_session,
        pool=lambda: None,
        account_sink=None,
        dl_lock=threading.Lock(),
        dl_jobs={},
        dl_tasks={},
        dl_worker=worker,
        start_dl_cancel_watcher=lambda *_args: None,
        engine=SimpleNamespace(loop=object()),
        friendly_error=lambda exc, scope="download": {"message": str(exc)},
        load_task=lambda task_id: task if task and task.get("id") == task_id else None,
        is_task_active=lambda _task_id: False,
        reconcile_task=lambda value: reconcile.append(value) or {
            "changed": 0, "reset": 0, "promote": 0,
            "markers": 0, "stale_work": 0},
        save_task=lambda *_args, **_kwargs: None,
    )
    deps.calls = calls
    deps.created = created
    deps.opened = opened
    deps.workers = workers
    deps.reconcile = reconcile
    deps.folder_resolutions = folder_resolutions
    deps.delivered = delivered
    return deps


def start_args(deps):
    return dict(
        channel="channel",
        title="Batch",
        keys=[{"mid": 1, "src": "channel"}],
        parallel=1,
        deps=deps,
    )


def record():
    return {
        "msg": SimpleNamespace(id=1),
        "size": 7,
        "name": "video.mp4",
        "src": "channel",
    }


def test_first_smb_start_uses_private_spool_and_exact_schema(tmp_path, monkeypatch):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}
    monkeypatch.setattr(jobs.asyncio, "run_coroutine_threadsafe",
                        lambda coro, loop: FakeFuture(coro))
    monkeypatch.setattr(jobs.threading, "Thread", FakeThread)

    result = jobs.start_download_impl(
        **start_args(deps), destination=dict(RAW_DESTINATION))

    assert result["ok"] is True
    task = deps.created[0]
    assert task["smb_destination"] == NORMALIZED
    assert set(task["smb_destination"]) == {"kind", "id", "subdir"}
    assert pathlib.Path(task["folder"]).name == task["id"]
    assert pathlib.Path(task["folder"]).parent == tmp_path / "data" / "smb-spool"
    assert pathlib.Path(task["folder"]).parent != deps.default_download_root
    assert tvd_models.validate_task_header(task) is None
    assert deps.opened[0][0]["folder"] == task["folder"]
    assert deps.workers and deps.workers[0][2]["smb_destination"] == NORMALIZED


def test_real_api_passes_registered_renames_as_separate_job_metadata(
        tmp_path, monkeypatch):
    deps = deps_for(tmp_path)
    captured = {}

    def start(*args, **kwargs):
        captured.update(kwargs)
        return {"ok": True, "task_id": "task-a", "split": 1, "job_id": "job"}

    monkeypatch.setattr(gui.job_application, "start_download_impl", start)
    api = gui.Api.__new__(gui.Api)
    api.client = object()
    api.runtime_mode = "desktop"
    api._desktop_smb_profiles = object()
    api._validate_smb_destination = lambda value: NORMALIZED
    api._job_dependencies = lambda: deps
    keys = [
        {"mid": 1, "src": "channel", "rename": "Final name.mp4"},
        {"mid": 2, "src": "channel"},
    ]

    result = api.start_download(
        "channel", "Batch", keys, 1, destination=dict(RAW_DESTINATION))

    assert result["ok"] is True
    assert captured["renames"] == {
        ("channel", 1): "Final name.mp4",
    }
    assert keys == [
        {"mid": 1, "src": "channel", "rename": "Final name.mp4"},
        {"mid": 2, "src": "channel"},
    ]


def test_smb_split_tasks_keep_original_spool_names_and_registered_renames(
        tmp_path, monkeypatch):
    deps = deps_for(tmp_path)
    records = {
        ("channel", 1): record(),
        ("channel", 2): {
            "msg": SimpleNamespace(id=2), "size": 8,
            "name": "second.mp4", "src": "channel",
        },
    }
    deps.preview = lambda: records

    def split_tasks(channel, title, params, folder, items):
        return [
            {"id": f"task-{n}", "created": "2026-12-13 10:00:00",
             "channel": channel, "channel_title": title,
             "params": dict(params), "folder": folder,
             "items": [dict(item)]}
            for n, item in enumerate(items, 1)
        ]

    deps.build_task_dicts = split_tasks
    monkeypatch.setattr(jobs.asyncio, "run_coroutine_threadsafe",
                        lambda coro, loop: FakeFuture(coro))
    monkeypatch.setattr(jobs.threading, "Thread", FakeThread)
    args = start_args(deps)
    args["keys"] = [
        {"mid": 1, "src": "channel", "rename": "First final.mp4"},
        {"mid": 2, "src": "channel", "rename": "Second final.mp4"},
    ]

    result = jobs.start_download_impl(
        **args, destination=dict(RAW_DESTINATION))

    assert result["ok"] is True
    assert len(deps.created) == 2
    assert [
        (task["items"][0]["name"], task["items"][0]["rename"])
        for task in deps.created
    ] == [
        ("video.mp4", "First final.mp4"),
        ("second.mp4", "Second final.mp4"),
    ]
    assert [
        pathlib.Path(task["folder"]).name for task in deps.created
    ] == ["task-1", "task-2"]
    assert all(task["smb_destination"] == NORMALIZED
               for task in deps.created)


@pytest.mark.parametrize("rename", ["../escape.mp4", "CON", "bad?.mp4"])
def test_invalid_smb_rename_never_creates_a_task(tmp_path, rename):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}
    args = start_args(deps)
    args["keys"] = [{"mid": 1, "src": "channel", "rename": rename}]

    result = jobs.start_download_impl(
        **args, destination=dict(RAW_DESTINATION))

    assert result == {"ok": False, "error": "Invalid SMB file name."}
    assert not deps.created and not deps.opened


def test_invalid_or_deleted_target_never_opens_or_creates_task(tmp_path):
    deps = deps_for(tmp_path, validator=Mock(side_effect=ValueError("gone")))
    deps.preview = lambda: {("channel", 1): record()}

    result = jobs.start_download_impl(
        **start_args(deps), destination=dict(RAW_DESTINATION))

    assert result == {
        "ok": False,
        "error": jobs._SMB_DESTINATION_ERROR,
    }
    assert not deps.created and not deps.opened and not deps.workers


def test_local_folder_and_smb_destination_cannot_be_combined(tmp_path):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}

    result = jobs.start_download_impl(
        **start_args(deps), folder=str(tmp_path),
        destination=dict(RAW_DESTINATION))

    assert result == {
        "ok": False,
        "error": "Local folder and SMB destination cannot be combined.",
    }
    assert not deps.created and not deps.opened and not deps.workers


def test_desktop_custom_folder_is_rejected_before_resolve_or_mkdir(tmp_path):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}
    deps.validate_custom_folder = Mock(
        side_effect=ValueError("fixture-unc-is-not-local"))

    result = jobs.start_download_impl(
        **start_args(deps), folder=r"\\fixture.invalid\share")

    assert result == {"ok": False, "error": "Local folder is unavailable."}
    assert deps.folder_resolutions == []
    assert not deps.created and not deps.opened


def test_real_api_wires_smb_runtime_checks_into_job_dependencies():
    api = object.__new__(gui.Api)
    api.cfg = {}
    api.allowed_roots = ()
    api.runtime_mode = "desktop"
    api._desktop_smb_profiles = object()

    deps = api._job_dependencies()

    assert deps.runtime_mode == "desktop"
    assert deps.validate_custom_folder == api._validate_custom_download_folder
    assert deps.validate_smb_destination == api._validate_smb_destination


def test_real_api_rejects_unsafe_custom_folders_without_touching_them(
        tmp_path, monkeypatch):
    api = object.__new__(gui.Api)
    api.client = object()
    api.cfg = {}
    api.allowed_roots = ()
    api.runtime_mode = "desktop"
    api._desktop_smb_profiles = object()
    api._preview_lock = threading.Lock()
    api._preview = {("channel", 1): record()}
    api._search_previews = {}
    calls = []
    unsafe = (
        r"\\fixture.invalid\share",
        "//fixture.invalid/share",
        r"\\?\C:\fixture",
        "relative/fixture",
        "C:/fixture/./escape",
        "C:/fixture/../escape",
        "C:/fixture/NUL",
        "C:/fixture/file.mp4:stream",
        "C:/fixture/trailing.",
        "C:/fixture/trailing .",
    )
    if sys.platform != "win32":
        unsafe += (
            "/",
            "/fixture/./escape",
            "/fixture/../escape",
            "/fixture/NUL",
            "/fixture/file.mp4:stream",
            "/fixture/trailing.",
            "/fixture/trailing .",
            "/fixture/line\nbreak",
            r"/fixture/a\b",
            "/dev",
            "/dev/new",
            "/proc/new",
            "/sys/new",
        )

    original_exists = pathlib.Path.exists
    original_resolve = pathlib.Path.resolve

    def guarded_exists(path):
        assert str(path) not in unsafe, f"unsafe path probed: {path}"
        return original_exists(path)

    def guarded_resolve(path, *args, **kwargs):
        assert str(path) not in unsafe, f"unsafe path resolved: {path}"
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "exists", guarded_exists)
    monkeypatch.setattr(pathlib.Path, "resolve", guarded_resolve)
    monkeypatch.setattr(
        api, "_resolve_runtime_folder",
        lambda *_args, **_kwargs: pytest.fail(
            "unsafe custom folder reached runtime resolution"))

    for folder in unsafe:
        result = api.start_download(
            "channel", "Batch", [{"mid": 1, "src": "channel"}], 1,
            folder=folder)
        assert result == {"ok": False, "error": "Local folder is unavailable."}
    assert calls == []


def test_real_api_preserves_multi_level_custom_folder(tmp_path, monkeypatch):
    api = object.__new__(gui.Api)
    api.cfg = {}
    api.allowed_roots = ()
    api.runtime_mode = "desktop"
    target = tmp_path / "fixture" / "new" / "a" / "b"
    monkeypatch.setattr(task_delivery, "_windows_drive_type",
                        lambda _drive: 3)
    existing = set(tmp_path.parents)
    monkeypatch.setattr(pathlib.Path, "exists",
                        lambda self: self in existing)

    assert api._validate_custom_download_folder(str(target)) == str(target)


def test_real_api_accepts_existing_native_local_folder(tmp_path, monkeypatch):
    api = object.__new__(gui.Api)
    api.cfg = {}
    api.allowed_roots = ()
    api.runtime_mode = "desktop"
    destination = tmp_path.resolve() / "existing"
    destination.mkdir()
    monkeypatch.setattr(task_delivery, "_windows_drive_type",
                        lambda _drive: 3)
    assert api._validate_custom_download_folder(str(destination)) == str(destination)
    api.runtime_mode = "headless"
    with pytest.raises(ValueError, match="desktop_only"):
        api._validate_custom_download_folder(str(destination))


@pytest.mark.skipif(sys.platform == "win32",
                    reason="POSIX symlink creation needs no Windows privilege")
def test_real_api_rejects_posix_symlink_folders(tmp_path):
    api = object.__new__(gui.Api)
    api.runtime_mode = "desktop"
    root = tmp_path.resolve()
    original = root / "real"
    original.mkdir()
    linked = root / "linked"
    linked.symlink_to(original, target_is_directory=True)
    dangling = root / "dangling"
    dangling.symlink_to(root / "missing", target_is_directory=True)
    for target in (linked, linked / "new", dangling, dangling / "new"):
        with pytest.raises(ValueError, match="folder_unavailable"):
            api._validate_custom_download_folder(str(target))


def test_restart_resume_revalidates_before_reconcile_and_open(tmp_path, monkeypatch):
    spool = tmp_path / "data" / "smb-spool" / "task-a"
    spool.mkdir(parents=True)
    task = {
        "id": "task-a", "folder": str(spool),
        "smb_destination": dict(NORMALIZED),
        "params": {"parallel": 1},
        "items": [{"msg": 1, "src": "channel", "name": "video.mp4",
                   "size": 7, "status": "failed"}],
    }
    deps = deps_for(tmp_path, task=task)
    monkeypatch.setattr(jobs.asyncio, "run_coroutine_threadsafe",
                        lambda coro, loop: FakeFuture(coro))
    monkeypatch.setattr(jobs.threading, "Thread", FakeThread)
    order = []
    deps.validate_smb_destination = lambda value: order.append("validate") or NORMALIZED
    deps.reconcile_task = lambda value: order.append("reconcile") or {
        "changed": 0, "reset": 0, "promote": 0, "markers": 0, "stale_work": 0}
    deps.open_download_session = (
        lambda client, value, planned, parallel, **kw:
        order.append("open") or SimpleNamespace(
            task=value, task_id=value["id"], queue_source=[],
            request_abort=Mock(), smb_delivery=None))

    result = jobs.resume_task("task-a", deps=deps)

    assert result["ok"] is True
    assert order == [
        "validate", "validate", "reconcile", "validate", "validate", "open"]
    assert task["items"][0]["status"] == "failed"


def test_restart_resume_rejects_changed_spool_before_reconcile(tmp_path):
    wrong = tmp_path / "data" / "smb-spool" / "other-name"
    wrong.mkdir(parents=True)
    task = {
        "id": "task-a", "folder": str(wrong),
        "smb_destination": dict(NORMALIZED),
        "params": {"parallel": 1},
        "items": [{"msg": 1, "src": "channel", "name": "video.mp4",
                   "size": 7, "status": "pending"}],
    }
    deps = deps_for(tmp_path, task=task)

    result = jobs.resume_task("task-a", deps=deps)

    assert result == {
        "ok": False,
        "error": "Could not verify the download destination.",
    }
    assert not deps.reconcile and not deps.opened
    assert task["items"][0]["status"] == "pending"


def test_resume_requires_exact_spool_parent_not_only_task_name(tmp_path):
    wrong = tmp_path / "other-data" / "smb-spool" / "task-a"
    wrong.mkdir(parents=True)
    task = {
        "id": "task-a", "folder": str(wrong),
        "smb_destination": dict(NORMALIZED),
        "params": {"parallel": 1},
        "items": [{"msg": 1, "src": "channel", "name": "video.mp4",
                   "size": 7, "status": "pending"}],
    }
    deps = deps_for(tmp_path, task=task)

    result = jobs.resume_task("task-a", deps=deps)

    assert result == {
        "ok": False,
        "error": "Could not verify the download destination.",
    }
    assert not deps.reconcile and not deps.opened


def test_task_library_reconcile_never_promotes_smb_spool(tmp_path, monkeypatch):
    calls = []

    def reconcile(task, **kwargs):
        calls.append(kwargs)
        return {"changed": 0}

    monkeypatch.setattr(core.reconcile_service, "reconcile_task", reconcile)
    smb_task = {"id": "task-a", "smb_destination": dict(NORMALIZED)}
    local_task = {"id": "task-b"}

    core.reconcile_task(smb_task, promote_local=True)
    core.reconcile_task(local_task, promote_local=True)

    assert calls[0]["promotable_statuses"] == ()
    assert calls[1]["promotable_statuses"] == core.RECONCILE_PROMOTABLE


def test_run_wrapper_refuses_spool_mismatch_without_local_fallback(tmp_path, monkeypatch):
    wrong = tmp_path / "data" / "smb-spool" / "other-task"
    wrong.mkdir(parents=True)
    task = {"id": "task-a", "folder": str(wrong),
            "smb_destination": dict(NORMALIZED), "items": []}
    sess = SimpleNamespace(task_id="task-a", task=task, smb_delivery=None)
    close = Mock(side_effect=lambda *args, **kwargs: asyncio.sleep(0))
    run = Mock()
    monkeypatch.setattr(core, "_close_session", close)
    monkeypatch.setattr(core.application_service, "run_download_session", run)

    result = asyncio.run(core.run_download_session(None, task, sess))

    assert result["status"] == "error"
    assert "SMB destination" in result["error"]
    close.assert_called_once()
    run.assert_not_called()


def test_run_wrapper_wires_prebound_delivery_and_cancellation_state(tmp_path, monkeypatch):
    spool = tmp_path / "data" / "smb-spool" / "task-a"
    spool.mkdir(parents=True)
    task = {"id": "task-a", "folder": str(spool),
            "smb_destination": dict(NORMALIZED), "items": []}
    deliver = Mock(return_value=True)
    sess = SimpleNamespace(task_id="task-a", task=task, smb_delivery=deliver)
    captured = {}
    monkeypatch.setattr(core, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(core, "load_config", lambda: {})
    monkeypatch.setattr(core, "get_download_root",
                        lambda _cfg: tmp_path / "data" / "downloads")
    monkeypatch.setattr(core, "DATA_DIR", tmp_path / "data")

    async def run(client, value, session, *, gui=None, lazy_statuses=None, deps):
        captured["deps"] = deps
        return {"status": "done", "error": "", "counters": {"ok": 1}}

    monkeypatch.setattr(core.application_service, "run_download_session", run)
    result = asyncio.run(core.run_download_session(None, task, sess))

    assert result["status"] == "done", result
    assert captured["deps"].requires_remote_delivery is True
    assert captured["deps"].download_one.keywords["deliver_verified"] is deliver


def test_delivery_gate_keeps_spool_and_reports_retryable_failure(tmp_path):
    source = tmp_path / "video.mp4"
    source.write_bytes(b"fixture")
    state = {"monitor": None,
             "session": SimpleNamespace(abort=threading.Event())}
    seen = []

    def deliver(target, item, passed_state):
        seen.append((pathlib.Path(target), passed_state))
        return False

    hooks = SimpleNamespace(
        validate_target=lambda target, item, state: target,
        metadata_paths=lambda target: (tmp_path / "meta",
                                       tmp_path / "meta" / "id"),
        existing_matches=lambda *args: asyncio.sleep(0, result=True),
        deliver_verified=deliver,
    )
    policy = SimpleNamespace(default_source="channel")
    item = {"size": 7, "msg": SimpleNamespace(id=1)}

    async def run():
        return await core.download_orchestration.download_one(
            None, item, source, None, state, policy=policy, hooks=hooks)

    result = asyncio.run(run())
    assert result[0] == "fail"
    assert "SMB delivery did not complete" in result[1]
    assert source.read_bytes() == b"fixture"
    assert seen[0][0] == source
    assert seen[0][1] is state


def test_scan_rejects_smb_destination_before_any_job(tmp_path):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}

    result = jobs.start_download_impl(
        **start_args(deps), scan={}, destination=dict(RAW_DESTINATION))
    assert result["ok"] is False
    assert "scan-new" in result["error"]
    assert not deps.created and not deps.opened


def test_scan_rejects_smb_source_without_token_before_reading_its_spool(tmp_path):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}
    source = {
        "id": "source-task",
        "folder": str(tmp_path / "source-spool"),
        "smb_destination": dict(NORMALIZED),
        "items": [],
    }
    deps.load_task = lambda task_id: source
    deps.scan_group_info = Mock(side_effect=AssertionError("must not run"))

    result = jobs.start_download_impl(
        **start_args(deps),
        scan={"scan_task_id": "source-task", "scan_token": ""})

    assert result["ok"] is False
    assert "扫新令牌已失效" in result["error"]
    deps.scan_group_info.assert_not_called()
    assert not deps.created and not deps.opened

    result = jobs.start_download_impl(
        **start_args(deps), scan={"params": {"destination": dict(RAW_DESTINATION)}})
    assert result["ok"] is False
    assert not deps.created and not deps.opened


def test_local_start_regression_never_adds_smb_destination(tmp_path, monkeypatch):
    deps = deps_for(tmp_path)
    deps.preview = lambda: {("channel", 1): record()}
    monkeypatch.setattr(jobs.asyncio, "run_coroutine_threadsafe",
                        lambda coro, loop: FakeFuture(coro))
    monkeypatch.setattr(jobs.threading, "Thread", FakeThread)

    result = jobs.start_download_impl(**start_args(deps), folder=str(tmp_path))

    assert result["ok"] is True
    task = deps.created[0]
    assert "smb_destination" not in task
    assert pathlib.Path(task["folder"]).name == "Batch"
    assert tvd_models.validate_task_header(task) is None


def test_real_resolver_accepts_only_the_job_spool_identity_and_cancels(tmp_path, monkeypatch):
    profile = SimpleNamespace(
        target_id=TARGET_ID,
        is_direct=True,
        pin="direct-smb3-445",
        port=445,
        state="verified",
        key="b" * 32,
        binding="smb-" + "b" * 64,
    )
    store = SimpleNamespace(
        lock=threading.RLock(),
        profiles=lambda: {"Fixture": profile},
        vault=SimpleNamespace(load=lambda _binding: ("user", "secret")),
    )
    spool = tmp_path / "data" / "smb-spool" / "task-a"
    spool.mkdir(parents=True)
    source = spool / "video.mp4"
    source.write_bytes(b"fixture")
    task = {
        "id": "task-a",
        "folder": str(spool),
        "smb_destination": dict(NORMALIZED),
        "items": [{"msg": 1, "src": "channel", "name": "video.mp4",
                   "size": 7, "status": "failed"}],
    }
    deliver = task_delivery.resolve_delivery(store, task)
    abort = threading.Event()
    state = {"monitor": None,
             "session": SimpleNamespace(task=task, abort=abort)}
    hooks = SimpleNamespace(
        validate_target=lambda target, item, state: target,
        metadata_paths=lambda target: (tmp_path / "meta",
                                       tmp_path / "meta" / "id"),
        existing_matches=lambda *args: asyncio.sleep(0, result=True),
        deliver_verified=deliver,
    )
    calls = []
    module = ModuleType("tvd_smb_direct_delivery")

    def direct(*args):
        calls.append(args)
        return True

    module.deliver = direct
    monkeypatch.setitem(sys.modules, "tvd_smb_direct_delivery", module)
    item = {"size": 7, "msg": SimpleNamespace(id=1), "src": "channel",
            "name": "video.mp4"}
    policy = SimpleNamespace(default_source="channel")

    async def run():
        abort.set()
        stopped = await core.download_orchestration.download_one(
            None, item, source, None, state, policy=policy, hooks=hooks)
        abort.clear()
        completed = await core.download_orchestration.download_one(
            None, item, source, None, state, policy=policy, hooks=hooks)
        return stopped, completed

    stopped, completed = asyncio.run(run())
    assert stopped[0] == "fail"
    assert completed == "ok"
    assert len(calls) == 1
    assert calls[0][3] == source

@pytest.mark.parametrize("name", ["Channel name", ""])
def test_smb_custom_name_prepares_exact_child_or_uses_selected_parent(tmp_path,monkeypatch,name):
    deps=deps_for(tmp_path)
    deps.preview=lambda:{("channel",1):record()}
    calls=[]
    def ensure(target,parent,child):
        calls.append((target,parent,child))
        return {"ok":True,"id":target,"path":parent+"/"+child}
    deps.ensure_smb_folder=ensure
    from tvd_smb import normalize_smb_subdir
    deps.validate_smb_destination=lambda d:dict(d,subdir=normalize_smb_subdir(d["subdir"]))
    monkeypatch.setattr(jobs.asyncio,"run_coroutine_threadsafe",lambda coro,loop:FakeFuture(coro))
    monkeypatch.setattr(jobs.threading,"Thread",FakeThread)
    result=jobs.start_download_impl(**start_args(deps),destination=dict(RAW_DESTINATION),folder_name=name)
    assert result["ok"]
    assert deps.created[0]["smb_destination"]["subdir"]==("batch/one/"+name if name else "batch/one")
    assert calls==([(TARGET_ID,"batch/one",name)] if name else [])

@pytest.mark.parametrize("name", ["My directory", ""])
def test_local_custom_folder_name_respects_checkbox(tmp_path,monkeypatch,name):
    deps=deps_for(tmp_path)
    deps.preview=lambda:{("channel",1):record()}
    monkeypatch.setattr(jobs.asyncio,"run_coroutine_threadsafe",lambda coro,loop:FakeFuture(coro))
    monkeypatch.setattr(jobs.threading,"Thread",FakeThread)
    parent=tmp_path/"parent"
    result=jobs.start_download_impl(**start_args(deps),folder=str(parent),folder_name=name)
    assert result["ok"]
    assert pathlib.Path(deps.created[0]["folder"])==(parent/name if name else parent)

@pytest.mark.parametrize("name", ["../outside", "a/b", "CON", "  space", "a"*81])
def test_invalid_folder_name_fails_before_remote_preparation(tmp_path,name):
    deps=deps_for(tmp_path);deps.preview=lambda:{("channel",1):record()}
    deps.ensure_smb_folder=lambda *a:pytest.fail("unsafe remote folder preparation")
    assert not jobs.start_download_impl(**start_args(deps),destination=dict(RAW_DESTINATION),folder_name=name)["ok"]
    assert not deps.created
