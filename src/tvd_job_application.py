"""UI-independent job coordination for desktop and headless RPC adapters."""
import asyncio
import concurrent.futures
import pathlib
import threading
import time
from dataclasses import dataclass
from functools import partial
from typing import Any, Callable

from tvd_task_application import create_task_group, records_for_task, scan_content_key
from tvd_search_filters import _document_duration, _duration_in_range, _parse_date, _date_in_range
import taskport
from tvd_preview_dedup import verify_selection, InvalidDedupSelection


@dataclass(frozen=True)
class JobDependencies:
    search_coro: Callable
    engine: Any
    jobs: Any
    search_flood_wait: Callable
    search_tasks: Any
    preview_lock: Any
    search_event_state: Any
    search_previews: Any
    preview: Callable
    search_item_of: Callable
    search_push: Callable
    scan_search_stream: Callable
    client: Callable
    dl_lock: Any
    dl_jobs: Any
    dl_tasks: Any
    move_lock: Any
    move_tasks: Any
    scan_coro: Callable
    scan_lock: Any
    scan_tasks: Any
    replace_preview: Callable
    default_source: str
    search_videos_stream: Callable
    is_video_message: Callable
    make_record: Callable
    run_download_session: Callable
    get_session_tombstone: Callable
    phase_text: Callable
    get_active_session: Callable
    change_folder: Callable
    load_task: Callable
    item_key: Callable
    append_records: Callable
    save_task: Callable
    first_items: int
    first_secs: float
    interval: float
    delta_items: int
    flood_error: type[BaseException]
    friendly_error: Callable
    logger: Any
    validate_scan_token: Callable
    config: Callable
    resolve_runtime_folder: Callable
    scan_param_whitelist: Callable
    make_dl_phase_cb: Callable
    pool: Callable
    account_sink: Callable
    dl_worker: Callable
    start_dl_cancel_watcher: Callable
    scan_group_info: Callable
    default_download_root: Any
    make_task_item: Callable
    build_task_dicts: Callable
    create_task: Callable
    delete_task: Callable
    build_planned: Callable
    is_task_moving: Callable
    open_download_session: Callable
    is_task_active: Callable
    reconcile_task: Callable
    validate_smb_destination: Callable | None = None
    smb_store: Any = None
    data_dir: Any = None
    validate_custom_folder: Callable | None = None
    runtime_mode: str = ""
    ensure_smb_folder: Callable | None = None
    close_unstarted: Callable | None = None


_SMB_DESTINATION_ERROR = "Selected SMB destination is unavailable."
_SPOOL_ERROR_CODES = frozenset({
    "missing_task_spool", "spool_identity_mismatch",
    "spool_inside_download_root", "private_spool_unavailable",
    "spool_root_unavailable",
})
_SCAN_DESTINATION_KEYS = frozenset({
    "smb_destination", "smb_destinations", "destination", "destinations",
    "unc", "share", "subdir", "remote_path",
})


def _scan_destination_present(scan):
    if not isinstance(scan, dict):
        return False
    params = scan.get("params")
    return (any(key in scan for key in _SCAN_DESTINATION_KEYS)
            or (isinstance(params, dict)
                and any(key in params for key in _SCAN_DESTINATION_KEYS)))


def _smb_preflight_error(exc):
    if str(exc) in _SPOOL_ERROR_CODES:
        return "Could not verify the download destination."
    return _SMB_DESTINATION_ERROR


def _smb_store(deps):
    """Use the desktop profile store without adding a second source of truth."""
    store = getattr(deps, "smb_store", None)
    if store is not None:
        return store
    validator = getattr(deps, "validate_smb_destination", None)
    owner = getattr(validator, "__self__", None)
    return getattr(owner, "_desktop_smb_profiles", None)


def _is_local_folder(path):
    from tvd_smb_task_delivery import is_local_folder
    return is_local_folder(path)


def _smb_spool_root(deps):
    data_dir = getattr(deps, "data_dir", None)
    if data_dir is None:
        validator = getattr(deps, "validate_smb_destination", None)
        owner = getattr(validator, "__self__", None)
        data_dir = getattr(owner, "data_dir", None)
    if data_dir is None:
        from tg_video_dl import DATA_DIR
        data_dir = DATA_DIR
    raw = pathlib.Path(data_dir).expanduser().resolve() / "smb-spool"
    root, error = deps.resolve_runtime_folder(str(raw), create=True)
    if error:
        raise ValueError(error)
    if not _is_local_folder(root):
        raise ValueError("private_spool_unavailable")
    return pathlib.Path(root)


def _download_root(deps):
    raw = (deps.config() or {}).get("download_root") or deps.default_download_root
    return pathlib.Path(str(raw)).expanduser().resolve()


