# -*- coding: utf-8 -*-
"""TG 视频下载器 —— 现代图形界面（宿主适配层架构，协议见 host.py）。

架构说明：核心下载/扫描/任务引擎完全复用 tg_video_dl.py，本文件只做一层
HTTP/JSON-RPC 桥接，把引擎的异步能力暴露给 web/ 下的界面。引擎的 CLI 入口
与本 GUI 互不影响。窗口/定时器/UI 线程能力全部来自 host.HostApp 抽象，
具体宿主（迁移期旧窗口栈 / v2.0 原生 WebView2 / 后续 NAS、Android）
对本文件透明。
"""
import asyncio
import base64
import concurrent.futures
import contextlib
import ctypes
import io
import json
import logging
import os
import pathlib
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

import host

import tvd_task_application as task_application
import tvd_job_application as job_application
from tvd_preview_dedup import scan_binding, InvalidDedupSelection
from tvd_search_filters import _document_duration
import taskport
import tg_video_dl as core
import telegram_login
import wallpaper
from telethon import TelegramClient
from telethon.errors import (
    FloodWaitError,
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    PasswordHashInvalidError,
)


# N-02：preview 本地格式预检（模块级常量，避免依赖实例命名空间）
_PREVIEW_ENTITY_RE = re.compile(r"[A-Za-z0-9_]{4,}|-?\d+")
_PREVIEW_PRIVATE_RE = re.compile(r"(?:https?://)?t\.me/c/\d+")


def _friendly_error(exc, scope="item"):
    """把异常映射为可展示的友好错误字典；绝不回传原始类名串给 UI。"""
    describe = getattr(core, "describe_exception", None)
    if callable(describe):
        try:
            info = describe(
                exc, scope=scope, attempt=0, max_attempts=0, retry_after=None)
            if isinstance(info, dict):
                message = str(info.get("message") or "").strip()
                technical = str(info.get("technical") or "").strip()
                if message and not re.search(
                        r"\b[A-Za-z_]\w*(?:Error|Exception):\s", message):
                    return {
                        "code": str(info.get("code") or "unknown"),
                        "message": message,
                        "retryable": bool(info.get("retryable")),
                        "retry_after": info.get("retry_after"),
                        "scope": str(info.get("scope") or scope),
                        "action": str(info.get("action") or "manual_retry"),
                        "technical": technical,
                    }
        except Exception:  # noqa: BLE001 - 并行期 core 实现未落地时安全降级
            pass
    text = str(exc)
    ename = type(exc).__name__
    if "Request was unsuccessful" in text:
        return {
            "code": "request_unsuccessful",
            "message": "请求未成功，请稍后重试",
            "retryable": True,
            "retry_after": None,
            "scope": scope,
            "action": "auto_retry",
            "technical": "",
        }
    if ename == "ShardResetExhausted" or "分片" in text and "重置" in text:
        return {
            "code": "shard_reset_exhausted",
            "message": "分片传输多次中断，请稍后重试",
            "retryable": True,
            "retry_after": None,
            "scope": scope,
            "action": "manual_retry",
            "technical": "",
        }
    return {
        "code": "unknown",
        "message": "操作未能完成，请稍后重试",
        "retryable": False,
        "retry_after": None,
        "scope": scope,
        "action": "manual_retry",
        "technical": "",
    }


def resource_dir():
    """web 资源目录：打包后从解包目录取，开发时取脚本所在 web/"""
    if getattr(sys, "frozen", False):
        base = pathlib.Path(getattr(sys, "_MEIPASS", ""))
        p = base / "web"
        if p.exists():
            return str(p)
    return str(core.APP_DIR / "web")


_login_log = logging.getLogger("gui.login")
_login_log.setLevel(logging.INFO)
_login_file_handler = None


class _LoginDiagnosticHandler(logging.FileHandler):
    """Optional diagnostics must never block login, including on delayed open."""

    def emit(self, record):
        with contextlib.suppress(OSError, ValueError):
            if self.stream is None and taskport.is_reparse_point(self.baseFilename):
                return
            super().emit(record)


def _set_login_diagnostics(data_dir):
    """Bind after runtime configuration, without creating a portable profile on import."""
    global _login_file_handler
    if not getattr(sys, "frozen", False):
        return
    if _login_file_handler is not None:
        _login_log.removeHandler(_login_file_handler)
        _login_file_handler.close()
        _login_file_handler = None
    with contextlib.suppress(OSError, ValueError):
        path = pathlib.Path(data_dir) / "login-delivery.log"
        if taskport.is_reparse_point(path):
            return
        handler = _LoginDiagnosticHandler(path, encoding="utf-8", delay=True)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        _login_log.addHandler(handler)
        _login_file_handler = handler


class EngineLoop:
    """在独立线程跑一个 asyncio 事件循环，供桥接方法提交协程。"""

    def __init__(self):
        self.loop = None
        self.ready = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait()

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()

    def submit(self, coro):
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        except Exception:
            coro.close()
            raise
        return fut.result()


# ============================================================
# T45 作业模型（JobRegistry）：进程内内存作业表，不持久化。
#
# 契约（钉死，下游任务 T46+ 不得改）：
#   job 字段集 {job_id, kind, state, phase, phase_detail, done, total,
#     bytes_done, bytes_total, error, created_ts, updated_ts}；
#   state 枚举 queued|running|done|error|cancelled，终态不可变；
#   job_update 事件 payload 即完整 job 对象（根即 job，不再包 data）；
#   节流：state 突变必发；running 常态更新间隔 >=0.30s，尾帧 <=0.60s 必达。
# 线程安全：EngineLoop 线程、uvicorn to_thread 工作线程、作业 daemon
# 线程都会访问，内部一把锁保护全部状态。
# ============================================================
_job_log = logging.getLogger("gui.jobs")

# T48 search_items WS 节流阈值（gui 层钉死；JobRegistry 的 0.30s/0.60s
# job_update 节流契约零改动）：
#   首帧：累计 ≥40 条 或 作业启动后 ≥2.0s 且至少 1 条，先到即发；
#   追加帧：距上一帧 ≥0.5s 或 自上帧新增 ≥40 条。
SEARCH_WS_FIRST_ITEMS = 40
SEARCH_WS_FIRST_SECS = 2.0
SEARCH_WS_INTERVAL = 0.5
SEARCH_WS_DELTA_ITEMS = 40


class JobRegistry:
    """线程安全的作业注册表：创建/更新/取消/快照，并按节流规则外发 job_update。"""

    # T57 取消双根因 A：新增中间态 cancelling。取消请求只置
    # cancel_event + 流转 cancelling（非终态），真终态 cancelled/done/
    # error 一律由作业 worker 真实收尾 update 驱动；TERMINAL 集合
    # （done/error/cancelled，终态不可变）不动。
    STATES = frozenset({"queued", "running", "done", "error",
                        "cancelled", "cancelling"})
    TERMINAL = frozenset({"done", "error", "cancelled"})
    # 合法流转：queued->running->终态、queued/running->（cancelled|
    # cancelling）、cancelling->{done,error,cancelled}（取消与完成竞态时
    # 允许诚实显 done）；其余拒绝
    _TRANSITIONS = {
        "queued": frozenset({"running", "cancelled", "cancelling"}),
        "running": frozenset({"done", "error", "cancelled",
                               "cancelling"}),
        "cancelling": frozenset({"done", "error", "cancelled"}),
        "done": frozenset(),
        "error": frozenset(),
        "cancelled": frozenset(),
    }
    # update() 允许变更的字段（其余字段一律拒绝合并）
    _MUTABLE = frozenset({
        "state", "phase", "phase_detail", "done", "total",
        "bytes_done", "bytes_total", "error",
    })
    THROTTLE_SECS = 0.30      # running 常态更新最小发送间隔

    def __init__(self, sink=None):
        # sink(name:str, params:list) -> None；None 时推送为 no-op。
        # sink 允许延迟绑定（闭包运行时读取），适配“先建 Api、后注入 push_event”
        # 的启动顺序。
        self._sink = sink
        self._lock = threading.Lock()
        self._jobs = {}        # job_id -> job dict（12 字段齐全）
        self._events = {}      # job_id -> threading.Event（取消信号）
        self._cancelable = {}  # job_id -> bool
        self._last_emit = {}   # job_id -> float（上次 job_update 发送时刻）
        self._timers = {}      # job_id -> threading.Timer（节流尾帧）
        self._emit_errors = 0  # sink 异常计数（绝不向上抛）

    # ---------- 创建 / 更新 / 取消 ----------
    def create(self, kind, cancelable=True):
        """新建 queued 作业并入表，立即强制外发首帧 job_update。
        返回 (job_id, cancel_event)。"""
        job_id = "j_" + uuid.uuid4().hex[:16]
        now = time.time()
        job = {
            "job_id": job_id,
            "kind": str(kind),
            "state": "queued",
            "phase": "",
            "phase_detail": "",
            "done": 0,
            "total": 0,
            "bytes_done": 0,
            "bytes_total": 0,
            "error": "",
            "created_ts": now,
            "updated_ts": now,
        }
        ev = threading.Event()
        with self._lock:
            self._jobs[job_id] = job
            self._events[job_id] = ev
            self._cancelable[job_id] = bool(cancelable)
            self._last_emit[job_id] = now
            payload = dict(job)
        self._emit(payload)
        return job_id, ev

    def update(self, job_id, force=False, **fields):
        """合并允许变更的字段并按节流规则外发。
        未知 job / 终态 job / 非法流转：静默忽略并返回 False，不抛异常。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job["state"] in self.TERMINAL:
                return False   # 终态不可变
            bad = [k for k in fields if k not in self._MUTABLE]
            if bad:
                _job_log.warning("job %s update 忽略非法字段：%s", job_id, bad)
            new_state = fields.get("state")
            if new_state is not None:
                if new_state not in self.STATES:
                    _job_log.warning("job %s 未知 state：%r", job_id, new_state)
                    return False
                if (new_state != job["state"]
                        and new_state not in self._TRANSITIONS[job["state"]]):
                    _job_log.warning(
                        "job %s 非法流转 %s -> %s，已忽略",
                        job_id, job["state"], new_state)
                    return False
            old_state = job["state"]
            for k, v in fields.items():
                if k in self._MUTABLE:
                    job[k] = v
            # updated_ts 强制严格递增：worker 末 tick 与终态 update 可能仅隔
            # 数微秒，float 墙钟在 epoch 量级精度 ~0.5μs，两帧可能同值——若
            # 相等，前端按契约“同等更新不重写”会把终态帧丢掉。单调递增
            # 保证每个突变帧都可被 updated_ts 区分（最多领先真实墙钟 1ms）。
            now = time.time()
            if now <= job["updated_ts"]:
                now = job["updated_ts"] + 0.001
            job["updated_ts"] = now
            state_changed = (new_state is not None and new_state != old_state)
            payload = None
            if state_changed or force:
                # 突变必发；终态/新帧直发时取消待发尾帧
                self._cancel_tail_locked(job_id)
                self._last_emit[job_id] = now
                payload = dict(job)
            else:
                elapsed = now - self._last_emit.get(job_id, 0.0)
                if elapsed >= self.THROTTLE_SECS:
                    self._cancel_tail_locked(job_id)
                    self._last_emit[job_id] = now
                    payload = dict(job)
                else:
                    # 节流：安排尾帧，距上次发送满节流窗口即发最新值
                    self._schedule_tail_locked(job_id,
                                               self.THROTTLE_SECS - elapsed)
        if payload is not None:
            self._emit(payload)
        return True

    def request_cancel(self, job_id):
        """返回 "ok" | "unsupported" | "not_found"。
        取消请求受理（T57）：置 cancel_event、改中间态 cancelling 并
        立即强制外发——不再提前钉终态 cancelled；真终态只由作业
        worker 真实收尾 update 驱动（download/aborted→cancelled、
        search/scan/t45_demo 收尾点收口）。cancelling 重复请求幂等
        （重发一帧，状态不变）。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return "not_found"
            if (not self._cancelable.get(job_id, False)
                    or job["state"] in self.TERMINAL):
                return "unsupported"
            ev = self._events.get(job_id)
            if ev is not None:
                ev.set()
            job["state"] = "cancelling"
            now = time.time()
            if now <= job["updated_ts"]:
                now = job["updated_ts"] + 0.001   # 同 update：严格单调递增
            job["updated_ts"] = now
            self._cancel_tail_locked(job_id)
            self._last_emit[job_id] = now
            payload = dict(job)
        self._emit(payload)
        return "ok"

    # ---------- 快照 ----------
    def snapshot(self, job_id):
        """单作业完整字段 dict 拷贝；未知 id 返回 None。"""
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job is not None else None

    def snapshots(self):
        """全部作业的全量快照列表（重连/刷新用，顺序稳定）。"""
        with self._lock:
            return [dict(j) for j in self._jobs.values()]

    # ---------- 内部：节流尾帧 / 事件外发 ----------
    def _cancel_tail_locked(self, job_id):
        t = self._timers.pop(job_id, None)
        if t is not None:
            t.cancel()

    def _schedule_tail_locked(self, job_id, delay):
        self._cancel_tail_locked(job_id)
        t = threading.Timer(max(0.0, delay), self._tail_fire, args=(job_id,))
        t.daemon = True
        self._timers[job_id] = t
        t.start()

    def _tail_fire(self, job_id):
        # 尾帧：节流窗口期满后发送最新值；终态已直发则丢弃。
        # 竞态保护：距上次发送不足节流窗口时重排而不是早发。
        with self._lock:
            self._timers.pop(job_id, None)
            job = self._jobs.get(job_id)
            if job is None or job["state"] in self.TERMINAL:
                return
            elapsed = time.time() - self._last_emit.get(job_id, 0.0)
            if elapsed < self.THROTTLE_SECS:
                self._schedule_tail_locked(job_id,
                                           self.THROTTLE_SECS - elapsed)
                return
            self._last_emit[job_id] = time.time()
            payload = dict(job)
        self._emit(payload)

    def _emit(self, payload):
        """统一外发 job_update：params=[job dict 拷贝]；sink 异常全部吞掉。"""
        sink = self._sink
        if sink is None:
            return
        try:
            sink("job_update", [payload])
        except Exception:  # noqa: BLE001 - sink 异常绝不杀死作业线程
            self._emit_errors += 1
            _job_log.warning("job_update 外发失败（累计 %d 次）",
                             self._emit_errors, exc_info=True)


