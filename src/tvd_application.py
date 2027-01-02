"""Application-level download session coordination and lifecycle.

UI, persistence, Telegram account and transfer dependencies are supplied by the
composition root; this module does not import the legacy engine.
"""
from tvd_scheduler import drain_transfers
from tvd_models import (
    DownloadSessionResult, PlannedItem, Task, SessionSnapshot,
    transition_item,
)
from tvd_execution import AdaptiveSlots

import asyncio
import collections
import os
import pathlib
import shutil
import sys
import time
from dataclasses import dataclass
from typing import Callable



@dataclass(frozen=True)
class ApplicationDependencies:
    load_config: Callable
    yield_config: Callable
    find_item: Callable
    apply_pending_rename: Callable
    save_task: Callable
    enable_vt: Callable
    key_watch: Callable
    human: Callable
    close_session: Callable
    reconcile_task: Callable
    record_key: Callable
    pull_records: Callable
    describe_exception: Callable
    retry_log: Callable
    item_control: Callable
    client_view: Callable
    refresh_record: Callable
    download_one: Callable
    yield_manager: Callable
    task_counts: Callable
    paint: Callable
    monitor: Callable
    session: Callable
    schedule_queue: Callable
    translate_keys: Callable
    show_summary: Callable
    force_statuses: frozenset
    terminal_phases: frozenset
    red: str
    default_source: str
    account_unavailable: type[BaseException]
    account_denied: type[BaseException]
    main_account: str
    alt_account: str
    account_marks: dict
    active_sessions: dict
    moving_tasks: set
    tombstones: dict
    tombstone_ttl: float
    requires_remote_delivery: bool = False
    scheduling_policy: Callable | None = None
    terminal_text: Callable = str.format


def active_states(*, deps) -> list[SessionSnapshot]:
    """live 会话快照 + 未过期墓碑快照；同 task_id 以 live 为准。"""
    now = time.monotonic()
    for tid in [k for k, (_st, ts) in deps.tombstones.items()
                if now - ts > deps.tombstone_ttl]:
        deps.tombstones.pop(tid, None)
    out = [s.state() for s in deps.active_sessions.values()]
    for tid, (st, _ts) in deps.tombstones.items():
        if tid not in deps.active_sessions:
            out.append(st)
    return out


def any_active(*, deps):
    return bool(deps.active_sessions)     # 只数 live（退出提示语义不变）


def record_key(it, *, default_source):
    return (it.get("src", default_source), it["msg"].id)


def build_planned(task: Task, todo, lazy_statuses, *,
                  deps) -> list[PlannedItem]:
    """占位计划（全部待处理条目）纯函数，无 IO：Monitor 与磁盘估算都
    基于它，不依赖真实 Message 对象。lazy_statuses 非空从任务清单算
    （零网络），否则从 todo（记录已在内存）算。"""
    if lazy_statuses is not None:
        return [{
            "mid": ti["msg"], "src": ti.get("src", deps.default_source),
            "size": ti["size"], "name": ti["name"],
            "date": ti.get("date", ""),
        } for ti in task["items"] if ti["status"] in lazy_statuses]
    return [{
        "mid": it["msg"].id, "src": it.get("src", deps.default_source),
        "size": it["size"], "name": it["name"],
        "date": (f"{it['msg'].date:%Y-%m-%d}" if it["msg"].date else ""),
    } for it in todo]