def _inside(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _task_spool(task, deps):
    raw = task.get("folder")
    if not isinstance(raw, str) or not raw:
        raise ValueError("missing_task_spool")
    folder = pathlib.Path(raw).expanduser().resolve()
    expected = (_smb_spool_root(deps) / str(task.get("id"))).resolve()
    if folder != expected or not _is_local_folder(folder):
        raise ValueError("spool_identity_mismatch")
    if _inside(folder, _download_root(deps)):
        raise ValueError("spool_inside_download_root")
    return folder


def _prepare_task_spool(root, task_id, deps):
    expected = (pathlib.Path(root) / task_id).resolve()
    folder, error = deps.resolve_runtime_folder(str(expected),
                                               create=True)
    if error:
        raise ValueError(error)
    if pathlib.Path(folder).resolve() != expected or not _is_local_folder(folder):
        raise ValueError("spool_identity_mismatch")
    return pathlib.Path(folder)


def _item_renames(keys, default_source):
    """Validate requested names before creating folders, tasks or workers."""
    renames = {}
    for key in keys:
        if not isinstance(key, dict):
            continue
        raw = key.get("rename")
        if raw in (None, ""):
            continue
        if type(raw) is not str:
            raise ValueError("invalid_rename")
        name = taskport.validate_media_name(raw.strip())
        item_key = (key.get("src", default_source), int(key["mid"]))
        if item_key in renames:
            raise ValueError("duplicate_rename")
        renames[item_key] = name
    return renames


def _apply_item_renames(items, renames, default_source):
    # Keep original names until local completion or SMB delivery. This must
    # not touch existing files in a custom folder while preparing a batch.
    for item in items:
        key = (item.get("src", default_source), item.get("msg"))
        name = renames.get(key)
        if name is None or name == item.get("name"):
            continue
        item["rename"] = name


def _validate_desktop_custom_folder(folder, deps):
    if getattr(deps, "runtime_mode", "") != "desktop":
        return str(folder)
    validator = getattr(deps, "validate_custom_folder", None)
    if not callable(validator):
        raise ValueError("custom_folder_unavailable")
    validated = validator(str(folder))
    if not isinstance(validated, (str, pathlib.Path)):
        raise ValueError("custom_folder_unavailable")
    return str(validated)


def _validate_smb_task(task, deps):
    destination = task.get("smb_destination")
    if destination is None:
        return None
    validator = getattr(deps, "validate_smb_destination", None)
    if not callable(validator):
        raise ValueError(_SMB_DESTINATION_ERROR)
    normalized = validator(destination)
    if not isinstance(normalized, dict) or normalized != destination:
        raise ValueError(_SMB_DESTINATION_ERROR)
    _task_spool(task, deps)
    store = _smb_store(deps)
    from tvd_smb_task_delivery import _scan_origin, resolve_delivery
    if _scan_origin(task) and store is None:
        raise ValueError("scan_destination_not_allowed")
    if store is not None:
        deliver = resolve_delivery(store, task, source_loader=getattr(deps, "load_task", None))
        if not callable(deliver):
            raise ValueError(_SMB_DESTINATION_ERROR)
    return normalized


def _preflight_smb_task(task, deps, sess=None):
    destination = _validate_smb_task(task, deps)
    if destination is None:
        return None
    if sess is not None:
        if (getattr(sess, "task_id", None) != task.get("id")
                or getattr(sess, "task", None) is not task):
            raise ValueError("session/task mismatch")
    return destination


def _attach_smb_delivery(task, deps, sess):
    """Best-effort prebinding; the run wrapper remains the final fail-closed gate."""
    if task.get("smb_destination") is None or sess is None:
        return
    store = _smb_store(deps)
    if store is None:
        return
    try:
        from tvd_smb_task_delivery import resolve_delivery
        deliver = resolve_delivery(store, task, source_loader=getattr(deps, "load_task", None))
    except (OSError, ValueError, TypeError, ImportError):
        return
    if callable(deliver):
        sess.smb_delivery = deliver


def search_worker(job_id, cancel_event, channel_name, ref_mid, params, *, deps):
    """搜索作业 daemon 线程（仿 t45_demo 范式）：协程提交到
    engine.loop 消费 stream；任何异常兜底为作业 error，绝不带崩进程
    （cancelled 终态已由 request_cancel 原子置位并直发，registry 对
    终态 update 静默拒绝，兜底只对未终态生效）。

    N-03：preview_cancel 会 task.cancel() 打断在途请求，fut.result()
    因此抛 concurrent.futures.CancelledError——按 cancelled 收口，
    不再误记为 error。deps.flood_error（Telethon 主动抛出的限流）在
    本线程切片等待并透出剩余秒数，等待期间取消同样 1 秒内生效。"""
    try:
        fut = asyncio.run_coroutine_threadsafe(
            deps.search_coro(job_id, cancel_event, channel_name,
                              ref_mid, params),
            deps.engine.loop)
        fut.result()
    except concurrent.futures.CancelledError:
        deps.jobs.update(job_id, state="cancelled")
    except deps.flood_error as e:
        secs = max(0, int(getattr(e, "seconds", 0) or 0))
        if not deps.search_flood_wait(job_id, cancel_event, secs):
            return
        # 等待结束不重跑整个扫描（partial 结果会错位），
        # 明确失败并给出可重试文案。
        deps.jobs.update(
            job_id, state="error", phase="flood",
            phase_detail=f"已等待 {secs} 秒",
            error=f"Telegram 限流：已等待 {secs} 秒，请稍后重试")
    except Exception as e:  # noqa: BLE001 - worker 线程兜底
        deps.logger.warning("search worker 异常 job=%s", job_id,
                          exc_info=True)
        info = deps.friendly_error(e, scope="search")
        deps.jobs.update(job_id, state="error",
                         phase="error",
                         phase_detail=info["message"],
                         error=info["message"])
    finally:
        deps.search_tasks.pop(job_id, None)


def search_flood_wait(job_id, cancel_event, seconds, *, deps):
    """N-03：FloodWait 的可中断等待（worker 线程，1 秒切片）。

    phase 置 flood、phase_detail 透出剩余秒数（JobRegistry 12 字段
    契约不变，不新增键）；cancel_event 置位可在 1 秒内收敛 cancelled。
    返回 False 表示等待期间被取消。"""
    deadline = time.monotonic() + max(0, int(seconds or 0))
    while True:
        if cancel_event.is_set():
            deps.jobs.update(job_id, state="cancelled")
            return False
        remain = deadline - time.monotonic()
        deps.jobs.update(job_id, phase="flood",
                         phase_detail=f"剩余 {max(0, int(remain))} 秒")
        if remain <= 0:
            return True
        time.sleep(min(1.0, remain))


async def search_coro(job_id, cancel_event, channel_name, ref_mid, params, *, deps):
    """搜索作业协程（跑在 engine.loop）：消费 stream、按节流推
    search_items、终帧收敛，然后置 done。作业存储每帧并入
    _search_previews（cancelled 后已到达部分仍可建任务）。"""
    p = dict(params)
    p.pop("channel", None)
    scan_info = p.pop("scan_group_info", None)
    scan_item_keys = set(scan_info["item_keys"]) if scan_info else set()
    scan_content_keys = set(scan_info["content_keys"]) if scan_info else set()

    def _in_task(record):
        if not scan_info:
            return None
        key = (record.get("src", deps.default_source), record["msg"].id)
        return (key in scan_item_keys
                or scan_content_key(record) in scan_content_keys)
    # N-03：登记在途 Task，preview_cancel 可立即 cancel 打断网络等待。
    task = asyncio.current_task()
    if task is not None:
        deps.search_tasks[job_id] = task
    if cancel_event.is_set():
        deps.jobs.update(job_id, state="cancelled")
        return
    # 2.3「更宽上下文命名」开关（与 deep_scan 同款布尔词表解析）
    name_wide = str(p.get("name_wide", "")).strip().lower() in (
        "1", "true", "yes", "y", "on")
    job0 = deps.jobs.snapshot(job_id) or {}
    t0 = float(job0.get("created_ts", time.time()))
    items_seq = []       # 已到达序列化 item（按到达序，键唯一）
    with deps.preview_lock:
        state = deps.search_event_state.get(job_id)
        if state is not None:
            state["items"] = items_seq
    pushed_n = 0         # 已 WS 下发条数（items_seq 前缀长度）
    last_push = 0.0
    first_sent = False

    def _absorb(recs):
        """items 帧落地：并入作业存储与遗留全局映射（增量刷新，
        锁只包临界区，内存操作极短）。"""
        fresh = []
        with deps.preview_lock:
            store = deps.search_previews.setdefault(job_id, {})
            for r in recs:
                key = (r.get("src", deps.default_source), r["msg"].id)
                if key in store:
                    continue
                store[key] = r
                deps.preview()[key] = r
                fresh.append(r)
        fresh_items = [
            deps.search_item_of(
                r, p.get("query", ""), name_wide, _in_task(r))
            for r in fresh
        ]
        with deps.preview_lock:
            items_seq.extend(fresh_items)
        return len(fresh)

    def _maybe_push():
        """WS 节流：首帧（≥40 条或启动 ≥2.0s 且 ≥1 条）先到即发；
        其后追加帧满足距上一帧 ≥0.5s 或新增 ≥40 条。"""
        nonlocal pushed_n, last_push, first_sent
        n = len(items_seq)
        if n <= pushed_n:
            return
        now = time.time()
        if not first_sent:
            if ((n - pushed_n) >= deps.first_items
                    or (now - t0 >= deps.first_secs)):
                deps.search_push(
                    job_id, {"items": items_seq[:n]})
                pushed_n, last_push, first_sent = n, now, True
            return
        if ((now - last_push) >= deps.interval
                or (n - pushed_n) >= deps.delta_items):
            deps.search_push(job_id, {"items": items_seq[pushed_n:n]})
            pushed_n, last_push = n, now

    deps.jobs.update(job_id, state="running", phase="server_search",
                     phase_detail="搜索作业启动", total=0)
    entity = None
    stream = deps.scan_search_stream(job_id, p, cancel_event)
    if stream is None:
        client = deps.client()
        # Bind thumbnail records only to the actual search client, and only
        # if it still matches the initiating preview's account. A session swap
        # or synthetic stream does not create an eligible thumbnail binding.
        with deps.preview_lock:
            state = deps.search_event_state.get(job_id)
            if type(state) is dict and client is not None and state.get("thumbnail_initial_client") is client:
                state["thumbnail_record_client"] = client
        entity = await client.get_entity(channel_name)
        if ref_mid is not None and not scan_info:
            # A message link is one lookup, not a channel history query.
            async def permalink_stream():
                records = []
                if not cancel_event.is_set():
                    msg = await client.get_messages(entity, ids=ref_mid)
                    if (getattr(msg, "id", None) == ref_mid
                            and not cancel_event.is_set()
                            and deps.is_video_message(msg)):
                        start = _parse_date(p.get("date_from"))
                        end = _parse_date(p.get("date_to"))
                        if end is not None:
                            end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
                        if (_date_in_range(getattr(msg, "date", None), start, end)
                                and _duration_in_range(
                                    _document_duration(getattr(msg, "document", None)),
                                    p.get("min_duration"), p.get("max_duration"))):
                            records.append(deps.make_record(msg, deps.default_source))
                yield {"kind": "done", "records": records,
                       "meta": {"permalink": True}}

            stream = permalink_stream()
        else:
            stream = deps.search_videos_stream(client, entity, p,
                                               cancel=cancel_event)
    async for ev in stream:
        kind = ev["kind"]
        if kind == "progress":
            detail = (f"已扫描 {ev['scanned']} 条"
                      f" · 已匹配 {ev['matched']} 条")
            if ev.get("earliest"):
                detail += f" · 最早 {ev['earliest']}"
            deps.jobs.update(job_id, phase=ev["phase"],
                             phase_detail=detail,
                             done=len(items_seq), total=0)
            # T19f-E：内核 items 帧稀疏（仅 _flush 非空才 yield），
            # progress 帧每消息一条；若早到少量匹配后只剩 progress，
            # 「≥2.0s 且 ≥1 条」首帧规则在 items 节拍上永不触发，
            # 匹配项滞留到 done 终帧才下发（前端流式行空转）。progress
            # 节拍同评估 _maybe_push 使首帧/追加帧即时下发（幂等：
            # 无新增条目时 n<=pushed_n 直接返回）。
            _maybe_push()
        elif kind == "items":
            _absorb(ev["items"])
            _maybe_push()
        elif kind == "done":
            if cancel_event.is_set():
                # T57：取消竞态收口 cancelling→cancelled（真终态由
                # 本收尾驱动，不再依赖 request_cancel 提前钉死）
                deps.jobs.update(job_id, state="cancelled")
                return
            records, meta = ev["records"], ev["meta"]
            title = (getattr(entity, "title", None) if entity is not None
                     else None) or channel_name
            # gui 层附加键（与 permalink 同性质，内核 meta 不产）：
            # 旧 preview 响应承载的 title 改经终帧 meta 下发
            meta["title"] = title
            final_store = {
                (r.get("src", deps.default_source), r["msg"].id): r
                for r in records}
            final_items = [deps.search_item_of(r, p.get("query", ""),
                                                name_wide, _in_task(r))
                           for r in records]
            if scan_info:
                meta["in_task_count"] = sum(
                    1 for item in final_items if item.get("in_task"))
            with deps.preview_lock:
                deps.search_previews[job_id] = final_store
                deps.replace_preview(dict(final_store))
                state = deps.search_event_state.get(job_id)
                if state is not None:
                    state["items"] = final_items
                    state["meta"] = dict(meta)
                    state["title"] = str(title)
                    state["final"] = True
            # 终帧必须先于 done 突变的 job_update（同一协程内顺序调用）
            deps.search_push(
                job_id, {"items": final_items, "meta": meta,
                         "final": True})
            deps.jobs.update(job_id, state="done", phase="filter",
                             phase_detail=f"共 {len(records)} 条",
                             done=len(records), total=len(records))
            return
    # T57：搜索流被取消时内核生成器直接 return（不发 done），
    # async for 提前结束——作业此时停在 cancelling，必须由本侧
    # 收口真终态 cancelled，否则卡片永挂取消中
    if cancel_event.is_set():
        deps.jobs.update(job_id, state="cancelled")


def dl_worker(job_id, cancel_event, task_id, task, sess, lazy_statuses, *, deps, client=None):
    """download 作业 daemon 线程（仿 _search_worker 范式）：run_
    download_session 提交到 engine.loop，按返回 status 收口
    done/cancelled/error（错误文案透传）；线程兜底 except 同样
    error（type+msg 透传，禁裸 print 吞错）；finally 清双向映射
    （取消 watcher 据此退出）。registry 对已 cancelled 终态的
    update 静默拒绝——取消竞态由 request_cancel 原子置位兜底。"""
    _attach_smb_delivery(task, deps, sess)
    try:
        fut = asyncio.run_coroutine_threadsafe(
            deps.run_download_session(
                client if client is not None else deps.client(), task, sess, gui={},
                lazy_statuses=lazy_statuses),
            deps.engine.loop)
        result = fut.result()
    except Exception as e:  # noqa: BLE001 - worker 线程兜底
        deps.logger.warning("download worker 异常 job=%s", job_id,
                         exc_info=True)
        info = deps.friendly_error(e, scope="download")
        result = {"status": "error",
                  "error": info["message"]}
    result = result or {}
    status = result.get("status", "error")
    if status == "done":
        state, phase = "done", "done"
    elif status == "aborted":
        state, phase = "cancelled", "aborted"
    else:
        state, phase = "error", "error"
    # 终态细节优先取墓碑快照的 phase_detail（内核拼装的同源文本），
    # 过期/缺失时退化为 phase_text
    detail = ""
    ent = deps.get_session_tombstone(task_id)
    if isinstance(ent, tuple) and isinstance(ent[0], dict):
        detail = ent[0].get("phase_detail", "")
    if not detail:
        detail = deps.phase_text(phase)
    err = result.get("error", "") if status == "error" else ""
    deps.jobs.update(job_id, state=state, phase=phase,
                     phase_detail=detail, error=err)
    with deps.dl_lock:
        deps.dl_jobs.pop(job_id, None)
        if deps.dl_tasks.get(task_id) == job_id:
            deps.dl_tasks.pop(task_id, None)


def start_dl_cancel_watcher(job_id, cancel_event, task_id, *, deps):
    """download 作业取消 watcher：cancel_event 置位 → 对 live 会话
    request_abort()（job_cancel 与 abort_task 等效）；映射消失（worker
    收口）后退出。search/t45_demo 不挂 watcher（T45/T48 零回归）。"""
    def _watch():
        while True:
            cancel_event.wait(0.5)
            with deps.dl_lock:
                if deps.dl_tasks.get(task_id) != job_id:
                    return
                if cancel_event.is_set():
                    sess = deps.get_active_session(task_id)
                    if sess is not None:
                        sess.request_abort()
                    return

    threading.Thread(target=_watch, daemon=True,
                     name="dl-cancel-" + job_id).start()


def move_worker(job_id, task_id, new_path, *, deps):
    """move_folder 作业 daemon 线程（T50）：重新加载最新任务对象
    （不用请求线程的旧副本），progress 闭包转 jobs.update；调
    deps.change_folder（唯一搬运实现）——ok → done 终帧并记日志，
    fail → error 终帧 + 完整清单入日志；兜底 except 同样 error 终帧，
    线程绝不裸崩；finally 清 _move_tasks 映射并核对终帧已发。"""
    try:
        t = deps.load_task(task_id)
        if t is None:
            deps.jobs.update(job_id, force=True, state="error",
                             phase="error", phase_detail="移动失败",
                             error="任务不存在")
            return
        cell = {"total": 0, "bytes_total": 0}
        last = {"done": -1}

        def _cb(done, total, bytes_done, bytes_total, name):
            try:
                cell["total"] = total
                cell["bytes_total"] = bytes_total
                # 钉死格式：文件进行中 "[i/n] 文件名"（i 从 1 起，
                # 文件开始/分块帧 done==上一完成数 → i=done+1）；
                # 完成帧 done 前进 → i=done。开工帧 name 为空。
                if name:
                    i = done + 1 if done == last["done"] else done
                    detail = f"[{i}/{total}] {name[:80]}"
                else:
                    detail = "准备移动…"
                last["done"] = done
                deps.jobs.update(job_id, done=done, total=total,
                                 bytes_done=bytes_done,
                                 bytes_total=bytes_total,
                                 phase_detail=detail)
            except Exception:
                pass

        r = deps.change_folder(t, new_path, move_files=True,
                              progress=_cb)
        if r.get("ok"):
            n = int(cell["total"] or 0)
            deps.jobs.update(job_id, force=True, state="done",
                             phase="done",
                             phase_detail=f"已完成（共 {n} 个文件）",
                             done=n, total=n,
                             bytes_done=cell["bytes_total"],
                             bytes_total=cell["bytes_total"])
            deps.logger.info(
                "move_folder 完成 job=%s task=%s moved=%d skipped=%d"
                " moved清单=%s skipped清单=%s",
                job_id, task_id, len(r.get("moved") or []),
                len(r.get("skipped") or []),
                r.get("moved"), r.get("skipped"))
        else:
            deps.jobs.update(job_id, force=True, state="error",
                             phase="error", phase_detail="移动失败",
                             error=r.get("error", ""))
            deps.logger.warning(
                "move_folder 失败 job=%s task=%s error=%s moved=%s"
                " pending=%s", job_id, task_id, r.get("error", ""),
                r.get("moved"), r.get("pending"))
    except Exception as e:  # noqa: BLE001 - worker 线程兜底
        deps.logger.warning("move_folder worker 异常 job=%s", job_id,
                         exc_info=True)
        deps.jobs.update(job_id, force=True, state="error",
                         phase="error", phase_detail="移动失败",
                         error=f"{type(e).__name__}: {e}")
    finally:
        with deps.move_lock:
            deps.move_tasks.pop(task_id, None)
        snap = deps.jobs.snapshot(job_id)
        if (snap is not None
                and snap.get("state") not in ("done", "error",
                                              "cancelled")):
            # 终帧未达兜底（正常路径不可达）：补发 error 终帧
            deps.jobs.update(job_id, force=True, state="error",
                             phase="error", phase_detail="移动失败",
                             error="移动作业未正常收口")


def scan_worker(job_id, cancel_event, task_id, params, *, deps):
    """scan_append 作业 daemon 线程（仿 _search_worker/_move_worker）：
    协程提交到 engine.loop 消费 stream；异常兜底为 job error（文案含
    已追加数）；finally 仿 _move_worker 清 _scan_tasks 占位并做终态
    未达兜底。绝不裸崩进程。"""
    try:
        fut = asyncio.run_coroutine_threadsafe(
            deps.scan_coro(job_id, cancel_event, task_id, params),
            deps.engine.loop)
        fut.result()
    except Exception as e:  # noqa: BLE001 - worker 线程兜底
        deps.logger.warning("scan worker 异常 job=%s", job_id, exc_info=True)
        snap = deps.jobs.snapshot(job_id) or {}
        added = snap.get("done", 0)
        info = deps.friendly_error(e, scope="scan")
        err_msg = f"已追加 {added} 条后暂停：{info['message']}"
        deps.jobs.update(job_id, force=True, state="error",
                         phase="error", phase_detail="追加扫描失败",
                         error=err_msg)
    finally:
        with deps.scan_lock:
            deps.scan_tasks.pop(task_id, None)
        snap = deps.jobs.snapshot(job_id)
        if (snap is not None
                and snap.get("state") not in ("done", "error",
                                              "cancelled")):
            added = snap.get("done", 0)
            info = deps.friendly_error(
                RuntimeError("扫描未正常收口"), scope="scan")
            deps.jobs.update(job_id, force=True, state="error",
                             phase="error", phase_detail="追加扫描失败",
                             error=f"已追加 {added} 条后暂停：{info['message']}")


async def scan_coro(job_id, cancel_event, task_id, params, *, deps):
    """scan_append 作业协程（跑在 engine.loop）：消费 stream、
    每批重读任务→过滤真新增→append_records 落盘→节流推增量帧
    （task-item 8 键 msg 形）；终帧先于 done job_update；取消竞态
    按 preview 同构处理。"""
    p = dict(params)
    t0 = time.time()
    added_total = 0
    skipped_dup = 0
    items_seq = []       # 已追加条目的序列化（按到达序，键唯一）
    pushed_n = 0         # 已 WS 下发条数
    last_push = 0.0
    first_sent = False

    def _maybe_push():
        """WS 节流（沿用 SEARCH_WS_* 常量）。"""
        nonlocal pushed_n, last_push, first_sent
        n = len(items_seq)
        if n <= pushed_n:
            return
        now = time.time()
        if not first_sent:
            if ((n - pushed_n) >= deps.first_items
                    or (now - t0 >= deps.first_secs)):
                deps.search_push(
                    job_id, {"items": list(items_seq[:n])})
                pushed_n, last_push, first_sent = n, now, True
            return
        if ((now - last_push) >= deps.interval
                or (n - pushed_n) >= deps.delta_items):
            deps.search_push(
                job_id, {"items": list(items_seq[pushed_n:n])})
            pushed_n, last_push = n, now

    deps.jobs.update(job_id, state="running", phase="server_search",
                     phase_detail="追加扫描启动", total=0)
    # 任务对象每批重读（缩小并发丢更新窗口）
    t = deps.load_task(task_id)
    if t is None or t.get("id") != task_id:
        deps.jobs.update(job_id, force=True, state="error",
                         phase="error", phase_detail="追加扫描失败",
                         error="任务不存在")
        return
    channel = t["channel"]
    entity = await deps.client().get_entity(channel)
    async for ev in deps.search_videos_stream(deps.client(), entity, p,
                                              cancel=cancel_event):
        kind = ev["kind"]
        if kind == "progress":
            detail = (f"已扫描 {ev['scanned']} 条"
                      f" · 已匹配 {ev['matched']} 条"
                      f" · 已追加 {added_total} 条")
            deps.jobs.update(job_id, phase=ev["phase"],
                             phase_detail=detail,
                             done=added_total, total=0)
            # T19f-E：与 _search_coro 同款——progress 节拍同评估
            # _maybe_push，防 items 帧稀疏时已追加条目滞留到终帧
            _maybe_push()
        elif kind == "items":
            # 每批重读任务对象（获取最新已落盘条目）
            t = deps.load_task(task_id)
            if t is None or t.get("id") != task_id:
                deps.jobs.update(
                    job_id, force=True, state="error",
                    phase="error", phase_detail="追加扫描失败",
                    error=f"已追加 {added_total} 条后任务丢失")
                return
            # 用 item_key + (name,size) 集合过滤本批真新增候选
            exist_keys = {deps.item_key(ti) for ti in t["items"]}
            exist_content = {value for ti in t["items"]
                             if (value := scan_content_key(ti)) is not None}
            fresh_recs = []
            for r in ev["items"]:
                k = (r.get("src", deps.default_source), r["msg"].id)
                value = scan_content_key(r)
                if k in exist_keys or value in exist_content:
                    skipped_dup += 1
                    continue
                fresh_recs.append(r)
                exist_keys.add(k)
                if value is not None:
                    exist_content.add(value)
            if fresh_recs:
                before_n = len(t["items"])
                added = deps.append_records(t, fresh_recs)
                added_total += added
                for ti in t["items"][before_n:]:
                    items_seq.append(ti)
                _maybe_push()
        elif kind == "done":
            if cancel_event.is_set():
                # T57：取消竞态收口 cancelling→cancelled
                deps.jobs.update(job_id, state="cancelled")
                return
            records, meta = ev["records"], ev["meta"]
            max_mid = max(
                [int(r["msg"].id) for r in records
                 if r.get("src", deps.default_source) == deps.default_source],
                default=0,
            )
            if max_mid > 0:
                t_cur = deps.load_task(task_id)
                if t_cur is not None and max_mid > int(t_cur.get("last_msg_id") or 0):
                    t_cur["last_msg_id"] = max_mid
                    deps.save_task(t_cur)
            meta["added"] = added_total
            meta["skipped_dup"] = skipped_dup
            meta["n_matched"] = len(records)
            # 终帧必须先于 done 的 job_update（同一协程内顺序调用）
            deps.search_push(
                job_id, {"items": [], "meta": meta, "final": True})
            deps.jobs.update(job_id, state="done", phase="filter",
                             phase_detail=f"已追加 {added_total} 条",
                             done=added_total, total=0)
            return
    # T57：扫描流被取消时生成器直接 return（不一致 done），
    # async for 提前结束——收口 cancelling→cancelled，防卡片永挂取消中
    if cancel_event.is_set():
        deps.jobs.update(job_id, state="cancelled")



def start_download_impl(channel, title, keys, parallel, folder="", job_id="",
                        query="", name_wide="", scan=None, destination=None,
                        renames=None, folder_name=None, dedup=None, acct_pref=None,
                        *, deps, agent=None):
    if acct_pref is not None and acct_pref not in ("auto", "main", "alt1"):
        return {"ok": False, "error": "Invalid account preference."}
    preview_filters = {}
    dedup_records = None
    if dedup is not None:
        # New UI contract: snapshot one explicit job only. No fallback to the
        # legacy global preview, and no directory/worker side effects first.
        try:
            if type(job_id) is not str or not job_id:
                raise InvalidDedupSelection("invalid_preview")
            with deps.preview_lock:
                state = (getattr(deps, "search_event_state", None) or {}).get(job_id)
                if type(state) is not dict:
                    raise InvalidDedupSelection("invalid_preview")
                pool = dict(deps.search_previews.get(job_id) or {})
                snapshot = dict(state)
                snapshot["items"] = [dict(item) if type(item) is dict else item
                                     for item in state.get("items") or ()]
                snapshot["params"] = dict(state.get("params") or {})
                preview_filters = snapshot["params"]
            dedup_records = verify_selection(
                dedup, job_id=job_id, channel=channel, scan=scan, keys=keys,
                pool=pool, state=snapshot)
        except (InvalidDedupSelection, TypeError, ValueError, KeyError, AttributeError):
            return {"ok":False,"code":"preview_dedup_changed",
                    "error":"Preview selection changed. Search again or review the selected videos."}

    if folder_name is not None:
        if scan is not None or (destination is None and not folder):
            return {"ok": False, "error": "Invalid custom folder name."}
        if type(folder_name) is not str or len(folder_name) > 80 or folder_name != folder_name.strip():
            return {"ok": False, "error": "Invalid custom folder name."}
        try:
            if folder_name:
                taskport.validate_media_name(folder_name)
        except (TypeError, ValueError):
            return {"ok":False,"error":"Invalid custom folder name."}
    if destination is not None and str(folder or "").strip():
        return {
            "ok": False,
            "error": "Local folder and SMB destination cannot be combined.",
        }
    if renames is None or destination is None:
        try:
            item_renames = _item_renames(keys, deps.default_source)
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": ("Invalid SMB file name." if destination is not None
                                           else "Invalid file name.")}
    else:
        # Older desktop SMB callers pass the name map separately.
        if not isinstance(renames, dict):
            return {"ok": False, "error": "Invalid SMB file name."}
        try:
            item_renames = {
                (src, int(mid)): taskport.validate_media_name(name.strip())
                for (src, mid), name in renames.items()
                if type(src) is str and type(mid) is int
                and type(name) is str and name.strip()
            }
        except (AttributeError, KeyError, TypeError, ValueError):
            return {"ok": False, "error": "Invalid SMB file name."}
    if scan is not None and destination is not None:
        return {
            "ok": False,
            "error": "SMB destination is not available for scan-new batches.",
        }
    if scan is not None and _scan_destination_present(scan):
        return {
            "ok": False,
            "error": "SMB destination is not available for scan-new batches.",
        }
    custom_folder = folder if isinstance(folder, str) else ""
    if destination is None and scan is None and custom_folder:
        try:
            folder = _validate_desktop_custom_folder(custom_folder, deps)
        except (OSError, ValueError, TypeError):
            return {"ok": False, "error": "Local folder is unavailable."}
    smb_destination = None
    if destination is not None:
        validator = getattr(deps, "validate_smb_destination", None)
        if not callable(validator):
            return {"ok": False, "error": _SMB_DESTINATION_ERROR}
        try:
            smb_destination = validator(destination)
        except (OSError, ValueError, TypeError):
            return {"ok": False, "error": _SMB_DESTINATION_ERROR}
        if not isinstance(smb_destination, dict):
            return {"ok": False, "error": _SMB_DESTINATION_ERROR}
    if dedup_records is not None:
        # Use the already authorized record snapshot, not a second mutable
        # lookup. No failed representative is automatically substituted.
        todo = dedup_records
    else:
        # Preserve the absent-job legacy flow only. An explicit stale job
        # or missing event state cannot select records from a global preview.
        if job_id:
            if type(job_id) is not str:
                return {"ok":False,"error":"Preview selection unavailable."}
            with deps.preview_lock:
                pool_map = dict(deps.search_previews.get(job_id) or {})
                event_state = (getattr(deps,"search_event_state",None) or {}).get(job_id)
                if isinstance(event_state, dict) and isinstance(event_state.get("params"), dict):
                    preview_filters = dict(event_state["params"])
            if not pool_map or type(event_state) is not dict or event_state.get("channel") != channel:
                return {"ok":False,"error":"Preview selection unavailable."}
        else:
            with deps.preview_lock:
                pool_map = dict(deps.preview())
        todo = []
        for k in keys:
            src = k.get("src", deps.default_source)
            rec = pool_map.get((src, int(k["mid"])))
            if rec is not None:
                todo.append(rec)
    if not todo:
        return {"ok": False, "error": "没有选择视频"}
    skipped_in_task = 0
    if scan:
        source_task = deps.load_task(scan.get("scan_task_id"))
        if source_task is None or source_task.get("id") != scan.get("scan_task_id"):
            return {"ok": False, "error": "扫新来源任务不存在",
                    "skipped_in_task": 0}
        inherits_smb = "smb_destination" in source_task
        if inherits_smb and not scan.get("scan_token"):
            return {"ok": False, "error": "扫新令牌已失效或属于其它逻辑库，请重新扫新",
                    "skipped_in_task": 0}
        info = deps.scan_group_info(source_task)
        token_error = deps.validate_scan_token(
            scan.get("scan_token"), info)
        if token_error:
            return {"ok": False, "busy": True, "error": token_error,
                    "skipped_in_task": 0}
        if scan.get("scan_token"):
            scan["_token_verified"] = True
        if inherits_smb:
            # The destination is taken exclusively from the persisted source,
            # after the group token is verified. No caller override is allowed.
            try:
                smb_destination = _validate_smb_task(source_task, deps)
                if not isinstance(smb_destination, dict):
                    raise ValueError(_SMB_DESTINATION_ERROR)
            except (OSError, ValueError, TypeError, KeyError, ImportError):
                return {"ok":False,"error":_SMB_DESTINATION_ERROR,"skipped_in_task":0}
        before = len(todo)
        todo = [rec for rec in todo
                if (rec.get("src", deps.default_source), rec["msg"].id)
                not in info["item_keys"]]
        skipped_in_task = before - len(todo)
        if not todo:
            return {
                "ok": False,
                "error": "所选视频均已在任务中，无需重复创建",
                "skipped_in_task": skipped_in_task,
            }
        params_in = dict(scan.get("params") or {})
        scan_date = str(params_in.get("scan_date")
                        or time.strftime("%Y-%m-%d"))
        if inherits_smb:
            # Persist the server-selected source/group, not caller-supplied
            # metadata. On restart the source will be checked again.
            scan_date = time.strftime("%Y-%m-%d")
            params_in.update({"scan_task_id":source_task["id"],
                              "scan_base_title":info["base_title"],
                              "scan_date":scan_date})
        channel = info["channel"]
        title = info["base_title"] + " · 扫新 " + scan_date
        folder = info["folder"]
    spool_root = None
    if smb_destination is not None:
        try:
            spool_root = _smb_spool_root(deps)
        except (OSError, ValueError, TypeError):
            return {"ok": False, "error": _SMB_DESTINATION_ERROR}
        folder_dest = spool_root
    else:
        if not folder:
            raw_root = deps.config().get("download_root") or str(
                deps.default_download_root
            )
        else:
            raw_root = folder
        root, folder_error = deps.resolve_runtime_folder(
            raw_root, create=True
        )
        if folder_error:
            return {"ok": False, "error": folder_error}
        if scan or folder_name == "":
            folder_dest = root
        elif folder_name is not None:
            folder_dest = root / folder_name
            try:
                if taskport.is_reparse_point(folder_dest):
                    return {"ok":False,"error":"Local folder is unavailable."}
            except (OSError,ValueError):
                return {"ok":False,"error":"Local folder is unavailable."}
        else:
            safe = "".join(
                c for c in (title or channel) if c not in '\\/:*?"<>|').strip()
            folder_dest = root / (safe or "channel")
        # N-01：父目录可进入但子目录不可写时 mkdir 会抛 PermissionError，
        # 这里与 _resolve_runtime_folder 同语义收敛为业务错误（不再冒到
        # /rpc 变 HTTP 500）。
        try:
            folder_dest.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return {"ok": False,
                    "error": f"目录不可用：{type(e).__name__}: {e}"}

    if smb_destination is not None and scan is None and folder_name:
        ensure = getattr(deps, "ensure_smb_folder", None)
        if not callable(ensure):
            return {"ok": False, "error": _SMB_DESTINATION_ERROR}
        parent = smb_destination["subdir"]
        expected = "/".join(filter(None, (parent, folder_name)))
        try:
            from tvd_smb import normalize_smb_subdir
            if len(expected) > 240 or normalize_smb_subdir(expected) != expected:
                return {"ok":False,"error":"Invalid custom folder name."}
            result = ensure(smb_destination["id"], parent, folder_name)
            if not isinstance(result, dict) or not result.get("ok") or (
                result.get("id"),result.get("path")) != (smb_destination["id"],expected):
                return {"ok":False,"error":"Could not prepare the SMB download folder."}
            smb_destination = dict(smb_destination, subdir=expected)
        except (OSError, ValueError, TypeError, ImportError):
            return {"ok":False,"error":"Could not prepare the SMB download folder."}
    task_items = [deps.make_task_item(r) for r in todo]
    _apply_item_renames(task_items, item_renames, deps.default_source)
    task_params = {
        "parallel": max(1, min(int(parallel), 8)),
        "query": str(query or ""),
        "name_wide": str(name_wide or ""),
    }
    # Keep only reusable criteria from this job's snapshot. A new library
    # must never inherit scan authority, a destination, or a date watermark.
    if not scan:
        for key in ("mode", "scope", "sort", "limit", "min_mb", "max_mb",
                    "deep_scan", "min_duration", "max_duration"):
            if type(preview_filters.get(key)) in (str, int, float, bool):
                task_params[key] = preview_filters[key]
    if scan:
        params_in.pop("scan_token", None)
        for key in deps.scan_param_whitelist():
            if key in params_in:
                task_params[key] = params_in[key]
        task_params["parallel"] = max(1, min(int(parallel), 8))
    if acct_pref in ("main", "alt1"):
        task_params["acct_pref"] = acct_pref
    tasks = deps.build_task_dicts(
        channel, title, task_params, str(folder_dest), task_items,
    )
    if smb_destination is not None:
        for task in tasks:
            task["smb_destination"] = dict(smb_destination)
            try:
                task["folder"] = str(
                    _prepare_task_spool(spool_root, task["id"], deps))
            except (OSError, ValueError, TypeError):
                return {"ok": False, "error": _SMB_DESTINATION_ERROR}
    if scan:
        max_mid = max(
            [int(rec["msg"].id) for rec in todo
             if rec.get("src", deps.default_source) == deps.default_source],
            default=0,
        )
        for task in tasks:
            if max_mid > 0:
                task["last_msg_id"] = max_mid
    if scan and smb_destination is not None:
        try:
            for task in tasks:
                _preflight_smb_task(task, deps)
        except (OSError, ValueError, TypeError, ImportError):
            return {"ok":False,"error":_SMB_DESTINATION_ERROR}
    if agent and (not tasks or not agent.reserve(tasks[0]["id"])):
        return {"ok": False, "error": "Session expired."}
    result = create_task_group(
        tasks, create_task=deps.create_task, delete_task=deps.delete_task)
    if not result["ok"]:
        return result
    n_split = len(tasks)

    # 只自动开始第 1 个任务；拆分后的其余任务保存在任务库，
    # 由用户按需点"继续下载"，避免同时建立过多连接
    first = tasks[0]
    if agent:
        agent.saved(first["id"])
    first_todo = records_for_task(first, todo, deps.default_source)

    # T49：同步段（选记录/makedirs/save_task 先落盘）全部完成后才
    # 建 download 作业（占位-实例 1:1）——open 纯内存动作即刻注册，
    # 点"开始"后轮询立刻可见 preparing。
    try:
        planned = deps.build_planned(first, first_todo, None)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        _preflight_smb_task(first, deps)
    except (OSError, ValueError, TypeError, ImportError):
        return {"ok": False, "error": _SMB_DESTINATION_ERROR}
    # T50 反向防线：目录搬运中禁开下载（拆分任务通常新 id 不会命中，
    # 属防御性检查；与 resume_task/open_download_session 同源）
    if deps.is_task_moving(first["id"]):
        return {"ok": False, "error": "任务目录正在移动中，暂不能开始下载"}
    if agent and not agent.active():
        return {"ok": False, "error": "Session expired."}
    job_id, cancel_event = deps.jobs.create("download")
    deps.jobs.update(job_id, force=True, state="running",
                     phase="preparing",
                     phase_detail=deps.phase_text("preparing"),
                     total=len(first["items"]))
    cb = deps.make_dl_phase_cb(first["id"])
    try:
        fut = asyncio.run_coroutine_threadsafe(
            deps.open_download_session(
                agent.client if agent else deps.client(), first, planned,
                first["params"]["parallel"], gui={},
                lazy_statuses=None, phase_cb=cb,
                pool=deps.pool(), event_cb=deps.account_sink),
            deps.engine.loop)
        sess = fut.result()
    except Exception as e:
        info = deps.friendly_error(e, scope="download")
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=deps.phase_text("error"),
                         error=info["message"])
        return {"ok": False, "error": info["message"]}
    if sess is None:
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=deps.phase_text("error"),
                         error="该任务已在下载中，请勿重复开始")
        return {"ok": False, "error": "该任务已在下载中，请勿重复开始"}
    sess.queue_source = first_todo   # 非 lazy 模式 run 入队用
    with deps.dl_lock:
        deps.dl_jobs[job_id] = first["id"]
        deps.dl_tasks[first["id"]] = job_id
    threading.Thread(
        target=partial(deps.dl_worker, client=agent.client) if agent else deps.dl_worker,
        args=(job_id, cancel_event, first["id"], first, sess,
              None),
        daemon=True, name="dl-" + job_id,
    ).start()
    deps.start_dl_cancel_watcher(job_id, cancel_event, first["id"])
    result = {"ok": True, "task_id": first["id"], "split": n_split,
              "job_id": job_id}
    if scan:
        result["skipped_in_task"] = skipped_in_task
    return result