class Api:
    def __init__(self, engine, *, delivery_resolver=None, smb_selections=None):
        _set_login_diagnostics(core.DATA_DIR)
        self.engine = engine
        if smb_selections is not None and delivery_resolver is not None:
            raise ValueError("SMB selection and direct resolver cannot coexist")
        self._smb_selections = smb_selections
        self._smb_browse_lock = threading.Lock()
        self._delivery_resolver = smb_selections.resolve if smb_selections is not None else delivery_resolver
        self.client = None
        self.cfg = {}
        # 游客（离线受限）模式：纯内存态，严禁写盘；重启进程必然复位为 False
        self.guest = False
        self._preview = {}      # mid -> record（含活动消息对象）
        # T48 搜索作业存储：job_id -> {(src, mid): record}。worker 线程写、
        # start_download 读——并发由 _preview_lock 保护（帧边界小锁）。
        # 作业 cancelled 后已到达部分仍可用其建任务（任务书 3.2）。
        self._search_previews = {}
        self._preview_lock = threading.Lock()
        self._draft_account = (None, None)
        # 当前搜索的可序列化事件快照：用于 WebSocket 缺口后的完整重同步。
        self._search_event_state = {}
        self._last_search_job_id = ""
        # 宿主适配（main 启动时注入；离线/假宿主测试时可为 None）
        self.host = None
        # 进程内 HTTP/WS 连接信息（main 启动时从 server_app 句柄注入）
        self.base_url = ""
        self.token = ""
        # v2.4：同一 Api 同时服务桌面与无头浏览器。无头模式禁用服务器
        # 上的本地打开/文件选择动作，并把目录写操作限制在允许根目录内。
        self.runtime_mode = "desktop"
        self.allowed_roots = ()
        # Explicit data directory for on-disk caches (wallpaper). Falls back to
        # core.DATA_DIR only when nothing injected it, e.g. in unit tests.
        self.data_dir = None
        # 事件推送句柄（main 注入；签名 push_event(name:str, params:list)）
        self.push_event = None
        # 实时取光相关（仅 Windows 液态玻璃模式使用）
        self.capture = None
        self._drv = None
        # T45 作业注册表：sink 闭包延迟读 self.push_event（main 在 L1175 附近
        # 才注入；注入前推送为 no-op 不报错，注入后自动生效，零额外接线）
        def _job_sink(name, params):
            push = self.push_event
            if push is None:
                return
            push(name, params)
        self.jobs = JobRegistry(sink=_job_sink)
        # T49 download 作业双向映射（纯内存，_dl_lock 保护；绝不向
        # JobRegistry 12 字段加 task_id 等任何键）：
        #   _dl_jobs: job_id -> task_id；_dl_tasks: task_id -> job_id。
        # 生命周期与作业一致：open 成功登记，worker 收口 finally 清除。
        self._dl_jobs = {}
        self._dl_tasks = {}
        self._dl_lock = threading.Lock()
        # T50 move_folder 作业映射（纯内存，_move_lock 保护）：task_id ->
        # job_id。防同任务并发两个搬运作业（与内核 core.MOVING_TASKS 双
        # 保险）。生命周期与作业一致：worker 收口 finally 清除。
        self._move_tasks = {}
        self._move_lock = threading.Lock()
        # T53b-E scan_append 作业映射（纯内存，_scan_lock 保护）：
        # task_id -> job_id。防同任务并发两个追加扫描作业。生命周期与
        # 作业一致：worker finally 清除（含 error/cancelled 全路径）。
        self._scan_tasks = {}
        self._scan_lock = threading.Lock()
        # v2.7 扫新流程：token -> group key / scan_task_id / creation lock
        self._scan_group_tokens = {}
        self._scan_group_locks = {}
        self._scan_group_lock = threading.Lock()
        # N-03：搜索作业协程的在途 asyncio.Task（job_id -> Task，纯内存）。
        # preview_cancel 经 engine.loop.call_soon_threadsafe(task.cancel)
        # 立即打断 FloodWait/网络等待；worker 收口时清理。
        self._search_tasks = {}
        # T51 账号池：唯一调度内核（选号/状态/登录参数化全在
        # core.AccountPool，本层只做参数传递与转发）。event_cb 延迟
        # 绑定 push_event（仿 jobs sink；注入前 no-op）。池侧 emit 传
        # 单 payload，这里包成 [payload]（T45 推送包络契约）。
        def _acct_sink(name, payload):
            push = self.push_event
            if push is None:
                return
            push(name, [payload])
        self._acct_sink = _acct_sink
        self._pool = core.AccountPool(event_cb=_acct_sink)
        # T58 2.1：本进程内是否已成功发出“待验证”验证码（phone_code_hash
        # 在 client 内存中）。纯内存态：不写盘、不进 JSON、不加配置键。
        # 唯一信号——connect 早退分支与 login_state 的 has_session 共用。
        self._code_sent = False
        self._code_delivery = {}
        self._qr_login = telegram_login.QRLoginManager(logger=_login_log)
        self._qr_client = None
        self._qr_pending_password = False
        # connect can be requested by the UI probe and by a background
        # headless restore. Single-flight the probe, and cache a recent
        # non-ready result briefly so a container browser opening during the
        # restore does not open a second client on the same session file.
        self._connect_lock = threading.Lock()
        self._connect_recent = (0.0, None)

    def _resolve_runtime_folder(self, raw, *, create=False):
        """校验无头模式目录；桌面模式保持原有任意目录语义。"""
        value = "" if raw is None else str(raw)
        if not value:
            value = str(core.DEFAULT_DOWNLOAD_ROOT)
        path = pathlib.Path(value).expanduser()
        if not path.is_absolute():
            path = core.DATA_DIR / path
        if self.runtime_mode == "headless":
            try:
                taskport.check_download_root(path)
            except (OSError, RuntimeError):
                return None, "下载目录授权已失效"
        path = path.resolve()
        if self.runtime_mode != "headless":
            if create:
                path.mkdir(parents=True, exist_ok=True)
            return path, ""
        roots = tuple(taskport.available_roots(self.allowed_roots or (core.DATA_DIR,)))
        inside = False
        for root in roots:
            try:
                path.relative_to(root)
                inside = True
                break
            except ValueError:
                continue
        if not inside:
            roots_text = "、".join(str(root) for root in roots)
            return None, f"目录必须位于允许范围内：{roots_text}"
        if create:
            try:
                path.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                return None, f"目录不可用：{type(exc).__name__}: {exc}"
        return path, ""

    def _ensure_scan_group_state(self):
        """兼容 Api.__new__ 测试对象：锁字典懒初始化，且不丢引用。"""
        if not hasattr(self, "_scan_group_lock"):
            self._scan_group_lock = threading.Lock()
        if not hasattr(self, "_scan_group_tokens"):
            self._scan_group_tokens = {}
        if not hasattr(self, "_scan_group_locks"):
            self._scan_group_locks = {}

    @staticmethod
    def _scan_param_whitelist():
        return ("channel", "query", "mode", "scope", "sort", "limit",
                "min_mb", "max_mb", "name_wide", "deep_scan", "date_from",
                "min_duration", "max_duration",
                "min_id", "scan_date", "scan_base_title", "scan_task_id")

    def _acquire_scan_group(self, task_id, info):
        """同逻辑库只允许一个扫新流程；返回 (token, error)。"""
        self._ensure_scan_group_state()
        key = info["key"]
        token = str(uuid.uuid4())
        with self._scan_group_lock:
            creation_lock = self._scan_group_locks.get(key)
            if creation_lock is None:
                creation_lock = threading.Lock()
                self._scan_group_locks[key] = creation_lock
            if not creation_lock.acquire(blocking=False):
                return None, "该频道逻辑库正在扫新，请稍候"
            self._scan_group_tokens[token] = {
                "key": key,
                "task_id": task_id,
                "lock": creation_lock,
            }
        return token, ""

    def _validate_scan_token(self, token, info):
        """校验 token 仍持有对应逻辑库的创建锁。"""
        if not token:
            return ""
        self._ensure_scan_group_state()
        with self._scan_group_lock:
            state = self._scan_group_tokens.get(str(token))
            if state is None or state["key"] != info["key"]:
                return "扫新令牌已失效或属于其它逻辑库，请重新扫新"
        return ""

    def _release_scan_token(self, token):
        """幂等释放 token；未知 token 返回 False。"""
        if not token:
            return False
        self._ensure_scan_group_state()
        with self._scan_group_lock:
            state = self._scan_group_tokens.pop(str(token), None)
        if state is None:
            return False
        state["lock"].release()
        return True

    def scan_release(self, token):
        """显式释放扫新流程令牌（未知 token 幂等成功）。"""
        self._release_scan_token(token)
        return {"ok": True}

    def scan_prefill(self, task_id):
        """打开扫新流程：按频道逻辑库占位并返回新建下载的预填参数。"""
        if self.client is None:
            print("[GUI] need_login: scan_prefill")
            return {"ok": False, "need_login": True}
        task = core.load_task(task_id)
        if task is None or task.get("id") != task_id:
            return {"ok": False, "error": "任务不存在"}
        if core.is_task_active(task_id):
            return {"ok": False, "busy": True,
                    "error": "任务正在下载中，请先停止或走新流程"}
        if taskport.nas_scope_active():
            _, error = self._resolve_runtime_folder(task.get("folder"))
            if error:
                return {"ok": False, "error": error}
        info = core.scan_group_info(task)
        params = {key: value for key, value in (task.get("params") or {}).items()
                  if key in self._scan_param_whitelist()}
        scan_date = time.strftime("%Y-%m-%d")
        params.update({
            "channel": info["channel"],
            "date_from": info["date_from"],
            "min_id": info["watermark_id"],
            "scan_task_id": task_id,
            "scan_base_title": info["base_title"],
            "scan_date": scan_date,
        })
        params.pop("date_to", None)
        token, error = self._acquire_scan_group(task_id, info)
        if error:
            return {"ok": False, "busy": True, "error": error}
        return {
            "ok": True,
            "token": token,
            "params": params,
            "folder": info["folder"],
            "title": info["base_title"] + " · 扫新 " + scan_date,
            "watermark_id": info["watermark_id"],
            "date_from": info["date_from"],
            "group_size": info["group_size"],
        }

    # ---------- 外观模式 ----------
    def get_appearance(self):
        """外观：dark=静态暗（默认）/ light=静态亮 / liquid=实时透明液态玻璃。"""
        return {"ok": True, "mode": self.cfg.get("appearance", "dark")}

    def set_appearance(self, mode):
        # "bing" is the daily-wallpaper theme. Its image is fetched by the
        # wallpaper cache, not by the Windows backdrop sampler, so it is valid
        # on every host (desktop, browser, container).
        if mode not in ("dark", "light", "liquid", "bing"):
            return {"ok": False, "error": "未知外观模式"}
        self.cfg["appearance"] = mode
        core.save_config(self.cfg)
        if sys.platform == "win32":
            try:
                self._apply_mode(mode)
            except Exception as e:
                print("[GUI] 切换外观失败：", e)
        return {"ok": True}

    def _apply_mode(self, mode):
        """把取光任务的启停 marshal 到 UI 线程（经宿主适配接口）。"""
        host_app, drv = self.host, self._drv
        if host_app is None or drv is None:
            return

        def _do():
            drv.set_mode(mode)

        host_app.ui_invoke(_do)

    # ---------- client 生命周期辅助 ----------
    def _new_client(self):
        # T56 Bug1：构造前补凭证（全新数据目录未先 connect 直接 send_code
        # 时 self.cfg 为空，此处同步补齐并落盘，消除 KeyError 风险）
        self.cfg = core.ensure_builtin_credentials()
        return TelegramClient(
            core.SESSION_PATH, self.cfg["api_id"], self.cfg["api_hash"],
            flood_sleep_threshold=120, raise_last_call_error=True,
        )

    def _discard_client(self, client):
        """断开并丢弃一个（可能半连接的）client，任何失败都吞掉。
        T58 2.1：client 一经丢弃，其内存中的 phone_code_hash 随之消亡，
        _code_sent 复位（集中覆盖 connect/_ensure_client/send_code/
        logout_promote 全部丢弃调用点）。"""
        self._code_sent = False
        self._code_delivery = {}
        if client is getattr(self, "_qr_client", None):
            self._qr_client = None
            self._qr_pending_password = False
        if client is None:
            return

        async def _do():
            try:
                await client.disconnect()
            except Exception:
                pass

        try:
            self.engine.submit(_do())
        except Exception:
            pass

    def _cancel_qr_login(self):
        manager = getattr(self, "_qr_login", None)
        client = getattr(self, "_qr_client", None)
        if manager is not None:
            manager.cancel()
        self._qr_client = None
        self._qr_pending_password = False
        if client is not None:
            self._discard_client(client)

    def _remove_session_files(self):
        for p in (core.SESSION_PATH + ".session",
                  core.SESSION_PATH + ".session-journal"):
            try:
                pathlib.Path(p).unlink()
            except Exception:
                pass

    def _ensure_client(self):
        """client 缺失时（connect() 曾失败）新建并连接。返回 None 或错误串。"""
        if self.client is not None:
            return None
        client = self._new_client()

        async def _do():
            # 连接整体限时 20s（对齐 connect() 的 wait_for 上限）：
            # 网络不通时快速失败，不让 send_code 无限挂起。
            await asyncio.wait_for(client.connect(), timeout=20.0)

        try:
            self.engine.submit(_do())
        except Exception as e:
            # 半成品 client 绝不保留（对齐 connect()/send_code 失败路径）
            self._discard_client(client)
            if type(e).__name__ in ("TimeoutError", "asyncio.TimeoutError"):
                return ("连接 Telegram 服务器超时（20 秒）。\n"
                        "请检查网络或代理后重试；若桌面版正在运行，"
                        "请先关闭它再启动。")
            return f"{type(e).__name__}: {e}"
        self.client = client
        return None

    def set_api_credentials(self, api_id, api_hash):
        """Web 首跑向导写入 api_id/api_hash；不改 Telethon 登录流程。"""
        if self.client is not None:
            return {"ok": False, "error": "已连接 Telegram，请先退出登录"}
        self._cancel_qr_login()
        aid = str(api_id or "").strip()
        ahash = str(api_hash or "").strip()
        if not aid.isdigit() or not 1 <= int(aid) <= 9_999_999_999:
            return {"ok": False, "error": "api_id 必须是正整数"}
        if len(ahash) != 32 or any(c not in "0123456789abcdefABCDEF"
                                   for c in ahash):
            return {"ok": False, "error": "api_hash 必须是 32 位十六进制字符串"}
        core.ensure_dirs_and_migrate()
        cfg = core.load_config()
        cfg["api_id"] = int(aid)
        cfg["api_hash"] = ahash.lower()
        cfg.pop("builtin_api", None)
        core.save_config(cfg)
        self.cfg = cfg
        return {"ok": True}

    # ---------- 退出登录 ----------
    def logout(self):
        """退出登录。T56 Bug5：有小号（cfg 已配置且 session 文件在——
        adding 半成品绝不提升）时第一次退出 = 主号 Telegram 注销 + 小号
        会话提升为主号 + 进程内重建连接（返回 stage=promoted）；无小号 =
        维持既有清光语义（stage=logged_out）。重连失败仍返回 promoted
        +warning（本地授权有效，下次启动自动恢复，绝不回滚文件）。
        busy 闸：下载 ACTIVE_SESSIONS / 目录搬运 MOVING_TASKS / 小号
        添加中 / 小号下载忙，任一非空拒绝（文案单一真源 LOGOUT_BUSY_TEXT）。"""
        if (core.any_active() or core.any_task_moving()
                or self._pool.alt_adding()
                or self._pool.busy_snapshot().get(core.ACCT_ALT, 0) > 0):
            return {"ok": False, "busy": True,
                    "error": core.LOGOUT_BUSY_TEXT}
        # alt 判定双条件：cfg 已配置 且 alt session 文件在（契约 Q3：
        # accounts 正常态只在 alt 登录成功后写入，"有 accounts 无文件"
        # 只能来自提升中断——由启动对账收敛，不当提升依据）
        has_alt = (core.alt_configured()
                   and pathlib.Path(
                       core.session_path_for(core.ACCT_ALT)
                       + ".session").exists())
        if has_alt:
            return self._logout_promote()
        return self._logout_plain()

    def _logout_plain(self):
        """无小号：既有清光语义（T55 登出），返回体补 stage=logged_out。"""
        client = self.client

        async def _do():
            if client is None:
                return
            try:
                await client.log_out()
            except Exception:
                # 网络异常等导致服务端注销失败，也要本地断开，
                # 否则旧连接仍占着事件循环
                try:
                    await client.disconnect()
                except Exception:
                    pass

        try:
            if client is not None:
                self.engine.submit(_do())
        except Exception:
            pass
        # T51：主号退出时断开小号运行态（不删 alt 文件/配置）
        try:
            self.engine.submit(self._pool.shutdown_alts())
        except Exception:
            pass
        self.client = None
        self._code_sent = False
        self._code_delivery = {}
        if self.guest:
            print("[GUI] guest=False（logout）")
        self.guest = False
        self._clear_search_state()
        self._remove_session_files()
        # 清掉已保存手机号，重新登录时从输入手机号开始。
        # T56：以盘上 cfg 为准重读再写（内存 self.cfg 可能已被提升
        # 流程/其它写盘点更新，直接写回会把旧键复活）
        cfg = core.load_config()
        cfg.pop("phone", None)
        try:
            core.save_config(cfg)
        except Exception:
            pass
        self.cfg = cfg
        return {"ok": True, "stage": "logged_out"}

    def _logout_promote(self):
        """T56 Bug5：有 alt 的退出编排——主号注销（失败降级 disconnect
        → alt 最佳努力取 phone 后断开 → 主号残留文件扫尾 → alt 会话
        文件提升 → cfg 单次写 → 池清态 → 进程内重连（wait_for 20s）→
        adopt+me 缓存。返回 {ok, stage:"promoted"}（重连失败仍 promoted
        +warning，不回滚——服务端主号已注销，回滚只会得到死会话）。"""
        client = self.client
        # T58 2.1：退出/提升路径无待验证码
        self._code_sent = False
        self._code_delivery = {}

        async def _main_do():
            # 主号 Telegram 授权注销；限时 20s 防挂死，失败/超时降级
            # disconnect（沿用既有"本地照登出"语义）
            if client is None:
                return
            try:
                await asyncio.wait_for(client.log_out(), timeout=20.0)
                return
            except Exception:
                pass
            try:
                await client.disconnect()
            except Exception:
                pass

        async def _alt_do():
            # 最佳努力：惰性连上小号拿 phone（cfg 回填用），拿完优雅断开
            # （get_me 失败不阻断——授权会话不依赖 phone）
            phone = ""
            try:
                c = await asyncio.wait_for(
                    self._pool.aclient(core.ACCT_ALT), timeout=20.0)
                try:
                    me = await asyncio.wait_for(c.get_me(), timeout=10.0)
                    phone = getattr(me, "phone", "") or ""
                except Exception:
                    pass
            except Exception:
                pass
            c = self._pool.clients.get(core.ACCT_ALT)
            if c is not None:
                try:
                    await c.disconnect()
                except Exception:
                    pass
            return phone

        try:
            if client is not None:
                self.engine.submit(_main_do())
        except Exception:
            pass
        alt_phone = ""
        try:
            alt_phone = self.engine.submit(_alt_do()) or ""
        except Exception:
            alt_phone = ""
        # 主号残留会话文件扫尾（log_out 内 telethon 会自删 .session 本体；
        # -journal 等残留在此清）
        self._remove_session_files()
        # alt 会话文件提升为主号（RPC 线程同步段，毫秒级）
        # alt 会话文件提升为主号（RPC 线程同步段，毫秒级）；成功判据：
        # 主号 .session 出现在 moved（两侧同为 str(Path()) 规范化后
        # 比较，免受正反斜杠拼接差异影响）
        moved = core.promote_alt_session_files()
        if str(pathlib.Path(core.SESSION_PATH + ".session")) \
                not in moved["moved"]:
            # 提升失败（.session 改名未成，常见为被占用）：alt 文件原地
            # 保留、cfg 不动——重启时启动对账按残缺组合自愈；当前进程
            # 维持登出视图
            self.client = None
            self.guest = False
            self._clear_search_state()
            return {"ok": False,
                    "error": "小号会话提升失败（会话文件被占用），"
                             "请重启应用后重试"}
        # cfg 单次写：pop accounts + phone 置小号（alt phone 是本轮
        # 最佳努力取的展示便利值，取不到为空——授权不依赖 phone）
        cfg = core.load_config()
        cfg.pop("accounts", None)
        cfg["phone"] = alt_phone
        try:
            core.save_config(cfg)
        except Exception:
            pass          # 写失败不回滚文件；重启由启动对账组合 B 自愈
        self.cfg = cfg
        # 池清态：旧主号 + 旧 alt 运行态全清（连接已断、文件已改）
        self._pool.shutdown_main_state()
        self._pool.reset_alt_runtime()
        # 内存态收尾（与无 alt 登出路径一致的部分——账号态留空，
        # 由下方重连成功后 re-adopt）
        self.client = None
        if self.guest:
            print("[GUI] guest=False（logout promote）")
        self.guest = False
        self._clear_search_state()
        # 进程内重建连接（不重启进程）：SESSION_PATH 已是提升后会话
        new_client = self._new_client()
        ready = False
        try:
            async def _reconnect():
                async def _do():
                    await new_client.connect()
                    if await new_client.is_user_authorized():
                        return "ok"
                    raise RuntimeError("新主号会话未授权")
                return await asyncio.wait_for(_do(), timeout=20.0)
            ready = (self.engine.submit(_reconnect()) == "ok")
        except Exception:
            ready = False
        if ready:
            self.client = new_client
            self._adopt_and_cache_me()
            return {"ok": True, "stage": "promoted"}
        # 重连失败：client 丢弃（下次启动 connect() 自动恢复），
        # 仍返回 promoted+warning
        self._discard_client(new_client)
        return {"ok": True, "stage": "promoted",
                "warning": "小号已提升为主号；当前网络连接失败，"
                           "下次启动将自动恢复登录"}

    # ---------- 登录 ----------
    def set_guest(self, on=True):
        """进入/退出游客（离线受限）模式。

        - 纯内存态，严禁写盘（重启进程必然复位为 False）；
        - 已登录（client 非 None）时拒绝进入游客模式；
        - 立即返回（毫秒级），不触网、不碰 EngineLoop。
        """
        if not isinstance(on, bool):
            on = False
        if self.client is not None:
            print("[GUI] set_guest 拒绝：已登录账号无需进入游客模式")
            return {"ok": False, "error": "已登录账号无需进入游客模式"}
        # T51：池内有 alt 就绪/adding 时拒绝进入游客模式
        # （退出游客 on=False 不受限）
        if on and self._pool.alt_ready_or_adding():
            print("[GUI] set_guest 拒绝：已有小号登录信息")
            return {"ok": False, "error": "已有小号登录信息，请先移除小号再进入游客模式"}
        self.guest = on
        print(f"[GUI] guest={self.guest}")
        return {"ok": True, "guest": self.guest}

    def login_state(self):
        # T58 2.3：新三态口径（has_session 不再读 .session 文件）。
        # has_session 新语义=“本轮已发码待验证”，仅在 _code_sent 时为 true。
        if self.client is not None:
            if self._code_sent:
                state = {"logged_in": False, "has_session": True,
                         "guest": bool(self.guest)}
                if self._code_delivery:
                    state["delivery"] = self._code_delivery.get("delivery", "unknown")
                    state["delivery_info"] = dict(self._code_delivery)
                    state["notice"] = core.sent_code_hint(self._code_delivery)
                return state
            return {"logged_in": True, "guest": False}
        manager = getattr(self, "_qr_login", None)
        qr_state = manager.state() if manager is not None else {"active": False}
        if getattr(self, "_qr_pending_password", False):
            qr_state["need_password"] = True
        return {"logged_in": False, "has_session": False,
                "guest": bool(self.guest), "qr": qr_state}

    def _adopt_and_cache_me(self):
        """T51：主号就绪（connect ok / verify ready 后调用）——交池
        托管（幂等，池不断开主号）+ 缓存 get_me（失败只吞，不影响
        RPC 返回；account_list 自身绝不触网）。
        T56 Bug3：同一处 fire-and-forget 预热小号（run_coroutine_
        threadssafe 提交即返回，绝不阻塞本方法/engine.submit 等待）。"""
        self._pool.adopt_main(self.client)
        primary = self.client
        self._draft_account = (None, None)

        async def _do():
            u = await primary.get_me()
            if self.client is not primary:
                return
            self._draft_account = (primary, getattr(u, "id", None))
            self._pool.me_cache[core.ACCT_MAIN] = {
                "name": u.first_name or "", "username": u.username or "",
                "phone": u.phone or ""}

        try:
            self.engine.submit(_do())
        except Exception:
            pass

        # T56 Bug3：小号预热（静默、失败吞掉；warm 内部自带
        # 前置判定/20s 限时/失败回落 has_session）
        async def _warm():
            try:
                await self._pool.warm_alt()
            except Exception as e:
                print(f"[acct] 小号预热异常已吞：{type(e).__name__}")

        try:
            asyncio.run_coroutine_threadsafe(_warm(), self.engine.loop)
        except Exception:
            pass

    def connect(self):
        with self._connect_lock:
            if self.client is None:
                started, recent = self._connect_recent
                if recent is not None and time.monotonic() - started < 8.0:
                    return recent
            result = self._connect_locked()
            if self.client is None:
                self._connect_recent = (time.monotonic(), result)
            else:
                self._connect_recent = (0.0, None)
            return result

    def _connect_locked(self):
        # T58 2.2：早退分支按 _code_sent 区分——已发码待验证 → need_code；
        # 已授权就绪 → {"ok":True}（前端等同 ready）。
        if self.client is not None:
            if self._code_sent:
                result = {"ok": True, "stage": "need_code"}
                if self._code_delivery:
                    result["delivery"] = self._code_delivery.get(
                        "delivery", "unknown")
                    result["delivery_info"] = dict(self._code_delivery)
                    result["notice"] = core.sent_code_hint(self._code_delivery)
                return result
            return {"ok": True}
        # v2.6：二维码会话期间，页面入场探测不得重建普通 session 并取消
        # 正在等待扫码的临时 client；直接告诉前端停在二维码步骤。
        manager = getattr(self, "_qr_login", None)
        if manager is not None:
            qr_state = manager.state()
            if getattr(self, "_qr_pending_password", False):
                return {"ok": True, "stage": "need_password"}
            if qr_state.get("active"):
                return {"ok": True, "stage": "qr_waiting"}
        core.ensure_dirs_and_migrate()
        # T56 Bug1：GUI 改用非交互补凭证（绝不 input；phone 缺失由
        # need_phone 步骤补），消除 windowed GUI 无控制台时的冻结风险
        self.cfg = core.ensure_builtin_credentials()
        client = self._new_client()
        # T58 2.1：新建探测 client → 本轮无待验证码
        self._code_sent = False
        self._code_delivery = {}
        self._cancel_qr_login()

        async def _do():
            return await telegram_login.probe_authorization(client, timeout=20.0)

        try:
            status = self.engine.submit(_do())
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            # 半成品 client 不能保留，否则后续 send_code 会拿到死连接/None
            self._discard_client(client)
            if type(e).__name__ == "AuthKeyDuplicatedError":
                # 会话密钥已被服务端作废（同一 session 被两处 IP 同时使用），
                # 删除会话文件，稍后由 send_code 走全新连接
                self._remove_session_files()
                msg += "\n本地登录信息已失效，请直接重新发送验证码登录。"
            if type(e).__name__ in ("TimeoutError", "asyncio.TimeoutError"):
                msg = ("连接 Telegram 服务器超时（20 秒）。\n"
                       "请检查网络或代理后重试；若桌面版正在运行，"
                       "请先关闭它再启动。")
            if "locked" in msg or "is locked" in msg:
                return {"ok": False, "busy": True,
                        "error": "会话正被其它程序占用（桌面版还在运行？），请先关闭后重试。"}
            return {"ok": False, "error": msg}
        if status == "ok":
            self.client = client
            if self.guest:
                print("[GUI] guest=False（connect 就绪）")
            self.guest = False
            self._adopt_and_cache_me()       # T51：主号就绪交池托管
            return {"ok": True, "stage": "ready"}
        # need_phone：探测 client 未授权，丢弃（不留半成品——否则
        # login_state 会误判 logged_in，且下次 connect 早退返 ready）。
        # cfg phone 仅作 phone_prefill 预填，绝不触发任何发送。
        self._discard_client(client)
        return {"ok": True, "stage": "need_phone",
                "phone_prefill": self.cfg.get("phone") or ""}

    @staticmethod
    def _is_net_exc(e):
        return telegram_login.is_net_exc(e)

    def _submit_net_retry(self, coro_fn, *, retry=True):
        return telegram_login.submit_net_retry(
            coro_fn, retry=retry, submit=self.engine.submit,
            is_net_exc=self._is_net_exc)

    def _map_send_code_exc(self, e):
        return telegram_login.map_send_code_exc(e, is_net_exc=self._is_net_exc)

    def send_code(self, phone):
        # connect() 失败后 self.client 可能为 None，先补建连接。
        # _ensure_client 失败（连接都没建成、无 hash）时不带 recoverable。
        err = self._ensure_client()
        if err:
            return {"ok": False, "error": err}

        async def _do():
            return await self.client.send_code_request(phone)

        try:
            sent_code = self._submit_net_retry(_do, retry=False)
        except Exception as e:
            _login_log.info("主号发码失败：%s", type(e).__name__)
            ename = type(e).__name__
            if ename == "AuthKeyDuplicatedError":
                # T58 2.4：维持现行清理（discard+置空+删会话文件），
                # 且强制无 recoverable
                self._discard_client(self.client)
                self.client = None
                self._remove_session_files()
                self._code_sent = False
                self._code_delivery = {}
                return {"ok": False, "error": f"{ename}: {e}"}
            mapped = self._map_send_code_exc(e)
            if mapped.get("__soft__"):
                _login_log.info("主号发码软成功：%s", ename)
                # 首次发送已成功，升级重发失败；实际投递渠道未知
                self.cfg["phone"] = phone
                core.save_config(self.cfg)
                self._code_sent = True
                self._code_delivery = {}
                return {"ok": True, "stage": "need_code",
                        "delivery": "unknown",
                        "notice": core.app_code_only_hint()}
            return mapped
        info = core.sent_code_delivery(sent_code)
        _login_log.info(
            "主号发码响应：%s", info)
        self._code_delivery = info
        self.cfg["phone"] = phone
        core.save_config(self.cfg)
        self._code_sent = True
        notice = core.sent_code_hint(info)
        if core.app_code_only(info):
            notice = core.app_code_only_hint()
            _login_log.info("主号发码：仅 App 投递且无备用渠道")
        return {"ok": True, "stage": "need_code",
                "delivery": info["delivery"], "delivery_info": info,
                "notice": notice}

    def _map_verify_exc(self, e):
        return telegram_login.map_verify_exc(e, is_net_exc=self._is_net_exc)

    def _finalize_qr_login(self, client, message):
        """二维码登录成功后复用现有会话/账号池收口，并丢弃临时 client。"""
        self._qr_login.cancel()
        if self._qr_client is client:
            self._qr_client = None
        self._qr_pending_password = False
        self.client = client
        self.guest = False
        self._code_sent = False
        self._code_delivery = {}
        self._adopt_and_cache_me()
        return {"ok": True, "stage": "ready", "message": message}

    def qr_login_start(self):
        if self.client is not None and not self._code_sent:
            return {"ok": False, "error": "已经登录 Telegram"}
        if self.client is not None and self._code_sent:
            self._discard_client(self.client)
            self.client = None
            self._code_sent = False
            self._code_delivery = {}
            self._connect_recent = (0.0, None)
        if not hasattr(self, "_qr_login"):
            self._qr_login = telegram_login.QRLoginManager(logger=_login_log)
        core.ensure_dirs_and_migrate()
        self.cfg = core.ensure_builtin_credentials()
        self._code_sent = False
        self._code_delivery = {}
        self._qr_pending_password = False

        def lease_client(client):
            self._qr_client = client

        def client_factory():
            # v2.6：二维码登录必须写主 session（SESSION_PATH）。若写独立
            # `-qr` 文件，扫码得到的授权只存在该临时文件里，主流程重启后
            # 仍读不到登录态，用户会被要求反复扫码。
            return TelegramClient(
                core.SESSION_PATH,
                self.cfg["api_id"], self.cfg["api_hash"],
                flood_sleep_threshold=120, raise_last_call_error=True,
            )

        return self._qr_login.start(
            lease_client=lease_client,
            client_factory=client_factory,
            engine=self.engine,
            password_error=SessionPasswordNeededError,
        )

    def qr_login_status(self):
        if self.client is not None:
            return {"ok": True, "stage": "ready"}
        state = self._qr_login.state()
        if self._qr_pending_password:
            return {"ok": True, "stage": "need_password"}
        if not state.get("active"):
            return {"ok": False, "error": "二维码会话不存在或已过期"}
        return {"ok": True, "stage": "qr_waiting",
                "expires_in": state.get("expires_in", 0)}

    def qr_login_cancel(self):
        manager = getattr(self, "_qr_login", None)
        client = getattr(self, "_qr_client", None)
        if manager is not None:
            manager.cancel()
        self._qr_client = None
        self._qr_pending_password = False
        if client is not None:
            self._discard_client(client)
        return {"ok": True}

    def qr_login_password(self, password):
        client = self._qr_client
        if client is None or not self._qr_pending_password:
            return {"ok": False, "error": "当前没有等待两步验证的二维码登录"}

        async def _do():
            try:
                await client.sign_in(password=password)
                return "ready"
            except PasswordHashInvalidError as exc:
                return f"__err__{type(exc).__name__}: {exc}"

        try:
            result = self.engine.submit(_do())
        except Exception as exc:
            return self._map_verify_exc(exc)
        if isinstance(result, str) and result.startswith("__err__"):
            return {"ok": False, "error": "两步验证密码错误"}
        return self._finalize_qr_login(client, "扫码登录完成")

    def verify_code(self, code):
        async def _do():
            try:
                await self.client.sign_in(self.cfg.get("phone"), code)
                return "ready"
            except SessionPasswordNeededError:
                return "need_password"
            except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
                return f"__err__{type(e).__name__}: {e}"
        try:
            r = self.engine.submit(_do())
        except Exception as e:
            # D1 加固：网络异常不再裸抛（"验证码登录也报错"根因），
            # 统一映射为 UI 可消费的返回形状
            return self._map_verify_exc(e)
        if r.startswith("__err__"):
            # PhoneCodeInvalid/Expired：仍在 code 步，_code_sent 保持 True
            return {"ok": False, "error": r[len("__err__"):]}
        if r in ("ready", "need_password"):
            # T58 2.5：代码已核验（need_password 时代码也已通过）→ 清标志
            self._code_sent = False
            self._code_delivery = {}
        if r == "ready" and self.guest:
            print("[GUI] guest=False（verify_code 就绪）")
            self.guest = False
        if r == "ready":
            self._adopt_and_cache_me()       # T51：主号就绪交池托管
        return {"ok": True, "stage": r}

    def qr_login_poll(self):
        if self.client is not None:
            return {"ok": True, "stage": "ready"}
        session = self._qr_login._session
        if session is None:
            if self._qr_pending_password:
                return {"ok": True, "stage": "need_password"}
            return {"ok": False, "error": "二维码会话不存在或已过期"}
        result = session.result
        if result is None:
            return {"ok": True, "stage": "qr_waiting",
                    "expires_in": max(0, int(session.expires - time.time()))}
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error", "二维码登录失败")}
        if result.get("stage") == "need_password":
            self._qr_pending_password = True
            return {"ok": True, "stage": "need_password"}
        return self._finalize_qr_login(session.client, "扫码登录完成")

    def verify_password(self, password):
        async def _do():
            try:
                await self.client.sign_in(password=password)
                return "ready"
            except PasswordHashInvalidError as e:
                return f"__err__{e}"
        try:
            r = self.engine.submit(_do())
        except Exception as e:
            # D1 加固：同 verify_code，网络异常统一映射不裸抛
            return self._map_verify_exc(e)
        if r.startswith("__err__"):
            return {"ok": False, "error": r[len("__err__"):]}
        if r == "ready" and self.guest:
            print("[GUI] guest=False（verify_password 就绪）")
            self.guest = False
        if r == "ready":
            self._adopt_and_cache_me()       # T51：主号就绪交池托管
        return {"ok": True, "stage": r}

    def me(self):
        if self.client is None:
            print("[GUI] need_login: me")
            return {"ok": False, "need_login": True}
        # 账号资料先吃池内缓存（_adopt_and_cache_me 登录就绪时已预热）：
        # get_me 是一次真实网络往返，登录成功后再等它会把「获取账号资料中…」
        # 挂在卡上好几秒（用户实测等待过长）。缓存命中直接返回，0 等待。
        cached = self._pool.me_cache.get(core.ACCT_MAIN) or {}
        if cached.get("name") or cached.get("username") or cached.get("phone"):
            return {"ok": True, "cached": True,
                    "name": cached.get("name", ""),
                    "username": cached.get("username", ""),
                    "phone": cached.get("phone", "")}
        async def _do():
            # 冷缓存：限时取一次；网络慢也不让登录卡无限转圈
            primary = self.client
            user = await asyncio.wait_for(primary.get_me(), timeout=8)
            if self.client is not primary:
                raise RuntimeError("account_changed")
            self._draft_account = (primary, getattr(user, "id", None))
            return user
        try:
            u = self.engine.submit(_do())
        except Exception:
            # 拿不到资料不该挡住登录成功：回退手机号（或空串），卡片不再转圈
            phone = str(self.cfg.get("phone") or "")
            return {"ok": True, "partial": True, "name": "", "username": "",
                    "phone": phone}
        # T58 2.6：成功同步回填主号 me 缓存（account_list 只读该缓存）
        self._pool.me_cache[core.ACCT_MAIN] = {
            "name": u.first_name or "", "username": u.username or "",
            "phone": u.phone or ""}
        return {"ok": True, "name": u.first_name or "", "username": u.username or "",
                "phone": u.phone or ""}

    # ---------- T51 账号池 RPC（5 个；除 account_list 外主号就绪+非游客闸门） ----------

    def _acct_gate(self):
        """账号管理闸门：游客态（用户明确进入）优先返回游客拒绝；
        主号未就绪 -> need_login。返回拒绝 dict 或 None（通过）。"""
        if self.guest:
            return {"ok": False, "error": "游客模式下不可管理账号"}
        if self.client is None:
            print("[GUI] need_login: account rpc")
            return {"ok": False, "need_login": True}
        return None

    def account_list(self):
        """账号列表快照（不触网）：main 恒在列；alt1 仅在已配置或
        adding 中时在列。main phone 补 cfg；me 取登录成功缓存。"""
        rows = []
        for a in self._pool.snapshot():
            a = dict(a)
            if a["id"] == core.ACCT_MAIN:
                a["phone"] = (self.cfg.get("phone") or "")
            rows.append(a)
        return {"ok": True, "guest": bool(self.guest), "accounts": rows}

    def account_add_start(self, account_id, phone):
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持添加小号（alt1）"}
        phone = (phone or "").strip()
        if not phone:
            return {"ok": False, "error": "手机号不能为空"}
        # T58 2.7 重入回收：上次向导取消/返回留下的半成品（前端"取消"
        # 不调后端，池 _adding 残留会让下次添加永远报"正在添加中"）——
        # 先丢弃旧半成品（断旧 client），再走正常 add_start。"正在添加中"
        # 只留作下方防御性兜底，正常重入不透传给用户。
        if self._pool.alt_adding():
            self.engine.submit(self._pool._cleanup_add())
        try:
            stage = self.engine.submit(
                self._pool.add_start(account_id, phone))
            if isinstance(stage, dict) and stage.get("stage") == "need_code":
                info = stage.get("delivery_info") or {}
                _login_log.info(
                    "小号发码响应：%s", info)
                self._code_delivery = info
                return {"ok": True, "stage": "need_code",
                        "delivery": info.get("delivery", "unknown"),
                        "delivery_info": info,
                        "notice": core.sent_code_hint(info)}
        except Exception as e:
            _login_log.info("小号发码失败：%s", type(e).__name__)
            # 池域逻辑错误（已存在/正在添加中）优先按原语义返回，不走
            # 网络异常映射（避免把池错误误判为可恢复）
            if "已存在" in str(e):
                return {"ok": False, "error": "小号已存在"}
            if "正在添加中" in str(e):
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            # T58 2.7：与 send_code 同一辅助映射（软成功/网络族/未知…）
            mapped = self._map_send_code_exc(e)
            if mapped.get("__soft__"):
                _login_log.info("小号发码软成功：%s", type(e).__name__)
                self._code_delivery = {}
                return {"ok": True, "stage": "need_code",
                        "delivery": "unknown",
                        "notice": core.app_code_only_hint()}
            return mapped
        return {"ok": True, "stage": stage}

    def account_verify_code(self, account_id, code):
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持小号（alt1）"}
        try:
            stage = self.engine.submit(
                self._pool.add_verify_code(account_id, code))
        except Exception as e:
            # 与 verify_code 同形：PhoneCodeInvalid/Expired 等原样透传
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": True, "stage": stage}

    def account_verify_password(self, account_id, password):
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持小号（alt1）"}
        try:
            stage = self.engine.submit(
                self._pool.add_verify_password(account_id, password))
        except Exception as e:
            # 与 verify_password 同形：PasswordHashInvalid 等原样透传
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": True, "stage": stage}

    def account_add_qr_start(self, account_id):
        """小号扫码登录：独立二维码会话，写小号 session 文件。"""
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持添加小号（alt1）"}
        if self._pool.clients.get(core.ACCT_ALT) is not None:
            return {"ok": False, "error": "小号已存在"}
        if self._pool.alt_adding():
            self.engine.submit(self._pool._cleanup_add())
        core.ensure_dirs_and_migrate()
        self.cfg = core.ensure_builtin_credentials()
        if not hasattr(self, "_qr_login_alt"):
            self._qr_login_alt = telegram_login.QRLoginManager(logger=_login_log)

        def lease_client(client):
            self._pool._adding[core.ACCT_ALT] = {"client": client, "phone": ""}
            self._pool.state[core.ACCT_ALT] = "adding"

        def client_factory():
            return TelegramClient(
                core.session_path_for(core.ACCT_ALT),
                self.cfg["api_id"], self.cfg["api_hash"],
                flood_sleep_threshold=120, raise_last_call_error=True,
            )

        result = self._qr_login_alt.start(
            lease_client=lease_client,
            client_factory=client_factory,
            engine=self.engine,
            password_error=SessionPasswordNeededError,
        )
        if result.get("ok"):
            result["stage"] = "qr"
        return result

    def account_add_qr_poll(self, account_id):
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持添加小号（alt1）"}
        if self._pool.clients.get(core.ACCT_ALT) is not None:
            return {"ok": True, "stage": "ready"}
        manager = getattr(self, "_qr_login_alt", None)
        if manager is None:
            return {"ok": False, "error": "二维码会话不存在或已过期"}
        session = manager._session
        if session is None:
            if self._pool.state.get(core.ACCT_ALT) == "need_password":
                return {"ok": True, "stage": "need_password"}
            return {"ok": False, "error": "二维码会话不存在或已过期"}
        result = session.result
        if result is None:
            return {"ok": True, "stage": "qr_waiting",
                    "expires_in": max(0, int(session.expires - time.time()))}
        if not result.get("ok"):
            self.engine.submit(self._pool._cleanup_add())
            return {"ok": False, "error": result.get("error", "二维码登录失败")}
        if result.get("stage") == "need_password":
            self._pool.state[core.ACCT_ALT] = "need_password"
            return {"ok": True, "stage": "need_password"}
        return self._finalize_alt_qr_login(session.client)

    def account_add_qr_password(self, account_id, password):
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持添加小号（alt1）"}
        manager = getattr(self, "_qr_login_alt", None)
        session = manager._session if manager is not None else None
        client = session.client if session is not None else None
        if client is None or self._pool.state.get(core.ACCT_ALT) != "need_password":
            return {"ok": False, "error": "当前没有等待两步验证的二维码登录"}

        async def _do():
            try:
                await client.sign_in(password=password)
                return "ready"
            except PasswordHashInvalidError as exc:
                return f"__err__{type(exc).__name__}: {exc}"

        try:
            result = self.engine.submit(_do())
        except Exception as exc:
            return self._map_verify_exc(exc)
        if isinstance(result, str) and result.startswith("__err__"):
            return {"ok": False, "error": "两步验证密码错误"}
        return self._finalize_alt_qr_login(client)

    def account_add_qr_cancel(self, account_id):
        """取消小号扫码：断开半成品并按池失败路径清理。"""
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持添加小号（alt1）"}
        manager = getattr(self, "_qr_login_alt", None)
        if manager is not None:
            manager.cancel()
        if self._pool.alt_adding():
            self.engine.submit(self._pool._cleanup_add())
        return {"ok": True}

    def _finalize_alt_qr_login(self, client):
        """小号扫码成功收口：走池 _finish_add 同款落盘/状态流转。"""
        manager = getattr(self, "_qr_login_alt", None)
        if manager is not None:
            manager.cancel()
        ent = self._pool._adding.pop(core.ACCT_ALT, None)
        self._pool.clients[core.ACCT_ALT] = client
        self._pool.me_cache[core.ACCT_ALT] = None

        async def _do():
            me = None
            try:
                me = await client.get_me()
                self._pool.me_cache[core.ACCT_ALT] = {
                    "name": me.first_name or "", "username": me.username or "",
                    "phone": me.phone or ""}
            except Exception:
                self._pool.me_cache[core.ACCT_ALT] = None
            if me is not None and getattr(me, "phone", None):
                self._pool._alt_phone = me.phone
            self._pool.state[core.ACCT_ALT] = "ready"
            self._pool._alt_cfg = True
            core.save_accounts_add_alt()

        self.engine.submit(_do())
        return {"ok": True, "stage": "ready"}

    def account_remove(self, account_id):
        if account_id == core.ACCT_MAIN:
            return {"ok": False, "error": "主号请使用退出登录"}
        gate = self._acct_gate()
        if gate is not None:
            return gate
        if account_id != core.ACCT_ALT:
            return {"ok": False, "error": "仅支持小号（alt1）"}
        # 同步段先判（RPC 线程毫秒级拒绝；池内 remove_account 再判一次）
        if (core.any_active()
                or self._pool.alt_adding()
                or self._pool.busy_snapshot().get(core.ACCT_ALT, 0) > 0):
            return {"ok": False, "busy": True,
                    "error": "小号仍有下载任务，请先中止后再移除。"}
        try:
            self.engine.submit(self._pool.remove_account(account_id))
        except core.AccountBusy:
            return {"ok": False, "busy": True,
                    "error": "小号仍有下载任务，请先中止后再移除。"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": True}

    # ---------- 频道预览（高级搜索；T48 改为 300ms ACK 作业式） ----------
    # N-02：明显不可能解析的输入（空串、私链 t.me/c/…、非链接/含空格文本）
    # 在 ACK 前零成本拒绝，避免“ok:true 但永远搜不到结果”。
    def _preview_precheck(self, params):
        """preview 本地格式预检（绝不触网）；返回错误文案，空串表示通过。"""
        if not isinstance(params, dict):
            return "参数必须是对象"
        text = str(params.get("channel", "") or "").strip()
        if not text:
            return "请输入频道或链接"
        if _PREVIEW_PRIVATE_RE.search(text):
            return ("私有频道链接（t.me/c/…）无法直接解析：请改用公开频道的 "
                    "@用户名 或 t.me/<用户名> 链接")
        try:
            values = [params.get(key) for key in ("min_duration", "max_duration")]
            if any(v is not None and type(v) not in (int, float, str) for v in values):
                return "视频时长必须是非负整数秒"
            bounds = [float(v or 0) for v in values]
        except (ValueError, TypeError, OverflowError):
            return "视频时长必须是非负整数秒"
        if any(v < 0 or not v.is_integer() for v in bounds):
            return "视频时长必须是非负整数秒"
        if bounds[1] and bounds[0] > bounds[1]:
            return "最短时长不能超过最长时长"
        channel_name, _ref_mid = core.parse_channel_ref(text)
        if not _PREVIEW_ENTITY_RE.fullmatch(channel_name or ""):
            return f"无法识别的频道或链接：{text}"
        return ""

    def preview(self, params):
        """params: 前端组装的高级搜索参数对象。

        T48 起立即返回 {"ok": true, "job_id": ...}（ACK 前不触网），
        后台 daemon 线程消费 core.search_videos_stream 并经 WS 推
        search_items 增量帧 + job_update；done 由终帧（final:true）
        权威收敛。N-02：格式非法输入在 ACK 前直接 ok:false。"""
        if self.client is None:
            print("[GUI] need_login: preview")
            return {"ok": False, "need_login": True}
        precheck_error = self._preview_precheck(params)
        if precheck_error:
            return {"ok": False, "error": precheck_error}
        p = dict(params)
        scan_token = p.get("scan_token") or ""
        dedup_scan_binding = None
        if scan_token:
            source_task = core.load_task(p.get("scan_task_id"))
            if source_task is None or source_task.get("id") != p.get("scan_task_id"):
                return {"ok": False, "error": "扫新来源任务不存在"}
            info = core.scan_group_info(source_task)
            token_error = self._validate_scan_token(scan_token, info)
            if token_error:
                return {"ok": False, "busy": True, "error": token_error}
            p["scan_group_info"] = info
            try:
                dedup_scan_binding = scan_binding(p.get("scan_task_id"), scan_token)
            except InvalidDedupSelection:
                return {"ok":False,"error":"Invalid scan selection."}
        try:
            channel_in = p.get("channel", "")
            channel_name, ref_mid = core.parse_channel_ref(channel_in)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        thumbnail_initial_client = self.client
        job_id, cancel_event = self.jobs.create("search")
        # 保存最近搜索的 WS 可恢复视图；原始记录仍由
        # _search_previews 按 job_id 保留，供已取消搜索继续建任务。
        safe_params = {
            key: value for key, value in params.items()
            if key not in ("scan_token", "scan_group_info")
        }
        active_search_ids = {job_id}
        jobs_snapshot = getattr(self.jobs, "snapshots", None)
        if callable(jobs_snapshot):
            active_search_ids.update(
                job["job_id"] for job in jobs_snapshot()
                if job.get("kind") == "search"
                and job.get("state") in ("queued", "running", "cancelling")
            )
        with self._preview_lock:
            # Some compatibility tests/embedders construct Api via __new__
            # and intentionally bypass __init__; lazily add the new fields.
            if not hasattr(self, "_search_event_state"):
                self._search_event_state = {}
            if not hasattr(self, "_last_search_job_id"):
                self._last_search_job_id = ""
            self._last_search_job_id = job_id
            self._search_event_state[job_id] = {
                "channel": str(params.get("channel") or ""),
                "title": str(params.get("channel") or ""),
                "params": safe_params,
                "items": [],
                "meta": {},
                "final": False,
                # Private object identity, never exported by events_snapshot.
                "thumbnail_initial_client": thumbnail_initial_client,
            }
            if dedup_scan_binding is not None:
                self._search_event_state[job_id]["dedup_scan_binding"] = dedup_scan_binding
            # Multiple browser tabs can have concurrent active searches.
            # Keep every active search recoverable, plus the eight most recent
            # completed previews; never evict a live tab's state under load.
            self._prune_search_event_state_locked(active_search_ids)
        # The initial jobs.create() event precedes the search snapshot
        # registration above. Emit a second full job frame after registration
        # so a resync racing that tiny window can always rebuild the search UI.
        self.jobs.update(job_id, force=True)
        threading.Thread(
            target=self._search_worker,
            args=(job_id, cancel_event, channel_name, ref_mid, p),
            daemon=True, name="search-" + job_id,
        ).start()
        return {"ok": True, "job_id": job_id}

    @staticmethod
    def _search_item_of(r, query="", name_wide=False, in_task=None):
        """record → 前端 item 序列化：T47 6 键纯增 match_in/ref_text 2 键
        （.get 取值，缺省 "self"/None 与 record 一致），无其它形变；
        2.3 智能重命名再纯增 rename 1 键（关键词命中句拟名，可为空串；
        前端行内可编辑，创建任务后下载完成即按所登记名命名）。"""
        out = {
            "mid": r["msg"].id,
            "src": r.get("src", core.SRC_CHANNEL),
            "name": r["name"],
            "size": r["size"],
            "date": (f"{r['msg'].date:%Y-%m-%d}" if r["msg"].date else ""),
            "text": r["text"],
            "match_in": r.get("match_in", "self"),
            "ref_text": r.get("ref_text"),
            "rename": core.smart_name_for(
                r.get("text", "") or "", query, r["name"],
                r.get("ref_text"), wide=name_wide),
        }
        duration = _document_duration(r.get("doc") or getattr(r["msg"], "document", None))
        if duration is not None:
            out["duration"] = duration
        if in_task is not None:
            out["in_task"] = bool(in_task)
        return out

    def _search_push(self, job_id, data):
        """经既有线程安全 hub 扇出一帧 search_items（包络钉死：
        params[0] = {"job_id", "data": {...}}）。"""
        push = self.push_event
        if push is not None:
            push("search_items", [{"job_id": job_id, "data": data}])

    def _search_worker(self, job_id, cancel_event, channel_name, ref_mid, params):
        return job_application.search_worker(
            job_id, cancel_event, channel_name, ref_mid, params, deps=self._job_dependencies())

    def _search_flood_wait(self, job_id, cancel_event, seconds):
        return job_application.search_flood_wait(
            job_id, cancel_event, seconds, deps=self._job_dependencies())

    async def _search_coro(self, job_id, cancel_event, channel_name, ref_mid, params):
        return await job_application.search_coro(
            job_id, cancel_event, channel_name, ref_mid, params, deps=self._job_dependencies())

    def _scan_search_stream(self, job_id, params, cancel_event):
        """测试挂点：返回异步事件流则替代真实网络搜索；生产恒 None。"""
        return None

    def preview_cancel(self, job_id):
        """取消搜索作业（T48 新 RPC）。返回体与 job_cancel 同构：
        成功 {"ok":true}；未知 id job_not_found；不可取消/已终态 unsupported。

        游客态豁免论证（不设 need_login 闸门）：本方法只读写进程内
        JobRegistry 内存（request_cancel 置位取消令牌 + 改 state），
        不触网、不碰磁盘、不访问 client、幂等；作业表不区分登录态，
        游客态调用与登录态完全同构，且取消一个不存在的或已终态的
        作业只会得到 job_not_found/unsupported，无任何副作用。"""
        r = self.jobs.request_cancel(job_id)
        if r == "ok":
            # N-03：除 cancel_event 外直接 cancel 在途协程，使 FloodWait/
            # 网络等待中的搜索立即退出（worker 收口为 cancelled）。
            task = self._search_tasks.get(job_id)
            if task is not None:
                with contextlib.suppress(RuntimeError):
                    self.engine.loop.call_soon_threadsafe(task.cancel)
            return {"ok": True}
        if r == "unsupported":
            return {"ok": False, "unsupported": True}
        return {"ok": False, "error": "job_not_found"}

    # ---------- T49 download 作业（kind="download"，占位-实例 1:1） ----------

    def _make_dl_phase_cb(self, task_id):
        """构造 download 作业的 phase_cb（6 参契约 (task_id, phase,
        detail, index, total, snap)，跑在 engine.loop 线程；闭包状态只被
        该线程触达）。job_update 计数映射：fetching 用 fetched/fetch_total，
        终态与 downloading 用 task_finished/task_total，其余阶段不动
        done/total（flood 倒计时秒不进计数）；节流交给 JobRegistry 既有
        契约。dl_phase 另算节拍（Api 内每 task 记 last）：阶段突变立即推、
        flood_wait 每秒必达、其余 ≥0.4s；push_event 为 None 时 no-op；
        回调异常禁上抛（渲染失败不影响下载）。"""
        st = {"phase": None, "ts": 0.0}

        def cb(tid, phase, detail, index, total, snap):
            try:
                with self._dl_lock:
                    job_id = self._dl_tasks.get(tid)
                if job_id is None:
                    return
                fields = {"phase": phase, "phase_detail": detail}
                if phase == "fetching":
                    fields["done"] = snap.get("fetched", 0)
                    fields["total"] = snap.get("fetch_total", 0)
                elif phase in ("downloading", "done", "aborted", "error"):
                    fields["done"] = snap.get("task_finished", 0)
                    fields["total"] = snap.get("task_total", 0)
                self.jobs.update(job_id, **fields)
                now = time.monotonic()
                if (phase != st["phase"] or phase == "flood_wait"
                        or now - st["ts"] >= 0.4):
                    st["phase"] = phase
                    st["ts"] = now
                    push = self.push_event
                    if push is not None:
                        push("dl_phase", [{
                            "task_id": tid,
                            "phase": phase,
                            "phase_detail": detail,
                            "phase_index": int(index or 0),
                            "phase_total": int(total or 0),
                        }])
            except Exception:  # noqa: BLE001 - 回调异常绝不上抛
                pass

        return cb

    def _dl_worker(self, job_id, cancel_event, task_id, task, sess, lazy_statuses, *, client=None):
        return job_application.dl_worker(
            job_id, cancel_event, task_id, task, sess, lazy_statuses,
            deps=self._job_dependencies(), client=client)

    def _start_dl_cancel_watcher(self, job_id, cancel_event, task_id):
        return job_application.start_dl_cancel_watcher(
            job_id, cancel_event, task_id, deps=self._job_dependencies())

    # ---------- 建任务并下载 ----------
    def start_download(self, channel, title, keys, parallel, folder="",
                       job_id="", query="", name_wide="", scan=None,
                       destination=None, folder_name=None, dedup=None,
                       acct_pref=None):
        """T48：job_id 非空 → 从 _search_previews[job_id] 取记录（作业已
        cancelled 也允许用其已到达部分建任务）；仅 job_id 空/缺失 → 走遗留
        全局 _preview（兼容窗口，至少保留一个版本）。其余逻辑逐行不变。"""
        if self.client is None:
            print("[GUI] need_login: start_download")
            return {"ok": False, "need_login": True}
        if scan is not None and destination is not None:
            return {
                "ok": False,
                "error": "SMB destination is not available for scan-new batches.",
            }
        if destination is not None and dedup is None:
            try:
                destination = self._validate_smb_destination(destination)
            except (OSError, ValueError, TypeError):
                return {"ok": False, "error": "SMB destination is unavailable."}
        if dedup is not None and scan is not None and type(scan) is not dict:
            return {"ok":False,"code":"preview_dedup_changed","error":"Preview selection changed. Search again or review the selected videos."}
        scan = dict(scan) if isinstance(scan, dict) else None
        if scan:
            scan["scan_token"] = scan.get("scan_token") or scan.get("token") or ""
            scan["scan_task_id"] = (scan.get("scan_task_id")
                                    or scan.get("task_id") or "")
            scan["_token_verified"] = False
        scan_token = str(scan.get("scan_token") or "") if scan else ""
        try:
            return self._start_download_impl(
                channel, title, keys, parallel, folder=folder,
                job_id=job_id, query=query, name_wide=name_wide, scan=scan,
                destination=destination, folder_name=folder_name,
                dedup=dedup, acct_pref=acct_pref)
        finally:
            if scan_token and scan.get("_token_verified"):
                self._release_scan_token(scan_token)

    def _start_download_impl(self, channel, title, keys, parallel, folder="",
                             job_id="", query="", name_wide="", scan=None,
                             destination=None, folder_name=None, dedup=None,
                             acct_pref=None, *, agent=None):
        renames = None
        if destination is not None and dedup is None:
            renames = {
                (item.get("src", core.SRC_CHANNEL), int(item["mid"])):
                    item["rename"]
                for item in keys
                if isinstance(item, dict)
                and "mid" in item
                and item.get("rename") not in (None, "")
            }
        return job_application.start_download_impl(
            channel, title, keys, parallel, folder=folder, job_id=job_id,
            query=query, name_wide=name_wide, scan=scan,
            destination=destination, renames=renames, folder_name=folder_name,
            deps=self._job_dependencies(), dedup=dedup, acct_pref=acct_pref,
            **({"agent": agent} if agent else {}))

    def _validate_smb_destination(self, destination):
        profiles = getattr(self, "_desktop_smb_profiles", None)
        if profiles is None or self.runtime_mode != "desktop":
            raise ValueError("smb_unavailable")
        from tvd_smb_task_delivery import validate_destination
        return validate_destination(profiles, destination)

    def _validate_custom_download_folder(self, raw):
        if self.runtime_mode != "desktop":
            raise ValueError("desktop_only")
        if not isinstance(raw, str):
            raise ValueError("folder_required")
        value = raw
        if (
            not value
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or value.startswith(("\\\\", "//"))
        ):
            raise ValueError("folder_required")
        windows = os.name == "nt"
        if windows:
            if re.fullmatch(r"[A-Za-z]:[\\/].+", value) is None:
                raise ValueError("folder_required")
            raw_parts = re.split(r"[\\/]+", value[2:].strip("\\/"))
        else:
            if not value.startswith("/") or "\\" in value:
                raise ValueError("folder_required")
            raw_parts = re.split(r"/+", value[1:].strip("/"))
            if raw_parts[0] in {"dev", "proc", "sys"}:
                raise ValueError("folder_required")
        if not raw_parts or any(
            part in {"", ".", ".."} for part in raw_parts
        ):
            raise ValueError("folder_required")
        from tvd_smb_task_delivery import is_local_folder, _safe_component
        path = pathlib.Path(value)
        if (
            not path.is_absolute()
            or (windows and not re.fullmatch(r"[A-Za-z]:", path.drive))
            or ".." in path.parts
            or any(not _safe_component(part) for part in path.parts[1:])
        ):
            raise ValueError("absolute_path_required")
        if is_local_folder(path):
            return str(path)
        current = pathlib.Path(path.anchor)
        if not is_local_folder(current):
            raise ValueError("folder_unavailable")
        missing = False
        for part in path.parts[1:]:
            if not missing:
                current = current / part
                if current.is_symlink():
                    raise ValueError("folder_unavailable")
                if current.exists():
                    if not is_local_folder(current):
                        raise ValueError("folder_unavailable")
                    continue
                missing = True
        if not missing:
            raise ValueError("folder_unavailable")
        return str(path)

    # ---------- 实时状态 ----------
    def active_states(self):
        return core.active_states()

    def is_active(self):
        return core.any_active()

    # ---------- T45 作业模型（job_state / jobs_state / job_cancel + 测试挂点） ----------
    def job_state(self, job_id):
        """单作业快照；未知 id -> {"ok":false,"error":"job_not_found"}。"""
        job = self.jobs.snapshot(job_id)
        if job is None:
            return {"ok": False, "error": "job_not_found"}
        return {"ok": True, "job": job}

    def jobs_state(self):
        """全部作业全量快照（重连/刷新补全用）。"""
        return {"ok": True, "jobs": self.jobs.snapshots()}

    def _prune_search_event_state_locked(self, active_search_ids):
        """Keep all live searches and the eight newest completed previews.

        Caller must hold _preview_lock. Active tabs are never evicted merely
        because another tab starts a search; completed history stays bounded.
        """
        active = set(active_search_ids or ())
        completed = [
            job_id for job_id in self._search_event_state
            if job_id not in active
        ]
        for job_id in completed[:-8]:
            self._search_event_state.pop(job_id, None)

    def events_snapshot(self):
        """WebSocket 缺口恢复用的完整、可 JSON 序列化状态快照。"""
        jobs = self.jobs.snapshots()
        active = self.active_states()
        with self._preview_lock:
            def _copy_search(job_id, state):
                return {
                    "job_id": job_id,
                    "channel": state.get("channel", ""),
                    "title": state.get("title", ""),
                    "params": dict(state.get("params") or {}),
                    "items": [
                        dict(item) for item in state.get("items") or []
                        if isinstance(item, dict)
                    ],
                    "meta": dict(state.get("meta") or {}),
                    "final": bool(state.get("final")),
                }

            searches = [
                _copy_search(job_id, state)
                for job_id, state in self._search_event_state.items()
            ]
            search = next(
                (item for item in searches
                 if item["job_id"] == self._last_search_job_id),
                None,
            )
        return {
            "jobs": jobs, "active": active,
            "search": search, "searches": searches,
        }

    def _clear_search_state(self):
        """Clear both legacy and resync search state after logout/session swap."""
        self._draft_account = (None, None)
        drafts = getattr(self, "_preview_drafts", None)
        if drafts is not None:
            with contextlib.suppress(OSError, ValueError):
                drafts.clear()
        with self._preview_lock:
            self._preview = {}
            self._search_previews = {}
            self._search_event_state = {}
            self._last_search_job_id = ""

    def job_cancel(self, job_id):
        """取消作业：可取消且非终态 -> ok；否则 unsupported；未知 -> not_found。"""
        r = self.jobs.request_cancel(job_id)
        if r == "ok":
            return {"ok": True}
        if r == "unsupported":
            return {"ok": False, "unsupported": True}
        return {"ok": False, "error": "job_not_found"}

    # ---------- T45 测试挂点（env 门控：TG_T45_TEST_HOOK=1 才进有效白名单） ----------
    def t45_demo_job(self, duration_ms=3000, steps=10, cancelable=True,
                     fail=False):
        """演示作业：立即建 queued job 并起 daemon 线程按 tick 推进，
        RPC 立即返回 {"ok":true,"job_id":...}（ACK<=300ms）。"""
        if (isinstance(duration_ms, bool) or not isinstance(duration_ms, int)
                or not 200 <= duration_ms <= 30000):
            return {"ok": False, "error": "duration_ms 必须为 200..30000 的整数"}
        if (isinstance(steps, bool) or not isinstance(steps, int)
                or not 1 <= steps <= 100):
            return {"ok": False, "error": "steps 必须为 1..100 的整数"}
        if not isinstance(cancelable, bool) or not isinstance(fail, bool):
            return {"ok": False, "error": "cancelable/fail 必须为布尔值"}
        job_id, cancel_event = self.jobs.create("t45_demo",
                                                cancelable=cancelable)
        threading.Thread(
            target=self._t45_demo_worker,
            args=(job_id, cancel_event, duration_ms, steps, fail),
            daemon=True, name="t45-demo-" + job_id,
        ).start()
        return {"ok": True, "job_id": job_id}

    def _t45_demo_worker(self, job_id, cancel_event, duration_ms, steps, fail):
        try:
            interval = (duration_ms / 1000.0) / steps
            self.jobs.update(job_id, state="running", phase="t45_demo",
                             phase_detail="演示作业运行中",
                             total=steps, bytes_total=steps * 1048576)
            for i in range(steps):
                time.sleep(interval)
                if cancel_event.is_set():
                    # T57：取消收尾（cancelling→cancelled，真终态由
                    # 本收点驱动；request_cancel 不再提前钉终态；取消帧
                    # phase/phase_detail 保持原值，与旧直发帧内容一致）
                    self.jobs.update(job_id, state="cancelled")
                    return
                done_n = i + 1
                if fail and i == steps - 1:
                    self.jobs.update(
                        job_id, done=done_n, bytes_done=done_n * 1048576,
                        state="error", phase="t45_demo",
                        phase_detail="模拟失败",
                        error="t45_demo deliberate failure")
                    return
                self.jobs.update(job_id, done=done_n,
                                 bytes_done=done_n * 1048576)
            self.jobs.update(job_id, state="done", phase="t45_demo",
                             phase_detail="演示作业完成")
        except Exception:  # noqa: BLE001 - 测试挂点线程绝不允许带崩进程
            _job_log.warning("t45_demo worker 异常", exc_info=True)

    def get_item_text(self, task_id, src, mid):
        return task_application.get_item_text(task_id, src, mid, deps=self._task_dependencies())

    def abort_task(self, task_id):
        return task_application.abort_task(task_id, deps=self._task_dependencies())

    def item_action(self, task_id, action, keys):
        return task_application.item_action(task_id, action, keys, deps=self._task_dependencies())

    # ---------- 任务历史 ----------
    def list_tasks(self):
        return task_application.list_tasks(deps=self._task_dependencies())

    def get_task(self, task_id, detail_query=None):
        return task_application.get_task(task_id, detail_query, deps=self._task_dependencies())

    def delete_task(self, task_id):
        return task_application.delete_task(task_id, deps=self._task_dependencies())

    def resume_task(self, task_id, only_failed=False, only_skipped=False):
        return self._resume_checked(task_id, only_failed, only_skipped)

    def _resume_checked(self, task_id, only_failed=False, only_skipped=False, *, source_check=None):
        from contextlib import nullcontext
        selections = getattr(self, "_smb_selections", None)
        with selections.lock if selections is not None else nullcontext():
            return job_application.resume_task(
                task_id, only_failed=only_failed, only_skipped=only_skipped,
                deps=self._job_dependencies(), source_check=source_check)

    # ---------- 任务编辑 ----------
    def _job_dependencies(self):
        from functools import partial

        def resolver(task_id):
            task = core.load_task(task_id)
            profiles = getattr(self, "_desktop_smb_profiles", None)
            if isinstance(task, dict) and "smb_destination" in task:
                if profiles is None or self.runtime_mode != "desktop":
                    raise ValueError("SMB profile store unavailable")
                from tvd_smb_task_delivery import resolve_delivery
                selected = resolve_delivery(profiles, task, source_loader=core.load_task)
                if selected is None:
                    raise ValueError("Invalid SMB destination")
                return selected
            fallback = getattr(self, "_delivery_resolver", None)
            return None if fallback is None else fallback(task_id)

        runner = partial(core.run_download_session, delivery_resolver=resolver)

        def reconcile_for_resume(task):
            # Do not let a recoverable spool remove this from the resume plan.
            # The job resolves again immediately before I/O.
            selected = resolver(task["id"])
            if selected is not None and not callable(selected):
                raise ValueError("Invalid SMB destination")
            return core.reconcile_task(task, promote_local=selected is None)
        reconcile = reconcile_for_resume
        return job_application.JobDependencies(
            search_coro=self._search_coro,
            engine=getattr(self, "engine", None),
            jobs=getattr(self, "jobs", None),
            search_flood_wait=self._search_flood_wait,
            search_tasks=getattr(self, "_search_tasks", None),
            preview_lock=getattr(self, "_preview_lock", None),
            search_event_state=getattr(self, "_search_event_state", None),
            search_previews=getattr(self, "_search_previews", None),
            preview=lambda: self._preview,
            search_item_of=self._search_item_of,
            search_push=self._search_push,
            scan_search_stream=self._scan_search_stream,
            client=lambda: self.client,
            dl_lock=getattr(self, "_dl_lock", None),
            dl_jobs=getattr(self, "_dl_jobs", None),
            dl_tasks=getattr(self, "_dl_tasks", None),
            move_lock=getattr(self, "_move_lock", None),
            move_tasks=getattr(self, "_move_tasks", None),
            scan_coro=self._scan_coro,
            scan_lock=getattr(self, "_scan_lock", None),
            scan_tasks=getattr(self, "_scan_tasks", None),
            replace_preview=lambda records: setattr(self, "_preview", records),
            default_source=core.SRC_CHANNEL,
            search_videos_stream=core.search_videos_stream,
            is_video_message=core.is_video_message,
            make_record=core.make_record,
            run_download_session=runner,
            get_session_tombstone=core.get_session_tombstone,
            phase_text=core.phase_text,
            get_active_session=core.get_active_session,
            change_folder=core.change_folder,
            load_task=core.load_task,
            item_key=core.item_key,
            append_records=core.append_records,
            save_task=core.save_task,
            first_items=SEARCH_WS_FIRST_ITEMS,
            first_secs=SEARCH_WS_FIRST_SECS,
            interval=SEARCH_WS_INTERVAL,
            delta_items=SEARCH_WS_DELTA_ITEMS,
            flood_error=FloodWaitError,
            friendly_error=_friendly_error,
            logger=_job_log,
            validate_scan_token=self._validate_scan_token,
            config=lambda: self.cfg,
            resolve_runtime_folder=self._resolve_runtime_folder,
            scan_param_whitelist=self._scan_param_whitelist,
            make_dl_phase_cb=self._make_dl_phase_cb,
            pool=lambda: self._pool,
            account_sink=getattr(self, "_acct_sink", None),
            dl_worker=self._dl_worker,
            start_dl_cancel_watcher=self._start_dl_cancel_watcher,
            scan_group_info=core.scan_group_info,
            default_download_root=core.DEFAULT_DOWNLOAD_ROOT,
            make_task_item=core.make_task_item,
            build_task_dicts=core.build_task_dicts,
            create_task=core.create_task,
            delete_task=core.delete_task,
            build_planned=core.build_planned,
            is_task_moving=core.is_task_moving,
            open_download_session=core.open_download_session,
            close_unstarted=core._close_session,
            is_task_active=core.is_task_active,
            reconcile_task=reconcile,
            validate_smb_destination=self._validate_smb_destination,
            ensure_smb_folder=self._ensure_smb_download_folder,
            runtime_mode=self.runtime_mode,
            validate_custom_folder=self._validate_custom_download_folder,
        )

    def _task_dependencies(self):
        return task_application.TaskDependencies(
            active_session=core.get_active_session,
            apply_item_rename=core.apply_item_rename,
            create_task=core.create_task,
            default_source=core.SRC_CHANNEL,
            delete_task=core.delete_task,
            download_root=lambda: core.get_download_root(self.cfg),
            find_item=core.find_item,
            load_one=self._load_one,
            load_task=core.load_task,
            load_tasks=core.load_tasks,
            new_task_id=core.new_task_id,
            remove_items=core.remove_items,
            rename_task=core.rename_task,
            restore_item_names=core.restore_item_names,
            save_task=core.save_task,
            set_item_status=core.set_item_status,
            set_items_status=core.set_items_status,
            set_parallel=core.set_parallel,
            sync_live_items=self._sync_live_items,
            task_counts=core.task_counts,
            task_id_exists=core.task_id_exists,
            load_summaries=core.load_task_summaries,
        )

    def _load_one(self, task_id):
        return core.load_task(task_id)

    def _sync_live_items(self, task_id, task, keys, *, title=None):
        return task_application._sync_live_items(task_id, task, keys, title=title, deps=self._task_dependencies())

    def edit_task(self, task_id, fields):
        """Edit common task fields, then handle runtime-specific folder jobs."""
        t = self._load_one(task_id)
        if t is None:
            return {"ok": False, "error": "任务不存在"}
        result = task_application.edit_task_fields(
            task_id, fields, t, deps=self._task_dependencies())
        if result is not None:
            return result
        folder = (fields.get("folder") or "").strip()
        if not folder:
            if not task_application.save_interpolation_option(t, fields, core.save_task):
                return {"ok": False, "error": "补帧设置保存失败，请检查磁盘空间和写入权限"}
            return {"ok": True, "warnings": []}
        resolved_folder, folder_error = self._resolve_runtime_folder(
            folder, create=False
        )
        if folder_error:
            return {"ok": False, "error": folder_error}
        folder = str(resolved_folder)
        new_norm = str(resolved_folder)
        cur_norm = os.path.abspath(os.path.expanduser(
            str(t.get("folder") or "")))
        if new_norm == cur_norm:
            # 路径未变化：不写 folder、不建作业
            if not task_application.save_interpolation_option(t, fields, core.save_task):
                return {"ok": False, "error": "补帧设置保存失败，请检查磁盘空间和写入权限"}
            return {"ok": True, "warnings": []}
        # Folder changes are local file operations. They must stay available
        # while Telegram is offline (notably after copying a data directory
        # from another machine), so do not gate them behind login.
        # 状态闸：下载中禁搬 / 同任务防重复提交
        if core.is_task_active(task_id):
            return {"ok": False, "error": "该任务正在下载中，无法移动目录"}
        with self._move_lock:
            if task_id in self._move_tasks:
                return {"ok": False,
                        "error": "目录正在移动中，请勿重复提交"}
        if bool(fields.get("move_files")):
            if taskport.nas_scope_active():
                _, error = self._resolve_runtime_folder(t.get("folder"))
                if error:
                    return {"ok": False, "error": error}
            # 请求线程只做：建目标目录 + stat 级规划（首帧 total/
            # bytes_total 估算），不做任何阻塞搬运 IO
            try:
                os.makedirs(folder, exist_ok=True)
                plan, size_sum = core.plan_move_files(t, new_norm)
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if not task_application.save_interpolation_option(t, fields, core.save_task):
                return {"ok": False, "error": "补帧设置保存失败，请检查磁盘空间和写入权限"}
            job_id, _ev = self.jobs.create("move_folder", cancelable=False)
            with self._move_lock:
                self._move_tasks[task_id] = job_id
            self.jobs.update(job_id, force=True, state="running",
                             phase="moving", phase_detail="准备移动…",
                             total=len(plan), bytes_total=size_sum,
                             done=0, bytes_done=0)
            threading.Thread(
                target=self._move_worker,
                args=(job_id, task_id, new_norm),
                daemon=True, name="move-" + job_id,
            ).start()
            # 立即返回（不带 warnings 键），搬运进度经 job_update 推送
            return {"ok": True, "job_id": job_id}
        # 纯路径（不搬文件）：瞬时同步路径（一次 save_task），行为不变
        try:
            r = core.change_folder(t, folder, move_files=False)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        if r.get("ok"):
            if not task_application.save_interpolation_option(t, fields, core.save_task):
                return {"ok": False, "error": "补帧设置保存失败，请检查磁盘空间和写入权限"}
            return {"ok": True, "warnings": []}
        return {"ok": False, "error": r.get("error") or "修改失败"}

    def _move_worker(self, job_id, task_id, new_path):
        return job_application.move_worker(
            job_id, task_id, new_path, deps=self._job_dependencies())

    def set_item(self, task_id, src, mid, status):
        return task_application.set_item(task_id, src, mid, status, deps=self._task_dependencies())

    def remove_items(self, task_id, keys):
        return task_application.remove_items(task_id, keys, deps=self._task_dependencies())

    def scan_append(self, task_id, params):
        """T53b-E：追加扫描作业化（ACK 式，仿 preview/gui.py:758-779）。

        同步前置校验（全部在建 job 之前完成，ACK 前零触网）：
          1. 游客/未登录 -> need_login（建 job 前）
          2. core.load_task 单读（不再全目录扫描）
          3. 每任务并发占位（仿 _move_tasks）
        成功返回 {"ok":True,"job_id":...}；后台 daemon 线程消费
        search_videos_stream 并按批 append_records 落盘，经
        search_items 增量帧 + job_update 推送进度与终态。"""
        if self.client is None:
            print("[GUI] need_login: scan_append")
            return {"ok": False, "need_login": True}
        t = core.load_task(task_id)
        if t is None or t.get("id") != task_id:
            return {"ok": False, "error": "任务不存在"}
        if taskport.nas_scope_active():
            _, error = self._resolve_runtime_folder(t.get("folder"))
            if error:
                return {"ok": False, "error": error}
        # 下载中的 live 会话持有旧 items 快照并会周期性 force 保存；
        # 此时追加条目/写 last_msg_id 会被旧快照覆盖。先要求停止下载。
        if core.is_task_active(task_id):
            return {"ok": False, "busy": True,
                    "error": "任务正在下载中，请先停止后再追加扫描"}
        scan_params = dict(params or {})
        if scan_params.get("incremental"):
            merged = dict(t.get("params") or {})
            merged.pop("min_id", None)
            merged.pop("date_to", None)
            if scan_params.get("min_id") is None:
                mids = [int(t.get("last_msg_id") or 0)]
                for ti in t.get("items") or []:
                    if ti.get("src", core.SRC_CHANNEL) == core.SRC_CHANNEL:
                        mids.append(int(ti.get("msg") or 0))
                watermark = max(mids)
                if watermark > 0:
                    merged["min_id"] = watermark
            else:
                try:
                    explicit_min_id = int(scan_params["min_id"])
                except (TypeError, ValueError):
                    return {"ok": False,
                            "error": "min_id 必须是非负整数"}
                if explicit_min_id < 0:
                    return {"ok": False,
                            "error": "min_id 必须是非负整数"}
                merged["min_id"] = explicit_min_id
            scan_params = merged
        with self._scan_lock:
            if core.is_task_active(task_id):
                return {"ok": False, "busy": True, "error": "任务正在运行，请稍后重试"}
            if task_id in self._scan_tasks:
                return {"ok": False,
                        "error": "该任务正在追加扫描中，请勿重复提交"}
            job_id, cancel_event = self.jobs.create("scan_append")
            self._scan_tasks[task_id] = job_id
        try:
            threading.Thread(
                target=self._scan_worker,
                args=(job_id, cancel_event, task_id, scan_params),
                daemon=True, name="scan-" + job_id,
            ).start()
        except Exception as e:
            with self._scan_lock:
                self._scan_tasks.pop(task_id, None)
            info = _friendly_error(e, scope="scan")
            self.jobs.update(job_id, force=True, state="error",
                             phase="error", phase_detail="追加扫描失败",
                             error=f"追加扫描启动失败：{info['message']}")
            return {"ok": False, "error": "追加扫描启动失败"}
        return {"ok": True, "job_id": job_id}

    def _scan_worker(self, job_id, cancel_event, task_id, params):
        return job_application.scan_worker(
            job_id, cancel_event, task_id, params, deps=self._job_dependencies())

    async def _scan_coro(self, job_id, cancel_event, task_id, params):
        return await job_application.scan_coro(
            job_id, cancel_event, task_id, params, deps=self._job_dependencies())

    def editor_data(self, task_id, enrich=True, name_wide=None):
        """任务与全部条目（含 TG 消息原文、时长、日期）。
        enrich=True 时后台补全缺失 text/duration；回捞时传 False 仅取本地。"""
        t = self._load_one(task_id)
        if t is None:
            return {"ok": False, "error": "任务不存在"}
        # 从 Telegram 补全旧条目缺失的消息文本/时长：改为后台执行，绝不阻塞
        # 首屏返回——否则条目多时 get_entity + 分批 get_messages 会让编辑窗口
        # 长时间停在 loading。后台独立重新加载任务副本，避免与本次返回竞争；
        # 补全结果由 enrich 内部 save_task 持久化，前端再静默拉一次即可。
        active = core.get_active_session(task_id)
        copy_job = getattr(active, "copy_job_id", None)
        if enrich and self.client is not None and active is None:
            def _bg_enrich():
                try:
                    tt = self._load_one(task_id)
                    if tt is None:
                        return

                    async def _en():
                        await core.enrich_task_items(self.client, tt)

                    self.engine.submit(_en())
                except Exception as e:
                    print("[GUI] 条目详情补全失败：", e)

            threading.Thread(target=_bg_enrich, daemon=True).start()
        # 2.3 智能重命名：缺 rename 的条目按搜索上下文补「拟用名」建议——
        # 仅响应侧副本不落盘（用户点「应用命名」才经 edit_task 登记，避免
        # 未确认就改盘）。query 取任务落盘的 params.query（新建时记录）；
        # 旧任务无 query 时 smart_name_for 回退正文头部上下文命名。
        # name_wide=None 跟随任务建档档位（params.name_wide），显式布尔覆盖
        # （编辑窗「更宽上下文命名」开关即时切换）。
        tp = t.get("params") or {}
        q = str(tp.get("query") or "")
        if name_wide is None:
            wide = str(tp.get("name_wide", "")).strip().lower() in (
                "1", "true", "yes", "y", "on")
        else:
            wide = bool(name_wide)
        items_out = []
        for ti in t["items"]:
            if str(ti.get("rename") or "").strip():
                items_out.append(dict(ti, rename_saved=True))
                continue
            it2 = dict(ti)
            sug = core.smart_name_for(ti.get("text", "") or "", q,
                                      ti.get("name", ""),
                                      ti.get("ref_text"), wide=wide)
            if sug:
                it2["rename"] = sug
            items_out.append(it2)
        return {
            "ok": True,
            "task": {
                "id": t["id"],
                "channel_title": t.get("channel_title", ""),
                "channel": t.get("channel", ""),
                "folder": t.get("folder", ""),
                "parallel": t.get("params", {}).get("parallel", 1),
                "created": t.get("created", ""),
                "name_wide": "1" if wide else "",
                "interpolate_downloads": t.get("interpolate_downloads") is True,
                "interpolation_local": "smb_destination" not in t,
                "interpolation_job": copy_job if isinstance(copy_job, str) else "",
                "interpolation_retry": ("smb_destination" not in t and
                                        any(task_application.can_retry_copy(i) for i in items_out)),
                "interpolation_ready": sum(i.get("interpolation") == "ready" for i in items_out),
                "interpolation_incomplete": sum(bool(i.get("interpolation")) and
                                                i["interpolation"] != "ready" for i in items_out),
                "retries": t.get("params", {}).get("retries", ""),
            },
            "items": items_out,
            "counts": core.task_counts(t),
        }

    def editor_save(self, task_id, fields):
        if isinstance(fields, dict) and "retry_copies" in fields:
            if len(fields) != 1 or fields["retry_copies"] is not True:
                return {"ok": False, "error": "补帧重试参数无效"}
            return job_application.retry_copies(task_id, deps=self._job_dependencies())
        return self.edit_task(task_id, fields)

    def editor_set_status(self, task_id, keys, status):
        return task_application.editor_set_status(task_id, keys, status, deps=self._task_dependencies())

    def editor_remove(self, task_id, keys):
        return self.remove_items(task_id, keys)

    def item_file_info(self, task_id, src, mid):
        return task_application.item_file_info(task_id, src, mid, deps=self._task_dependencies())

    def items_file_info(self, task_id, keys=None):
        return task_application.items_file_info(task_id, keys=keys, deps=self._task_dependencies())

    def open_item_file(self, task_id, src, mid):
        if self.runtime_mode == "headless":
            # No server-side desktop exists to open files on, but the file is
            # reachable over HTTP. Return a same-origin URL so the browser can
            # stream/play it (and still save it locally).
            info = self.item_file_info(task_id, src, mid)
            if not info.get("exists"):
                return {"ok": False, "error": "文件不存在"}
            from urllib.parse import quote
            rel = ("/media/file?task=" + quote(str(task_id))
                   + "&src=" + quote(str(src))
                   + "&mid=" + quote(str(mid)))
            return {
                "ok": False,
                "headless": True,
                "url": rel,
                "error": "浏览器模式不能在服务器本机打开文件",
            }
        r = self.item_file_info(task_id, src, mid)
        if r.get("exists"):
            return self._open_path(r["path"])
        return {"ok": False, "error": "文件不存在"}

    def _open_path(self, p):
        try:
            if sys.platform.startswith("win"):
                os.startfile(p)  # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", p])
            else:
                subprocess.Popen(["xdg-open", p])
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------- 其它 ----------
    def open_editor(self, task_id, language="zh-CN"):
        """弹出独立任务编辑窗口（2.1 双窗模式；T19h 用户裁决恢复）。
        加载 web/taskedit.html（2.1 editor.html 布局/样式/行为原样承载，
        文件名避开 WC-4d 旧壳四资源断言），create_aux_window 与主窗同壳。"""
        language = language if language in ("zh-CN","en","ja") else "zh-CN"
        if not self.host:
            # Headless: there is no window host, but taskedit.html is a plain
            # browser page. Hand the URL back so the caller can open a tab
            # instead of falling back to the in-shell /task/:id/edit route,
            # whose layout is not usable at browser widths.
            from urllib.parse import quote
            if self._load_one(task_id) is None:
                return {"ok": False, "error": "任务不存在"}
            return {
                "ok": False,
                "headless": True,
                "url": ("/taskedit.html?id=" + quote(str(task_id)) + "&lang=" + language
                        + "#t=" + self.token),
                "error": "窗口宿主未就绪",
            }
        t = self._load_one(task_id)
        if t is None:
            return {"ok": False, "error": "任务不存在"}
        from urllib.parse import quote
        url = (self.base_url + "/taskedit.html?id=" + quote(str(task_id)) + "&lang=" + language
               + "#t=" + self.token)
        mode = str(self.cfg.get("appearance") or "")
        bg = "#e9ecf5" if mode == "light" else "#07080f"
        self.host.create_aux_window(
            {"zh-CN":"任务编辑","en":"Edit task","ja":"タスク編集"}[language] + " · " + str(t.get("channel_title", "")),
            url, self,
            1080, 740,
            # T19i：尺寸裸传同主窗口径（gui.py 主窗 create_window 同款，
            # 不乘 _dpi_scale——否则最小 518x921 放不到主窗的 360x640）
            (360, 640),
            bg,
        )
        return {"ok": True}

    def open_folder(self, path):
        if self.runtime_mode == "headless":
            return {
                "ok": False,
                "error": "浏览器模式不能在服务器本机打开目录",
                "unsupported_in_headless": True,
            }
        if not path:
            path = str(core.get_download_root(self.cfg))
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def browse_smb_folders(self, target_id, subdir=""):
        """Desktop only: browse an explicitly saved verified profile, read-only."""
        profiles = getattr(self, "_desktop_smb_profiles", None)
        if profiles is None or self.runtime_mode != "desktop":
            return {"ok": False, "error": "Could not browse the saved SMB location."}
        lock = getattr(self, "_smb_browse_lock", None)
        if lock is None or not lock.acquire(blocking=False):
            return {"ok": False, "error": "Could not browse the saved SMB location."}
        try:
            from tvd_smb_directory_browser import browse_saved_directory
            return browse_saved_directory(profiles, target_id, subdir)
        finally:
            lock.release()

    def _ensure_smb_download_folder(self, target_id, parent, name):
        """Called only after new download validation, not a public RPC."""
        profiles = getattr(self, "_desktop_smb_profiles", None)
        lock = getattr(self, "_smb_browse_lock", None)
        if profiles is None or self.runtime_mode != "desktop" or lock is None or not lock.acquire(blocking=False):
            return {"ok": False, "reason": "unavailable"}
        try:
            from tvd_smb_directory_browser import create_saved_folder
            return create_saved_folder(profiles, target_id, parent, name)
        finally:
            lock.release()

    def browse_folders(self, path=""):
        """List desktop folders or stay within the configured server roots.

        The browser cannot use a native folder dialog, so the editor needs a
        small server-side picker. Symlinked directories are deliberately not
        listed: resolving them would make containment depend on the target and
        can change after validation.
        """
        roots = []
        for root in taskport.available_roots(self.allowed_roots or (core.DATA_DIR,)):
            try:
                if root.is_dir():
                    roots.append(root)
            except (OSError, ValueError, RuntimeError):
                continue
        desktop = self.runtime_mode == "desktop"
        if desktop:
            # Enumerate drive letters without probing removable or offline volumes.
            if os.name == "nt":
                mask = ctypes.windll.kernel32.GetLogicalDrives()
                roots.extend(pathlib.Path(f"{chr(65 + i)}:/") for i in range(26) if mask & (1 << i))
            else:
                roots.append(pathlib.Path("/"))
        shortcuts = [{"name": root.name or str(root), "path": str(root)}
                     for root in dict.fromkeys(roots)]
        if not roots:
            return {"ok": False, "reason": "no_roots", "roots": [], "error": "没有可浏览的目录根"}

        raw = str(path or "").strip()
        try:
            if not raw:
                raw = str(core.get_download_root(self.cfg))
            current, error = self._resolve_runtime_folder(raw)
            if error:
                return {"ok": False, "roots": shortcuts, "reason": "outside_roots", "error": error}
            if not current.is_dir():
                return {"ok": False, "roots": shortcuts, "reason": "missing", "error": f"目录不存在：{current}"}
        except (OSError, ValueError, RuntimeError):
            return {"ok": False, "roots": shortcuts, "reason": "unreadable", "error": "目录不可读取"}

        dirs = []
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        child = current / entry.name
                        resolved, child_error = self._resolve_runtime_folder(child)
                        if child_error or not resolved.is_dir():
                            continue
                    except (OSError, ValueError, RuntimeError):
                        continue
                    dirs.append({
                        "name": entry.name,
                        "path": str(resolved),
                    })
        except OSError as exc:
            return {
                "ok": False, "roots": shortcuts, "reason": "unreadable",
                "error": f"目录不可读取：{type(exc).__name__}: {exc}",
            }
        dirs.sort(key=lambda item: item["name"].casefold())

        parent = ""
        if desktop:
            if current.parent != current:
                parent = str(current.parent)
        else:
            for root in roots:
                if current == root:
                    break
                try:
                    current.relative_to(root)
                    parent = str(current.parent)
                    break
                except ValueError:
                    continue

        return {
            "ok": True,
            "roots": shortcuts,
            "path": str(current),
            "parent": parent,
            "dirs": dirs,
            "writable": os.access(current, os.W_OK),
        }

    def choose_folder(self):
        if self.runtime_mode == "headless":
            return {
                "ok": False,
                "error": "浏览器模式请直接输入服务器路径",
                "unsupported_in_headless": True,
            }
        if sys.platform == "win32":
            return self._choose_folder_win()
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            p = filedialog.askdirectory()
            root.destroy()
            return {"ok": True, "path": p}
        except ImportError:
            # tkinter 缺失（ARM64 打包排除）→ Windows 原生目录选择兜底
            # （PowerShell STA FolderBrowserDialog：与 tkinter 同为系统经典
            #  目录选择器，打包零依赖；取消返回空串同 tkinter 口径）
            try:
                import base64
                import subprocess
                import sys as _sys

                ps = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    "$d.ShowNewFolderButton = $true; "
                    "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK)"
                    " { [Console]::Out.Write($d.SelectedPath) }"
                )
                enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
                argv = ["powershell.exe", "-NoProfile", "-STA", "-EncodedCommand", enc]
                kw = {"capture_output": True, "timeout": 600}
                if _sys.platform == "win32":
                    kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                out = subprocess.run(argv, **kw)
                p = (out.stdout or b"").decode("utf-8", "ignore").strip()
                return {"ok": True, "path": p}
            except Exception as e2:
                return {"ok": False, "error": str(e2)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    def _choose_folder_win():
        """Windows folder picker via IFileOpenDialog.

        The legacy FolderBrowserDialog (and tkinter's askdirectory) has no
        address bar, so the user can only click down through the tree and
        cannot paste a path. IFileOpenDialog is the Vista+ dialog Explorer
        itself uses: editable address bar, breadcrumbs and a search box.

        The COM shim lives in folderpicker.cs beside this file and is
        compiled in-memory by Add-Type, so there is no build step.
        """
        try:
            import base64
            import subprocess

            shim = pathlib.Path(__file__).with_name("folderpicker.cs")
            try:
                cs = shim.read_text(encoding="utf-8")
            except OSError as exc:
                return {"ok": False, "error": f"缺少 {shim.name}：{exc}"}
            payload = base64.b64encode(cs.encode("utf-8")).decode("ascii")
            ps = (
                "$c = [Text.Encoding]::UTF8.GetString("
                "[Convert]::FromBase64String('" + payload + "')); "
                "Add-Type -TypeDefinition $c -Language CSharp; "
                "$p = [TgvdFolderPicker]::Pick("
                "'选择保存目录（可直接粘贴路径）'); "
                "if ($p) { [Console]::Out.Write($p) }"
            )
            enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
            argv = ["powershell.exe", "-NoProfile", "-STA",
                    "-EncodedCommand", enc]
            kw = {"capture_output": True, "timeout": 600}
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run(argv, **kw)
            p = (out.stdout or b"").decode("utf-8", "ignore").strip()
            return {"ok": True, "path": p}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------- 任务导入 / 导出（仅元数据，绝不含视频本体）----------
    def tasks_exportable(self):
        return task_application.tasks_exportable(deps=self._task_dependencies())

    def export_tasks(self, ids, keep_status=True):
        return task_application.export_tasks(ids, keep_status=keep_status, deps=self._task_dependencies())

    def import_tasks(self, bundle):
        return task_application.import_tasks(bundle, deps=self._task_dependencies())

    # ---------- 每日壁纸（Bing 图片，缓存到 data_dir/cache）----------
    def _wallpaper(self):
        wp = getattr(self, "_wallpaper_cache", None)
        if wp is None:
            data_dir = getattr(self, "data_dir", None) or core.DATA_DIR
            wp = wallpaper.WallpaperCache(data_dir)
            self._wallpaper_cache = wp
        return wp

    def wallpaper_status(self):
        return self._wallpaper().status()

    def wallpaper_refresh(self, force=False):
        return self._wallpaper().refresh(force=bool(force))

    def wallpaper_history(self):
        return self._wallpaper().history()

    def wallpaper_select(self, date):
        return self._wallpaper().select(date)

    def wallpaper_delete(self, date):
        return self._wallpaper().delete(date)

    def set_wallpaper_history(self, enabled):
        return self._wallpaper().set_save_history(enabled)

    def get_settings(self):
        roots = [str(root) for root in taskport.available_roots(self.allowed_roots or ())]
        profiles = getattr(self, "_desktop_smb_profiles", None)
        return {
            **({"smb_profiles": profiles.summary()} if profiles is not None
               and self.runtime_mode == "desktop" else {}),
            "download_root": str(
                self.cfg.get("download_root") or core.DEFAULT_DOWNLOAD_ROOT
            ),
            "mode": self.runtime_mode,
            "allowed_roots": roots,
            "can_open_local": self.runtime_mode != "headless",
            "can_choose_folder": self.runtime_mode != "headless",
        }

    def disk_space(self, task_id=None):
        """Read the selected task's real destination, never its default fallback."""
        scope = "default" if task_id is None else "task"
        try:
            if task_id is None:
                root = core.get_download_root(self.cfg)
            else:
                if not isinstance(task_id, str) or not task_id:
                    return {"ok": False, "scope": scope}
                task = core.load_task(task_id)
                if not task or task.get("id") != task_id or not task.get("folder"):
                    return {"ok": False, "scope": scope}
                # SMB task folders are private local spools, not the remote share.
                # Until the verified remote destination exposes capacity, report unknown.
                if "smb_destination" in task:
                    result = {"ok": False, "scope": scope, "capacity_unknown": True,
                              "storage_kind": "smb", "profile_state": "unavailable"}
                    profiles = getattr(self, "_desktop_smb_profiles", None)
                    if profiles is None or self.runtime_mode != "desktop":
                        return result
                    try:
                        destination = self._validate_smb_destination(task["smb_destination"])
                        row = next((r for r in profiles.summary()
                                    if r.get("id") == destination["id"]
                                    and r.get("status") == "verified"), None)
                        if row is not None:
                            # No UNC, secret, local spool, or live availability inference.
                            result.update(profile_state="verified", label=row["name"],
                                          subdir=destination["subdir"])
                    except (OSError, ValueError, TypeError, KeyError):
                        pass
                    return result
                root, error = self._resolve_runtime_folder(task["folder"], create=False)
                if error or root is None or not root.is_dir():
                    return {"ok": False, "scope": scope}
            usage = shutil.disk_usage(str(root))
        except (OSError, ValueError, RuntimeError):
            return {"ok": False, "scope": scope}
        return {
            "ok": True,
            "scope": scope,
            **({"path": str(root)} if task_id is None else {}),
            "free": int(usage.free),
            "total": int(usage.total),
            "used": int(usage.used),
            "writable": os.access(root, os.W_OK),
        }

    def set_download_root(self, path):
        resolved, error = self._resolve_runtime_folder(path, create=True)
        if error:
            return {"ok": False, "error": error}
        self.cfg["download_root"] = str(resolved)
        core.save_config(self.cfg)
        core.get_download_root(self.cfg)
        return {"ok": True}

    # ---------- 实时环境取光 ----------
    def backdrop_frame(self):
        cap = getattr(self, "capture", None)
        if cap is None:
            return {"ok": False}
        try:
            changed, url, ver, lum = cap.render_jpeg()
            return {
                "ok": True,
                "changed": changed,
                "url": url,
                "v": ver,
                "lum": lum,
            }
        except Exception as e:
            print("[GUI] backdrop_frame 失败：", e)
            return {"ok": False}


_frame_compare = None
if sys.platform == "win32":
    from ctypes import wintypes

    class _MagImageHeader(ctypes.Structure):
        # width/height/format/stride 的偏移（0/4/8/24）是回调唯一读取的
        # 字段，必须与运行时一致；尾部字段不使用。
        _fields_ = [
            ("width", wintypes.UINT),
            ("height", wintypes.UINT),
            ("format", ctypes.c_byte * 16),
            ("stride", wintypes.UINT),
            ("offset_x", wintypes.LONG),
            ("offset_y", wintypes.LONG),
        ]

    _MAGCB = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, ctypes.c_void_p, _MagImageHeader,
        ctypes.c_void_p, _MagImageHeader, wintypes.RECT, wintypes.RECT,
        wintypes.HRGN,
    )

    class _MagTransform(ctypes.Structure):
        _fields_ = [("v", ctypes.c_float * 3 * 3)]

    # ---- 64 位安全的原型声明 ----
    # 不声明时 ctypes 默认把句柄当 32 位 c_int：CreateWindowExW 返回的 HWND
    # 一旦超过 0x7FFFFFFF 就被截断，后续 Mag* 调用拿到坏句柄而 access
    # violation（取光组件偶发初始化失败、液态玻璃“时有时无”的根因）。
    _u32 = ctypes.windll.user32
    _magf = ctypes.windll.magnification
    # Compare under the same lock as the copy. The source is valid only
    # during the capture callback. No additional full-screen buffer is kept.
    try:
        _frame_compare = ctypes.CDLL("msvcrt").memcmp
        _frame_compare.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        _frame_compare.restype = ctypes.c_int
    except (AttributeError, OSError):
        _frame_compare = None
    _EnumProcT = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _u32.GetWindowRect.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u32.GetWindowRect.restype = wintypes.BOOL
    _u32.EnumChildWindows.argtypes = [
        wintypes.HWND, _EnumProcT, wintypes.LPARAM]
    _u32.EnumChildWindows.restype = wintypes.BOOL
    _u32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.EnumThreadWindows.argtypes = [
        wintypes.DWORD, _EnumProcT, wintypes.LPARAM]
    _u32.EnumThreadWindows.restype = wintypes.BOOL
    _u32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    _u32.CreateWindowExW.restype = wintypes.HWND
    _u32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
    _u32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    _u32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _u32.SetWindowPos.restype = wintypes.BOOL
    _u32.InvalidateRect.argtypes = [
        wintypes.HWND, wintypes.LPVOID, wintypes.BOOL]
    _u32.InvalidateRect.restype = wintypes.BOOL
    _u32.UpdateWindow.argtypes = [wintypes.HWND]
    _u32.UpdateWindow.restype = wintypes.BOOL
    _u32.IsIconic.argtypes = [wintypes.HWND]
    _u32.IsIconic.restype = wintypes.BOOL
    _u32.IsWindowVisible.argtypes = [wintypes.HWND]
    _u32.IsWindowVisible.restype = wintypes.BOOL

    _magf.MagInitialize.restype = wintypes.BOOL
    _magf.MagSetWindowFilterList.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_int,
        ctypes.POINTER(wintypes.HWND)]
    _magf.MagSetWindowFilterList.restype = wintypes.BOOL
    _magf.MagSetImageScalingCallback.argtypes = [wintypes.HWND, _MAGCB]
    _magf.MagSetImageScalingCallback.restype = wintypes.BOOL
    _magf.MagSetWindowSource.argtypes = [wintypes.HWND, wintypes.RECT]
    _magf.MagSetWindowSource.restype = wintypes.BOOL
    _magf.MagSetWindowTransform.argtypes = [
        wintypes.HWND, ctypes.POINTER(_MagTransform)]
    _magf.MagSetWindowTransform.restype = wintypes.BOOL