async def open_download_session(client, task, planned, parallel, *, gui=None,
                                lazy_statuses=None, phase_cb=None,
                                pool=None, event_cb=None, deps):
    """纯内存打开下载会话（T49）：构造 Monitor/DownloadSession 并以
    preparing 阶段注册进 deps.active_sessions——不做任何磁盘/网络/阻塞
    调用，GUI 点"继续"后轮询立刻可见 preparing（≤200ms 预算的关键）。

    - task_id 已有 live 会话：打印既有提示并返回 None（调用方收口）。
    - 同 id 墓碑无条件清除后重建（中止后可立即再继续，不等 TTL）。
    - phase_cb：6 参契约 (task_id, phase, detail, index, total, snap)，
      内部包装成 Monitor 的 4 参 phase_cb；回调异常只记不抛。
    - pool/event_cb（T51，仅 keyword-only 可选）：挂到 sess（sess.pool/
      sess.event_cb），不传时 worker 选号退化为主 client——全部既有
      夹具调用零改、行为逐字节一致。pool 非空时慢速采样任务随本 open
      启动（run 收尾 finally 取消）。
    返回 sess（已置 preparing 并注册）。"""
    if task["id"] in deps.active_sessions:
        print("[!] 该任务已有下载会话，忽略重复启动")
        return None
    # T50：目录搬运中禁开新下载会话（GUI/TUI 共同防线，worker 已建作业、
    # 会话未注册的窗口由此兜底；异常经调用方既有 except 转 error 文案）
    if task["id"] in deps.moving_tasks:
        raise RuntimeError("任务目录正在移动中，暂不能开始下载")
    deps.tombstones.pop(task["id"], None)
    loop = asyncio.get_running_loop()
    mon = deps.monitor(
        planned, parallel,
        task.get("channel_title", task.get("channel", "")), False,
    )
    sess = deps.session(task, mon, loop)
    sess.resume_q = collections.deque()
    sess.wake = asyncio.Event()
    sess.entities = {}            # src -> entity（file_reference 刷新缓存）
    sess.fatal_error = ""         # worker/feeder 致命错误槽（首条不覆盖）
    sess.pool = pool              # T51：账号池（None=现状主 client 单号）
    sess.event_cb = event_cb      # T51：acct_hint 出口（None=no-op）
    if phase_cb is not None:
        def _notify(phase, text, index, total, _cb=phase_cb, _s=sess):
            try:
                _cb(_s.task_id, phase, text, index, total, _s.state())
            except Exception:
                pass
        mon.phase_cb = _notify
    await mon.set_phase("preparing")
    deps.active_sessions[task["id"]] = sess
    if pool is not None:
        pool.start_sampler(sess)
    return sess


async def close_session(task_id, phase, detail, error="", *, deps):
    """终态收口：终态 set_phase -> 快照入墓碑 -> 摘除 live 会话。"""
    sess = deps.active_sessions.get(task_id)
    if sess is None:
        return
    await sess.mon.set_phase(phase, detail if detail else error)
    st = sess.state()
    deps.active_sessions.pop(task_id, None)
    deps.tombstones[task_id] = (st, time.monotonic())
    # T21 终态收口：显式 flush 该任务（force），终态 durably 可见
    if getattr(sess, "task", None) is not None:
        deps.save_task(sess.task, force=True)


def persist_download_item(task: Task, key, status: str, error=None, *, deps) -> bool:
    """Persist one worker result unless it conflicts with a newer state intent.

    A manual skip may race with an already-running download. Rejecting the
    stale completion is expected control flow, not a worker exception.
    """
    ti = deps.find_item(task, key)
    if ti is None:
        return False
    try:
        transition_item(ti, status, cause="download")
    except ValueError:
        deps.retry_log(
            f"status_transition_rejected task={task.get('id', '?')} cause=download")
        return False
    if error:
        ti["error"] = error
    else:
        ti.pop("error", None)
    if (status in ("done", "exists")
            and "smb_destination" not in task):
        deps.apply_pending_rename(task, ti)
    if status == "done":
        ti.pop("interpolation", None)
        if task.get("interpolate_downloads") is True and "smb_destination" not in task:
            ti["interpolation"] = "pending"
    if deps.save_task(task, force=(status in deps.force_statuses)) is False:
        raise OSError("无法保存下载状态，请检查磁盘空间和写入权限")
    return True


async def _create_copy(task, sess, item, deps):
    folder = pathlib.Path(task["folder"])
    if (not item or item.get("history_only") is True or item.get("status") != "done"
            or item.get("interpolation") != "pending"):
        return
    from tvd_item_media import scheduled_copy
    name = item["name"]
    reserved = {str(i.get("name", "")).casefold() for i in task["items"]}
    job = asyncio.create_task(asyncio.to_thread(
        scheduled_copy, folder, name, reserved, sess.abort))
    try:
        await asyncio.shield(job)
    except asyncio.CancelledError:
        sess.abort.set()
        # Wait for the writer to relinquish the source and report any
        # already-published result before releasing the task.
        while not job.done():
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                continue
        raise
    finally:
        if (job.done() and not job.cancelled() and job.exception() is None
                and item.get("status") == "done" and item.get("name") == name
                and any(i is item for i in task["items"])):
            item["interpolation"] = job.result()
            if deps.save_task(task, force=True) is False:
                sess.copy_save_failed = True
                sess.fatal_error = sess.fatal_error or "无法保存补帧结果，请检查磁盘空间和写入权限"