class _DispatchRejected(Exception):
    """A queued request lost its account, lease, source or live backend."""


class _CheckedResume:
    """Pin only control-plane resumes. Ordinary UI calls keep their old path."""

    def __init__(self, deps, source_check, client):
        self.deps = deps
        self.client = client
        self.pool = deps.pool()
        self.active = getattr(source_check, "active", lambda: True)
        self.revalidate = getattr(source_check, "revalidate", lambda: True)

    def current(self):
        return (self.active() and self.deps.client() is self.client
                and self.deps.pool() is self.pool)

    def open(self, task, planned, parallel, statuses, cb, cancelled):
        """Revalidate after the engine queue, without blocking its event loop."""
        deps = self.deps
        loop = deps.engine.loop
        admission = concurrent.futures.Future()

        def available():
            return not cancelled.is_set() and self.current()

        async def start():
            if (not available() or not await asyncio.to_thread(self.revalidate)
                    or not available() or not admission.set_running_or_notify_cancel()):
                raise _DispatchRejected
            return await deps.open_download_session(
                self.client, task, planned, parallel, gui={},
                lazy_statuses=statuses, phase_cb=cb,
                pool=self.pool, event_cb=deps.account_sink)

        if not available() or not loop.is_running():
            raise _DispatchRejected
        coro = start()
        try:
            pending = asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:
            coro.close()
            raise _DispatchRejected from None
        while True:
            try:
                return pending.result(timeout=0.2)
            except concurrent.futures.TimeoutError:
                if pending.done():
                    return pending.result()
                # An already admitted session must be handed to the worker.
                # Cancellation may only win BEFORE in-memory registration.
                if (not available() or not loop.is_running()) and admission.cancel():
                    pending.cancel()
                    raise _DispatchRejected from None