def _ambient_output_size(width, height, target_width):
    """Bound the temporary image even when just a sliver is on screen."""
    out_h = max(2, round(target_width * height / width))
    # A one-pixel intersection used to expand into millions of rows when
    # a window crossed the edge of a monitor. Preserve the visible aspect.
    if out_h > 3200:
        return max(1, round(3200 * width / height)), 3200
    return target_width, out_h


class AmbientCapture:
    """实时环境取光。

    创建一个不可见、鼠标穿透的全屏放大镜窗口，借助 Magnification API
    的缩放回调持续拿到真实屏幕像素；主窗口被排除在采样之外，于是
    主窗口区域采到的正是它"背后"的内容（壁纸 / 其他窗口）。
    """

    def __init__(self):
        self._cb = None
        self.mag_hwnd = None
        self.main_hwnd = None
        self.sw = self.sh = 0
        self._lock = threading.Lock()
        self._frame = None           # (w, h, buffer BGRA)
        self._buf = None             # 复用的全屏缓冲，避免每帧分配大块
        self.version = 0
        self._content_version = 0
        self._cache_key = None
        self._render_lock = threading.Lock()  # RPC and push share one completed image
        self._cached_url = None
        self._cache_lum = None

    def _main_rect(self):
        r = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(
            self.main_hwnd, ctypes.byref(r))
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def start(self, main_hwnd):
        user32 = ctypes.windll.user32
        mag = ctypes.windll.magnification
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        self.sw, self.sh = sw, sh
        self.main_hwnd = int(main_hwnd)

        if not mag.MagInitialize():
            raise OSError("MagInitialize 失败")

        # 收集要排除的窗口：主窗 + 全部子窗
        excluded = [self.main_hwnd]
        enum_proc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )(lambda h, _l: (excluded.append(int(h)), True)[1])
        user32.EnumChildWindows(self.main_hwnd, enum_proc, 0)

        # 同一 UI 线程的所有窗口（WebView2/Chromium 的隐藏窗口在该线程）
        tid = user32.GetWindowThreadProcessId(self.main_hwnd, None)
        user32.EnumThreadWindows(int(tid), enum_proc, 0)

        # 放大镜始终为全屏：几何完全不依赖主窗当前矩形（主窗在线程恢复
        # DPI 的瞬间可能处于虚拟化中间态），这是取光稳定不崩的关键。
        # 主窗背后的像素在 render_jpeg 里按主窗矩形实时裁剪。
        # 分层（alpha=0 不可见）+ 鼠标穿透 + 工具窗（不进任务栏）。
        # 归主窗所有（owned），确保不在任务栏/Alt+Tab 出现，并随主窗销毁。
        self.mag_hwnd = user32.CreateWindowExW(
            0x00080000 |            # WS_EX_LAYERED
            0x00000020 |            # WS_EX_TRANSPARENT（鼠标穿透）
            0x00000080 |            # WS_EX_TOOLWINDOW（不显示任务栏按钮）
            0x08000000,             # WS_EX_NOACTIVATE（不抢焦点）
            "Magnifier", None,
            0x80000000 | 0x10000000,      # WS_POPUP | WS_VISIBLE
            0, 0, sw, sh,
            wintypes.HWND(self.main_hwnd), None, None, None,
        )
        if not self.mag_hwnd:
            raise OSError("放大镜窗口创建失败")
        user32.SetLayeredWindowAttributes(self.mag_hwnd, 0, 0, 0x2)
        excluded.append(int(self.mag_hwnd))

        # 去重
        seen, uniq = set(), []
        for hh in excluded:
            if hh not in seen:
                seen.add(hh)
                uniq.append(hh)

        arr = (wintypes.HWND * len(uniq))(*[wintypes.HWND(hh) for hh in uniq])
        # MW_FILTERMODE_EXCLUDE = 0
        mag.MagSetWindowFilterList(self.mag_hwnd, 0, len(uniq), arr)

        self._cb = _MAGCB(self._on_frame)
        mag.MagSetImageScalingCallback(self.mag_hwnd, self._cb)
        mag.MagSetWindowSource(self.mag_hwnd, wintypes.RECT(0, 0, sw, sh))
        mt = _MagTransform()
        for i in range(3):
            mt.v[i][i] = 1.0
        mag.MagSetWindowTransform(self.mag_hwnd, ctypes.byref(mt))

        # 放大镜宿主窗口在创建/首次显示阶段会自行带上 WS_EX_TOPMOST，并把
        # 属主（主窗）一起抬进置顶层——表现为其它应用窗口无法盖到主窗上。
        # 该窗口 alpha=0 不可见、只用于采样，置顶毫无必要：统一显式取消。
        # 已实测 pump 的 MagSetWindowSource 不会再把置顶加回。
        _SWP = 0x0001 | 0x0002      # SWP_NOSIZE | SWP_NOMOVE
        _NOTOPMOST = wintypes.HWND(-2)
        user32.SetWindowPos(self.mag_hwnd, _NOTOPMOST, 0, 0, 0, 0, _SWP)
        user32.SetWindowPos(wintypes.HWND(self.main_hwnd),
                            _NOTOPMOST, 0, 0, 0, 0, _SWP)

    def _on_frame(self, hwnd, src, hdr, dst, dhdr, unc, clip, dirty):
        try:
            if src and hdr.stride and hdr.width and hdr.height:
                w, h, st = int(hdr.width), int(hdr.height), int(hdr.stride)
                row, need = w * 4, w * 4 * h
                if st < row:
                    return True
                with self._lock:
                    if (st == row and self._frame is not None
                            and self._frame[:2] == (w, h)
                            and _frame_compare is not None
                            and _frame_compare(self._buf, src, need) == 0):
                        self.version += 1
                        return True
                    if self._buf is None or len(self._buf) < need:
                        self._buf = ctypes.create_string_buffer(need)
                    buf = self._buf
                    if st == row:
                        # 行紧凑：一次整块拷贝，不再逐行 Python 循环
                        ctypes.memmove(buf, src, need)
                    else:
                        addr = ctypes.addressof(buf)
                        for yy in range(h):
                            ctypes.memmove(addr + yy * row, src + yy * st, row)
                    self._frame = (w, h, buf)
                    self.version += 1
                    self._content_version = self.version
        except Exception:
            pass
        return True

    def pump(self):
        """在 UI 线程主动驱动全屏放大镜重采样（UpdateWindow 同步触发回调）。"""
        user32 = ctypes.windll.user32
        mag = ctypes.windll.magnification
        mag.MagSetWindowSource(self.mag_hwnd,
                               wintypes.RECT(0, 0, self.sw, self.sh))
        user32.InvalidateRect(self.mag_hwnd, None, False)
        user32.UpdateWindow(self.mag_hwnd)

    def render_jpeg(self, out_w=None, quality=82):
        """按主窗当前屏幕位置，从最新全屏帧裁剪背后区域，降采样并烘焙
        模糊，编码为 JPEG data URL。
        返回 (是否有变化, url或None, 版本号, 感知亮度)。可从任意线程调用。"""
        with self._render_lock:
            changed, url, version, lum = self._render_frame(out_w, quality)
            return changed, url if changed else None, version, lum

    def frame_for_push(self):
        # A fresh document needs a complete image even if an RPC already read it.
        with self._render_lock:
            return self._render_frame(None, 82)[1:]

    def _render_frame(self, out_w, quality):
        rect = self._main_rect()
        with self._lock:
            if self._frame is None:
                return False, None, 0, None
            fw, fh, buf = self._frame
            ver = self.version
            if out_w is None:
                # 输出宽按主窗物理宽自适应：背景是预模糊环境光，按物理
                # 像素 2:1 降采样即可，彻底消除旧版固定 560 宽在 4K 屏被
                # 拉伸 6 倍造成的缩略图/马赛克感；上下限兼容低 DPI 窗口。
                rw = rect[2]
                out_w = max(640, min(1600, round(rw * 0.5)))
            key = (self._content_version, rect, out_w, quality)
            if key == self._cache_key:
                return False, self._cached_url, ver, self._cache_lum
            x, y, w, h = rect
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(fw, x + w), min(fh, y + h)
            if x1 <= x0 or y1 <= y0:
                return False, None, ver, self._cache_lum
            from PIL import Image
            # BGRA decoding owns the resulting RGBA pixels. The original
            # screen stride is retained while decoding the clipped rectangle.
            start = 4 * (y0 * fw + x0)
            view = memoryview(buf).cast("B")[start:]
            crop = Image.frombytes("RGBA", (x1 - x0, y1 - y0), view,
                                   "raw", "BGRA", fw * 4, 1)
        cw, ch = _ambient_output_size(crop.width, crop.height, out_w)
        small = crop.resize((cw, ch), Image.Resampling.BILINEAR).convert("RGB")
        del crop

        # 锁外后处理：一次干净的高斯霜化 + 提色 + gamma 提亮 + 白色雾气 +
        # 对角冷色液晶染色。旧版“盒式 resize 霜化”（先缩到约 74px 再放大
        # 回全尺寸）会让文本行变成横向条带，深色 IDE 背景整体 murky 灰暗，
        # 故彻底删除。注：仅 liquid 主题调用，静态主题不受影响。
        from PIL import Image, ImageFilter, ImageEnhance, ImageStat
        phys_w = rect[2] or cw
        # 输出宽约为主窗物理宽的一半，半径按比例反推，目标≈28 物理像素霜化
        r_eff = max(8, min(22, round(28 * cw / max(1, phys_w))))
        baked = small.filter(ImageFilter.GaussianBlur(r_eff))
        # 提亮前提色：环境彩光在玻璃边缘的折射更生动
        baked = ImageEnhance.Color(baked).enhance(1.40)
        # Compute the original per-channel operations on the 256 possible
        # inputs once. Pillow still determines rounding and clipping.
        if getattr(self, "_tone_table", None) is None:
            ramp = bytes(int(255 * ((i / 255.0) ** 0.82)) for i in range(256))
            curve = Image.frombytes("RGB", (256, 1), bytes(v for v in ramp for _ in range(3)))
            curve = ImageEnhance.Brightness(curve).enhance(1.16)
            curve = Image.blend(curve, Image.new("RGB", curve.size, "white"), 0.10)
            self._tone_table = curve.tobytes()[::3] * 3
        baked = baked.point(self._tone_table)
        # 冷色液晶染色：左上纯蓝 (59,107,255) → 右下纯紫 (163,91,255) 的
        # 对角渐变，alpha 0.10，让灰色背景也有液晶冷调。256x256 对角掩码
        # 只生成一次并缓存，渐变层随后放大到当前帧尺寸。
        if getattr(self, "_diag_mask", None) is None:
            diag = Image.new("L", (256, 256))
            dpx = diag.load()
            for yy in range(256):
                for xx in range(256):
                    dpx[xx, yy] = (xx + yy) >> 1   # 左上 0 → 右下 255
            self._diag_mask = diag
        blue = Image.new("RGB", (256, 256), (59, 107, 255))
        purple = Image.new("RGB", (256, 256), (163, 91, 255))
        tint = Image.composite(purple, blue, self._diag_mask)
        tint = tint.resize((cw, ch), Image.BILINEAR)
        baked = Image.blend(baked, tint, 0.10)
        lum = round(float(ImageStat.Stat(baked.convert("L")).mean[0]), 1)
        bio = io.BytesIO()
        baked.save(bio, format="JPEG", quality=quality)
        url = ("data:image/jpeg;base64,"
               + base64.b64encode(bio.getvalue()).decode("ascii"))
        changed = url != self._cached_url or lum != self._cache_lum
        if changed:
            self._cached_url = url
        self._cache_lum = lum
        self._cache_key = key
        return changed, self._cached_url, ver, lum