async def _retry_copies(task, sess, deps):
    """A registered, cancellable session that never enters the transfer queue."""
    from tvd_task_application import can_retry_copy
    counters = {"ok": 0, "skipped": 0, "exists": 0, "fail": 0}
    status, detail = "error", "补帧未完成"
    try:
        if "smb_destination" in task or sess.task is not task:
            raise ValueError("invalid copy source")
        await sess.mon.set_phase("disk_check", "核对原视频")
        todo = [i for i in task["items"] if can_retry_copy(i)]
        for index, item in enumerate(todo):
            if sess.abort.is_set() or sess.fatal_error:
                break
            await sess.mon.set_phase("downloading", f"补帧 {index + 1}/{len(todo)}",
                                     index=index, total=len(todo))
            previous = item["interpolation"]
            item["interpolation"] = "pending"
            if deps.save_task(task, force=True) is False:
                item["interpolation"] = previous
                sess.fatal_error = "无法保存补帧状态，请检查磁盘空间和写入权限"
                break
            await _create_copy(task, sess, item, deps)
            counters["ok" if item.get("interpolation") == "ready" else "fail"] += 1
        if sess.fatal_error:
            detail = sess.fatal_error
        elif sess.abort.is_set():
            status, detail = "aborted", "已取消补帧"
        elif todo and not counters["fail"]:
            status, detail = "done", "补帧副本已生成"
        elif any(i.get("interpolation") == "conflict" for i in todo):
            detail = "已有同名文件，未覆盖。请另存副本或更改文件名后重试"
    except asyncio.CancelledError:
        status, detail = "aborted", "已取消补帧"
        raise
    except (OSError, ValueError, KeyError, TypeError):
        detail = "无法生成补帧副本，请检查原文件和目录权限"
    finally:
        await deps.close_session(task["id"], status, detail)
    return {"status": status, "error": detail if status == "error" else "", "counters": counters}


async def run_download_session(client, task: Task, sess, *, gui=None,
                               lazy_statuses=None, deps) -> DownloadSessionResult:
    """执行已 open 的下载会话（T49）。返回
    {"status": "done"|"aborted"|"error", "error": str, "counters": {...}}。
    阶段时序：preparing(open 已置) -> disk_check -> (reconciling) ->
    fetching(lazy) -> downloading <=> flood_wait/refreshing -> 终态墓碑。"""
    import collections
    if getattr(sess, "retry_copies", False) is True:
        return await _retry_copies(task, sess, deps)
    try:
        return await _run_transfers(client, task, sess, gui, lazy_statuses, deps)
    except (Exception, asyncio.CancelledError) as exc:
        if deps.active_sessions.get(task["id"]) is sess:
            cancelled = isinstance(exc, asyncio.CancelledError)
            await deps.close_session(task["id"], "aborted" if cancelled else "error",
                                     "未完成视频可随时继续" if cancelled else "下载会话异常结束")
        raise
    finally:
        if sess.pool is not None:
            sess.pool.stop_sampler()