def resume_task(task_id, only_failed=False, only_skipped=False, *, deps, source_check=None):
    """T57 C8：新增 only_skipped（与 only_failed 同构、互斥、bool
    校验）——True 时仅恢复 skipped 条目（"继续下载"仍负责
    pending/failed）。默认 False 行为与旧版逐字节一致；任务
    JSON 零新增字段，白名单 45 零改（kwargs/位置传参同通路）。"""
    # 入参硬校验（仿 t45_demo_job：类型先行，互斥同真返回参数错误）
    if (not isinstance(only_failed, bool)
            or not isinstance(only_skipped, bool)):
        return {"ok": False,
                "error": "only_failed/only_skipped 必须为布尔值"}
    if only_failed and only_skipped:
        return {"ok": False,
                "error": "only_failed 与 only_skipped 不能同时开启"}
    client = deps.client()
    if client is None:
        print("[GUI] need_login: resume_task")
        return {"ok": False, "need_login": True}
    # T49：按 id 直读单个任务（deps.load_task），不再 load_tasks()
    # 全目录解析——多任务目录下那是 preparing 占位 ≤200ms 的主要
    # 耗时（Defender 扫描下实测 p50 117ms）；语义与逐条过滤一致。
    t = deps.load_task(task_id)
    if t is None or t.get("id") != task_id:
        return {"ok": False, "error": "任务不存在"}
    conflict = {"ok": False, "code": "revision_conflict", "error": "任务已变化，请重新读取"}
    checked = None
    if source_check is not None:
        if not source_check(t):
            return conflict
        checked = _CheckedResume(deps, source_check, client)
        if not checked.current():
            return conflict
    task_folder, folder_error = deps.resolve_runtime_folder(
        t.get("folder"), create=True
    )
    if folder_error:
        return {"ok": False, "error": folder_error}
    t["folder"] = str(task_folder)
    if deps.is_task_active(task_id):
        return {"ok": False, "error": "该任务已在下载中，请勿重复开始"}
    # T50 反向防线：目录搬运中禁开下载（补 worker 已建作业、会话
    # 未注册的窗口；open_download_session 内另有同源兜底）
    if deps.is_task_moving(task_id):
        return {"ok": False, "error": "任务目录正在移动中，暂不能开始下载"}
    if checked and not checked.current():
        return conflict
    try:
        _preflight_smb_task(t, deps)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        return {"ok": False, "error": _smb_preflight_error(exc)}
    # T23：会话启动前对账（FR-10）——与 run_download_session d 段
    # 同的对账内核。此处先行的原因是：本方法后续的 n 计数与
    # build_planned 都基于清单 status，必须在磁盘事实重建后取值。
    try:
        _preflight_smb_task(t, deps)
        r = deps.reconcile_task(t)
    except (OSError, ValueError, TypeError, KeyError, ImportError):
        return {"ok": False, "error": "Could not verify the download destination."}
    if checked and not checked.current():
        return conflict
    # A checked resume must not overwrite a concurrent edit or invalidate its
    # own revision before admission. A live session flushes its task on close.
    if r["changed"] and not checked:
        deps.save_task(t, force=True)
    # T57：only_skipped 只拉 skipped（C10：语义单一，不兼带
    # pending/failed）；pull_records 的 make 确认消息后自动重置
    # pending 清错，全链复用既有 statuses 通路，零分支新增
    if only_skipped:
        statuses = ("skipped",)
    elif only_failed:
        statuses = ("failed",)
    else:
        statuses = ("pending", "failed")
    n = sum(1 for ti in t["items"] if ti["status"] in statuses)
    if not n:
        if checked and r["changed"]:
            if not checked.revalidate() or not checked.current():
                return conflict
            deps.save_task(t, force=True)
        return {"ok": False, "error": "没有需要下载的视频"}
    parallel = int(t.get("params", {}).get("parallel") or 1)

    # T49：全部同步校验之后才建 download 作业（占位-实例 1:1；
    # 游客/无条目/重复/任务不存在均不挂空作业）。open 纯内存动作
    # 即刻注册 ACTIVE_SESSIONS（preparing 立即可轮询可见）。
    try:
        planned = deps.build_planned(t, [], statuses)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        _preflight_smb_task(t, deps)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        return {"ok": False, "error": _smb_preflight_error(exc)}
    if checked and not checked.current():
        return conflict
    return _launch_resume(task_id, t, planned, parallel, statuses, n, deps, checked=checked, conflict=conflict)


