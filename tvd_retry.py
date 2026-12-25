"""Download retry/error policy; independent of runtime engine state."""
import asyncio
import random
import re
from collections.abc import Callable
from typing import TypeGuard

from telethon.errors import FileReferenceExpiredError, FloodPremiumWaitError, FloodWaitError
from tvd_download_errors import DeterministicDownloadError


class ShardResetExhausted(Exception):
    """T24 分片累计停滞重置超限：单次 parallel_download 中最多重建 3 次
    迭代器（首取 + 3 次重建，共 4 代）；新字节不会补充该预算。超限后
    由 download_one 的有界 T22 条目级重试决定是否再试。"""

    def __init__(self, mid, part):
        self.mid = mid
        self.part = part
        super().__init__(f"分片 {part} 累计停滞重置超限（3/3）")


def _technical_text(exc) -> str:
    """技术信息只保留类型名与异常文本，截到 240 字符。"""
    text = str(exc) if exc is not None else ""
    return f"{type(exc).__name__}: {text}"[:240]


def shard_stall_delay(reset, *, jitter=None, backoff) -> float:
    """分片停滞重置基准退避：reset 从 1 起，1/3/6 秒，越界取 6 秒。"""
    try:
        n = int(reset)
    except (TypeError, ValueError):
        n = 1
    base = backoff[n - 1] if 1 <= n <= len(backoff) \
        else backoff[-1]
    if jitter is None:
        jitter = random.uniform(-0.15, 0.15)
    return max(0.0, base * (1.0 + float(jitter)))


def describe_exception(exc, *, scope="item", attempt=0, max_attempts=0,
                       retry_after=None, unstable_names, deterministic_names) -> dict:
    """统一错误描述（core 公共面；gui 可经 core 调用）。

    返回键固定为 code/message/retryable/retry_after/scope/action/technical；
    technical 绝不进默认 message。旧客户端把真实 RPC 错误吞成
    ``Request was unsuccessful N time(s)`` ValueError 的识别保留。
    """
    text = str(exc) if exc is not None else ""
    name = type(exc).__name__
    if scope in ("item", "download"):
        keep_progress = "；已下载进度保留"
    elif scope in ("scan", "search", "fetch"):
        keep_progress = "；已保留已有结果"
    else:
        keep_progress = "；请稍后重试"
    unstable_match = re.search(
        r"Request was unsuccessful (\d+) time\(s\)", text)
    if ((unstable_match and
         (isinstance(exc, ValueError) or name == "ValueError"))
            or name in unstable_names):
        times = int(unstable_match.group(1)) if unstable_match else 6
        effective = int(max_attempts) if max_attempts else times
        code, message = (
            "telegram_unstable",
            f"Telegram 服务端暂时不稳定，已自动重试 {effective} 次"
            + keep_progress,
        )
    elif isinstance(exc, ShardResetExhausted) or name == "ShardResetExhausted":
        code, message = (
            "network_stalled", "网络停滞，已自动重置 3 次；已下载进度保留")
    elif (name in {"FloodWaitError", "FloodPremiumWaitError"}
          or isinstance(exc, (FloodWaitError, FloodPremiumWaitError))):
        code, message = (
            "flood_wait", "Telegram 请求过于频繁，请稍候" + keep_progress)
    elif (isinstance(exc, DeterministicDownloadError)
          or name in deterministic_names):
        code, message = "message_unavailable", "消息已删除或无权访问"
    elif (isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError))
          or name in ("ConnectionError", "TimeoutError")):
        code, message = (
            "network_timeout", "网络连接超时或已断开，请检查网络"
            + keep_progress)
    elif isinstance(exc, EOFError):
        code, message = "input_required", "没有收到输入，操作已取消"
    else:
        if scope in ("item", "download"):
            code, message = (
                "download_failed", "下载暂时中断，已保留已下载进度")
        elif scope in ("scan", "search", "fetch"):
            code, message = (
                "scan_failed", "扫描暂时中断，请稍后重试；已保留已有结果")
        else:
            code, message = "operation_failed", "操作暂时中断，请稍后重试"
    info = {
        "code": code,
        "message": message,
        "retryable": code not in ("message_unavailable", "input_required"),
        "retry_after": retry_after,
        "scope": scope,
        "action": ("none" if code in ("message_unavailable", "input_required")
                   else "wait" if code in ("flood_wait", "network_timeout")
                   else "retry"),
        "technical": _technical_text(exc),
    }
    if code == "flood_wait":
        seconds = retry_after
        if seconds is None:
            seconds = getattr(exc, "seconds", None)
        info["retry_after"] = seconds
    return info