def _dpi_scale():
    """系统/主屏 DPI 缩放比例（不受调用线程 DPI context 影响的取法）。"""
    u = ctypes.windll.user32
    try:
        d = u.GetDpiForSystem()
        if d and d >= 96:
            return d / 96.0
    except Exception:
        pass
    try:
        shcore = ctypes.windll.shcore
        mon = u.MonitorFromWindow(wintypes.HWND(0), 1)  # MONITOR_DEFAULTTOPRIMARY
        dpx = wintypes.UINT()
        dpy = wintypes.UINT()
        shcore.GetDpiForMonitor(mon, 0, ctypes.byref(dpx), ctypes.byref(dpy))
        if dpx.value:
            return dpx.value / 96.0
    except Exception:
        pass
    return 1.0


class _BackdropDriver:
    """液态玻璃取光驱动：UI 线程周期采样 + 后台线程 JPEG 推送。

    窗口与定时器能力全部来自 host.HostApp/HostWindow 抽象，不含任何
    旧窗口栈专有符号（具体委托封装由宿主实现负责）。
    """

    PUMP_MS = 200       # 5fps 环境取光：背景帧每帧要解码+
                        # 重光栅全屏层，5fps 较 10fps GPU 减半

    def __init__(self, api, win, host_app, hwnd, user32):
        self.api = api
        self.cap = None        # 放大镜懒创建：仅液态玻璃模式才存在
        self.timer = None      # host.TimerHandle
        self.win = win
        self.host_app = host_app
        self.hwnd = hwnd
        self.user32 = user32
        self._epoch = 0
        self._resume_after = 0
        self.mode = "dark"

    def set_mode(self, mode):
        """UI 线程调用：进入液态玻璃才创建放大镜并启动泵，其余模式停止。"""
        if mode != self.mode:
            self._resume_after = self.cap.version if self.cap else 0
            self._epoch += 1
        self.mode = mode
        # T19c：沉浸式标题栏随外观联动（light=浅色 caption，
        # dark/liquid=深色 caption + Mica）；失败不阻塞外观切换
        try:
            import wv2_native
            wv2_native.set_immersive_caption(self.hwnd, mode != "light")
        except Exception as ex:
            print("[GUI] 标题栏外观同步失败：", ex)
        if mode == "liquid":
            if self.cap is None:
                cap = AmbientCapture()
                cap.start(self.hwnd)
                self.cap = cap
                self.api.capture = cap
            if self.timer is None:
                self.timer = self.host_app.set_interval(self.on_pump,
                                                        self.PUMP_MS)
            self.timer.start()
        elif self.timer is not None:
            self.timer.stop()

    def _visible(self):
        return (self.user32.IsWindowVisible(self.hwnd)
                and not self.user32.IsIconic(self.hwnd))

    def on_pump(self):
        # 必须在 UI 线程：同步驱动放大镜更新最新帧
        try:
            if self.cap is None or self.mode != "liquid":
                return
            if not self._visible():
                self._resume_after = self.cap.version
                return
            self.cap.pump()
        except Exception as ex:
            print("[GUI] pump 失败：", ex)

    # A page that reloads (entering 设置 re-renders the view, and a hash change
    # can reload the document) loses the backdrop image: it lives only in a CSS
    # background-image set by the last pushed frame. Because this loop only
    # pushed on *change*, a static scene never sent anything again, so the
    # background stayed blank until the user moved the window. Re-push the last
    # encoded frame on a slow heartbeat so any fresh document recovers on its
    # own.
    BACKDROP_REPUSH_SECS = 2.0

    def _push_frame(self, sent):
        cap, epoch = self.cap, self._epoch
        if cap is None or self.mode != "liquid":
            return None
        if not self._visible():
            self._resume_after = cap.version
            return None
        if cap.version <= self._resume_after:
            return None
        url, version, lum = cap.frame_for_push()
        # The user may have left and reentered liquid while encoding.
        if (not url or version <= self._resume_after or epoch != self._epoch
                or self.mode != "liquid" or not self._visible()):
            return None
        now = time.monotonic()
        if (sent and sent[:3] == (epoch, url, lum)
                and now - sent[3] < self.BACKDROP_REPUSH_SECS):
            return sent
        self.api.push_event("_setBackdrop", [url, lum])
        return epoch, url, lum, now

    def push_loop(self):
        sent = None
        while True:
            time.sleep(self.PUMP_MS / 1000)
            try:
                if self.mode != "liquid":
                    sent = None
                    continue
                sent = self._push_frame(sent)
            except Exception as ex:
                print("[GUI] 背景推送失败：", ex)
                time.sleep(0.5)