def retry_copies(task_id, *, deps):
    # Reserve the task before reading it. A concurrent append must never
    # publish a new watermark into a snapshot the retry is about to replace.
    guard = object()
    with deps.scan_lock:
        if task_id in deps.scan_tasks:
            return {"ok": False, "busy": True, "error": "任务正在运行，请稍后重试"}
        deps.scan_tasks[task_id] = guard
    try:
        return _retry_local_copies(task_id, deps)
    finally:
        with deps.scan_lock:
            if deps.scan_tasks.get(task_id) is guard:
                deps.scan_tasks.pop(task_id)


def _retry_local_copies(task_id, deps):
    from tvd_task_application import can_retry_copy
    t = deps.load_task(task_id)
    if not t or t.get("id") != task_id or "smb_destination" in t:
        return {"ok": False, "error": "仅本地任务支持重试补帧"}
    from tvd_smb_task_delivery import is_local_folder
    if not is_local_folder(t.get("folder")):
        return {"ok": False, "error": "原保存目录不可用"}
    folder, error = deps.resolve_runtime_folder(t["folder"], create=False)
    if error or not is_local_folder(folder):
        return {"ok": False, "error": error or "原保存目录不可用"}
    if deps.is_task_active(task_id) or deps.is_task_moving(task_id):
        return {"ok": False, "error": "任务正在运行，请稍后重试"}
    count = sum(can_retry_copy(i) for i in t["items"])
    if not count:
        return {"ok": False, "error": "没有需要重试的补帧副本"}
    t["folder"] = str(folder)
    return _launch_resume(task_id, t, [], 1, None, count, deps, copies_only=True)