def classify_download_error(exc, *, control_types, control_names, deterministic_names) -> str:
    """T22 五档分类：control | flood | reference | deterministic | transient。
    - control（PauseFile/RemoveFile/SkipFile/AccountDenied/CancelledError，
      名字+isinstance 双保险）；AccountDenied/CancelledError 为
      BaseException 本就穿出 except Exception——分类器只归档不截留。
    - flood（FloodWaitError）/ reference（FileReferenceExpiredError）：
      名字判定优先，兜底真类 isinstance。
    - deterministic：DeterministicDownloadError，或名字命中
      DETERMINISTIC_ERROR_NAMES（三件均已在 telethon 1.45.0 验证存在，
      见常量区注释；T22/1.45+ 若更名按报告铁则剔除并记录）。
    - 其余（TimeoutError/ConnectionError/OSError/asyncio.TimeoutError/
      5xx/未知）一律 transient（保守，维持现行重试行为）。"""
    name = type(exc).__name__
    if (name in control_names
            or isinstance(exc, control_types)
            or isinstance(exc, asyncio.CancelledError)):
        return "control"
    if (name in {"FloodWaitError", "FloodPremiumWaitError"}
          or isinstance(exc, (FloodWaitError, FloodPremiumWaitError))):
        return "flood"
    if (name == "FileReferenceExpiredError"
            or isinstance(exc, FileReferenceExpiredError)):
        return "reference"
    if isinstance(exc, DeterministicDownloadError):
        return "deterministic"
    if name in deterministic_names:
        return "deterministic"
    return "transient"


def valid_retries(v: object, *, minimum: int, maximum: int) -> TypeGuard[int]:
    """retries 合法值：0..8 整数（bool 排除；float/str/越界均非法）。"""
    return (isinstance(v, int) and not isinstance(v, bool)
            and minimum <= v <= maximum)


def _exec_cap(tries) -> int:
    """retries 配置值 → 总尝试次数上限（§2/TR-22.5 联合锁定）：
    0→1（不重试即仅 1 次尝试）；1→2（允许一次退避重试）；
    >=2→retries 自身（2→2，默认 3→3，8→8）。由任务书 TR-22.5
    （0→1 次尝试、1→2 次尝试）与 TR-22.2（默认 3 次执行、5 次执行）、
    TR-22.5（cfg=2→2 次尝试）四点共同钉死，唯一自洽公式。"""
    if tries <= 0:
        return 1
    return max(2, tries)


def resolve_retries(
    task: object, cfg: object = None, *, valid: Callable[[object], TypeGuard[int]], default: int
) -> int:
    """T22 有效重试次数（总尝试次数上限；0=仅 1 次尝试由 download_one
    兑现）：params.retries 合法→其值；否则 cfg['retries']（tg_config
    可选键，仅读取无写入口）合法→其值；否则模块常量 RETRIES(=3)。
    非法值一律回落不抛（核心侧读到无效值忽略回默认——§2）。"""
    params = task.get("params") if isinstance(task, dict) else None
    if isinstance(params, dict):
        v = params.get("retries")
        if valid(v):
            return v
    if isinstance(cfg, dict):
        v2 = cfg.get("retries")
        if valid(v2):
            return v2
    return default