class _ScreenshotSession:
    """Read-only active-state snapshot used only by the isolated UI harness."""

    def __init__(self, snapshot):
        self._snapshot = snapshot
        order = {
            (str(item.get("src") or core.SRC_CHANNEL), int(item["mid"])): {
                "text": item.get("text", ""),
            }
            for item in snapshot.get("items", [])
            if item.get("mid") is not None
        }
        task_id = str(snapshot.get("task_id") or "")
        if task_id:
            task = core.load_task(task_id)
            if task is not None:
                for item in task.get("items", []):
                    key = (
                        str(item.get("src") or core.SRC_CHANNEL),
                        int(item["msg"]),
                    )
                    entry = order.setdefault(key, {})
                    if not entry.get("text"):
                        entry["text"] = item.get("text", "")
        self.mon = type("_ScreenshotMonitor", (), {
            "order": order,
        })()

    def state(self):
        return self._snapshot


def _run_screenshot_server():
    """Serve the packaged web UI/backend without creating a visible window.

    This mode exists solely for release screenshot verification. It is gated by
    TGDL_SCREENSHOT_MODE=1, uses an isolated TGDL_DATA_DIR, and writes the
    per-process loopback URL/token into that directory for the capture script.
    The normal desktop launch path never enters this branch.
    """
    import json
    import pathlib
    import server_app

    data_dir = pathlib.Path(
        os.environ.get("TGDL_DATA_DIR") or (core.APP_DIR / core.DATA_DIR_NAME)
    )
    if sys.platform == "win32":
        _hold_desktop_profile(data_dir)
    handle = server_app.start(data_dir)
    fixture_path = os.environ.get("TGDL_UI_FIXTURE", "").strip()
    try:
        if fixture_path:
            payload = json.loads(
                pathlib.Path(fixture_path).read_text(encoding="utf-8")
            )
            for snapshot in payload.get("active_states", []):
                task_id = str(snapshot.get("task_id") or "")
                if task_id:
                    core.ACTIVE_SESSIONS[task_id] = _ScreenshotSession(snapshot)
            preview_items = payload.get("preview_items") or []

            def _screenshot_preview(_params, _items=preview_items):
                job_id, _event = handle.api.jobs.create("search")

                def _finish():
                    try:
                        time.sleep(0.25)
                        handle.api.jobs.update(
                            job_id, state="running", phase="filter",
                            phase_detail="已扫描频道消息",
                            done=0, total=len(_items),
                        )
                        handle.api._search_push(job_id, {
                            "items": _items,
                            "meta": {
                                "candidates": 120,
                                "n_video": len(_items),
                                "matched": len(_items),
                                "scanned": 120,
                                "n_small": 0,
                                "n_large": 0,
                                "title": "深夜频道",
                            },
                            "final": True,
                        })
                        handle.api.jobs.update(
                            job_id, state="done", phase="filter",
                            phase_detail=f"已找到 {len(_items)} 条",
                            done=len(_items), total=len(_items),
                        )
                    except Exception:
                        pass

                threading.Thread(target=_finish, daemon=True).start()
                return {"ok": True, "job_id": job_id}

            handle.api.preview = _screenshot_preview
        info = {
            "base_url": handle.base_url,
            "token": handle.token,
            "data_dir": str(data_dir),
        }
        (data_dir / ".screenshot-server.json").write_text(
            json.dumps(info, ensure_ascii=False), encoding="utf-8"
        )
        print("[screenshot-mode] ready", flush=True)
        while True:
            time.sleep(1)
    finally:
        core.ACTIVE_SESSIONS.clear()
        handle.shutdown()


