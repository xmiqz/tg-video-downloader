"""Download session state and circuit breaker, independent of engine globals."""
from tvd_models import Task, SessionSnapshot, transition_item

import asyncio
import collections
import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class BreakerPolicy:
    window_seconds: float
    threshold: int
    max_rounds: int
    delays: tuple[float, ...]


@dataclass(frozen=True)
class SessionHooks:
    find_item: Callable
    save_task: Callable
    item_key: Callable
    task_counts: Callable
    retry_log: Callable
    breaker_sleep: Callable


class DownloadSession:
    """单个任务的下载会话：独立监控/调度/控制。不同任务各一个，互不干扰。"""

    def __init__(self, task: Task, mon, loop, *, policy, hooks):
        self._policy = policy
        self._hooks = hooks
        self.task = task
        self.task_id = task["id"]
        self.mon = mon
        self.loop = loop
        self.abort = asyncio.Event()
        self.ctls = {}            # key -> ItemCtl（正在下载）
        self.paused = {}          # key -> record（暂停中）
        self.records = {}         # key -> record（本会话全部，供失败重试）
        self.queue = None         # collections.deque（待调度）
        self.resume_q = None      # 优先队列（暂停/失败恢复）
        self.wake = None          # asyncio.Event（唤醒调度器）
        self.tasks = {}           # key -> asyncio.Task
        self._want = {}           # key -> action（排队中预置命令）
        # v2.7 任务级熔断（纯内存态；不进任务 JSON）：
        self.recent_failures = collections.deque()
        self.breaker_round = 0
        self.breaker_until = 0.0
        self.breaker_hold = collections.deque()   # 熔断恢复后回队首的条目
        self.health = None

    # ----- 控制入口（可从其他线程调用） -----
    def request(self, action, keys):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._apply, action, list(keys))

    def _do_abort(self):
        # T57 取消双根因 B：abort 与 wake 双事件同置（跑在事件循环内，
        # 免去跨线程 set 的线程安全限制）——唤醒被 wake.wait() 挂住的
        # 调度器，使循环顶即有的取消全套（cancel feeder+全部 worker）
        # 能真正进入；wake 为 None（尚未 open/测试直接构造）防御性跳过。
        self.abort.set()
        if self.wake is not None:
            self.wake.set()

    def request_abort(self):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._do_abort)

    def _apply(self, action, keys):
        # 仅在下载事件循环线程内执行
        for key in keys:
            ctl = self.ctls.get(key)
            if ctl is not None:
                if action == "skip":
                    ctl.skip.set()
                elif action == "pause":
                    ctl.pause.set()
                elif action == "remove":
                    ctl.cancel.set()
            elif key in self.paused:
                if action == "resume":
                    self._begin_resume(key)
                elif action == "remove":
                    self.paused.pop(key, None)
                    self._begin_remove(key)
            else:
                # 排队中或已落定（完成/失败）
                if action in ("skip", "pause", "remove"):
                    self._want[key] = action
                if action == "remove":
                    self._begin_remove(key)
                elif action == "resume":
                    self._begin_resume(key)

    def _begin_resume(self, key, tail=False):
        rec = self.paused.pop(key, None) or self.records.get(key)
        if rec is None:
            return
        self._want.pop(key, None)

        async def _do():
            ti = self._hooks.find_item(self.task, key)
            if ti is not None and ti["status"] != "pending":
                transition_item(ti, "pending", cause="resume")
                ti.pop("error", None)
                self._hooks.save_task(self.task, force=True)
            mode = rec.get("_mode") or (
                "parallel" if rec["size"] > 4 * 1024 * 1024
                else "simple")
            await self.mon.restart(key, keep_done=mode != "simple")
            # T25：tail=True（让路条目恢复）追加 sess.queue 尾——
            # "排队尾"语义（入 resume_q 会前插抢在排队条目之前，违背
            # 让路初衷）；缺省 False 手动暂停/失败恢复依旧前插
            # resume_q，手动路径逐字零变化。
            if tail:
                self.queue.append(rec)
            else:
                self.resume_q.append(rec)
            self.wake.set()

        asyncio.ensure_future(_do())

    def _begin_remove(self, key):
        async def _do():
            await self._do_remove(key)

        asyncio.ensure_future(_do())

    async def _do_remove(self, key):
        ti = self._hooks.find_item(self.task, key)
        if ti is not None:
            self.task["items"] = [
                x for x in self.task["items"] if self._hooks.item_key(x) != key
            ]
            self._hooks.save_task(self.task, force=True)
        await self.mon.remove(key)
        self.wake.set()

    def state(self) -> SessionSnapshot:
        snap = self.mon.snapshot_json()
        c = self._hooks.task_counts(self.task)
        snap["task_id"] = self.task_id
        snap["task_total"] = c["total"]
        snap["task_finished"] = c["finished"]
        snap["health"] = self._health_snapshot()
        return snap

    def _health_snapshot(self):
        """动态计算 retry_in；hold/health 清空后返回 None。"""
        h = self.health
        if not h:
            return None
        return dict(h, retry_in=max(
            0, round(self.breaker_until - time.monotonic())))

    def note_item_failure(self, key, rec, info):
        """记录条目可重试失败；同类达阈值时激活任务级熔断。

        返回 True 表示 worker 不再写 failed；返回 False 走正常落盘。
        120s 窗内同类失败达到 3 次且未超过 3 轮才激活；超过轮次上限
        落 exhausted 文案，不再 hold。
        """
        if not info.get("retryable") or info.get("scope") != "item":
            return False
        now = time.monotonic()
        code = info.get("code") or "download_failed"
        self.recent_failures = collections.deque(
            f for f in self.recent_failures
            if now - f[0] <= self._policy().window_seconds)
        self.recent_failures.append((now, code, key, rec, info))
        hold_key = self._hold_key(key, rec)
        hold_rec = rec if isinstance(rec, dict) else key
        if self.breaker_until > now or self.breaker_hold:
            if hold_key not in self.breaker_hold:
                self.breaker_hold.append(hold_rec)
            asyncio.ensure_future(
                self.mon.restart(hold_key, keep_done=True))
            return True
        if len(self.recent_failures) < self._policy().threshold:
            return False
        if self.breaker_round >= self._policy().max_rounds:
            self.health = {
                "code": "breaker_exhausted",
                "message": "连接不稳定，自动重试已达上限，请检查网络后手动重试",
                "retryable": False,
                "retry_in": 0,
                "attempt": self.breaker_round,
                "max_attempts": self._policy().max_rounds,
                "action": "manual_retry",
                "scope": "task",
            }
            return False
        delay = self._policy().delays[min(
            self.breaker_round, len(self._policy().delays) - 1)]
        self.breaker_round += 1
        self.breaker_until = now + delay
        recent = [
            (ts, failure_code, self._hold_key(failure_key, failure_rec),
             failure_rec if isinstance(failure_rec, dict) else failure_key,
             failure_info)
            for ts, failure_code, failure_key, failure_rec, failure_info
            in self.recent_failures
        ]
        self.recent_failures.clear()
        held = [f[3] for f in recent]
        self.breaker_hold = collections.deque(held)

        async def _activate():
            for fail_rec in list(self.breaker_hold):
                fail_key = self._hold_key(fail_rec, fail_rec)
                ti = self._hooks.find_item(self.task, fail_key)
                if ti is not None and ti.get("status") == "failed":
                    transition_item(ti, "pending", cause="resume")
                    ti.pop("error", None)
                try:
                    await self.mon.restart(fail_key, keep_done=True)
                except Exception:
                    self._hooks.retry_log(
                        f"kind=breaker_restart_skip key={fail_key[1]}")
            self._hooks.save_task(self.task, force=True)
            self.health = {
                "code": code,
                "message": f"连接不稳定，已暂停新任务，约 {delay:g} 秒后自动重试",
                "retryable": True,
                "retry_in": max(0, round(self.breaker_until - time.monotonic())),
                "attempt": self.breaker_round,
                "max_attempts": self._policy().max_rounds,
                "action": "auto_retry",
                "scope": "task",
            }
            await self.mon.set_phase(
                "downloading", self.health["message"])
            if self.wake is not None:
                self.wake.set()

        asyncio.ensure_future(_activate())
        return True

    def note_item_success(self):
        """任一条目成功：最近失败与轮次清零。

        熔断 hold 未恢复时保留 health/breaker_until，避免调度器
        丢掉正在等待的自动重试；hold 已清空才一并清 health。
        """
        self.recent_failures.clear()
        if not self.breaker_hold and self.breaker_until <= time.monotonic():
            self.breaker_round = 0
            self.health = None

    @staticmethod
    def _hold_key(key, rec, *, default_source="频道"):
        """hold 始终保存 _rec_key(rec) 形状，兼容元组/rec 两种入参。"""
        def _mid(value):
            if isinstance(value, dict):
                value = value.get("msg", value.get("mid"))
            return getattr(value, "id", value)

        if isinstance(key, dict):
            return (key.get("src", default_source), _mid(key))
        if len(key) == 2 and not isinstance(rec, dict):
            return key
        if isinstance(rec, dict):
            return (rec.get("src", default_source), _mid(rec))
        return key

    async def await_breaker(self):
        """调度器安排新任务前的熔断等待；abort 立即退出。

        返回 True 表示已恢复可继续调度，False 表示会话已中止。
        """
        while self.breaker_until > time.monotonic():
            if self.abort.is_set():
                return False
            remaining = max(0.0, self.breaker_until - time.monotonic())
            acq = asyncio.ensure_future(self._hooks.breaker_sleep(min(remaining, 1.0)))
            abt = asyncio.ensure_future(self.abort.wait())
            try:
                await asyncio.wait({acq, abt},
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                if not acq.done():
                    acq.cancel()
                abt.cancel()
        if self.abort.is_set():
            return False
        self.breaker_until = 0.0
        held = list(self.breaker_hold)
        self.breaker_hold.clear()
        if not held:
            held = [f[3] if isinstance(f[3], dict) else f[2]
                    for f in self.recent_failures]
        self.resume_q.extendleft(reversed(held))
        self.recent_failures.clear()
        self.health = None
        self._hooks.save_task(self.task, force=True)
        await self.mon.set_phase("downloading", "连接恢复，继续下载")
        if self.wake is not None:
            self.wake.set()
        return True