async def _run_transfers(client, task, sess, gui, lazy_statuses, deps):
    mon = sess.mon
    folder = pathlib.Path(task["folder"])
    planned_n = len(mon.entries)
    counters = {"ok": 0, "skipped": 0, "exists": 0, "fail": 0}
    # T22 S3：会话级 tg_config 快照（仅读可选 retries 键；无全局写入口），
    # 经 state["cfg"] 透传给 download_one，在循环内与 sess.task 同源解析
    # （选型：download_one 内经 sess.task 解析 + state 增 cfg 键，报告说明）。
    _cfg_snapshot = deps.load_config()
    policy = await deps.scheduling_policy() if deps.scheduling_policy else {}
    # T25：慢任务让路配置每会话快照一次（运行中改 params 不热生效，
    # 与 parallel 键现状一致）；缺省关——enabled=0 时管理器不构造、
    # 不启动，零新代码路径执行（TR-25.2 默认态与基线零差异）。
    _yield_cfg = deps.yield_config(task)

    def persist(key, status, error=None):
        # A late worker result must not overwrite a newer manual skip.
        return persist_download_item(task, key, status, error, deps=deps)

    # ---- b. TUI 按键/显示任务（照现状创建：keys.start() 延后到磁盘
    #      y/N 询问之后——msvcrt 与 input 同抢控制台输入会把用户的
    #      应答字符吞掉导致误判取消，现状语义必须保留） ----
    vt = False if gui is not None else deps.enable_vt()
    mon.vt = vt
    keys = deps.key_watch()

    # ---- c. disk_check ----
    need = sum(e["total"] for e in mon.entries)
    free = shutil.disk_usage(str(folder)).free
    await mon.set_phase(
        "disk_check", f"需要约 {deps.human(need)}，剩余 {deps.human(free)}",
        index=0, total=planned_n)
    tr = deps.terminal_text if gui is None else str.format
    print(tr("\n本次处理 {0} 个；保存目录：{1}", planned_n, folder))
    if need > free:
        if gui is not None:
            # GUI：不询问，直接终态失败（错误文案透传，不再静默 return）
            err = f"磁盘空间不足：需要约 {deps.human(need)}，仅剩 {deps.human(free)}"
            await deps.close_session(task["id"], "error", err)
            print(f"[GUI] 下载结束：error 磁盘空间不足 aborted=False")
            return {"status": "error", "error": err, "counters": counters}
        print(tr("!! 磁盘空间不足：需要约 {0}，仅剩 {1}", deps.human(need), deps.human(free)))
        if input(tr("仍要开始下载吗？（y=继续，其他=取消）：")).strip().lower() != "y":
            print(tr("已取消"))
            await deps.close_session(task["id"], "aborted", "已取消")
            return {"status": "aborted", "error": "", "counters": counters}

    # ---- d. reconciling（T23：会话启动前强制对账——GUI/TUI 同一
    #      chokepoint，磁盘事实优先重建后再进下载；changed=0 时静默
    #      （不打 phase 零机读行），逐条/汇总行由 reconcile_task 输出） ----
    r = deps.reconcile_task(task)
    if r["changed"]:
        deps.save_task(task, force=True)
        await mon.set_phase(
            "reconciling",
            f"重置 {r['reset']} 条，补登 {r['promote']} 条，"
            f"清理分片工件 {(r['markers'] + r['stale_work'])} 个")

    feeder_task = None
    feeder_done = lazy_statuses is None

    # 预填期间不接管终端，消息读取与下载在同一清理区启动。
    if lazy_statuses is None:
        todo = getattr(sess, "queue_source", None) or []
        sess.records = {deps.record_key(it): it for it in todo}
        sess.queue = collections.deque(todo)
        for it in todo:
            await mon.fill(it)
        await mon.set_phase("downloading", "" if todo else "没有可下载条目")
    else:
        mon.fetching = True
        await mon.set_phase("fetching", "", index=0, total=mon.fetch_total)

        async def _tick_fetch(done, total):
            # 执行时再查：FloodWait 分支先调 _progress 再 enter_flood，
            # 排队时 phase 仍是 fetching；flood 期间组头归 enter_flood
            # 倒计时独占，跳过本帧批进度 tick——否则首帧"等待 Ns"会在
            # 下一轮事件循环被"已取 N 条"覆盖（倒计时 2s→1s 首跳丢失）。
            if mon.phase != "flood_wait":
                await mon.tick_phase(detail=f"已取 {done}/{total} 条",
                                     index=done, total=total)

        def _progress(done, total, note=None):
            asyncio.ensure_future(
                mon.set_fetch(done, total, note or "", fetching=True))
            asyncio.ensure_future(_tick_fetch(done, total))
            if gui is None and note:
                print("  " + note)

        async def _feed():
            nonlocal feeder_done
            first_batch = True
            try:
                async for rec in deps.pull_records(
                    client, task, lazy_statuses, progress=_progress,
                    mon=mon,
                ):
                    await mon.fill(rec)
                    sess.records[deps.record_key(rec)] = rec
                    sess.queue.append(rec)
                    sess.wake.set()
                    if first_batch:
                        first_batch = False
                        await mon.set_phase(
                            "downloading",
                            f"已取 {mon.fetched} 条，开始下载")
            except asyncio.CancelledError:
                raise
            except Exception as ex:
                info = deps.describe_exception(ex, scope="fetch")
                sess.fatal_error = (sess.fatal_error or
                                    f"读取消息信息失败：{info['message']}")
                print(f"[!] {sess.fatal_error}")
                deps.retry_log(f"kind=feeder_fatal exc={type(ex).__name__}")
            finally:
                feeder_done = True
                await mon.set_fetch(mon.fetched, mon.fetch_total,
                                    "", fetching=False)
                sess.wake.set()

        sess.records = {}
        sess.queue = collections.deque()

    FINAL_LABEL = {"ok": "完成", "skipped": "已跳过",
                   "skip-exists": "已存在"}
    COUNT_KEY = {"ok": "ok", "skipped": "skipped",
                 "skip-exists": "exists"}
    # 下载结果 → 持久状态（注意 "ok" 的持久态是 "done"）
    PERSIST_STATUS = {"ok": "done", "skipped": "skipped",
                      "skip-exists": "exists"}

    automatic = task.get("interpolate_downloads") is True and "smb_destination" not in task
    interrupted = [item for item in task["items"]
                   if item.get("history_only") is not True
                   and item.get("interpolation") == "pending" and item.get("status") == "done"
                   ] if automatic else []

    async def worker(it):
        key = deps.record_key(it)
        # T51 选号态（pool=None 即现状行为：单主号直下）
        pool = getattr(sess, "pool", None)
        acct = deps.main_account
        busy_on = False
        try:
            ti = deps.find_item(task, key)
            want = sess._want.pop(key, None)
            if ti is None or want == "remove":
                if ti is not None:
                    await sess._do_remove(key)
                return
            if want == "skip":
                counters["skipped"] += 1
                persist(key, "skipped")
                await mon.finish(key, "已跳过")
                return
            if want == "pause":
                # 还没开始就被暂停：进暂停区，不占槽位
                sess.paused[key] = it
                await mon.finish(key, "已暂停")
                return

            ctl = deps.item_control(key)
            sess.ctls[key] = ctl
            # 记录实际走的下载路径，暂停后恢复才能决定是否保留字节
            it["_mode"] = "parallel" if it["size"] > 4 * 1024 * 1024 \
                else "simple"

            # ---- T51 条目选号（唯一实现；每次实时读 sess.task 同一
            #      dict，运行中改偏好立即对排队条目生效） ----
            dl_client = client
            if pool is not None:
                acct = pool.select(task, key,
                                   (ti.get("acct") if ti is not None
                                    else None))
                ment = mon.order.get(key)
                if ment is not None:
                    ment["acct"] = acct
                # 持久条目归属变化才写盘一次（main→main 零写盘）
                if ti is not None and ti.get("acct") != acct:
                    if acct == deps.alt_account:
                        ti["acct"] = deps.alt_account
                    else:
                        ti.pop("acct", None)
                    deps.save_task(task, force=True)
                try:
                    raw_client = await pool.aclient(acct)
                except deps.account_unavailable as ex:
                    # 该号不可用（懒连接失败/未授权，已置 error）：
                    # 本条改派 main 一次，后续选号自动跳过该号
                    print(f"[acct] #{key[1]} 小号不可用（{ex}），"
                          f"本条改派主号")
                    acct = deps.main_account
                    if ment is not None:
                        ment["acct"] = deps.main_account
                    if ti is not None and "acct" in ti:
                        ti.pop("acct", None)
                        deps.save_task(task, force=True)
                    raw_client = client
                # 客户端视图：FloodWait note_flood 后原样上抛（download_one
                # 严格等待——FR-9 不变）；alt 上 ChannelPrivate 转池内
                # deps.account_denied（main 保持现状原样）
                dl_client = deps.client_view(
                    raw_client, pool, acct,
                    deny_convert=(acct == deps.alt_account))
                # 跨号/换号刷新引用（同号续传不刷新，保持 T49 现状）：
                # 用目标号自己的授权取新 file_reference/access_hash
                if raw_client is not client:
                    print(f"[acct] #{key[1]} 由 "
                          f"{deps.account_marks.get(acct, acct)} 下载"
                          f"（切换账号，先刷新文件引用）")
                    try:
                        await deps.refresh_record(raw_client, sess, it)
                    except Exception as rex:
                        print(f"[acct] #{key[1]} 引用刷新失败"
                              f"（{type(rex).__name__}），"
                              f"交由下载重试链兜底")
                pool.busy_add(acct)
                busy_on = True

            try:
                try:
                    r = await deps.download_one(
                        dl_client, it, str(folder / it["name"]), ctl,
                            state={"monitor": mon, "session": sess,
                                   "cfg": _cfg_snapshot},
                    )
                except deps.account_denied:
                    # ---- alt 无权限（ChannelPrivate）：仅一次回退 main。
                    # main 的 view 不做 deny 转换（自身无权限维持现状
                    # 重试→失败语义），故二次 deps.account_denied 理论不可达；
                    # 防御性兜底按普通失败落终态。----
                    prev_acct = acct
                    pool.note_deny(prev_acct, task.get("channel"),
                                   it["msg"].id)
                    pool.acct_hint(task, "channel_private", prev_acct,
                                   deps.main_account, item_msg=it["msg"].id,
                                   has_alt=True)
                    if busy_on:
                        pool.busy_sub(prev_acct)
                        busy_on = False
                    acct = deps.main_account
                    ment2 = mon.order.get(key)
                    if ment2 is not None:
                        ment2["acct"] = deps.main_account
                    ti2 = deps.find_item(task, key)
                    if ti2 is not None and "acct" in ti2:
                        ti2.pop("acct", None)
                        deps.save_task(task, force=True)
                    # main 接续 alt 的条目（跨号）：先刷新引用再重下
                    try:
                        await deps.refresh_record(client, sess, it)
                    except Exception as rex:
                        print(f"[acct] #{key[1]} 回退主号后引用刷新失败"
                              f"（{type(rex).__name__}）")
                    print(f"[acct] #{key[1]} 小号无该频道权限，"
                          f"回退主号重下")
                    pool.busy_add(deps.main_account)
                    busy_on = True
                    try:
                        r = await deps.download_one(
                            client, it, str(folder / it["name"]), ctl,
                        state={"monitor": mon, "session": sess,
                               "cfg": _cfg_snapshot},
                        )
                    except deps.account_denied:
                        r = ("fail", "AccountDenied: 主号也无权限")
            finally:
                if busy_on and pool is not None:
                    pool.busy_sub(acct)

            err = None
            info = None
            if isinstance(r, tuple):
                if len(r) >= 3:
                    r, err, info = r[0], r[1], r[2]
                else:
                    r, err = r
            if r == "paused":
                sess.paused[key] = it
                await mon.finish(key, "已暂停")
                return
            if r == "removed":
                await sess._do_remove(key)
                return
            if r == "ok" or r not in FINAL_LABEL:
                sem.observe(failed=r != "ok", queue=len(sess.resume_q) + len(sess.queue),
                            samples=mon.order.get(key, {}).get("samples", ()))
                mon.parallel = sem.limit
            if r in FINAL_LABEL:
                counters[COUNT_KEY[r]] += 1
                if r == "ok":
                    sess.note_item_success()
                persisted = persist(key, PERSIST_STATUS[r])
                if persisted and r == "ok" and automatic:
                    await _create_copy(task, sess, deps.find_item(task, key), deps)
                await mon.finish(key, FINAL_LABEL[r])
            else:
                if info is None:
                    info = deps.describe_exception(
                        RuntimeError(err or "下载失败"), scope="item")
                if sess.note_item_failure(key, it, info):
                    return
                counters["fail"] += 1
                persist(key, "failed", err or "下载失败")
                await mon.finish(key, "失败")
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            info = deps.describe_exception(ex, scope="item")
            msg = f"worker 异常：{info['message']}"
            print(f"[!] {msg}")
            if not sess.fatal_error:
                sess.fatal_error = info["message"]   # 致命错误槽：首条不覆盖
        finally:
            sess.ctls.pop(key, None)
            sem.release()
            sess.wake.set()

    # Take the lower of task and profile ceilings. A reduction only changes
    # admission for subsequent records, never interrupts running transfers.
    sem = AdaptiveSlots(min(mon.parallel, policy.get("max_parallel", 8)),
                        adaptive=policy.get("adaptive", True),
                        low_space=free - need < min(64 * 1024**2, need // 10))
    mon.parallel = sem.limit

    async def schedule():
        await deps.schedule_queue(
            sess, sem, worker, feeder_task=feeder_task,
            feeder_done=lambda: feeder_done, record_key=deps.record_key)
    # 控制台按键 → 会话控制。独立轮询，不依赖 schedule：
    # 所有槽位占满、调度器挂起等待时按键也能即时生效。
    translate = (
        None if gui is not None
        else asyncio.create_task(deps.translate_keys(sess, keys))
    )
    display = (
        None if gui is not None
        else asyncio.create_task(mon.display_loop(keys))
    )

    # T49 阶段心跳：0.5s 节拍；fetching 每满 1s tick（距上一批 >2s 追加
    # 等待文案）、refreshing 停留 >1s 追加已用秒数；downloading/disk_check/
    # preparing 不强制（TR-49.1 分类断言）；flood_wait 由 enter_flood 倒计时。
    async def phase_heartbeat():
        last_tick = time.monotonic()
        while True:
            await asyncio.sleep(0.5)
            ph = mon.phase
            if ph in deps.terminal_phases:
                return
            now = time.monotonic()
            if ph == "fetching":
                if now - last_tick >= 1.0:
                    last_tick = now
                    idle = now - mon._last_fetch_ts
                    d = f"已取 {mon.fetched}/{mon.fetch_total} 条"
                    if idle > 2.0:
                        d += f" · 等待服务器 {int(idle)}s"
                    await mon.tick_phase(detail=d, index=mon.fetched,
                                         total=mon.fetch_total)
            elif ph == "refreshing":
                if now - mon.phase_entered > 1.0:
                    await mon.tick_phase(
                        detail=(f"{mon._refresh_note} · "
                                f"已用 {int(now - mon.phase_entered)}s"))
    heartbeat = asyncio.create_task(phase_heartbeat())

    # T25 慢任务让路（FR-12）：仅开启态启动巡检（随 run_download_
    # session 生命周期：收尾 finally 取消，与 T51 慢速采样/
    # phase_heartbeat 同生命周期范式）；默认关时零实例化、零
    # [yield] 输出、零计时器。
    yield_mgr = None
    if _yield_cfg["enabled"]:
        yield_mgr = deps.yield_manager(sess, _yield_cfg)
        yield_mgr.start()

    try:
        if gui is None:
            keys.start()
        if lazy_statuses is not None:
            feeder_task = asyncio.create_task(_feed())
        await schedule()
        for item in interrupted:
            if sess.abort.is_set() or sess.fatal_error:
                break
            await _create_copy(task, sess, item, deps)
    except (Exception, asyncio.CancelledError):
        # 外层任务被取消时调度器无法再处理 abort。等所有写入者退出后
        # 才能释放会话，否则重试可能与旧下载同时写入同一文件。
        sess.abort.set()
        await drain_transfers(sess, feeder_task)
        raise
    finally:
        heartbeat.cancel()
        try:
            if yield_mgr is not None:
                yield_mgr.stop()
                await asyncio.sleep(0)  # 让巡检在当前会话内退出
        finally:
            keys.stop()
            if translate is not None:
                translate.cancel()
            if display is not None:
                try:
                    await asyncio.sleep(0.5)   # 让面板定格在最终状态
                finally:
                    display.cancel()

    # ---- i. 收尾判定 + 终态墓碑 ----
    if getattr(sess, "copy_save_failed", False) is True:
        status, detail = "error", sess.fatal_error
    elif sess.abort.is_set():
        status, detail = "aborted", "未完成视频可随时继续"
    elif sess.fatal_error:
        status, detail = "error", sess.fatal_error
    elif deps.requires_remote_delivery and counters["fail"]:
        status, detail = "error", "One or more files did not reach the selected SMB destination."
    else:
        status, detail = "done", ""
    await deps.close_session(task["id"], status, detail)

    if gui is not None:
        # GUI 模式：仅打印技术日志，界面自行刷新任务状态
        c = deps.task_counts(task)
        print(f"[GUI] 下载结束：{c['finished']}/{c['total']}，"
              f"status={status} aborted={sess.abort.is_set()}")
        return {"status": status,
                "error": (detail if status == "error" else ""),
                "counters": counters}

    deps.show_summary(sess, task, folder, counters, status, vt,
                      task_counts=deps.task_counts, paint=deps.paint, red=deps.red)
    return {"status": status,
            "error": (detail if status == "error" else ""),
            "counters": counters}