def _desktop_data_dir(args):
    """Default to the existing portable layout. Never silently change profiles."""
    if not any(arg == "--data-dir" or arg.startswith("--data-dir=") for arg in args):
        return None
    if len(args) != 2 or args[0] != "--data-dir":
        raise ValueError("profile_argument")
    path = pathlib.Path(args[1])
    if (not path.is_absolute() or str(path).startswith(("\\", "//"))
            or ".." in path.parts or not path.is_dir()
            or any(taskport.is_reparse_point(p) for p in (path, *path.parents))):
        raise ValueError("profile_directory")
    return path.resolve(strict=True)


def _hold_desktop_profile(path):
    """Lock the resolved profile, including the portable default, before startup."""
    import atexit
    import hashlib

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    if path is None:
        path = core.APP_DIR / core.DATA_DIR_NAME
    resolved = pathlib.Path(path).resolve()
    key = hashlib.sha256(os.path.normcase(str(resolved)).encode("utf-8")).hexdigest()
    ctypes.set_last_error(0)
    handle = create(None, False, "Local\\TVD-profile-" + key)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        close(handle)
        raise FileExistsError("profile_in_use")
    atexit.register(close, handle)


def _tray_status():
    # Read only the live registry and constant-time counters. A full session
    # snapshot would walk every media item on the native window thread.
    sessions = tuple(core.ACTIVE_SESSIONS.values())
    return (len(sessions), sum(len(s.ctls) for s in sessions),
            sum(len(s.paused) for s in sessions))


