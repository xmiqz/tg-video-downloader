"""Ordered coalescing JSON writer with instance-owned lifecycle and state."""
import copy as _copy
import threading
import time


class PersistenceWriter:
    """One writer queue per storage instance; disk write and timing injected."""

    def __init__(self, *, write_one, debounce_secs, max_wait_secs):
        self.write_one = write_one
        self.debounce_secs = debounce_secs
        self.max_wait_secs = max_wait_secs
        self.lock = threading.Lock()        # 保护下方全部 _PERSIST_* 状态
        self.io_lock = threading.RLock()    # 串行化任务文件写入、恢复与删除
        self.pending = {}                  # task_id -> (snapshot, seq, force)
        self.window = {}                   # task_id -> 合并窗口截止（monotonic）
        self.written = {}                  # task_id -> 已写 seq（同步等待用）
        self.written_ok = {}               # task_id -> 该次写是否成功
        self.seq = 0                       # 单调递增请求序号（newest-only）
        self.replace_count = 0             # 机读：实际 os.replace 成功次数（测试）
        self.thread = None                 # daemon writer 线程
        self.stop = threading.Event()
        self.cond = threading.Condition(self.lock)
        self.exiting = False               # 解释器退出中：抑制 [persist] 打印

    def log(self, msg):
        if self.exiting:
            return
        print(f"[persist] {msg}", flush=True)


    def snapshot(self, task):
        """锁外 deepcopy 一致快照：worker 序列化期间调用方改 dict 无影响。"""
        return _copy.deepcopy(task)


    def ensure_writer(self):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.stop.clear()
                self.thread = threading.Thread(
                    target=self.writer_main, name="t21-persist-writer",
                    daemon=True)
                self.thread.start()


    def coalesce(self, task):
        """非 force 默认合卷。冷启动（窗口已关）本次同步 durable 落盘；
        窗口内只合并最新值不阻塞。返回 None。"""
        tid = task["id"]
        snap = self.snapshot(task)
        self.ensure_writer()
        with self.lock:
            self.seq += 1
            seq = self.seq
            now = time.monotonic()
            if now < self.window.get(tid, 0):
                # 窗口内：只更新最新值，不阻塞调用方
                self.pending[tid] = (snap, seq, False)
                self.cond.notify_all()
                return None
            # 冷启动：开本轮窗口，本次同步写（durable）
            self.window[tid] = now + self.debounce_secs()
            self.pending[tid] = (snap, seq, True)
            self.cond.notify_all()
        self.wait_seq(tid, seq)
        return None


    def force(self, task):
        """force 同步落盘：走同一通道并等待该 seq 真正写出。"""
        tid = task["id"]
        snap = self.snapshot(task)
        self.ensure_writer()
        with self.lock:
            self.seq += 1
            seq = self.seq
            self.pending[tid] = (snap, seq, True)
            self.window[tid] = time.monotonic()   # 重开窗口：下一次视为冷
            self.cond.notify_all()
        return self.wait_seq(tid, seq)


    def wait_seq(self, tid, seq):
        """有界等待该 seq 的写入。成功返回 True、失败/超时返回 False。"""
        with self.lock:
            deadline = time.monotonic() + self.max_wait_secs() * 2 + 2.0
            while True:
                if self.written.get(tid, -1) >= seq:
                    return bool(self.written_ok.get(tid, False))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.cond.wait(remaining)


    def writer_main(self):
        while True:
            with self.cond:
                while True:
                    now = time.monotonic()
                    ready = [tid for tid, (_snap, _sq, force)
                             in self.pending.items()
                             if force or now >= self.window.get(tid, 0)]
                    if ready or self.stop.is_set():
                        break
                    self.cond.wait(0.05)
                if self.stop.is_set() and not self.pending:
                    break
                if not ready:
                    continue
                batch = [(tid, self.pending.pop(tid)) for tid in ready]
            # 锁外逐个写；失败保留最新快照（以非 force 重新入队、重开窗口）
            for tid, (snap, seq, force) in batch:
                ok = self.write_one(snap, force)
                with self.lock:
                    self.written[tid] = seq
                    self.written_ok[tid] = ok
                    if not ok:
                        cur = self.pending.get(tid)
                        if cur is None or cur[1] <= seq:
                            self.pending[tid] = (snap, seq, False)
                            self.window[tid] = (time.monotonic()
                                                     + self.debounce_secs())
                    self.cond.notify_all()


    def reset(self):
        """测试复位钩子：停 writer、清待写、join、复位状态（生产代码不调用）。"""
        self.stop.set()
        with self.lock:
            self.cond.notify_all()
        t = self.thread
        if t is not None:
            t.join(timeout=self.max_wait_secs() + 1.0)
        with self.lock:
            self.pending.clear()
            self.window.clear()
            self.written.clear()
            self.written_ok.clear()
            self.seq = 0
            self.replace_count = 0
        self.stop.clear()


    def flush_on_exit(self):
        """解释器退出有界 flush：先停 daemon writer（防 finalize 期其继续
        打印/写盘），再兜底把剩余待写同步写掉（退出期静默，出错即丢）。"""
        try:
            self.exiting = True
            self.stop.set()
            with self.lock:
                self.cond.notify_all()
            if self.thread is not None:
                self.thread.join(timeout=self.max_wait_secs() + 1.0)
            if self.pending:
                with self.lock:
                    batch = list(self.pending.items())
                    self.pending.clear()
                for tid, (snap, seq, force) in batch:
                    try:
                        self.write_one(snap, force)
                    except Exception:
                        pass
        except Exception:
            pass