def _launch_resume(task_id, t, planned, parallel, statuses, n, deps, *, copies_only=False, checked=None, conflict=None):
    job_id, cancel_event = deps.jobs.create("download")
    deps.jobs.update(job_id, force=True, state="running",
                     phase="preparing",
                     phase_detail=deps.phase_text("preparing"),
                     total=n)
    cb = deps.make_dl_phase_cb(task_id)
    try:
        _preflight_smb_task(t, deps)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        error = _smb_preflight_error(exc)
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=deps.phase_text("error"),
                         error=error)
        return {"ok": False, "error": error}
    try:
        if checked:
            sess = checked.open(t, planned, parallel, statuses, cb, cancel_event)
        else:
            fut = asyncio.run_coroutine_threadsafe(
                deps.open_download_session(
                    deps.client(), t, planned, parallel, gui={},
                    lazy_statuses=statuses, phase_cb=cb,
                    pool=None if copies_only else deps.pool(), event_cb=deps.account_sink),
                deps.engine.loop)
            sess = fut.result()
    except _DispatchRejected:
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=deps.phase_text("error"), error=conflict["error"])
        return conflict
    except Exception as e:
        info = deps.friendly_error(e, scope="download")
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=deps.phase_text("error"),
                         error=info["message"])
        return {"ok": False, "error": info["message"]}
    if sess is None:
        # open 重复守卫命中（同步检查与 open 之间的竞态窗口）
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=deps.phase_text("error"),
                         error="该任务已在下载中，请勿重复开始")
        return {"ok": False,
                "error": "该任务已在下载中，请勿重复开始"}
    if copies_only:
        sess.retry_copies = True
        sess.copy_job_id = job_id
    with deps.dl_lock:
        deps.dl_jobs[job_id] = task_id
        deps.dl_tasks[task_id] = job_id
    # 边读边下：会话已建立，消息分批补取（大清单读取阶段有反馈）
    try:
        deps.start_dl_cancel_watcher(job_id, cancel_event, task_id)
        threading.Thread(
            target=deps.dl_worker,
            args=(job_id, cancel_event, task_id, t, sess,
                  statuses),
            kwargs={"client": checked.client} if checked else {},
            daemon=True, name="dl-" + job_id,
        ).start()
    except RuntimeError:
        with deps.dl_lock:
            deps.dl_jobs.pop(job_id, None)
            if deps.dl_tasks.get(task_id) == job_id:
                deps.dl_tasks.pop(task_id, None)
        message = "任务启动失败，请稍后重试"
        if deps.close_unstarted and deps.get_active_session(task_id) is sess:
            asyncio.run_coroutine_threadsafe(
                deps.close_unstarted(task_id, "error", message), deps.engine.loop).result()
        deps.jobs.update(job_id, state="error", phase="error",
                         phase_detail=message, error=message)
        return {"ok": False, "error": message}
    return {"ok": True, "job_id": job_id}