def main():
    if sys.platform != "win32":
        sys.stderr.write("v2.0 原生壳仅支持 Windows 桌面系统。\n")
        return 2

    if os.environ.get("TGDL_SCREENSHOT_MODE") == "1":
        return _run_screenshot_server()

    # 1) PerMonitorV2 DPI 感知，保证物理坐标与放大镜裁剪准确
    try:
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(-4):
            raise OSError
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()

    # 2) 启动进程内 HTTP/WS 服务（api.cfg 由 server_app 负责加载）
    # 以脚本启动时本模块名是 __main__，而 server_app 顶层有 `import gui`：
    # 不登记会把 gui.py 二次加载为模块 gui，产生两份 WinFunctionType，第二份
    # 覆盖放大镜回调的 argtypes，导致 MagSetImageScalingCallback 注册失败。
    # 先把自身登记为 gui，保证全进程唯一模块身份（已存在则不覆盖）。
    sys.modules.setdefault("gui", sys.modules[__name__])
    import server_app
    try:
        profile = _desktop_data_dir(sys.argv[1:])
        _hold_desktop_profile(profile)
    except (OSError, ValueError) as exc:
        problem = ("此数据目录已在使用，请先关闭另一个窗口。"
                   if isinstance(exc, FileExistsError) else
                   "无法打开数据目录。请指定一个已有的本机目录。")
        ctypes.windll.user32.MessageBoxW(None, problem, "TVD", 0x10)
        return 2
    handle = server_app.start(profile)
    try:
        api = handle.api
        _mode = api.cfg.get("appearance", "dark")
        _bg = "#e9ecf5" if _mode == "light" else "#07080f"

        # 3) 原生壳初始化：UserDataFolder 入数据目录
        import wv2_app
        from tvd_smb_profiles import ProfileStore
        from tvd_smb_vault import WindowsVault
        try:
            api._desktop_smb_profiles = ProfileStore(WindowsVault(core.DATA_DIR / "smb-vault"))
        except OSError:
            api._desktop_smb_profiles = None
        host_app = wv2_app.NativeHost(
            os.path.join(str(core.DATA_DIR), "wv2"),
            tray_status=_tray_status,
            smb_panel_provider=lambda: api._desktop_smb_profiles,
            smb_panel_opened=lambda: handle.push_event("smb_panel_opened", [{}]),
            smb_panel_closed=lambda: handle.push_event("smb_profiles_changed", [{}]))

        # 4) 注入连接信息与事件推送句柄
        api.host = host_app
        api.base_url = handle.base_url
        api.token = handle.token
        api.push_event = handle.push_event

        # on_shown：原生壳在 UI 线程直接触发 setup，不再 Invoke 包一层
        def on_shown(win):
            user32 = ctypes.windll.user32
            try:
                hwnd = win.hwnd

                # 恢复/确认 UI 线程 PerMonitorV2 context（保留 Win32 接线）
                user32.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
                user32.SetThreadDpiAwarenessContext.argtypes = [
                    wintypes.HANDLE]
                _newctx = user32.SetThreadDpiAwarenessContext(
                    wintypes.HANDLE(-4))
                print("[GUI] thread ctx ->", _newctx,
                      "DPI=", user32.GetDpiForSystem())

                drv = _BackdropDriver(api, win, host_app, hwnd, user32)
                threading.Thread(target=drv.push_loop,
                                 daemon=True).start()
                api._drv = drv
                # 按已保存外观决定是否创建放大镜并启动泵
                drv.set_mode(api.cfg.get("appearance", "dark"))

                # 物理尺寸补回（原生壳窗口已按物理尺寸创建，保留接线）
                s = user32.GetDpiForSystem() / 96.0
                if s > 1.0:
                    SWP_NOMOVE = 0x0002
                    SWP_NOZORDER = 0x0004
                    user32.SetWindowPos(
                        hwnd, 0, 0, 0,
                        int(1180 * s), int(780 * s),
                        SWP_NOMOVE | SWP_NOZORDER)
                user32.SetWindowTextW(hwnd, "TG 视频下载器")
            except Exception as e:
                print("[GUI] 取光组件初始化失败：", e)

        # 5) 创建主窗：token 只走 URL hash（不进访问日志）
        host_app.create_window(
            "TG 视频下载器",
            handle.base_url + "/#t=" + handle.token,
            api,
            1180, 780,
            # 最小尺寸放宽至移动宽度（360 对齐 T18 视口矩阵移动档），
            # 使窗口可拉伸到移动尺寸并展示 <768 移动适配页
            (360, 640),
            _bg,
            on_shown,
        )

        # 6) 消息循环；退出路径收口服务
        host_app.run()
    finally:
        handle.shutdown()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
