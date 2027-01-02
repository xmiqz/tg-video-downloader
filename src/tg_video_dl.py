# -*- coding: utf-8 -*-
"""
Telegram 频道视频下载器（交互选择版）

功能：
- 扫描公开频道最近 N 个视频（可设最小大小过滤小视频）
- 下载前列出清单，输入编号排除不需要的（如 1,3,5-8）
- 任务级断点续传：任务清单实时落盘，中途关机/退出后重启可继续，
  已完成视频和已下分片不重新下载；失败视频可单独重试
- 下载中随时按 S 跳过当前视频
- 大文件(>4MB) 8MB 分片 x4 连接并行下载，分片级断点续传
- 下完自动把 moov 无损移到文件开头（快速起播），任何播放器都能直接放
- 下载停滞 90 秒自动掐断，最多重试 3 次
- 内置官方公开登录凭证，开箱即用；登录状态保存在本地数据目录

程序平级目录「TG视频下载器数据」保存全部数据：配置、登录会话、
任务清单、下载的视频，整个文件夹随程序一起拷贝即可换电脑使用。

命令行（可选）：src/tg_video_dl.py @频道名 数量 [最小MB] [关键词] [并发数]
     例：  src/tg_video_dl.py @somechan 20 50 "4K,预告片" 2
"""
import asyncio
import bisect
import collections
import ctypes
import difflib
import glob
import hashlib
import json
import os
import pathlib
import random
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import unicodedata
import uuid

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Local control must not initialize clients, search profiles or enter the
# interactive login loop. Keep the original positional channel syntax intact.
if __name__ == "__main__" and sys.argv[1:2] == ["--agent"]:
    from tvd_agent import main as agent_main
    raise SystemExit(agent_main(sys.argv[2:]))

from telethon import TelegramClient
from telethon.tl.types import DocumentAttributeVideo, DocumentAttributeFilename
from telethon.errors import FloodWaitError, FileReferenceExpiredError
import taskport
from tvd_tui_locale import language as _language, text as _tr
from tvd_download_errors import DeterministicDownloadError
import tvd_retry as retry_policy
import tvd_transfer as transfer_engine
import tvd_download as download_orchestration
import tvd_session as session_runtime
import tvd_scheduler as download_scheduler
from tvd_execution import BoundedPool, Busy
import tvd_accounts as accounts_runtime
import tvd_search as search_service
import tvd_messages as message_service
import tvd_storage as task_storage
import tvd_reconcile as reconcile_service
import tvd_files as file_service
import tvd_config as config_service
import tvd_models as model_types
import tvd_task_application as task_application
from tvd_task_summary import SummaryCache
import tvd_application as application_service
import tvd_persistence as persistence_service
import tvd_download_ui as download_ui
from tvd_accounts import AccountUnavailable, AccountBusy, AccountDenied
from tvd_retry import ShardResetExhausted, _technical_text, _exec_cap
from tvd_integrity import (
    DOWNLOAD_META_DIR, DOWNLOAD_META_VERSION, _validate_download_target,
    download_identity, _download_meta_paths, _sha256_file, _read_download_metadata,
    _publish_no_replace, _new_simple_download_temp, existing_download_matches,
    write_download_metadata,
)
from tvd_media import (
    _scan_boxes_file, _copy_range, _patch_chunk_offsets, faststart_mp4,
)
from tvd_search_filters import (
    SEARCH_MODES, parse_keywords, kw_match, fuzzy_term_hit, advanced_match,
    _parse_date, _date_in_range,
)
from tvd_resume import (
    RESUME_MANIFEST_VERSION,
    _resume_identity as _resume_identity_impl,
    _resume_manifest_payload, _resume_manifest_matches, _resume_marker_payload,
    _read_resume_json, _write_resume_json, _remove_resume_file,
    prepare_resume_state,
)

# 程序所在目录：打包后是 exe 目录，开发态是仓库根目录
APP_DIR = config_service.application_directory()

# Existing portable directory wins on every start, regardless of current locale.
# A new directory is localized exactly once, until it becomes an existing root.
DATA_DIR, PORTABLE_DATA_AMBIGUOUS = config_service.portable_data_directory(APP_DIR)
DATA_DIR_NAME = DATA_DIR.name
CONFIG_PATH = DATA_DIR / "tg_config.json"
SESSION_PATH = str(DATA_DIR / "tg_session")
DEFAULT_DOWNLOAD_ROOT = DATA_DIR / "downloads"
TASK_ROOT = DATA_DIR / "tasks"          # 任务清单（断点续传）
_TASK_RELOCATION_DONE = False


def configure_data_dir(path):
    """覆盖进程级数据目录。

    必须在 EngineLoop / Telethon client 启动前调用。桌面端不调用时保持
    「程序平级 TG视频下载器数据」的便携语义；无头服务与容器传入卷路径。
    """
    global DATA_DIR, CONFIG_PATH, SESSION_PATH
    global DEFAULT_DOWNLOAD_ROOT, TASK_ROOT, _TASK_RELOCATION_DONE

    DATA_DIR = pathlib.Path(path).expanduser().resolve()
    CONFIG_PATH = DATA_DIR / "tg_config.json"
    SESSION_PATH = str(DATA_DIR / "tg_session")
    DEFAULT_DOWNLOAD_ROOT = DATA_DIR / "downloads"
    TASK_ROOT = DATA_DIR / "tasks"
    _TASK_RELOCATION_DONE = False
    return DATA_DIR


PART = 8 * 1024 * 1024     # 分片大小
CONCURRENT = 4             # 并行连接数
RETRIES = 3                # 单视频重试次数
STALL_SECS = 90            # 停滞判定秒数
# ---- T24 断网感知与停滞分片重置（FR-11 / AC-9）----
SHARD_RESET_MAX = 3        # 单分片/单次 parallel_download 的累计停滞重置上限；首取 +3 次重置 = 至多 4 代迭代器
SHARD_STALL_BACKOFF = (1.0, 3.0, 6.0)   # 每次停滞重置前的退避基准（±15% jitter）
NET_POLL_SECS = 2.0        # 断网轮询间隔（生产 2s；测试 monkeypatch 即退）
SIMPLE_TIMEOUT_SECS = 1800 # simple_download 总超时（断网期间暂停计时）
TASK_SCHEMA_VERSION = 1   # 缺少 schema_version 的旧任务按 v1 读取
SPEED_WIN_SEC = 10.0       # 总速度滑动窗口：统计最近 10 秒下载量，每秒更新
# T50 目录搬运跨卷分块大小。依据：单搬运线程内存上限 ≤4 MiB；4 MiB 在
# 10 MB/s 慢速 U 盘上单块约 0.4s，满足作业帧 ≤500ms 节拍预算；NVMe/SSD
# 上单块数毫秒~数十毫秒，由 JobRegistry 0.30s 节流聚合；相对下载分片
# PART=8 MiB 取半，节拍更细。
MOVE_CHUNK = 4 * 1024 * 1024

# T51 多账号（小号）池：账号 id 白名单与标记（v2.1 仅两个，硬校验）。
from tvd_accounts import ACCT_MAIN, ACCT_ALT, ACCT_IDS, ACCT_MARK

# 小号 session 同组附属文件后缀钉死 4 个（Telethon SQLite 可能产物，
# 存在才删）；清理按完整 basename 逐后缀精确删除，严禁 tg_session*
# 之类可能误伤主号的通配。
ALT_SESSION_SUFFIXES = (".session", ".session-journal", ".session-wal",
                        ".session-shm")

# 慢速判定阈值（acct_policy 键缺省时的默认；高级用户可在 tg_config.json
# 手改 acct_policy 覆盖，应用永远只读、永不主动写入）。依据：
#   ACCT_SLOW_BPS=200KB/s：TG 服务端账号级限速典型体感档为几十~一百多
#     KB/s；200KB/s 下 1GB 视频约 87 分钟，属明显被限速、值得分流；正常
#     媒体下载常见 ≥1MB/s 不会误伤；与 STALL_SECS=90（停滞 90s 零字节）
#     互补——后者抓死链，本阈值抓持续低速。
#   ACCT_SLOW_WIN_SEC=20：2 倍于总速度窗 SPEED_WIN_SEC，跨新条目启动
#     爬坡，避免误判。
#   ACCT_COOLDOWN_SECS=60 初判冷却；重复判慢翻倍、封顶 ACCT_COOLDOWN_MAX。
ACCT_SLOW_BPS = 200 * 1024        # 204800 B/s ≈ 200 KB/s
ACCT_SLOW_WIN_SEC = 20.0
ACCT_COOLDOWN_SECS = 60.0
ACCT_COOLDOWN_MAX = 300.0

# acct_hint 事件去抖：同 task+reason 最小间隔（channel_private 不受限）。
ACCT_HINT_MIN_INTERVAL = 30.0

# ---- T59 账号健康巡检阈值（FR-41 收口 / tasks.md Task 59）----
# warm_alt 由一次性 20s fire-and-forget 预热升级为有界后台巡检
# （health loop）。以下阈值全部可被 cfg.acct_policy 可选键覆盖
# （load_acct_policy——与 T51 慢速阈值同源，无第二配置源）：
#   warm_poll_sec=60：巡检轮询间隔（10..600）；
#   warm_hard_fail_max=3：连续确定性硬错上限→标 unhealthy（1..10）；
#   warm_unhealthy_backoff_sec=600：unhealthy 退避秒（30..3600）；
#   warm_transient_backoff_sec=30：瞬时错指数退避基值（1..300）。
WARM_POLL_SEC = 60.0
WARM_HARD_FAIL_MAX = 3
WARM_UNHEALTHY_BACKOFF = 600.0
# 瞬时退避序列钉死 30/60/120/300/300…（任务书 TR-59.1①）：前 3 次
# 指数 2 倍，第 4 次起一律封顶本值。
WARM_TRANSIENT_BACKOFF = 30.0
WARM_TRANSIENT_BACKOFF_MAX = 300.0

# ---- T25 慢任务让路（FR-12 / tasks.md Task 25，默认关）----
# 判定阈值四件（独立于 ACCT_* 账号级常量——那是"账号慢→改派分流"，
# 本组是"条目慢→暂停让路"；缺省值与 ACCT_* 同源取值但不共享变量）：
#   SLOW_YIELD_BPS=200KB/s：条目档典型限速体感（同 ACCT_SLOW_BPS 档位）；
#   SLOW_YIELD_WIN_SEC=20：持续低速满 20s 才触发（跨短抖动，同
#     ACCT_SLOW_WIN_SEC 两倍于速度采样窗以避开启动爬坡）；
#   SLOW_YIELD_COOLDOWN_SEC=60：让路后最短暂停时长（到期才谈恢复）；
#   SLOW_YIELD_MAX=3：单条目单会话让路上限（防抖/防饿死）。模块常量、
#     不提供任务级键——task["params"] 四可选键被红线钉死（§2.1），
#     上限唯一来源即本常量（测试经 monkeypatch 独立验证生效）。
SLOW_YIELD_BPS = 200 * 1024        # 204800 B/s ≈ 200 KB/s
SLOW_YIELD_WIN_SEC = 20.0
SLOW_YIELD_COOLDOWN_SEC = 60.0
SLOW_YIELD_MAX = 3

# 无权限频道错误类名钉死集合（用 type(e).__name__ 与真 telethon 类比较）。
PRIVATE_ERROR_NAMES = {"ChannelPrivateError"}

# ---- T21 持久化防抖与 .bak 轮转（FR-8 / AC-8）----
PERSIST_DEBOUNCE_SECS = 1.0      # 合并窗口（FR-8 要求 1–2s，取 1.0）
PERSIST_MAX_WAIT_SECS = 2.0      # 自首次脏起的保底落盘上限
PERSIST_BAK_COUNT = 3            # .bak 轮转保留份数
# 终态状态词集合（判定 force 落盘；沿用既有状态词，不新造）
PERSIST_FORCE_STATUSES = ("done", "exists", "failed", "skipped", "cancelled")

# ---- T22 错误分类重试与 file_reference 刷新（FR-9 / AC-6）----
# 瞬时退避序列钉死 3s/6s/12s，超过 3 次间隔后一律封顶 12s（§2 契约）。
RETRY_BACKOFF = (3.0, 6.0, 12.0)
RETRY_BACKOFF_CAP = 12.0       # 越界取此封顶值
FILE_REFRESH_MAX = 3           # file_reference 单条刷新上限（第 4 次过期=确定性失败）
RETRIES_MIN = 0                # 任务级/全局 retries 合法区间（0..8；
                               # 0=不重试即仅 1 次尝试，由 download_one 兑现）
RETRIES_MAX = 8
RETRY_FLOOD_SPARE = 32         # flood 不计次的有界安全阀（§2“任何路径
                               # 不得无限重试”）；一次性会话远达不到，
                               # 仅防极端 flood 背靠背导致循环无界续转。
# 确定性错误名集合（按 type(e).__name__ 判定，不硬 import；与
# PRIVATE_ERROR_NAMES 同风格）。三件均已在当前 telethon 1.45.0
# 验证存在（t22_result.md 形状备忘逐项证明）：
#   ChannelPrivateError——频道私有/无权限（该账号永不可访问此频道）
#   MediaEmptyError——引用消息无文档/无媒体
#   MessageIdInvalidError——消息 ID 无效/已删除
# 候选剔除记录（不存在或非永久无效，终版不入集）：DiscussionGroup
# UnavailableError / EntitySizeKnownError（当前 telethon 无此类）；
# ChatWriteForbiddenError / SlowModeWaitError（存在但下载场景非永久
# 无效/属等待语义）；MsgIdInvalidError（存在但为旧别名，避免双名歧义）。
DETERMINISTIC_ERROR_NAMES = frozenset({
    "ChannelPrivateError", "MediaEmptyError", "MessageIdInvalidError",
})
TELEGRAM_UNSTABLE_ERROR_NAMES = frozenset({
    "ServerError", "RpcCallFailError", "RpcMcgetFailError",
    "InterdcCallErrorError", "InterdcCallRichErrorError", "TimedOutError",
})
# v2.7 任务级熔断：120s 内 3 次同类可重试失败触发暂停；最多 3 轮自动重试。
RETRY_BREAKER_THRESHOLD = 3
RETRY_BREAKER_DELAYS = (20.0, 45.0, 90.0)
RETRY_BREAKER_MAX_ROUNDS = 3
RETRY_BREAKER_WINDOW_SEC = 120.0
# 控制类名集合（分类器归档 control；download_one 侧维持现状
# 穿透（AccountDenied/CancelledError 走 BaseException）或经专属
# except 原样返回 paused/removed/skipped——分类器不得截留）。
CONTROL_ERROR_NAMES = frozenset({
    "PauseFile", "RemoveFile", "SkipFile",
    "AccountDenied", "CancelledError",
})


# 分片停滞退避测试缝（生产恒为 asyncio.sleep）。
_SHARD_SLEEP = asyncio.sleep
_SHARD_WAIT_FOR = asyncio.wait_for
# 任务级熔断等待测试缝（生产恒为 asyncio.sleep；测试用即退/假时钟）。
_BREAKER_SLEEP = asyncio.sleep


def shard_stall_delay(reset, *, jitter=None) -> float:
    return retry_policy.shard_stall_delay(
        reset, jitter=jitter, backoff=SHARD_STALL_BACKOFF)


def describe_exception(exc, *, scope="item", attempt=0, max_attempts=0,
                       retry_after=None) -> dict:
    return retry_policy.describe_exception(
        exc, scope=scope, attempt=attempt, max_attempts=max_attempts,
        retry_after=retry_after, unstable_names=TELEGRAM_UNSTABLE_ERROR_NAMES,
        deterministic_names=DETERMINISTIC_ERROR_NAMES)


# ---------------- 配置与登录 ----------------

def load_config():
    return config_service.load_config(config_path=CONFIG_PATH)


def save_config(cfg):
    return config_service.save_config(cfg, data_dir=DATA_DIR, config_path=CONFIG_PATH)


def get_download_root(cfg):
    return config_service.get_download_root(cfg, default_root=DEFAULT_DOWNLOAD_ROOT)


def relocate_imported_tasks():
    if os.environ.get("TGDL_SCREENSHOT_MODE") == "1":
        return []
    global _TASK_RELOCATION_DONE
    if _TASK_RELOCATION_DONE:
        return []
    _TASK_RELOCATION_DONE = True
    return config_service.relocate_imported_tasks(
        task_root=TASK_ROOT, load_config=load_config,
        get_download_root=get_download_root, save_task=save_task,
        schema_version=TASK_SCHEMA_VERSION)


def setup_console_utf8():
    """Windows 控制台切到 UTF-8 代码页，避免中文乱码（真实窗口下生效）"""
    if os.name != "nt":
        return
    try:
        k = ctypes.windll.kernel32
        k.SetConsoleOutputCP(65001)
        k.SetConsoleCP(65001)
    except Exception:
        pass


def enable_vt():
    """开启 Windows 控制台 ANSI 转义（光标定位/清屏），成功返回 True"""
    if os.name != "nt":
        return True
    try:
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        if not k.SetConsoleMode(h, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING):
            return False
        return True
    except Exception:
        return False


def ensure_dirs_and_migrate():
    return config_service.ensure_dirs_and_migrate(
        app_dir=APP_DIR, data_dir=DATA_DIR, data_dir_name=DATA_DIR_NAME,
        config_path=CONFIG_PATH, default_root=DEFAULT_DOWNLOAD_ROOT,
        task_root=TASK_ROOT, reconcile_session_promotion=reconcile_session_promotion,
        reconcile_phones=reconcile_phones, load_config=load_config,
        relocate_imported_tasks=relocate_imported_tasks)


# 内置凭证：Telegram 官方桌面客户端公开使用的 api_id/api_hash，
# 普通用户无需自己去 my.telegram.org 申请，开箱即用。
BUILTIN_API_ID = 2040
BUILTIN_API_HASH = "b18441a1ff607e10a989891a5462e627"


def setup_credentials():
    cfg = load_config()
    if not cfg.get("api_id") or not cfg.get("api_hash"):
        # 默认使用内置凭证（用户也可以在设置中换成自己申请的）
        cfg["api_id"] = BUILTIN_API_ID
        cfg["api_hash"] = BUILTIN_API_HASH
        cfg["builtin_api"] = True
        print(_tr("（使用内置登录凭证，无需自行申请 API）"))
    # A valid existing Telegram session does not require a stored phone number.
    # The account service asks for login details only after authorization fails.
    save_config(cfg)
    return cfg


def ensure_builtin_credentials():
    """GUI 专用（T56 Bug1）：非交互补凭证——只保证 api_id/api_hash
    存在（缺则补内置值并落盘），绝不 input、绝不碰 phone。
    覆盖 send_code/account_add_start 等未先 connect 的构造路径
    （GUI 无控制台，setup_credentials 的 phone input 有冻结风险）。"""
    cfg = load_config()
    if not cfg.get("api_id") or not cfg.get("api_hash"):
        cfg["api_id"] = BUILTIN_API_ID
        cfg["api_hash"] = BUILTIN_API_HASH
        cfg["builtin_api"] = True
        save_config(cfg)
    return cfg


# ---------------- T51 账号池配置辅助（accounts/acct_policy 读写边界） ----------------

def session_path_for(account_id):
    """账号 session 路径：main 沿用 SESSION_PATH（零迁移零触碰）；
    alt1 为 DATA_DIR/tg_session_alt1；其它 id 一律 ValueError。"""
    if account_id == ACCT_MAIN:
        return SESSION_PATH
    if account_id == ACCT_ALT:
        return str(DATA_DIR / "tg_session_alt1")
    raise ValueError(f"未知账号 id：{account_id!r}")


def alt_session_files():
    """小号 session 同组附属文件完整路径列表（4 后缀逐个精确枚举）。"""
    base = session_path_for(ACCT_ALT)
    return tuple(base + suf for suf in ALT_SESSION_SUFFIXES)


def load_acct_policy():
    """读 cfg.acct_policy（只读、永不写）：缺省/非法值回退默认并 print
    技术日志；数值夹紧到合法区间，任何情况不抛异常。"""
    try:
        raw = load_config().get("acct_policy")
    except Exception:
        raw = None
    if not isinstance(raw, dict):
        raw = {}

    def _num(key, dflt, lo, hi):
        try:
            v = float(raw.get(key, dflt))
        except (TypeError, ValueError):
            print(f"[acct] acct_policy.{key} 非法，回退默认 {dflt}")
            return dflt
        if v < lo or v > hi:
            print(f"[acct] acct_policy.{key}={v} 越界 [{lo},{hi}]，夹紧")
            v = max(lo, min(v, hi))
        return v

    return {
        "slow_bps": int(_num("slow_bps", ACCT_SLOW_BPS,
                             1024, 100 * 1024 * 1024)),
        "slow_win_sec": _num("slow_win_sec", ACCT_SLOW_WIN_SEC, 5, 300),
        "cooldown_sec": _num("cooldown_sec", ACCT_COOLDOWN_SECS, 10, 1800),
        # T59 巡检阈值（§2.4：可选键；缺省=内置默认，非法值回落默认，
        # 与 T51 阈值同源——本函数是唯一配置覆盖入口）
        "warm_poll_sec": _num("warm_poll_sec", WARM_POLL_SEC, 10, 600),
        "warm_hard_fail_max": int(_num("warm_hard_fail_max",
                                       WARM_HARD_FAIL_MAX, 1, 10)),
        "warm_unhealthy_backoff_sec": _num(
            "warm_unhealthy_backoff_sec", WARM_UNHEALTHY_BACKOFF, 30, 3600),
        "warm_transient_backoff_sec": _num(
            "warm_transient_backoff_sec", WARM_TRANSIENT_BACKOFF, 1, 300),
    }


def alt_configured():
    """cfg 已配置 alt1（accounts 含 alt1）？只读，任何路径不补写该键。"""
    try:
        accts = load_config().get("accounts")
    except Exception:
        return False
    if not isinstance(accts, list):
        return False
    return any(isinstance(a, dict) and a.get("id") == ACCT_ALT
               for a in accts)


def save_accounts_add_alt(label=""):
    """accounts 键的首次且唯一常规落盘时机：alt1 登录流程最终成功
    （sign_in 完成且已授权）的那一刻。与 cfg 合并一次 save_config；
    旧文件无该键视单账号，绝不因启动/主号登录/下载补写。"""
    cfg = load_config()
    accts = cfg.get("accounts")
    if not isinstance(accts, list):
        accts = [{"id": ACCT_MAIN}]
    if not any(isinstance(a, dict) and a.get("id") == ACCT_MAIN
               for a in accts):
        accts.insert(0, {"id": ACCT_MAIN})
    if any(isinstance(a, dict) and a.get("id") == ACCT_ALT for a in accts):
        return                       # 已在表（幂等）：不重写
    accts.append({"id": ACCT_ALT, "label": label or ""})
    cfg["accounts"] = accts
    save_config(cfg)


def save_accounts_remove_alt():
    """移除小号成功后：删除 accounts 键（恢复无该键状态），
    pop 后一次 save_config；无键时零写盘。"""
    cfg = load_config()
    if "accounts" not in cfg:
        return
    cfg.pop("accounts", None)
    save_config(cfg)


# ---------------- T56 Bug5：小号提升为主号（纯 FS，可离线单测） ----------------

def promote_alt_session_files():
    """把 alt1 的 4 个 session 文件提升（改名）为 main 同名文件。
    前提：主号已完成登出/断开（目标 main 文件是死文件，存在先删）。
    - 逐后缀 os.replace（同目录同卷原子改名）；缺失跳过；
    - .session 本体放最后改名（中途崩溃时启动对账把"alt .session 在
      且 main .session 缺"识别为未完成态续办，授权文件不双存）；
    - 单个 OSError 吞掉继续（不中断编排；调用方以返回值判定成功）。
    返回 {"moved": [...], "removed": [...]}（main 侧最终路径）。"""
    moved, removed = [], []
    sufs = [s for s in ALT_SESSION_SUFFIXES if s != ".session"] + [".session"]
    for suf in sufs:
        alt_f = pathlib.Path(session_path_for(ACCT_ALT) + suf)
        if not alt_f.exists():
            continue
        main_f = pathlib.Path(SESSION_PATH + suf)
        if main_f.exists():
            try:
                os.remove(main_f)
                removed.append(str(main_f))
            except OSError:
                pass
        try:
            os.replace(alt_f, main_f)
            moved.append(str(main_f))
        except OSError:
            pass
    return {"moved": moved, "removed": removed}


def reconcile_session_promotion():
    """启动对账（ensure_dirs_and_migrate 末尾调用；零网络）：
    提升（logout 主号位）流程在改名单与 cfg 写入之间崩溃时，
    依据"正常态不可达"的 accounts×session 组合收敛。正常态零动作。

    组合与判定（前提：cfg accounts 含 alt1——正常只在 alt 登录成功后
    写入、只在 alt 文件删除后移除，故"有 accounts 无 alt 文件"的中间
    态只能来自提升流程中断）：
      A. alt .session 在 且 main .session 缺 → 崩在改名中途：
         续完改名（alt 授权成为新主号）+ pop accounts + 清 phone；
      B. alt .session 缺 且 main .session 在 → 崩在改名后 cfg 前：
         main 已是提升后有效授权，删 alt 残留附属文件 + pop accounts
         + 清 phone；
      C. 其余组合（含双双在=正常双号在线）零动作。
    对账只做安全收敛，绝不删除 main 侧有效授权。"""
    try:
        cfg = load_config()
    except Exception:
        return
    accts = cfg.get("accounts")
    if not (isinstance(accts, list)
            and any(isinstance(a, dict) and a.get("id") == ACCT_ALT
                    for a in accts)):
        return
    alt_sess = pathlib.Path(session_path_for(ACCT_ALT) + ".session")
    main_sess = pathlib.Path(SESSION_PATH + ".session")
    if alt_sess.exists() and not main_sess.exists():
        r = promote_alt_session_files()
        if str(main_sess) in r["moved"]:
            print("[acct] reconcile: 检测到未完成的小号提升（崩在改名"
                  f"中途），已续完（moved={len(r['moved'])}）")
            cfg = load_config()
            cfg.pop("accounts", None)
            cfg.pop("phone", None)
            save_config(cfg)
            print("[acct] reconcile: 小号已提升为主号（accounts/phone "
                  "已收敛）")
        else:
            # .session 改名未成（被占用等）：保留 accounts 原样，
            # 下次启动由此组合继续重试（幂等、零丢失）
            print("[acct] reconcile: 小号提升改名未完成（会话文件被"
                  "占用），下次启动重试")
    elif not alt_sess.exists() and main_sess.exists():
        for f in alt_session_files():
            try:
                os.remove(f)
            except OSError:
                pass
        cfg = load_config()
        cfg.pop("accounts", None)
        cfg.pop("phone", None)
        save_config(cfg)
        print("[acct] reconcile: 检测到提升后残留的小号配置/附属文件，"
              "已收敛（新主号授权完好）")


def validate_phone(p):
    """T59 §2.2 异常手机号校验（纯函数；规则写死如下，禁自由发挥）：
      1) 空值（None/空串/纯空白）→ "empty"；
      2) 允许恰好一个前导 '+'，其余必须全为 ASCII 数字 → 否则
         "non-digit"；
      3) 数字总位数 7..15（E.164）→ 否则 "length"；
      4) 总位数 >7 时国家码段首位不得为 0（"国家码 1-3 位非零开头"
         规则的可判定投影：仅 >7 位时校验首位）→ 否则 "country-code"。
    合法返回 ""。钉死用例：q→non-digit；""→empty；123→length；
    "+"+90 位数字→length；+0123456789→country-code；+8613800138000
    →合法。"""
    s = str(p or "").strip()
    if not s:
        return "empty"
    if s.startswith("+"):
        s = s[1:]
    if not s or not (s.isascii() and s.isdigit()):
        return "non-digit"
    if not (7 <= len(s) <= 15):
        return "length"
    if len(s) > 7 and s[0] == "0":
        return "country-code"
    return ""


def _mask_phone(p):
    """T59 §2.2 手机号脱敏（日志强制）：显示为 ****+末 2 位；长度 <2
    （含空值）一律 ****。任何 [acct]/[wacct]/巡检/校验日志输出手机号
    必须经本助手，禁明文。"""
    s = str(p or "")
    return "****" + s[-2:] if len(s) >= 2 else "****"


def sent_code_delivery(sent_code):
    """把 Telegram auth.SentCode 的投递方式映射为稳定的前端/CLI 语义。"""
    def type_name(value):
        name = type(value).__name__
        if name.startswith("SentCodeType"):
            return "CodeType" + name[len("SentCodeType"):]
        return name

    def delivery(value):
        name = type_name(value)
        if not name.startswith("CodeType"):
            return "unknown"
        name = name[len("CodeType"):]
        if name in ("SmsWord", "SmsPhrase"):
            return "sms"
        if name == "SetUpEmailRequired":
            return "email_setup_required"
        return {
            "App": "app",
            "Sms": "sms",
            "Call": "call",
            "FlashCall": "flash_call",
            "MissedCall": "missed_call",
            "EmailCode": "email",
            "FragmentSms": "fragment",
            "FirebaseSms": "firebase_sms",
        }.get(name, "unknown")

    sent_type = getattr(sent_code, "type", None)
    next_type = getattr(sent_code, "next_type", None)
    timeout = getattr(sent_code, "timeout", None)
    result_type = type(sent_code).__name__
    return {
        "delivery": delivery(sent_type),
        "next_delivery": delivery(next_type) if next_type is not None else "",
        "timeout": timeout if isinstance(timeout, int) and timeout > 0 else None,
        "type": type(sent_type).__name__,
        "next_type": type(next_type).__name__ if next_type is not None else "",
        "result": result_type,
    }


def app_code_only(info):
    """判定"验证码只会以 App 服务通知投递且无备用渠道"这一卡死态。

    Telegram 官方 auth 文档：auth.sentCodeTypeApp 的码只发往"所有其他
    已登录会话"（other logged-in sessions）。next_type 为空即代表 Telegram
    本次不再提供短信/电话等替代渠道，重发只会得到
    SEND_CODE_UNAVAILABLE。此时若该号码没有任何活跃会话，App 端必然
    永远收不到——必须引导用户改用扫码登录。
    """
    if not isinstance(info, dict):
        return False
    if info.get("delivery") != "app":
        return False
    return not info.get("next_delivery")


def app_code_only_hint():
    """app-only 卡死态的用户文案：解释根因并给出唯一可靠出路。"""
    return ("Telegram 本次只把验证码发送到已登录的 Telegram App 会话，"
            "且不再提供短信或电话等备用渠道。"
            "若手机 App 里没有出现新的登录码，请确认该号码在 Telegram App"
            "内仍处于登录状态；已退出或已换机的情况下，"
            "请改用扫码登录（手机 Telegram → 设置 → 设备 → 扫码登录）。")


def sent_code_hint(info):
    """根据 Telegram 返回的投递类型生成用户可见的渠道说明。"""
    channel = {
        "app": "已登录的 Telegram App（服务通知）",
        "sms": "短信",
        "call": "语音电话",
        "flash_call": "闪电话",
        "missed_call": "未接来电",
        "email": "登录邮箱",
        "email_setup_required": "登录邮箱设置",
        "fragment": "Fragment 短信",
        "firebase_sms": "Firebase 短信",
    }.get(info.get("delivery"), "其他渠道")
    if channel == "登录邮箱设置":
        text = _tr("Telegram 要求先设置登录邮箱，当前验证码未发送；请在官方 Telegram App 完成设置后重试。")
    else:
        text = _tr("Telegram 本次通过{0}提供验证码，请按对应渠道查看；不要只等待 Telegram App 消息。", _tr(channel))
    next_delivery = info.get("next_delivery")
    if next_delivery and next_delivery != "unknown":
        next_channel = {
            "app": "Telegram App",
            "sms": "短信",
            "call": "语音电话",
            "flash_call": "闪电话",
            "missed_call": "未接来电",
            "email": "登录邮箱",
            "fragment": "Fragment",
            "firebase_sms": "Firebase 短信",
        }.get(next_delivery, "其他渠道")
        timeout = info.get("timeout")
        text += (" " + _tr("等待 {0} 秒后可改用{1}。", timeout, _tr(next_channel)) if timeout
                 else " " + _tr("后续可改用{0}。", _tr(next_channel)))
    return text


def reconcile_phones(cfg):
    """T59 §2.2 启动对账：异常手机号清洗——只标记不删除（零网络、
    幂等）。由 ensure_dirs_and_migrate 在 reconcile_session_promotion
    之后调用（入参为现读 cfg）。

    校验范围与落点（规则钉死）：
      - cfg["phone"]（主号顶层键；键缺席=未登录/已登出，正常态不算脏）
        与 cfg["accounts"][*]["phone"]（历史遗留可选键；键缺席=小号
        phone 本就不落盘的正常态，不算脏）；
      - 脏值 → 对应 accounts 条目加可选键 "phone_invalid": true；
        合法且该条目曾被标 → 清除标记自愈（不删除任何条目/文件/
        既有键；合法号零触碰）；
      - 主号标记落在 id=="main" 条目：accounts 键缺席但主号 phone 脏
        时补建仅含 main 的最小条目承载标记（T58 提升流程实测形态：
        脏 phone 写入顶层的同时 accounts 被 pop——不补建则该脏值
        永远不可见、不可清洗）；
      - 主号脏 phone 只影响可见性/登录预填，不进调度排除（主号是
        唯一回退号，_eligible 的 invalid 守卫仅对小号生效）。
    幂等：重复跑 changed=0、零写盘（mtime 不变）。返回 changed 计数。
    [wacct] invalid 行：id/reason/脱敏 phone，一行一条（仅首标时）。"""
    if not isinstance(cfg, dict):
        return 0
    accts = cfg.get("accounts")
    if not isinstance(accts, list):
        accts = None
    main_phone = cfg.get("phone")
    # 主号需要标记但无承载条目：补建仅含 main 的最小条目（红线 5：
    # cfg 仅 accounts 条目允许加可选标记键；不写任何 alt 配置）
    if (main_phone is not None and validate_phone(main_phone)
            and not any(isinstance(a, dict) and a.get("id") == ACCT_MAIN
                        for a in (accts or []))):
        if accts is None:
            accts = []
            cfg["accounts"] = accts
        accts.insert(0, {"id": ACCT_MAIN})
    if accts is None:
        return 0
    changed = 0
    for a in accts:
        if not isinstance(a, dict):
            continue
        aid = a.get("id")
        cand = []                       # (脏值, 原因)：main 含顶层键
        if aid == ACCT_MAIN and main_phone is not None:
            r = validate_phone(main_phone)
            if r:
                cand.append((main_phone, r))
        if "phone" in a:
            r = validate_phone(a.get("phone"))
            if r:
                cand.append((a.get("phone"), r))
        if cand:
            phone, reason = cand[0]
            if not a.get("phone_invalid"):
                a["phone_invalid"] = True
                changed += 1
                _wacct_log(f"id={aid} event=invalid reason={reason} "
                           f"phone={_mask_phone(phone)}")
        elif a.get("phone_invalid"):
            a.pop("phone_invalid", None)   # 自愈：清除过期标记
            changed += 1
    if changed:
        save_config(cfg)
    return changed


def prompt_manual_api(cfg):
    """内置凭证不可用时，引导用户填写自己的凭证"""
    print("\n" + _tr("内置凭证登录失败（可能被临时限制）。"))
    print(_tr("可免费自行申请：浏览器打开 https://my.telegram.org/apps 登录后创建应用"))
    print(_tr("（应用短名须用 5-32 位英文或数字，不能用中文）") + "\n")
    cfg["api_id"] = int(input(_tr("请输入 api_id：")).strip())
    cfg["api_hash"] = input(_tr("请输入 api_hash：")).strip()
    cfg.pop("builtin_api", None)
    save_config(cfg)


# ---------------- 工具函数 ----------------

def parse_channel_ref(text):
    """解析频道输入，返回 (频道标识, 消息id|None)。
    支持 t.me/<频道>/<id> 链接、裸写的 用户名/id、@用户名。
    私有频道 t.me/c/<...> 链接不在此处理（需邀请权限）。"""
    text = (text or "").strip()
    m = re.match(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})(?:/(\d+))?", text)
    if m:
        return m.group(1), (int(m.group(2)) if m.group(2) else None)
    # 裸写 用户名 或 用户名/消息id
    m = re.match(r"@?([A-Za-z0-9_]{4,})(?:/(\d+))?$", text)
    if m:
        return m.group(1), (int(m.group(2)) if m.group(2) else None)
    return text.lstrip("@"), None


def parse_channel(text):
    return parse_channel_ref(text)[0]


def safe_name(name, fallback):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name or "").strip().strip(".")
    return name or fallback


def is_video_message(msg):
    doc = msg.document
    if not doc:
        return False
    if doc.mime_type and doc.mime_type.lower().startswith("video/"):
        return True
    return any(isinstance(a, DocumentAttributeVideo) for a in doc.attributes)


def pick_filename(doc, msg_id):
    for a in doc.attributes:
        if isinstance(a, DocumentAttributeFilename) and a.file_name:
            return safe_name(f"{msg_id}_{a.file_name}", f"{msg_id}.mp4")
    mt = (doc.mime_type or "").lower()
    ext = {"video/quicktime": "mov", "video/x-matroska": "mkv",
           "video/webm": "webm"}.get(mt, "mp4")
    return f"{msg_id}.{ext}"


class SkipFile(Exception):
    """用户请求跳过当前视频（清理临时文件）"""


class PauseFile(Exception):
    """用户请求暂停当前视频（保留 .dl/分片标记，释放槽位）"""


class RemoveFile(Exception):
    """用户请求从任务移除当前视频（取消下载，条目从清单删除）"""


class ItemCtl:
    """单个视频的运行期控制信号；下载循环在每个断点检查。"""

    def __init__(self, key):
        self.key = key
        self.skip = asyncio.Event()
        self.pause = asyncio.Event()
        self.cancel = asyncio.Event()

    def tripped(self):
        """返回应抛出的异常类型，无则 None（优先级 取消>跳过>暂停）。"""
        if self.cancel.is_set():
            return RemoveFile
        if self.skip.is_set():
            return SkipFile
        if self.pause.is_set():
            return PauseFile
        return None


def _console_keys_posix(watch, dispatch):
    """Return the terminal to the next prompt even when no key was pressed."""
    import select
    import termios
    import tty

    try:
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
    except (AttributeError, OSError, ValueError, termios.error):
        return
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        while not watch._quit:
            if not select.select([fd], [], [], 0.05)[0]:
                continue
            if watch._quit:
                return
            # Hotkeys are ASCII. A partial UTF-8 sequence must not block stop.
            key = os.read(fd, 1)
            if not key or dispatch(key.decode("ascii", errors="ignore")):
                return
    except (OSError, ValueError, termios.error):
        pass
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, old)
        except (OSError, termios.error):
            pass


class KeyWatch:
    """后台线程监听键盘：P=暂停当前，R=继续一个暂停，S=跳过当前，
    X=移除当前，Q=中止全部，I=切换简洁/详细。
    Windows 用 msvcrt，macOS/Linux 用 termios 原始模式，无需回车。"""

    def __init__(self):
        self.skip = threading.Event()
        self.abort = threading.Event()
        self.toggle = threading.Event()
        self.pause = threading.Event()
        self.resume = threading.Event()
        self.remove = threading.Event()
        self._quit = False
        self._thread = None

    def start(self):
        target = self._listen_win if os.name == "nt" else self._listen_posix
        self._thread = threading.Thread(target=target, daemon=True)
        self._thread.start()

    def stop(self):
        self._quit = True
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=0.3 if os.name == "nt" else None)

    def clear(self):
        self.skip.clear()

    def _dispatch(self, ch):
        ch = ch.lower()
        if ch == "s":
            self.skip.set()
        elif ch == "q":
            self.abort.set()
        elif ch == "i":
            self.toggle.set()
        elif ch == "p":
            self.pause.set()
        elif ch == "r":
            self.resume.set()
        elif ch == "x":
            self.remove.set()

    def _listen_win(self):
        import msvcrt
        while not self._quit:
            try:
                if msvcrt.kbhit():
                    ch = msvcrt.getch().decode("latin-1", errors="ignore")
                    self._dispatch(ch)
            except Exception:
                pass
            time.sleep(0.1)

    def _listen_posix(self):
        _console_keys_posix(self, self._dispatch)


# ---------------- 扫描 ----------------

MAX_LOCAL_SCAN = 5000     # 本地兜底扫描条数上限
HARD_SCAN_CAP = 100000    # 指定起始日期时的绝对安全上限，防止超大频道失控

ENRICH_BATCH_SIZE = 100     # 引用/相册文本补抓：每批 get_messages 的 id 数，与 enrich_task_items/pull_records 既有 100/批约定一致
ENRICH_MAX_BATCHES = 60     # 单次 search_videos 全局补抓批次预算（channel+discuss 合计）；耗尽则 meta["truncated"]=True
ALBUM_ID_WINDOW = 10        # 相册组补抓的候选 id 近邻窗口半径（频道相册各条 id 连续，±10 覆盖 ≤21 条）
REF_TEXT_MAX_CHARS = 120    # record["ref_text"] 最大字符数（空白压缩后，超长追加省略号）

# ---- T48 流式搜索（search_videos_stream）----
STREAM_FLUSH_ITEMS = 40     # 脊线扫描中每攒满 40 条可下发命中即出一批 items 增量帧
STREAM_FLUSH_SECS = 0.8     # 2.3：出帧时间维——命中零散时也持续出帧（实测
                            # 44 条命中攒到第 40 条才首出帧，前端列表整程空转；
                            # 帧协议/每帧 ≤40 条/T48 上界断言均不变）
# progress.phase → 中文展示映射（TUI 与前端同源同文，逐字钉死）
SEARCH_PHASE_TEXT = {
    "server_search": "服务端搜索",
    "local_scan": "本地翻页扫描",
    "enrich": "引用内容补全",
    "filter": "结果整理",
}

SRC_CHANNEL = "频道"
SRC_COMMENT = "评论"

get_discuss_entity = search_service.get_discuss_entity
_peer_key = search_service._peer_key


def make_record(msg, src=SRC_CHANNEL):
    return search_service.make_record(msg, src, pick_filename=pick_filename)


def _clip_ref_text(text):
    return search_service._clip_ref_text(text, max_chars=REF_TEXT_MAX_CHARS)


async def _pull_ids_retry(client, ent, chunk):
    return await search_service._pull_ids_retry(
        client, ent, chunk, flood_error=FloodWaitError)


def _search_policy():
    return search_service.SearchPolicy(
        max_local_scan=MAX_LOCAL_SCAN,
        hard_scan_cap=HARD_SCAN_CAP,
        enrich_batch_size=ENRICH_BATCH_SIZE,
        enrich_max_batches=ENRICH_MAX_BATCHES,
        album_id_window=ALBUM_ID_WINDOW,
        ref_text_max_chars=REF_TEXT_MAX_CHARS,
        stream_flush_items=STREAM_FLUSH_ITEMS,
        stream_flush_secs=STREAM_FLUSH_SECS,
        src_channel=SRC_CHANNEL,
        src_comment=SRC_COMMENT,
    )


def _search_hooks():
    return search_service.SearchHooks(
        pick_filename=pick_filename,
        advanced_match=advanced_match,
        parse_date=_parse_date,
        date_in_range=_date_in_range,
        parse_keywords=parse_keywords,
        is_video_message=is_video_message,
        make_record=make_record,
        peer_key=_peer_key,
        clip_ref_text=_clip_ref_text,
        pull_ids_retry=_pull_ids_retry,
        search_ref_matches=_search_ref_matches,
        get_discuss_entity=get_discuss_entity,
        search_videos_stream=search_videos_stream,
        search_videos=search_videos,
    )


async def _search_ref_matches(client, pending, entity, discuss, pools,
                              terms, mode, excludes, raw, cancel=None,
                              max_batches=ENRICH_MAX_BATCHES):
    from contextlib import aclosing
    async with aclosing(search_service._search_ref_matches(
            client, pending, entity, discuss, pools, terms, mode, excludes,
            raw, cancel, max_batches=max_batches, policy=_search_policy(),
            hooks=_search_hooks())) as events:
        async for event in events:
            yield event


async def search_videos(client, entity, p):
    return await search_service.search_videos(
        client, entity, p, policy=_search_policy(), hooks=_search_hooks())


async def search_videos_stream(client, entity, p, cancel=None):
    from contextlib import aclosing
    async with aclosing(search_service.search_videos_stream(
            client, entity, p, cancel, policy=_search_policy(),
            hooks=_search_hooks())) as events:
        async for event in events:
            yield event


async def scan_videos(client, entity, limit, min_mb, includes, excludes):
    return await search_service.scan_videos(
        client, entity, limit, min_mb, includes, excludes,
        policy=_search_policy(), hooks=_search_hooks())


def parse_excludes(text, count):
    """解析 '1,3,5-8' → 排除的序号集合（1 起）。非法输入抛 ValueError"""
    text = (text or "").strip()
    if not text:
        return set()
    out = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a), int(b)
            if a > b:
                a, b = b, a
            if a < 1 or b > count:
                raise ValueError(f"{part} 超出范围")
            out.update(range(a, b + 1))
        else:
            v = int(part)
            if v < 1 or v > count:
                raise ValueError(f"{v} 超出范围")
            out.add(v)
    return out


# ---------------- 下载 ----------------

def human(n):
    return f"{n / 1048576:.1f} MB" if n < 1073741824 else f"{n / 1073741824:.2f} GB"


def highlight(text, words, lmark, rmark):
    """把文字中实际出现的关键词用标记包裹（大小写不敏感）。

    返回 (标注后文字, 实际命中的词原值列表)。
    按词长降序构建正则，避免短词先匹配截断长词。
    """
    present = list(dict.fromkeys(w for w in words if w and w in text.lower()))
    if not present:
        return text, []
    pattern = "|".join(
        sorted((re.escape(w) for w in present), key=len, reverse=True)
    )

    hits = []

    def repl(m):
        hits.append(m.group(0))
        return f"{lmark}{m.group(0)}{rmark}"

    out = re.sub(pattern, repl, text, flags=re.IGNORECASE)
    return out, list(dict.fromkeys(hits))


def snippet_with_hits(text, includes, excludes, width=180):
    """压缩空白 → 高亮 → 智能截断，返回 (显示文字, 命中包含词, 命中排除词)。

    消息过长且命中位置靠后时，截取命中词附近的上下文，
    避免出现'标了✓却看不到命中位置'。
    """
    s = re.sub(r"\s+", " ", text or "").strip()
    shown, hit_inc = highlight(s, includes, "【", "】")
    shown, hit_exc = highlight(shown, excludes, "〔", "〕")

    if len(shown) <= width:
        return shown, hit_inc, hit_exc

    head = shown[:width]
    if "【" in head or "〔" in head:
        return head + "…", hit_inc, hit_exc

    # 命中位置在文字后部：回退到原文取命中词上下文再高亮
    low = s.lower()
    pos = [low.find(w) for w in (includes + excludes) if low.find(w) >= 0]
    if not pos:
        return s[:width] + "…", hit_inc, hit_exc
    p = min(pos)
    st, en = max(0, p - 40), min(len(s), p + 80)
    ctx = ("…" if st else "") + s[st:en] + ("…" if en < len(s) else "")
    ctx, _ = highlight(ctx, includes, "【", "】")
    ctx, _ = highlight(ctx, excludes, "〔", "〕")
    return ctx, hit_inc, hit_exc


# ---------------- MP4 快速起播（moov 前置，无损） ----------------

async def _faststart_mp4_async(path):
    """Run MP4 relocation off-loop and drain its worker before cancellation.

    Cancelling asyncio.to_thread() cannot stop the underlying thread. Keep the
    staging file owned until the worker finishes, otherwise caller cleanup
    could race with the background rewrite.
    """
    worker = asyncio.create_task(asyncio.to_thread(faststart_mp4, path))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError as cancel_exc:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                # Repeated cancellation must not detach a writer from its file.
                continue
            except Exception:
                break
        try:
            worker.result()
        except Exception:
            # Preserve cancellation; faststart_mp4 has finished its own cleanup.
            pass
        raise cancel_exc


# ---------------- 下载监视面板 ----------------

def human_speed(bps):
    if bps >= 1048576:
        return f"{bps / 1048576:.2f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps:.0f} B/s"


def human_secs(s):
    if s < 0 or s != s or s == float("inf"):
        return "--:--"
    s = int(s)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def _bar(pct, width=22):
    pct = max(0, min(100, pct))
    fill = int(width * pct / 100)
    return "[" + "#" * fill + "-" * (width - fill) + "]"


def disp_width(s):
    """字符串在等宽终端里的显示宽度（中文/全角算 2）"""
    w = 0
    for c in s:
        if unicodedata.east_asian_width(c) in ("W", "F"):
            w += 2
        else:
            w += 1
    return w


def trunc_width(s, width):
    """按显示宽度截断，超出部分用 … 代替"""
    if disp_width(s) <= width:
        return s
    out, w = "", 0
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
        if w + cw + 1 > width:   # 预留 … 的位置
            return out + "…"
        out += c
        w += cw
    return out


def wrap_text(s, width, prefix=""):
    """按显示宽度换行。首行加 prefix，续行用与 prefix 等宽的空格缩进。
    支持原文中的换行符。"""
    width = max(10, width)
    iw = disp_width(prefix)
    cont_indent = " " * iw
    out = []
    for raw in str(s).split("\n"):
        cur, curw = prefix, iw
        for c in raw:
            cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
            if curw + cw > width:
                out.append(cur.rstrip())
                cur, curw = cont_indent, iw
            cur += c
            curw += cw
        out.append(cur)
    return out or [""]


# ---------------- 下载全阶段状态机（T49；内存态，绝不进任务 JSON） ----------------

# T49：下载全阶段（内存态，不进任务 JSON）。枚举字符串为跨语言契约，禁改。
PHASE_PREPARING = "preparing"
PHASE_DISK_CHECK = "disk_check"
PHASE_FETCHING = "fetching"
PHASE_REFRESHING = "refreshing"
PHASE_DOWNLOADING = "downloading"
PHASE_FLOOD_WAIT = "flood_wait"
PHASE_RECONCILING = "reconciling"
PHASE_DONE = "done"
PHASE_ABORTED = "aborted"
PHASE_ERROR = "error"

DOWNLOAD_PHASES = (
    PHASE_PREPARING, PHASE_DISK_CHECK, PHASE_FETCHING,
    PHASE_REFRESHING, PHASE_DOWNLOADING, PHASE_FLOOD_WAIT,
    PHASE_RECONCILING,
)
PHASE_TERMINAL = (PHASE_DONE, PHASE_ABORTED, PHASE_ERROR)
PHASE_LABELS = {
    "preparing": "准备", "disk_check": "磁盘检查", "fetching": "读取清单",
    "refreshing": "刷新引用", "downloading": "下载中",
    "flood_wait": "限速等待", "reconciling": "对账",
    "done": "完成", "aborted": "已中止", "error": "失败",
}


def phase_text(phase, detail=""):
    """唯一中文拼装函数：短名 + 可选细节。GUI/WS/TUI 全部消费其产物。"""
    return PHASE_LABELS[phase] + ((" · " + detail) if detail else "")


# 合法阶段转移表（§3.1）：任意非终态可进 aborted；worker/feeder 致命
# 错误进 error；flood_wait 自 fetching/downloading 进、leave 回原阶段；
# refreshing 仅自 downloading 进、leave 回 downloading。
_PHASE_NEXT = model_types._PHASE_NEXT


def phase_transition_ok(old, new):
    return model_types.phase_transition_ok(old, new)


class Monitor:
    """统一收集各视频字节进度、速度、状态，并按简洁/详细两种模式渲染。

    简单下载路径使用 start/add/finish/error；并行分片路径使用
    begin_parts/set_part_progress，按当前 generation 的有效区间计算 done。
    渲染由独立的 display_loop 定时做，与按键线程（I 切换）互不干扰。
    """

    def __init__(self, planned, parallel, title, vt, push_cb=None):
        """planned：占位条目列表，每项含 mid/src/size/name/date。
        无需真实 Message 对象——消息可在下载开始后分批补取（边读边下），
        条目取到后通过 fill() 补充日期/正文等展示信息。"""
        self.vt = vt
        self.title = title
        self.parallel = parallel
        self.push_cb = push_cb      # GUI 回调：每帧推送 JSON 状态
        self.detailed = False
        self.t0 = time.monotonic()
        self.lock = asyncio.Lock()
        self.entries = []
        self.order = {}
        # 全局测速滑动窗口：元素 (monotonic 时刻, 全部条目已下字节总量)，
        # 仅保留最近 SPEED_WIN_SEC 秒，总速度取窗口首尾的平均，每秒更新。
        self.win = []
        for n, p in enumerate(planned, 1):
            src = p.get("src", SRC_CHANNEL)
            e = {
                "n": n, "mid": p["mid"], "src": src,
                "key": (src, p["mid"]),
                "total": p["size"],
                "name": p["name"],
                "date": p.get("date", ""),
                "text": "",
                "done": 0, "status": "等待中", "speed": 0.0,
                "samples": [], "started": None, "ended": None,
                "error": "", "final": "",
                "error_code": "", "error_retryable": False,
                "error_action": "", "error_technical": "",
                "retry_at": None, "retry_count": 0, "retry_max": 0,
                # T51：条目下载账号（main 默认；快照/行标记消费，
                # 绝不进任务 JSON 以外的持久面）
                "acct": ACCT_MAIN,
            }
            self.entries.append(e)
            self.order[(src, p["mid"])] = e
        self.active_count = 0
        # N-05：最近一次条目状态迁移（供 UI/测试断言“曾经暂停过”）：
        # {"mid", "src", "status", "ts"}；纯内存，不落盘、不进任务 JSON。
        self.last_transition = None
        # 边读边下的读取进度（fetched/总数/说明）；非 lazy 模式直接置完成
        self.fetched = 0
        self.fetch_total = len(planned)
        self.fetching = False
        self.fetch_note = ""
        # T49 阶段状态机（内存态；详见模块级 PHASE_* 契约）
        self.phase = "preparing"
        self.phase_detail = phase_text("preparing")
        self.phase_index = 0
        self.phase_total = 0
        self.phase_entered = time.monotonic()
        self.phase_cb = None          # 4 参回调 (phase, text, index, total)
        # FloodWait is an aggregate overlay; each waiter owns its own token
        # and optional control probe. The underlying phase is saved separately.
        self._flood_waiters = {}
        self._phase_under_flood = None
        self._last_fetch_ts = time.monotonic()   # 最后一批消息到达时刻
        self._refresh_note = ""       # refreshing 期间的条目标注（#mid）

    async def fill(self, rec):
        """记录从服务器取到后，补充占位条目的展示信息。"""
        async with self.lock:
            e = self.order.get(_rec_key(rec))
            if e is None:
                return
            m = rec["msg"]
            e["total"] = rec["size"]
            if m.date:
                e["date"] = f"{m.date:%Y-%m-%d %H:%M}"
            e["text"] = getattr(m, "message", "") or ""
            # Public Document metadata only; never infer the network endpoint.
            dc = getattr(getattr(m, "document", None), "dc_id", None)
            if type(dc) is int and 0 < dc <= 2**53 - 1:
                e["file_dc"] = dc
            else:
                e.pop("file_dc", None)

    async def set_fetch(self, done, total, note="", fetching=True):
        async with self.lock:
            self.fetched, self.fetch_total = done, total
            self.fetching = fetching
            if fetching:
                self._last_fetch_ts = time.monotonic()
            if note:
                self.fetch_note = note

    # ---------- T49 阶段 API（均持锁改字段、锁外发回调；回调异常只记不抛） ----------

    def _fire_phase_cb(self, phase, text, index, total):
        cb = self.phase_cb
        if cb is None:
            return
        try:
            cb(phase, text, index, total)
        except Exception:
            pass    # 回调异常绝不上抛（GUI/TUI 渲染失败不影响下载）

    async def set_phase(self, phase, detail="", index=None, total=None):
        """切换阶段。未知阶段是编程错误（AssertionError）；非法转移拒绝并
        保持原阶段（打印技术日志）；终态幂等不可再变。detail 为裸细节，
        phase_detail 存 phase_text 拼装产物（全链同源文案）。
        T24：同相位 detail 刷新（old == phase 且 detail 非空）时就地
        更新 phase_detail 并照常发通知——不校验转移表、不改 self.phase、
        不重置 phase_entered、不动 index/total；供断网进入/恢复提示用
        （断网期不新增 phase，用既有 downloading + detail 表达）。"""
        if phase not in PHASE_LABELS:
            raise AssertionError(f"未知下载阶段：{phase!r}")
        callback = None
        async with self.lock:
            # FloodWait is an aggregate overlay. Update the underlying phase
            # without allowing another worker to hide an active wait.
            if self._flood_waiters and self.phase == "flood_wait":
                under = self._phase_under_flood
                if under is None:
                    return
                old_under = under["phase"]
                if old_under in PHASE_TERMINAL:
                    return
                if old_under == phase:
                    under["detail"] = phase_text(phase, detail)
                    if index is not None:
                        under["index"] = index
                    if total is not None:
                        under["total"] = total
                elif not phase_transition_ok(self.phase, phase):
                    print(f"[!] 忽略非法阶段转移 {self.phase} -> {phase}")
                    return
                else:
                    under["phase"] = phase
                    under["detail"] = phase_text(phase, detail)
                    if index is not None:
                        under["index"] = index
                    if total is not None:
                        under["total"] = total
                    under["entered"] = time.monotonic()
                if phase == "refreshing":
                    self._refresh_note = detail
                if phase in PHASE_TERMINAL:
                    # A terminal task phase outranks the aggregate wait overlay.
                    self.phase = phase
                    self.phase_detail = under["detail"]
                    self.phase_index = under["index"]
                    self.phase_total = under["total"]
                    self.phase_entered = under["entered"]
                    self._phase_under_flood = None
                else:
                    self._render_flood_wait_locked()
                callback = (self.phase, self.phase_detail,
                            self.phase_index, self.phase_total)
            else:
                old = self.phase
                if old == phase and not detail:
                    # Same-stage reset (including the initial preparing frame).
                    if self.phase_detail != phase_text(phase, ""):
                        self.phase_detail = phase_text(phase, "")
                    callback = (phase, self.phase_detail,
                                self.phase_index, self.phase_total)
                elif old in PHASE_TERMINAL:
                    return
                elif old == phase and detail:
                    # T24 same-stage detail refresh; do not reset stage elapsed.
                    self.phase_detail = phase_text(phase, detail)
                    callback = (phase, self.phase_detail,
                                self.phase_index, self.phase_total)
                elif not phase_transition_ok(old, phase):
                    print(f"[!] 忽略非法阶段转移 {old} -> {phase}")
                    return
                else:
                    self.phase = phase
                    self.phase_detail = phase_text(phase, detail)
                    if index is not None:
                        self.phase_index = index
                    if total is not None:
                        self.phase_total = total
                    self.phase_entered = time.monotonic()
                    if phase == "refreshing":
                        self._refresh_note = detail
                    callback = (phase, self.phase_detail,
                                self.phase_index, self.phase_total)
        if callback is not None:
            self._fire_phase_cb(*callback)

    async def tick_phase(self, detail=None, index=None, total=None):
        """停留期心跳：不换阶段、不重置 phase_entered；仅更新细节/计数。"""
        async with self.lock:
            if self.phase in PHASE_TERMINAL:
                return
            if self._flood_waiters and self.phase == "flood_wait":
                under = self._phase_under_flood
                if under is not None:
                    if detail is not None:
                        under["detail"] = phase_text(under["phase"], detail)
                    if index is not None:
                        under["index"] = index
                    if total is not None:
                        under["total"] = total
                self._render_flood_wait_locked()
            else:
                if detail is not None:
                    self.phase_detail = phase_text(self.phase, detail)
                if index is not None:
                    self.phase_index = index
                if total is not None:
                    self.phase_total = total
            callback = (self.phase, self.phase_detail,
                        self.phase_index, self.phase_total)
        self._fire_phase_cb(*callback)

    def _render_flood_wait_locked(self):
        """Render the aggregate wait while retaining per-waiter countdowns."""
        if not self._flood_waiters:
            return
        waiters = tuple(self._flood_waiters.values())
        remaining = max(waiter["remaining"] for waiter in waiters)
        total = max(waiter["total"] for waiter in waiters)
        detail = f"等待 {remaining}s"
        if len(waiters) > 1:
            detail += f"（{len(waiters)} 项）"
        self.phase_detail = phase_text("flood_wait", detail)
        self.phase_index = remaining
        self.phase_total = total

    async def _tick_flood_wait(self, token, remaining):
        async with self.lock:
            waiter = self._flood_waiters.get(token)
            if waiter is None:
                return
            waiter["remaining"] = remaining
            if self.phase != "flood_wait":
                return
            self._render_flood_wait_locked()
            callback = (self.phase, self.phase_detail,
                        self.phase_index, self.phase_total)
        self._fire_phase_cb(*callback)

    async def enter_flood(self, seconds, where, probe=None):
        """Wait for a Telegram FloodWait with a per-call control probe.

        The visible flood_wait phase is aggregated across active callers. Each
        caller owns a token and probe; this method always releases its token,
        including when paused, skipped, removed, aborted, or cancelled.
        """
        seconds = max(0, int(seconds))
        token = object()
        async with self.lock:
            if self.phase in PHASE_TERMINAL:
                terminal = True
                callback = None
            else:
                terminal = False
                if not self._flood_waiters:
                    self._phase_under_flood = {
                        "phase": self.phase,
                        "detail": self.phase_detail,
                        "index": self.phase_index,
                        "total": self.phase_total,
                        "entered": self.phase_entered,
                    }
                    self.phase = "flood_wait"
                    self.phase_entered = time.monotonic()
                self._flood_waiters[token] = {
                    "remaining": seconds,
                    "total": seconds,
                    "where": str(where),
                }
                self._render_flood_wait_locked()
                callback = (self.phase, self.phase_detail,
                            self.phase_index, self.phase_total)
        if terminal:
            tripped = probe() if probe is not None else None
            if tripped is not None:
                raise tripped
            return

        self._fire_phase_cb(*callback)
        remaining = seconds
        try:
            while remaining > 0:
                await asyncio.sleep(min(1.0, remaining))
                remaining -= 1
                if probe is not None:
                    tripped = probe()
                    if tripped is not None:
                        raise tripped
                await self._tick_flood_wait(token, remaining)
            await self._tick_flood_wait(token, 0)
        finally:
            await self.leave_flood(token)

    async def leave_flood(self, token):
        """Release one FloodWait token; restore the underlying phase at zero."""
        callback = None
        async with self.lock:
            if token not in self._flood_waiters:
                return
            del self._flood_waiters[token]
            if self._flood_waiters:
                if self.phase == "flood_wait":
                    self._render_flood_wait_locked()
                    callback = (self.phase, self.phase_detail,
                                self.phase_index, self.phase_total)
            else:
                back = self._phase_under_flood
                self._phase_under_flood = None
                if self.phase == "flood_wait" and back is not None:
                    # This is removal of an aggregate overlay, not a new
                    # business-stage transition; restore the last valid
                    # underlying phase exactly as it stood before the overlay.
                    self.phase = back["phase"]
                    self.phase_detail = back["detail"]
                    self.phase_index = back["index"]
                    self.phase_total = back["total"]
                    self.phase_entered = time.monotonic()
                    callback = (self.phase, self.phase_detail,
                                self.phase_index, self.phase_total)
        if callback is not None:
            self._fire_phase_cb(*callback)

    def snapshot_json(self):
        """当前状态的可序列化快照（GUI 轮询/推送用）"""
        snap = self._snapshot()
        return {
            "title": self.title,
            "parallel": self.parallel,
            "elapsed": snap["now"] - self.t0,
            "agg_speed": round(snap["agg_speed"], 1),
            # N-04：活动条目数（0 时前端强制速度显示为 —）
            "active_count": snap["active_count"],
            # N-05：最近一次状态迁移（无迁移为 None）
            "last_transition": snap["last_transition"],
            "total_bytes": snap["total_bytes"],
            "total_tot": snap["total_tot"],
            "remaining": snap["remaining"],
            "eta": (None if snap["eta"] == float("inf") else round(snap["eta"], 1)),
            "fetching": self.fetching,
            "fetched": self.fetched,
            "fetch_total": self.fetch_total,
            "fetch_note": self.fetch_note,
            # T49 纯增 4 键（旧消费方零破坏；绝不进任务 JSON）
            "phase": self.phase,
            "phase_detail": self.phase_detail,
            "phase_index": self.phase_index,
            "phase_total": self.phase_total,
            "counts": {"done": snap["done"], "fail": snap["fail"],
                       "skip": snap["skip"], "paused": snap["paused"],
                       "active": len(snap["active"])},
            "items": [
                {
                    "n": e["n"], "mid": e["mid"], "src": e["src"],
                    "name": e["name"],
                    "date": e["date"], "size": e["total"],
                    "done": e["done"],
                    "pct": round(e["done"] * 100 / (e["total"] or 1), 1),
                    "speed": round(e["speed"], 1),
                    "status": e["status"], "error": e["error"],
                    "error_code": e.get("error_code", ""),
                    "error_retryable": bool(e.get("error_retryable", False)),
                    "error_action": e.get("error_action", ""),
                    "error_technical": e.get("error_technical", ""),
                    "retry_at": e.get("retry_at"),
                    "retry_count": int(e.get("retry_count", 0) or 0),
                    "retry_max": int(e.get("retry_max", 0) or 0),
                    # T51 纯增 1 键：本条下载账号（默认 main）
                    "acct": e.get("acct", ACCT_MAIN),
                    **({"file_dc": e["file_dc"]} if "file_dc" in e else {}),
                    # text（消息原文）不随每秒轮询返回，前端展开时按需取
                }
                for e in self.entries
            ],
        }

    async def seed(self, key, bytes_already):
        """Legacy additive seed for non-range progress callers."""
        if bytes_already <= 0:
            return
        async with self.lock:
            e = self.order[key]
            if "_progress_generation" in e:
                raise RuntimeError(
                    "range-based progress must use begin_parts()")
            e["done"] = min(e["total"], e["done"] + bytes_already)

    async def begin_parts(self, key, generation, part_sizes,
                          completed_parts=()):
        """Start a range-based progress generation.

        Completed resume markers seed full ranges; all other ranges start at
        zero. Re-entering with a new generation replaces old attempt progress.
        """
        sizes = tuple(int(size) for size in part_sizes)
        if any(size < 0 for size in sizes):
            raise ValueError("part sizes must be non-negative")
        completed = {int(index) for index in completed_parts}
        if any(index < 0 or index >= len(sizes) for index in completed):
            raise IndexError("completed part index is out of range")
        now = time.monotonic()
        async with self.lock:
            e = self.order.get(key)
            if e is None:
                return False
            if sum(sizes) != int(e["total"]):
                raise ValueError(
                    "part sizes do not match the monitored item total")
            parts = {
                index: (size if index in completed else 0)
                for index, size in enumerate(sizes)
            }
            e["_progress_generation"] = generation
            e["_progress_part_sizes"] = sizes
            e["_progress_parts"] = parts
            e["done"] = sum(parts.values())
            # A generation reset is a new speed baseline, not a negative-rate
            # sample carried over from the previous attempt.
            e["samples"] = [(now, e["done"])]
            e["speed"] = 0.0
            return True

    async def set_part_progress(self, key, generation, part_index, bytes_done):
        """Set one range's current-generation byte count (not an increment)."""
        now = time.monotonic()
        async with self.lock:
            e = self.order.get(key)
            if e is None or e.get("_progress_generation") != generation:
                return False
            sizes = e.get("_progress_part_sizes", ())
            parts = e.get("_progress_parts")
            if parts is None or not isinstance(part_index, int):
                return False
            if part_index < 0 or part_index >= len(sizes):
                raise IndexError("part index is out of range")
            value = max(0, min(sizes[part_index], int(bytes_done)))
            if parts.get(part_index, 0) == value:
                return True
            old_done = e["done"]
            parts[part_index] = value
            e["done"] = sum(parts.values())
            if e["done"] < old_done:
                e["samples"] = [(now, e["done"])]
                e["speed"] = 0.0
            else:
                e["samples"].append((now, e["done"]))
                while (len(e["samples"]) > 2
                       and now - e["samples"][0][0] > SPEED_WIN_SEC):
                    e["samples"].pop(0)
            return True

    async def reset_parts_to_completed(self, key, generation,
                                       completed_parts=()):
        """Discard unfinished ranges only if this run still owns the entry."""
        now = time.monotonic()
        completed = {int(index) for index in completed_parts}
        async with self.lock:
            e = self.order.get(key)
            if e is None or e.get("_progress_generation") != generation:
                return False
            sizes = e.get("_progress_part_sizes", ())
            if any(index < 0 or index >= len(sizes) for index in completed):
                raise IndexError("completed part index is out of range")
            parts = {
                index: (size if index in completed else 0)
                for index, size in enumerate(sizes)
            }
            e["_progress_parts"] = parts
            e["done"] = sum(parts.values())
            e["samples"] = [(now, e["done"])]
            e["speed"] = 0.0
            return True

    async def start(self, key):
        async with self.lock:
            e = self.order[key]
            if e["started"] is None:
                e["started"] = time.monotonic()
                self._note_transition(e, "下载中")
                e["status"] = "下载中"
                self.active_count += 1

    async def add(self, key, nb):
        if nb <= 0:
            return
        now = time.monotonic()
        async with self.lock:
            e = self.order[key]
            if "_progress_generation" in e:
                raise RuntimeError(
                    "range-based progress must use set_part_progress()")
            e["done"] = min(e["total"], e["done"] + nb)
            e["samples"].append((now, e["done"]))
            # 只保留最近 SPEED_WIN_SEC 秒的样本用于测速
            while len(e["samples"]) > 2 and now - e["samples"][0][0] > SPEED_WIN_SEC:
                e["samples"].pop(0)

    def _note_transition(self, e, status):
        """N-05：记录条目最近一次状态迁移（调用方已持锁）。"""
        if e["status"] == status:
            return
        self.last_transition = {
            "mid": e["mid"], "src": e["src"], "status": status,
            "ts": time.time(),
        }

    async def finish(self, key, final):
        async with self.lock:
            e = self.order.get(key)
            if e is None or e["final"]:
                return                    # 幂等，避免重复计数
            e["final"] = final
            self._note_transition(e, final)
            e["status"] = final
            e["speed"] = 0.0
            # 完成/已存在：进度补满（部分条目可能未走 add 直接判定）
            if final in ("完成", "已存在"):
                e["done"] = e["total"]
            if e["started"] is not None and e["ended"] is None:
                e["ended"] = time.monotonic()
                self.active_count = max(0, self.active_count - 1)

    async def restart(self, key, keep_done=True):
        """暂停/失败项重新排队：重置运行态为等待中。
        keep_done=True 暂时保留进度；parallel 下次启动时会按持久化完成标记
        重建当前 generation。False 清零并移除 range-progress 元数据。"""
        async with self.lock:
            e = self.order.get(key)
            if e is None:
                return
            e["final"] = ""
            self._note_transition(e, "等待中")
            e["status"] = "等待中"
            e["speed"] = 0.0
            e["started"] = e["ended"] = None
            e["samples"] = []
            e["error"] = ""
            e["error_code"] = ""
            e["error_retryable"] = False
            e["error_action"] = ""
            e["error_technical"] = ""
            e["retry_at"] = None
            e["retry_count"] = 0
            e["retry_max"] = 0
            if not keep_done:
                e["done"] = 0
                e.pop("_progress_generation", None)
                e.pop("_progress_part_sizes", None)
                e.pop("_progress_parts", None)

    async def remove(self, key):
        """条目被移除：从面板删除；进行中的先扣活动计数。"""
        async with self.lock:
            e = self.order.pop(key, None)
            if e is None:
                return
            self.entries = [x for x in self.entries if x is not e]
            if e["started"] is not None and e["ended"] is None:
                self.active_count = max(0, self.active_count - 1)

    async def error(self, key, msg, *, code="", retryable=False, action="",
                    retry_after=None, attempt=0, max_attempts=0, technical=""):
        async with self.lock:
            e = self.order[key]
            e["error"] = msg
            e["error_code"] = code or ""
            e["error_retryable"] = bool(retryable)
            e["error_action"] = action or ""
            e["error_technical"] = technical or ""
            e["retry_at"] = retry_after
            e["retry_count"] = int(attempt or 0)
            e["retry_max"] = int(max_attempts or 0)

    def _snapshot(self):
        now = time.monotonic()
        active = []
        total_bytes = total_tot = 0
        active_bytes = 0         # N-04：仅“下载中”条目的已下字节
        done_cnt = fail_cnt = skip_cnt = paused_cnt = 0
        cutoff = now - SPEED_WIN_SEC
        for e in self.entries:
            st = e["status"]
            if st == "下载中":
                sm = e["samples"]
                # add() 只在收到分片时清旧样本；停滞期要靠这里补清窗口外数据
                while len(sm) > 1 and sm[0][0] < cutoff:
                    sm.pop(0)
                spd = 0.0
                if len(sm) >= 2:
                    # 窗口右端锚定“当前时刻”：网络停滞期间没有新样本，
                    # 分母随时间继续增大，速度平滑衰减到 0，不会卡在旧值。
                    dt = now - sm[0][0]
                    if dt > 0.1:
                        spd = max(0.0, (sm[-1][1] - sm[0][1]) / dt)
                e["speed"] = spd
                active.append(e)
                active_bytes += e["done"]
            total_bytes += e["done"]
            total_tot += e["total"]
            if e["final"] in ("完成", "已存在"):
                done_cnt += 1
            elif e["final"] == "失败":
                fail_cnt += 1
            elif e["final"] == "已跳过":
                skip_cnt += 1
            elif e["final"] == "已暂停":
                paused_cnt += 1
        # 全局滑动窗口：只记录“下载中”条目的已下字节总量（N-04）。
        # 条目翻转为“已存在/已跳过/已暂停/完成”时其字节不再计入窗口，
        # 避免整段大小一次性塞进差分造成 65 MB/s 之类的速度尖峰。
        # 总速度 = 最近 SPEED_WIN_SEC 秒的活动字节增量 / 实际经过时间。
        win = self.win
        win.append((now, active_bytes))
        while len(win) > 1 and win[0][0] < cutoff:
            win.pop(0)
        agg_speed = 0.0
        if len(win) >= 2:
            dt = now - win[0][0]
            if dt > 0.1:
                agg_speed = max(0.0, (win[-1][1] - win[0][1]) / dt)
        remaining = max(0, total_tot - total_bytes)
        eta = remaining / agg_speed if agg_speed > 0 else float("inf")
        return {
            "now": now, "active": active, "agg_speed": agg_speed,
            "total_bytes": total_bytes, "total_tot": total_tot,
            "remaining": remaining, "eta": eta,
            "done": done_cnt, "fail": fail_cnt, "skip": skip_cnt,
            "paused": paused_cnt, "active_count": len(active),
            "last_transition": self.last_transition,
        }

    def _entry_lines(self, e, now, w):
        """单个条目的逻辑行（已按宽度换行）。详细模式含消息原文。"""
        tot = e["total"] or 1
        pct = e["done"] * 100 / tot
        active = e["status"] == "下载中"
        lines = []

        if self.detailed:
            lines.append(
                _tr("{0} [{1}] 消息 #{2}   {3}",
                    _tr(ACCT_MARK[e.get('acct', ACCT_MAIN)]),
                    e['n'],
                    e['mid'],
                    _tr(e['status']))
            )
            lines += wrap_text(e["name"], w, _tr("     文件："))
            head = (
                _tr("日期：{0}    大小：{1}", e['date'] or '-', human(e['total']))
            )
            lines += wrap_text(head, w, "     ")
            barw = max(8, min(24, w - 40))
            lines.append(
                f"     {_bar(pct, barw)} {pct:5.1f}%  "
                f"{human(e['done'])}/{human(e['total'])}"
            )
            sp = human_speed(e["speed"]) if active else "--"
            dur = ((e["ended"] or now) - e["started"]) if e["started"] else 0
            rem = (
                (e["total"] - e["done"]) / e["speed"]
                if e["speed"] > 0 else float("inf")
            )
            lines += wrap_text(
                _tr("速度 {0}   本视频已用 {1}   剩余 {2}", sp, human_secs(dur), human_secs(rem)),
                w, "     "
            )
            if e["error"]:
                lines += wrap_text(e["error"], w, _tr("     备注："))
            if e.get("error_technical"):
                lines += wrap_text(
                    _tr("技术信息：") + e["error_technical"], w, "     ")
            # Telegram 对应消息原文
            if e["text"].strip():
                lines.append(_tr("     消息内容："))
                lines += wrap_text(e["text"], w, "       ")
            else:
                lines.append(_tr("     消息内容：（无文字）"))
        else:
            barw = max(8, min(24, w - 30))
            tail = human_speed(e["speed"]) if active else _tr(e["status"])
            lines.append(
                f"{_tr(ACCT_MARK[e.get('acct', ACCT_MAIN)])}"
                f"[{e['n']}] #{e['mid']} {_bar(pct, barw)} {pct:5.1f}% {tail}"
            )

        # 统一再裁一次，保证任何一行都不超出窗口宽度
        fixed = []
        for ln in lines:
            if disp_width(ln) <= w:
                fixed.append(ln)
            else:
                fixed += wrap_text(ln, w)
        return fixed

    def render(self, snap):
        """按当前控制台实际宽高渲染；窗口过小也保证关键信息可见。"""
        size = shutil.get_terminal_size((80, 25))
        w, h = max(20, size.columns), max(6, size.lines)
        now = snap["now"]
        el = now - self.t0
        mode = _tr("详细") if self.detailed else _tr("简洁")

        header = [
            "=" * w,
            trunc_width(
                _tr(" {0}   模式:{1}  已用 {2}", self.title, mode, human_secs(el)), w
            ),
            trunc_width(
                _tr(" 阶段：{0}  （{1}）", _tui_phase(self.phase_detail), human_secs(now - self.phase_entered)),
                w
            ),
            trunc_width(
                _tr(" 并发 {0} 路 | 进行中 {1} | 完成 {2} 失败 {3} 跳过 {4} 暂停 {5}",
                    self.parallel,
                    len(snap['active']),
                    snap['done'],
                    snap['fail'],
                    snap['skip'],
                    snap['paused']),
                w
            ),
            "-" * w,
        ]
        footer = [
            "-" * w,
            trunc_width(
                _tr(" [{0}] 总进度 {1:5.1f}%  {2}/{3}",
                    _tr(PHASE_LABELS.get(self.phase, self.phase)),
                    snap['total_bytes'] / (snap['total_tot'] or 1) * 100,
                    human(snap['total_bytes']),
                    human(snap['total_tot'])), w
            ),
            trunc_width(
                _tr(" 总速度 {0}   剩余 {1}   预计剩余 {2}",
                    human_speed(snap['agg_speed']),
                    human(snap['remaining']),
                    human_secs(snap['eta'])), w
            ),
            "=" * w,
            trunc_width(_tr(" I=详细  P=暂停  R=继续  S=跳过  X=移除  Q=中止"), w),
        ]

        if self.detailed:
            # 进行中的优先显示，其余按清单顺序
            groups = [
                self._entry_lines(e, now, w)
                for e in snap["active"]
            ] + [
                self._entry_lines(e, now, w)
                for e in self.entries if e["status"] != "下载中"
            ]
        else:
            groups = [
                self._entry_lines(e, now, w) for e in snap["active"]
            ]

        # 按高度贪心放置：保证页眉、页脚始终可见
        budget = h - len(header) - len(footer)
        body, hidden = [], 0
        for i, g in enumerate(groups):
            sep = [""] if body else []
            if budget - len(sep) <= 0:
                hidden += 1
                continue
            body += sep
            budget -= len(sep)
            take = min(len(g), budget)
            body += g[:take]
            budget -= take
            if take < len(g):
                note = _tr("  …（本条目未显示完，放大窗口可见更多）")
                if budget > 0:
                    body.append(trunc_width(note, w))
                    budget -= 1
                hidden += 1

        if hidden:
            body.append(trunc_width(
                _tr("  …另有 {0} 项未显示：放大窗口或按 I 切换简洁模式", hidden), w
            ))

        lines = header + body + footer
        return lines[:h]

    async def display_loop(self, keys):
        # 隐藏光标，避免面板刷新时光标闪动
        if self.vt:
            sys.stdout.write("\033[?25l")
            sys.stdout.flush()
        try:
            while True:
                if keys.toggle.is_set():
                    keys.toggle.clear()
                    self.detailed = not self.detailed
                async with self.lock:
                    snap = self._snapshot()
                    lines = self.render(snap)
                if self.vt:
                    # 每帧回到左上角 + 清屏，窗口大小变化也不会留残影
                    sys.stdout.write("\033[H\033[J" + "\n".join(lines))
                    sys.stdout.flush()
                else:
                    os.system("cls" if os.name == "nt" else "clear")
                    print("\n".join(lines))
                await asyncio.sleep(0.4)
        except asyncio.CancelledError:
            pass
        finally:
            if self.vt:
                sys.stdout.write("\033[?25h")
                sys.stdout.flush()


def _ctl_or_abort(ctl, state):
    """T57 根因 B：在途断点统一信号——优先条目自身 ctl（取消>跳过>
    暂停，原有语义）；无条目信号时查任务级 abort（state["session"].
    abort），中止升格为 CancelledError 穿出（worker 的 except
    asyncio.CancelledError 直穿与 schedule 循环顶取消全套同源同一
    语义，.part/.done 标记保留可续传）。state 为 None/无 session 时
    退化为纯 ctl（兼容直接调用下载函数的既有夹具）。"""
    t = ctl.tripped()
    if t is not None:
        return t
    sess_abort = getattr((state or {}).get("session"), "abort", None)
    if sess_abort is not None and sess_abort.is_set():
        return asyncio.CancelledError
    return None


def _resume_identity(task, msg_id, src, name):
    return _resume_identity_impl(task, msg_id, src, name,
                                 default_source=SRC_CHANNEL)


def _prepare_resume_state(work, ranges, identity, size):
    # The engine owns shard size; the resume module is independent of it.
    return prepare_resume_state(work, ranges, identity, size, part_size=PART)


def _transfer_policy():
    return transfer_engine.TransferPolicy(
        part_size=PART,
        concurrency=CONCURRENT,
        stall_seconds=STALL_SECS,
        shard_reset_max=SHARD_RESET_MAX,
        net_poll_seconds=NET_POLL_SECS,
        simple_timeout_seconds=SIMPLE_TIMEOUT_SECS,
        default_source=SRC_CHANNEL,
    )


def _transfer_hooks():
    # Resolve the compatibility seams at invocation time so configuration
    # overrides and existing regression-test injection continue to work.
    return transfer_engine.TransferHooks(
        validate_target=_validate_download_target,
        resume_identity=_resume_identity,
        prepare_resume=_prepare_resume_state,
        remove_resume_file=_remove_resume_file,
        marker_payload=_resume_marker_payload,
        read_resume_json=_read_resume_json,
        write_resume_json=_write_resume_json,
        control=_ctl_or_abort,
        net_sleep=_NET_SLEEP,
        is_connected=_net_is_connected,
        net_log=_net_log,
        shard_wait_for=_SHARD_WAIT_FOR,
        shard_log=_shard_log,
        stall_delay=shard_stall_delay,
        shard_sleep=_SHARD_SLEEP,
        faststart=_faststart_mp4_async,
        publish=_publish_no_replace,
        new_temp=_new_simple_download_temp,
    )


async def parallel_download(client, item, target, ctl, state=None):
    return await transfer_engine.parallel_download(
        client, item, target, ctl, state, policy=_transfer_policy(),
        hooks=_transfer_hooks())


async def simple_download(client, item, target, ctl, state=None):
    # Known small Telegram documents can use sequential, durable 512-KiB
    # chunks. Unknown media/size stays on the original streaming path.
    task = getattr((state or {}).get("session"), "task", None)
    msg = item.get("msg")
    document = getattr(getattr(msg, "media", None), "document", None)
    media_id = getattr(document, "id", None)
    media_size = getattr(document, "size", None)
    size = item.get("size")
    chunk = 512 * 1024
    if (isinstance(task, dict) and task.get("id") and task.get("channel")
            and type(media_id) is int and media_id > 0
            and type(media_size) is int and type(size) is int
            and media_size == size and chunk < size <= 4 * 1024 * 1024):
        from dataclasses import replace
        def identity(task, mid, source, target_name):
            result = _resume_identity(task, mid, source, target_name)
            result["document_id"] = media_id
            result["method"] = "small-verified-v1"
            return result

        def prepare(work, ranges, key, file_size):
            return prepare_resume_state(work, ranges, key, file_size, part_size=chunk)

        return await transfer_engine.parallel_download(
            client, item, target, ctl, state,
            policy=replace(_transfer_policy(), part_size=chunk, concurrency=1),
            hooks=replace(_transfer_hooks(), resume_identity=identity,
                          prepare_resume=prepare), verify_parts=True)
    return await transfer_engine.simple_download(
        client, item, target, ctl, state, policy=_transfer_policy(),
        hooks=_transfer_hooks())


# ============ T22 重试分类公共件（FR-9 / AC-6，refresh/download 邻域） ============

def _download_identity(item, state, target):
    return download_identity(item, state, target, default_source=SRC_CHANNEL)


async def _existing_download_matches(target, item, state):
    return await existing_download_matches(
        target, item, state, identity_for=_download_identity,
        hash_file=_sha256_file, metadata_paths=_download_meta_paths,
        read_metadata=_read_download_metadata)


def _write_download_metadata(target, identity, digest):
    return write_download_metadata(
        target, identity, digest, publish=_publish_no_replace,
        metadata_paths=_download_meta_paths, read_metadata=_read_download_metadata,
        version=DOWNLOAD_META_VERSION)


# 测试缝（照 _CLIENT_FACTORY 注释风格）：模块级可覆盖 sleep 句柄。
# 生产恒为 asyncio.sleep；测试 monkeypatch 为即退收集器（TR 不得
# 真实等 3+6+12 秒）。download_one 的瞬时退避与 FloodWait 无 mon
# 等待统一走此句柄；其他路径（pump 轮询 0.2s 等）不经句柄。
_RETRY_SLEEP = asyncio.sleep


# ---- T24 断网感知公共件（FR-11 / AC-9；本任务唯一新增公共面）----
# 测试缝（照 _RETRY_SLEEP 风格）：断网轮询专用可覆盖 sleep 句柄。
# 生产恒为 asyncio.sleep；测试 monkeypatch 为即退收集器（TR 不得
# 真实等 NET_POLL_SECS×N）。parallel 断网等待与 simple 断网期共用。
_NET_SLEEP = asyncio.sleep


# ---- T59 账号健康巡检公共件（FR-41 收口 / tasks.md Task 59）----
# 测试缝（照 _NET_SLEEP 风格）：巡检排程等待专用可覆盖 sleep 句柄。
# 生产恒为 asyncio.sleep；测试 monkeypatch 为假时钟推进器（TR 不得
# 真实等 60s 轮询/30-300s 退避/600s unhealthy 窗）。health loop 的
# 轮询等待一律走此句柄；单次预热 20s 限时仍走 asyncio.wait_for
# （不在本缝——探测本身受 20s 上限约束）。
_WARM_SLEEP = asyncio.sleep


# ---- T25 慢任务让路公共件（FR-12 / tasks.md Task 25，默认关）----
# 测试缝（照 _WARM_SLEEP 风格）：让路巡检专用可覆盖 sleep 句柄。
# 生产恒为 asyncio.sleep（巡检节拍 1.0s，随 run_download_session
# 生命周期启停）；测试 monkeypatch 为短真实 sleep（时间读数照常
# 走 time.monotonic() 真时，压缩的是巡检等待成本，禁真实等 20s 窗
# /60s 冷却；窗口与冷却秒数由 task.params 四键缩至秒级）。
_YIELD_SLEEP = asyncio.sleep


def _net_is_connected(client) -> bool:
    """T24 连通探测：调 client.is_connected()；任何异常 fail-open 返回
    True（探测失败不误判断网，保持旧行为——只有明确返回 False 才算
    断网）。普通函数（可 monkeypatch；parallel/simple 两路共用）。"""
    try:
        return bool(client.is_connected())
    except Exception:
        return True


def _net_log(line):
    """T24 机读日志：[net] 前缀，一行一条，字段稳定可 grep；
    只含 msg id/分片号/秒数，禁带文件名/手机号/密钥/会话串。"""
    print(f"[net] {line}", flush=True)


def _shard_log(line):
    """T24 机读日志：[shard] 前缀，一行一条，只含 msg id/分片号。"""
    print(f"[shard] {line}", flush=True)


def _retry_log(line):
    """T22 机读日志：固定前缀 [retry]，一行一条，字段稳定可 grep；
    只含 msg id/异常类名/秒数，禁带手机号/密钥/会话串。"""
    print(f"[retry] {line}", flush=True)


def _wacct_log(line):
    """T59 机读日志：[wacct] 前缀（账号巡检专用），一行一条，字段稳定
    可 grep；只含账号 id/秒数/计数/脱敏手机号，禁带明文手机号/密钥/
    会话串。探测结果行 event 词表钉死：probe|recover|flood|backoff|
    unhealthy|invalid；生命周期行（loop=exit，§2.1 循环退出一行）不带
    event（六词均为探测结果语义）。"""
    print(f"[wacct] {line}", flush=True)


def _yield_log(line):
    """T25 机读日志：[yield] 前缀（慢任务让路专用），一行一条，字段
    稳定可 grep。事件行键序钉死六键 event/item/speed_bps/win/queued/
    count（值均 int；win=与本事件相关的持续秒数：pause=低速已持续、
    resume=暂停已持续、skip_trigger=低速已累计、exhausted=低速已
    持续）；event 词表钉死 pause|resume|skip_trigger|exhausted；
    生命周期行 loop=exit（循环退出唯一行，关态零行=管理器零启动）。
    只含消息 id/秒数/计数，禁带文件名/路径/手机号/密钥/会话串。"""
    print(f"[yield] {line}", flush=True)


def classify_download_error(exc) -> str:
    return retry_policy.classify_download_error(
        exc, control_types=(PauseFile, RemoveFile, SkipFile, AccountDenied),
        control_names=CONTROL_ERROR_NAMES,
        deterministic_names=DETERMINISTIC_ERROR_NAMES)


def _valid_retries(v):
    return retry_policy.valid_retries(v, minimum=RETRIES_MIN, maximum=RETRIES_MAX)


def resolve_retries(task, cfg=None) -> int:
    return retry_policy.resolve_retries(task, cfg, valid=_valid_retries,
                                        default=RETRIES)


def _message_hooks():
    return message_service.MessageHooks(
        get_discuss_entity=get_discuss_entity,
        find_item=find_item,
        save_task=save_task,
        doc_duration=doc_duration,
        pull_records=pull_records,
    )


async def refresh_record(client, sess, item):
    return await message_service.refresh_record(
        client, sess, item, hooks=_message_hooks(), src_channel=SRC_CHANNEL,
        src_comment=SRC_COMMENT, flood_error=FloodWaitError)


async def download_one(client, item, target, ctl, state=None, *, deliver_verified=None):
    policy = download_orchestration.DownloadPolicy(
        default_source=SRC_CHANNEL,
        refresh_max=FILE_REFRESH_MAX,
        flood_spare=RETRY_FLOOD_SPARE,
        backoff=RETRY_BACKOFF,
        backoff_cap=RETRY_BACKOFF_CAP,
    )
    hooks = download_orchestration.DownloadHooks(
        validate_target=_validate_download_target,
        metadata_paths=_download_meta_paths,
        existing_matches=_existing_download_matches,
        exec_cap=_exec_cap,
        resolve_retries=resolve_retries,
        parallel_download=parallel_download,
        simple_download=simple_download,
        identity=_download_identity,
        hash_file=_sha256_file,
        write_metadata=_write_download_metadata,
        retry_log=_retry_log,
        describe_exception=describe_exception,
        refresh_record=refresh_record,
        classify_error=classify_download_error,
        retry_sleep=_RETRY_SLEEP,
        control=_ctl_or_abort,
        pause_error=PauseFile,
        remove_error=RemoveFile,
        skip_error=SkipFile,
        flood_error=FloodWaitError,
        reference_error=FileReferenceExpiredError,
        deliver_verified=deliver_verified,
    )
    return await download_orchestration.download_one(
        client, item, target, ctl, state, policy=policy, hooks=hooks)


# ---------------- 任务清单持久化 ----------------

# 视频状态：pending 待下载 / done 新下载完成 / exists 此前已存在
#           failed 失败 / skipped 用户手动跳过
DONE_STATUSES = ("done", "exists")
STATUS_MARK = {"done": "✓", "exists": "✓", "pending": "…",
               "failed": "✗", "skipped": "→"}


def task_id_exists(task_id):
    return (_persistence_writer.is_deleted(task_id)
            or task_storage.task_id_exists(task_id, root=TASK_ROOT))


def new_task_id():
    return task_storage.new_task_id(exists=task_id_exists)


def task_file_path(task):
    return task_storage.task_file_path(task, root=TASK_ROOT)


def save_task(task, *, force=False):
    """保存任务清单（T21 防抖合卷 + .bak 轮转）。

    force=False：默认合卷。若该任务正处于合并窗口（冷启动后 1s 内），本次
    只把最新值入队合并、不阻塞调用方、返回 None；若窗口已关（冷启动），
    本次同步落盘最新值（durable）后返回 None，保证“冷启动单次写”调用方
    视角立即可见（兼容既有 保存→load 同进程读）。latest 值胜出；窗口由
    周期兜底，自最近一次冷启动起 ≤ PERSIST_DEBOUNCE_SECS 必有新写。
    force=True：走同一有序原子落盘路径并完成 .bak 轮转后同步返回；成功
    返回 True、失败返回 False（不抛异常）。

    并发一致性：入队即 deepcopy 一致快照（锁内），序列化期间调用方改原
    dict 无影响；force 与合卷走同一通道、按任务 id 只留最新值。
    """
    if force:
        return _persist_force(task)
    return _persist_coalesce(task)


# ===================== T21 合卷落盘器（模块级） =====================
# 单 daemon writer 线程 + 每任务锁；按 task id 维护"最新待写 dict"；
# 最新值胜出；线程在首次脏写时懒启动。全部写盘异常在持久化层捕获并
# 输出机读日志（前缀 [persist]），绝不向 worker 调用栈抛异常。

import copy as _copy
import atexit as _atexit

_persistence_writer = persistence_service.PersistenceWriter(
    write_one=lambda task, force: _persist_write_one(task, force),
    debounce_secs=lambda: PERSIST_DEBOUNCE_SECS,
    max_wait_secs=lambda: PERSIST_MAX_WAIT_SECS,
    scope=lambda: TASK_ROOT,
)

# Compatibility aliases for the shared lock and mutable queue state.
_PERSIST_LOCK = _persistence_writer.lock
_PERSIST_IO_LOCK = _persistence_writer.io_lock
_PERSIST_PENDING = _persistence_writer.pending
_PERSIST_WINDOW = _persistence_writer.window
_PERSIST_WRITTEN = _persistence_writer.written
_PERSIST_WRITTEN_OK = _persistence_writer.written_ok
_PERSIST_STOP = _persistence_writer.stop
_PERSIST_COND = _persistence_writer.cond

_PERSIST_COMPAT_FIELDS = {
    "_PERSIST_SEQ": "seq",
    "_PERSIST_REPLACE_COUNT": "replace_count",
    "_PERSIST_THREAD": "thread",
    "_PERSIST_EXITING": "exiting",
}


def __getattr__(name):
    if name in _PERSIST_COMPAT_FIELDS:
        return getattr(_persistence_writer, _PERSIST_COMPAT_FIELDS[name])
    raise AttributeError(name)


_persist_log = _persistence_writer.log
_persist_snapshot = _persistence_writer.snapshot
_persist_ensure_writer = _persistence_writer.ensure_writer
_persist_coalesce = _persistence_writer.coalesce
_persist_force = _persistence_writer.force
_persist_wait_seq = _persistence_writer.wait_seq
_persist_writer_main = _persistence_writer.writer_main


_bak_rotate = task_storage._bak_rotate
control_observer = None


def _index_committed(task_id):
    observer = control_observer
    if observer is not None:
        observer.notify(TASK_ROOT, task_id)


_task_summaries = SummaryCache()


def load_task_summaries():
    return _task_summaries.rows(TASK_ROOT, _PERSIST_IO_LOCK, _load_task_path_locked, task_counts)


def _persist_write_one_locked(task, force):
    ok = task_storage.write_task(
        task, force, root=TASK_ROOT, path_for=task_file_path,
        log=_persist_log, rotate=_bak_rotate,
        schema_version=TASK_SCHEMA_VERSION)
    if ok:
        _persistence_writer.replace_count += 1
        _task_summaries.published(TASK_ROOT / (task["id"] + ".json"), task, task_counts)
        _index_committed(task["id"])
    return ok


def _persist_write_one(task, force):
    with _PERSIST_IO_LOCK:
        return _persist_write_one_locked(task, force)


def create_task(task):
    with _PERSIST_IO_LOCK:
        ok = task_storage.create_task(
            task, root=TASK_ROOT, exists=task_id_exists, log=_persist_log,
            schema_version=TASK_SCHEMA_VERSION)
        if ok:
            _task_summaries.published(TASK_ROOT / (task["id"] + ".json"), task, task_counts)
            _index_committed(task["id"])
        return ok


reset_persistence = _persistence_writer.reset
_persist_flush_on_exit = _persistence_writer.flush_on_exit


_atexit.register(_persist_flush_on_exit)


def _read_task_payload(path, expected_id):
    return task_storage._read_task_payload(
        path, expected_id, schema_version=TASK_SCHEMA_VERSION)


def _recover_task_from_backups(path, expected_id, main_reason, main_detail=None):
    recovered = task_storage._recover_task_from_backups(
        path, expected_id, main_reason, main_detail,
        read_payload=_read_task_payload, log=_persist_log)
    if recovered is not None:
        _index_committed(expected_id)
    return recovered


def _load_task_path_locked(path, expected_id):
    return task_storage.load_task_path(
        path, expected_id, read_payload=_read_task_payload,
        recover=_recover_task_from_backups, log=_persist_log)


def _load_task_path(path, expected_id):
    # Recovery must not race a writer rotating backups or a delete operation.
    with _PERSIST_IO_LOCK:
        return _load_task_path_locked(path, expected_id)


def load_tasks():
    return task_storage.load_tasks(root=TASK_ROOT, load_path=_load_task_path)


SCAN_SUFFIX_RE = re.compile(r"\s*[（(]\s*\d+\s*/\s*\d+\s*[）)]\s*$")


def scan_base_title(title):
    """去掉任务标题末尾的自动分片标记（n/N）作为逻辑库标题基名。"""
    text = str(title or "").strip()
    text = SCAN_SUFFIX_RE.sub("", text).strip()
    text = re.sub(r"\s*·\s*扫新\s*\d{4}-\d{2}-\d{2}\s*$", "", text)
    return text.strip()


def scan_group_key(channel, base_title, folder):
    """频道逻辑库键：频道 + 标题基名 + 文件夹。"""
    return (str(channel or "").strip(),
            str(base_title or "").strip(),
            str(folder or "").strip())


def scan_task_group_key(task, base_title):
    """Logical task identity; SMB spools are per-task and are not destinations.

    This grouping is informational only. The actual destination must still be
    verified through the desktop profile store before any delivery is allowed.
    """
    channel = task.get("channel")
    folder = task.get("folder")
    key = scan_group_key(channel, base_title, folder)
    if "smb_destination" not in task:
        return key
    destination = task.get("smb_destination")
    if (type(destination) is not dict or set(destination) != {"kind", "id", "subdir"}
            or destination.get("kind") != "smb"
            or type(destination.get("id")) is not str
            or re.fullmatch(r"smb-[a-f0-9]{64}", destination["id"]) is None):
        return (*key[:2], "invalid-smb", str(task.get("id") or ""))
    try:
        subdir = model_types.normalize_smb_subdir(destination.get("subdir"))
    except (TypeError, ValueError):
        return (*key[:2], "invalid-smb", str(task.get("id") or ""))
    if subdir != destination.get("subdir"):
        return (*key[:2], "invalid-smb", str(task.get("id") or ""))
    return (*key[:2], "smb", destination["id"], subdir)


def scan_group_info(task, tasks=None):
    """读取任务所属逻辑库并汇总水位、日期、已存在键。

    params.scan_base_title 优先，保证“· 扫新 YYYY-MM-DD”任务仍归属
    原逻辑库；否则从 channel_title 去掉（n/N）后缀。
    """
    tasks = list(tasks) if tasks is not None else load_tasks()
    params = task.get("params") or {}
    base_title = (str(params.get("scan_base_title") or "").strip()
                  or scan_base_title(task.get("channel_title")))
    channel = str(task.get("channel") or "").strip()
    folder = str(task.get("folder") or "").strip()
    params = dict(params or {})
    key = scan_task_group_key(task, base_title)

    group = []
    for candidate in tasks:
        cand_params = candidate.get("params") or {}
        cand_base = (str(cand_params.get("scan_base_title") or "").strip()
                     or scan_base_title(candidate.get("channel_title")))
        if scan_task_group_key(candidate, cand_base) == key:
            group.append(candidate)

    watermark_id = 0
    for item_task in group:
        watermark_id = max(
            watermark_id, int(item_task.get("last_msg_id") or 0))
        for ti in item_task.get("items") or []:
            if ti.get("src", SRC_CHANNEL) == SRC_CHANNEL:
                watermark_id = max(watermark_id, int(ti.get("msg") or 0))

    dated = {}
    channel_dates = []
    for item_task in group:
        for ti in item_task.get("items") or []:
            if ti.get("src", SRC_CHANNEL) != SRC_CHANNEL:
                continue
            date_text = str(ti.get("date") or "").strip()
            dated[int(ti.get("msg") or 0)] = date_text
            if date_text:
                channel_dates.append(date_text)
    date_from = dated.get(watermark_id, "")
    if not date_from and channel_dates:
        date_from = max(channel_dates)

    item_keys = set()
    content_keys = set()
    for item_task in group:
        for ti in item_task.get("items") or []:
            item_keys.add((ti.get("src", SRC_CHANNEL), ti["msg"]))
            if (content_key := task_application.scan_content_key(ti)) is not None:
                content_keys.add(content_key)

    return {
        "channel": channel,
        "base_title": base_title,
        "folder": folder,
        "key": key,
        "group": group,
        "group_size": len(group),
        "watermark_id": watermark_id,
        "date_from": date_from,
        "item_keys": item_keys,
        "content_keys": content_keys,
    }


def load_task(task_id):
    return task_storage.load_task(
        task_id, root=TASK_ROOT, load_path=_load_task_path)


def delete_task(task):
    deleted = _persistence_writer.delete(
        task["id"], lambda: task_storage.delete_task(
            task, io_lock=_PERSIST_IO_LOCK, path_for=task_file_path,
            log=_persist_log))
    if deleted:
        with _PERSIST_IO_LOCK:
            _task_summaries.discard(TASK_ROOT / (task["id"] + ".json"))
        _index_committed(task["id"])
    return deleted


# T23 启动对账（FR-10/AC-7）：对账允许自动变更的状态集合。
# downloading 仅是会话运行相位、正常路径从不持久化——出现在清单里即
# 崩溃残留（旧版/脏 JSON），无活动会话（由调用时机保证：会话启动前/
# 菜单入口均非运行期）一律回 pending。
RECONCILE_ACTIVE = frozenset(("downloading",))
# 反向补登：成品在且大小匹配时磁盘事实优先，未终态条目归 exists。
# skipped 是用户意图终态，两个状态变更集合都不含它（判定表 3/7 行）。
RECONCILE_PROMOTABLE = frozenset(("pending", "failed", "downloading"))


def _reconcile_artifacts(folder, ti, *, finished_ok, task=None):
    return reconcile_service.reconcile_artifacts(
        folder, ti, finished_ok=finished_ok, task=task, part_size=PART,
        default_source=SRC_CHANNEL, resume_identity=_resume_identity,
        read_resume_json=_read_resume_json, manifest_matches=_resume_manifest_matches,
        marker_payload=_resume_marker_payload)


def reconcile_task(task, *, promote_local=True):
    # A local spool file is not proof of publication on the selected SMB share.
    if task.get("smb_destination") is not None:
        promote_local = False
    return reconcile_service.reconcile_task(
        task, part_size=PART, done_statuses=DONE_STATUSES,
        active_statuses=RECONCILE_ACTIVE,
        promotable_statuses=RECONCILE_PROMOTABLE if promote_local else (),
        reconcile_artifacts=_reconcile_artifacts)


def task_counts(task: model_types.Task):
    c = {"total": len(task["items"]), "done": 0, "exists": 0,
         "pending": 0, "failed": 0, "skipped": 0,
         "total_bytes": 0, "done_bytes": 0}
    for ti in task["items"]:
        st = ti["status"]
        c[st] = c.get(st, 0) + 1
        sz = int(ti.get("size") or 0)
        if sz > 0:
            c["total_bytes"] += sz
            if st in ("done", "exists"):
                c["done_bytes"] += sz
    c["finished"] = c["done"] + c["exists"]
    c["unfinished"] = c["pending"] + c["failed"]
    return c


def doc_duration(doc):
    """从文档属性提取视频时长（秒），无则 0。"""
    for a in getattr(doc, "attributes", None) or []:
        if type(a).__name__ == "DocumentAttributeVideo":
            return int(getattr(a, "duration", 0) or 0)
    return 0


def make_task_item(record) -> model_types.TaskItem:
    m = record["msg"]
    return {
        "msg": m.id, "size": record["size"], "name": record["name"],
        "date": f"{m.date:%Y-%m-%d}", "status": "pending",
        "src": record.get("src", SRC_CHANNEL),
        "text": record.get("text", "") or "",
        # T61c：reply/album/fwd 外部命中时消息自身无正文，引用文本随条目
        # 落盘，否则编辑页与导出导入都会丢掉拟名依据（顶层键仍 7 个）
        "ref_text": _clip_ref_text(record.get("ref_text") or ""),
        "duration": doc_duration(record.get("doc")),
    }


def item_key(ti: model_types.TaskItem) -> tuple[str, int]:
    return (ti.get("src", SRC_CHANNEL), ti["msg"])


# ---------------- 大任务自动拆分 ----------------
SPLIT_TARGET_GB = 200      # 拆分后每片目标体积
SPLIT_TRIGGER_GB = 300     # 触发拆分的体积阈值
SPLIT_TRIGGER_COUNT = 300  # 与体积阈值同时满足的条数条件
SPLIT_MAX_ITEMS = 999      # 单任务条数硬上限（超过必拆）


def task_should_split(items):
    """是否需要自动拆分：条数>999 必拆；或条数>300 且总体积>300GB。
    只有一两个条目的任务永不拆（单个超大视频保持完整）。"""
    n = len(items)
    if n > SPLIT_MAX_ITEMS:
        return True
    if n > SPLIT_TRIGGER_COUNT and \
            sum(i.get("size", 0) for i in items) > SPLIT_TRIGGER_GB * 2**30:
        return True
    return False


def chunk_task_items(items):
    """按给定顺序贪心打包：每片不超过 200GB 且不超过 999 条。
    体积与条数两条上限同时生效——按 200GB 切完仍超 999 条的会继续切。
    单个视频本身超过 200GB 也不会被切开（该片即该视频）。"""
    target = SPLIT_TARGET_GB * 2**30
    chunks, cur, cur_sz = [], [], 0
    for it in items:
        size = it.get("size", 0)
        if cur and (cur_sz + size > target or len(cur) >= SPLIT_MAX_ITEMS):
            chunks.append(cur)
            cur, cur_sz = [], 0
        cur.append(it)
        cur_sz += size
    if cur:
        chunks.append(cur)
    return chunks


def build_task_dicts(channel, title, params, folder, items, stamp=None) -> list[model_types.Task]:
    """生成一个或按规则拆分后的多个任务字典；调用方负责 create_task。
    items 为已构造好的任务条目（make_task_item 的产物）。"""
    chunks = chunk_task_items(items) if task_should_split(items) else [items]
    total = len(chunks)
    if stamp is None:
        stamp = new_task_id()
    # A split task reserves the whole ID family, not just its unsuffixed base.
    # If a caller supplied a stale stamp, fall back to a fresh generated one.
    for _attempt in range(100):
        candidate_ids = [
            stamp if total == 1 else f"{stamp}_{n}"
            for n in range(1, total + 1)
        ]
        if not any(task_id_exists(tid) for tid in candidate_ids):
            break
        stamp = new_task_id()
    else:
        raise RuntimeError("无法为拆分任务分配不冲突的 ID")
    out = []
    for n, chunk in enumerate(chunks, 1):
        out.append({
            "id": stamp if total == 1 else f"{stamp}_{n}",
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "channel": channel,
            "channel_title": title if total == 1 else f"{title}（{n}/{total}）",
            "params": dict(params),
            "folder": folder,
            "items": chunk,
        })
    return out


def find_item(task: model_types.Task, key: tuple[str, int]) -> model_types.TaskItem | None:
    src, mid = key
    for ti in task["items"]:
        if ti["msg"] == mid and ti.get("src", SRC_CHANNEL) == src:
            return ti
    return None


def rename_task(task, title):
    title = (title or "").strip()
    if title:
        task["channel_title"] = title[:80]
        save_task(task, force=True)


def set_parallel(task, n):
    n = max(1, min(int(n), 8))
    task.setdefault("params", {})["parallel"] = n
    save_task(task, force=True)


# ---------------- 智能重命名（2.3） ----------------
NAME_MIN_LEN = 6       # 拟用新名主体最短字符数（不足视为无有效句）
NAME_CTX_MIN = 30      # 命中句扩句目标：前后文上下文至少 30 字（2.3 加大）
NAME_CTX_WIDE = 100    # 「更宽上下文命名」选项的扩句目标（2.3 追加开关）
NAME_MAX_LEN = 200     # 拟用新名主体最长字符数（2.3 加大；留余量给 (N) 与扩展名）
NAME_MAX_TOTAL = 240   # 落盘文件名总长上限（Windows 组件上限 255 内）
_NAME_SPLIT = re.compile(r"[。！？!?；;，,、\n\r\t ]+")
_NAME_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}")


def _split_name_stem(name):
    """文件名 → (stem, ext)；ext 含点且限 1..8 位字母数字，否则归入 stem。"""
    stem, ext = os.path.splitext(name or "")
    if ext and _NAME_EXT_RE.fullmatch(ext):
        return stem, ext
    return name or "", ""


def _name_segments(src_text):
    """句段偏移表（边界符之间，去空段）。"""
    parts, prev = [], 0
    for m in _NAME_SPLIT.finditer(src_text):
        parts.append((prev, m.start()))
        prev = m.end()
    parts.append((prev, len(src_text)))
    return [(s, e) for s, e in parts if e > s]


def smart_name_for(text, query, orig_name="", ref_text=None, wide=False):
    """关键词命中句 → 拟用新名（原扩展名保留）；无命中回退正文头部
    上下文；均无有效句返回 ""。

    规则：取首个命中词所在句（空格/句读断句）；向前后文扩句至上下文
    目标（宽窄两档：NAME_CTX_MIN / wide 时 NAME_CTX_WIDE）、过长以命中
    词为中心向句界收缩；无关键词命中（含无关键词）回退正文头部句块
    命名；非法字符走 safe_name 清洗；主体长度限 [NAME_MIN_LEN,
    NAME_MAX_LEN]。重名 (N) 后缀在落盘改名时解析（预览/登记阶段不
    预占）。单一 Python 实现，TUI/GUI/web 同源。
    """
    ctx = NAME_CTX_WIDE if wide else NAME_CTX_MIN
    includes, _ = parse_keywords(query)
    _stem, ext = _split_name_stem(orig_name)
    for src_text in (text or "", ref_text or ""):
        if not src_text:
            continue
        low = src_text.lower()
        hit = None
        for w in includes:
            i = low.find(w)
            if i >= 0 and (hit is None or i < hit[0]):
                hit = (i, i + len(w))
        if hit is None:
            continue
        hs, he = hit
        segs = _name_segments(src_text)
        if not segs:
            continue
        lo = hi = 0
        for i, (s, e) in enumerate(segs):
            if s <= hs and he <= e:
                lo = hi = i
                break
        else:
            lo = hi = min(range(len(segs)),
                          key=lambda i: abs(segs[i][0] - hs))
        # 扩句：上下文不足当前档目标（ctx）时左右交替逐句延伸（保前后文）
        grow_right = True
        while (segs[hi][1] - segs[lo][0]) < ctx:
            if grow_right and hi + 1 < len(segs):
                hi += 1
            elif lo > 0:
                lo -= 1
            elif hi + 1 < len(segs):
                hi += 1
            else:
                break
            grow_right = not grow_right
        s, e = segs[lo][0], segs[hi][1]
        # 收缩：过长以命中词为中心截窗，两侧尽量贴句界/空格
        if e - s > NAME_MAX_LEN:
            pad = max(0, (NAME_MAX_LEN - (he - hs)) // 2)
            s2 = max(s, hs - pad)
            e2 = min(e, s2 + NAME_MAX_LEN)
            s2 = max(s2, e2 - NAME_MAX_LEN)
            for m in _NAME_SPLIT.finditer(src_text, s2, hs):
                s2 = m.end()
            for m in _NAME_SPLIT.finditer(src_text, he, e2):
                e2 = m.start()
                break
            if e2 <= he or s2 >= hs:
                s2 = max(s, hs - pad)
                e2 = min(e, s2 + NAME_MAX_LEN)
            s, e = s2, e2
        raw = src_text[s:e].strip()
        raw = raw.strip(" ,，、:：;；-_—.。!！?？\"'“”‘’()（）[]【】")
        name = safe_name(raw, "").strip("_ ")
        if len(name) < NAME_MIN_LEN:
            continue
        return name[:NAME_MAX_LEN] + ext
    # 回退（2.3）：无关键词命中（含无关键词）→ 正文头部上下文命名。
    # 语义：拟用名只是候选（前端「是否重命名」勾选显式控制），静默空串
    # 会让整版「留空不改」不可用；正文头部句块是最稳的语义名。
    for src_text in (text or "", ref_text or ""):
        if not src_text:
            continue
        segs = _name_segments(src_text)
        if not segs:
            continue
        lo = hi = 0
        while hi + 1 < len(segs) and (segs[hi][1] - segs[lo][0]) < ctx:
            hi += 1
        raw = src_text[segs[lo][0]:segs[hi][1]][:NAME_MAX_LEN].strip()
        raw = raw.strip(" ,，、:：;；-_—.。!！?？\"'“”‘’()（）[]【】")
        name = safe_name(raw, "").strip("_ ")
        if len(name) >= NAME_MIN_LEN:
            return name[:NAME_MAX_LEN] + ext
    return ""


def _rename_on_disk(folder, cur, want):
    return file_service.rename_on_disk(
        folder, cur, want, split_name_stem=_split_name_stem,
        max_len=NAME_MAX_LEN, max_total=NAME_MAX_TOTAL)


def apply_item_rename(task, ti, new_name=None):
    return file_service.apply_item_rename(
        task, ti, new_name, safe_name=safe_name, split_name_stem=_split_name_stem,
        done_statuses=DONE_STATUSES, rename_on_disk=_rename_on_disk)


def apply_pending_rename(task, ti):
    if isinstance(task, dict) and "smb_destination" in task:
        return False
    return file_service.apply_pending_rename(
        task, ti, apply_item_rename=apply_item_rename)


def restore_item_names(task, keys):
    return file_service.restore_item_names(
        task, keys, find_item=find_item, rename_on_disk=_rename_on_disk)


_norm_dir = file_service._norm_dir


def plan_move_files(task, new_path):
    return file_service.plan_move_files(task, new_path, norm_dir=_norm_dir)


def _copy_file_chunked(src, dst_tmp, on_bytes):
    return file_service.copy_file_chunked(
        src, dst_tmp, on_bytes, chunk_size=MOVE_CHUNK)


def change_folder(task, new_path, move_files=False, progress=None):
    return file_service.change_folder(
        task, new_path, move_files, progress, norm_dir=_norm_dir,
        save_task=save_task, move_lock=_move_lock, moving_tasks=MOVING_TASKS,
        plan_move_files=plan_move_files, copy_file_chunked=_copy_file_chunked)


def set_item_status(task, key, status):
    """重置条目状态：pending=重新下载，skipped=永久跳过。"""
    ti = find_item(task, key)
    if ti is None or status not in ("pending", "skipped"):
        return False
    if ti.get("history_only") is True and file_service.history_conflict(task, [key], SRC_CHANNEL):
        return False
    model_types.transition_item(ti, status, cause="manual")
    ti.pop("error", None)
    save_task(task, force=True)
    return True


def set_items_status(task, keys, status):
    """批量修改条目状态，只写盘一次，返回修改数。"""
    if status not in ("pending", "skipped"):
        return 0
    ks = set(keys)
    if file_service.history_conflict(task, ks, SRC_CHANNEL):
        return 0
    n = 0
    for ti in task["items"]:
        if item_key(ti) in ks:
            model_types.transition_item(ti, status, cause="manual")
            ti.pop("error", None)
            n += 1
    if n:
        save_task(task, force=True)
    return n


def _commit_enrichment(snapshot, apply):
    # 网络请求返回时，原任务可能已编辑、扫新或完成补帧。仅在最新清单上补空值。
    tid = snapshot["id"]
    if get_active_session(tid) is not None:
        return
    with _PERSIST_IO_LOCK:
        current = load_task(tid)
        if current is None or current.get("channel") != snapshot.get("channel"):
            return
        if apply(current):
            # 已持有落盘锁，不能入队等待写线程。后续排队的用户变更仍优先。
            _persist_write_one_locked(current, True)


async def enrich_task_items(client, task):
    return await message_service.enrich_task_items(
        client, task, hooks=_message_hooks(), src_channel=SRC_CHANNEL,
        src_comment=SRC_COMMENT, flood_error=FloodWaitError, commit=_commit_enrichment)


def remove_items(task, keys):
    """从任务清单删除条目（不删本地文件），返回删除数"""
    ks = set(keys)
    before = len(task["items"])
    task["items"] = [
        ti for ti in task["items"] if item_key(ti) not in ks
    ]
    save_task(task, force=True)
    return before - len(task["items"])


def _rec_rank(r):
    """消息新旧排序键：日期优先，同日期取更大的消息 ID。"""
    m = r["msg"]
    return (m.date or None, m.id)


def dedup_records(records):
    """内容去重：文件名与视频大小都相同的两条消息，只保留最新的。
    保留首次出现的排列顺序，仅替换为更新的那条。"""
    best = {}
    order = []
    for r in records:
        k = (r["name"], r["size"])
        if k not in best:
            best[k] = r
            order.append(k)
        elif _rec_rank(r) > _rec_rank(best[k]):
            best[k] = r
    return [best[k] for k in order]


def append_records(task, records, status="pending"):
    """把扫描记录追加进任务。两层去重：
    1) 来源+消息ID 相同（重复扫描）
    2) 文件名+大小 与清单中某条相同（同视频两条消息）
    返回新增数。src==频道 的最大消息 ID 同时推进 last_msg_id；即使本批
    全部重复但水位前进，也以 force=True 持久化水位。"""
    exist = {item_key(ti) for ti in task["items"]}
    content = {value for ti in task["items"]
               if (value := task_application.scan_content_key(ti)) is not None}
    added = 0
    max_mid = 0
    for r in records:
        key = (r.get("src", SRC_CHANNEL), r["msg"].id)
        if r.get("src", SRC_CHANNEL) == SRC_CHANNEL:
            max_mid = max(max_mid, int(r["msg"].id))
        value = task_application.scan_content_key(r)
        if key in exist or value in content:
            continue
        ti = make_task_item(r)
        ti["status"] = status
        task["items"].append(ti)
        exist.add(key)
        if value is not None:
            content.add(value)
        added += 1
    old_watermark = int(task.get("last_msg_id") or 0)
    watermark_advanced = max_mid > old_watermark
    if watermark_advanced:
        task["last_msg_id"] = max_mid
    if added or watermark_advanced:
        save_task(task, force=True)
    return added


# ---------------- 下载执行（新建/续传共用） ----------------

class DownloadSession(session_runtime.DownloadSession):
    """Compatibility constructor; runtime owns session state and behavior."""

    def __init__(self, task, mon, loop):
        def policy():
            return session_runtime.BreakerPolicy(
                window_seconds=RETRY_BREAKER_WINDOW_SEC,
                threshold=RETRY_BREAKER_THRESHOLD,
                max_rounds=RETRY_BREAKER_MAX_ROUNDS,
                delays=RETRY_BREAKER_DELAYS,
            )

        hooks = session_runtime.SessionHooks(
            find_item=lambda *a, **kw: find_item(*a, **kw),
            save_task=lambda *a, **kw: save_task(*a, **kw),
            item_key=lambda *a, **kw: item_key(*a, **kw),
            task_counts=lambda *a, **kw: task_counts(*a, **kw),
            retry_log=lambda *a, **kw: _retry_log(*a, **kw),
            breaker_sleep=lambda *a, **kw: _BREAKER_SLEEP(*a, **kw),
        )
        super().__init__(task, mon, loop, policy=policy, hooks=hooks)

    @staticmethod
    def _hold_key(key, rec):
        return session_runtime.DownloadSession._hold_key(
            key, rec, default_source=SRC_CHANNEL)


# ---------------- T25 慢任务让路（FR-12；默认关——开关关时本段零实例化） ----------------

def _slow_yield_cfg(task):
    """任务级让路配置解析（每会话开始快照一次，运行中改任务文件
    不热生效——与 parallel 键现状一致）。task["params"] 四可选键是
    唯一配置入口（slow_yield/slow_yield_bps/slow_yield_win_sec/
    slow_yield_resume_sec）；缺省 enabled=0（关）：直接短路返回，
    不解析不打印其余键（默认态零行为变化/零新日志的解析面保障）。
    开启后非法/缺失值回落缺省（数值夹紧参照 load_acct_policy 范式，
    越界打印一行技术日志）。上限 max 恒源自模块常量 SLOW_YIELD_MAX
    （不提供任务级键，§2.1 红线钉死 params 仅四键）。"""
    raw = (task or {}).get("params") or {}
    if not isinstance(raw, dict):
        raw = {}
    try:
        on = int(raw.get("slow_yield", 0)) == 1
    except (TypeError, ValueError):
        on = False
    if not on:
        return {"enabled": 0}

    def _num(key, dflt, lo, hi):
        try:
            v = float(raw.get(key, dflt))
        except (TypeError, ValueError):
            print(f"[yield] params.{key} 非法，回退默认 {dflt}")
            return dflt
        if v < lo or v > hi:
            print(f"[yield] params.{key}={v} 越界 [{lo},{hi}]，夹紧")
            v = max(lo, min(v, hi))
        return v

    return {
        "enabled": 1,
        "bps": int(_num("slow_yield_bps", SLOW_YIELD_BPS,
                        1024, 100 * 1024 * 1024)),
        "win": _num("slow_yield_win_sec", SLOW_YIELD_WIN_SEC, 5.0, 300.0),
        "resume": _num("slow_yield_resume_sec", SLOW_YIELD_COOLDOWN_SEC,
                       5.0, 1800.0),
        "max": int(SLOW_YIELD_MAX),
    }


class SlowYieldManager:
    """T25 慢任务让路状态机（仅开启态随 run_download_session 生命周期
    存在；全部状态在实例内——不进 task JSON、不进 snapshot 结构、
    不发任何 WS 事件/reason）。每轮巡检（_YIELD_SLEEP 节拍，默认 1s）
    直接消费 Monitor 既有速度数据（mon._snapshot() 现刷新全部
    e["speed"]——窗口右端锚定当前时刻的现成语义——不另建测速器）：

      触发（三者与，§2.2）：
        1) 条目"下载中"且持续低速：低速 streak 满 win 秒（高速即清
           累计——单帧低速/短暂停顿不触发；"下载中"覆盖不足 0.8*win
           不判慢——参照 T51 cover 语义，避开启动爬坡）；
        2) sess.queue 非空（严格只看 queue，feeder 未读完但 queue 空
           不算）；
        3) 本会话该条目让路次数 < max 且不在让路冷却中。
      触发动作：ctl.pause.set()（复用 ItemCtl.pause→PauseFile→worker
        收场置 sess.paused 的既有半途暂停路径，与用户按 P 完全同
        一条路）；[yield] event=pause 机读行；槽位由 worker 收场释放，
        排队条目经 schedule 自然插队。
      恢复（两者与，§2.3）：冷却满 resume 秒且 queue 为空（冷却到期
        但 queue 非空→保持暂停继续等，每轮重查——恢复与触发条件天然
        互斥，无乒乓）→ sess._begin_resume(key, tail=True)：回
        sess.queue 尾（"排队尾"语义；入 resume_q 会前插抢在排队条目
        之前，故让路条目不走）。mon.restart 的 keep_done 语义照旧
        （parallel 分片续传保留、simple 丢弃）。
      边界：手动 pause/resume/remove 优先——条目不再呈现"已暂停"
        （被用户恢复）即让位：waiting 除名、让路计数保留、低速窗口
        从零重累计；条目落终态/被移除即除名；max 用尽后 event=
        exhausted、照常下载到底。
    单轮 tick 异常吞掉不炸循环（CancelledError 照常穿透拆除）；
    退出前打印 loop=exit 生命周期行（关态不启动 → 零 [yield] 行）。
    """

    def __init__(self, sess, cfg, interval=1.0):
        self.sess = sess
        self.mon = sess.mon
        self.cfg = cfg
        self.interval = float(interval)   # 巡检节拍（生产 1.0s）
        self._task = None
        self.streak = {}          # key -> 低速起始时刻（高速即除名）
        self.cover = {}           # key -> "下载中"连续覆盖秒
        self.yields = {}          # key -> 本会话让路次数（跨让路保留）
        self.waiting = {}         # key -> {"due": 冷却到期, "at": 让路时刻}
        self.last_skip = {}       # key -> 上次 skip_trigger 行时刻（10s 节流）
        self.exhausted_seen = set()   # key -> 本轮满窗已报 exhausted
        self.ticks = 0
        self._last = time.monotonic()   # 上轮巡检时刻（真实 dt 累计覆盖秒）

    # ---------- 生命周期（start/stop 与 T51 慢速采样同范式） ----------
    def start(self):
        self._task = asyncio.ensure_future(self._run())
        return self._task

    def stop(self):
        t = self._task
        self._task = None
        if t is not None and not t.done():
            t.cancel()

    async def _run(self):
        try:
            while True:
                await _YIELD_SLEEP(self.interval)
                try:
                    self._tick()
                except Exception:
                    pass           # 单轮异常吞掉：循环必须有界不炸
                self.ticks += 1
        except asyncio.CancelledError:
            raise
        finally:
            _yield_log(f"loop=exit task={self.sess.task_id} "
                       f"ticks={self.ticks} "
                       f"yields={sum(self.yields.values())}")

    # ---------- 单轮巡检 ----------
    def _tick(self):
        now = time.monotonic()
        # 眞实 dt：巡检节拍被测试缝压缩时覆盖秒不虚增（与 streak
        # 的时刻语义同源，均走 time.monotonic 真时）
        dt = max(0.0, min(now - self._last, self.interval * 3))
        self._last = now
        # 现刷新全部条目 e["speed"]（含窗口外样本清理/右端锚定语义，
        # 与渲染/GUI 快照共用同一函数——速度数据唯一来源）
        snap = self.mon._snapshot()
        q = getattr(self.sess, "queue", None)
        qn = len(q) if q is not None else 0
        active = set()
        for e in snap["active"]:
            key = e["key"]
            active.add(key)
            if key in self.waiting:
                continue           # 让路中短暂残留下载态：不累计
            self.cover[key] = self.cover.get(key, 0.0) + dt
            speed = e["speed"]
            if self.cover[key] < self.cfg["win"] * 0.8:
                # 覆盖不足（启动爬坡）不判慢；高速即清累计（照 T51）
                if speed >= self.cfg["bps"]:
                    self.streak.pop(key, None)
                self._skip(key, speed, qn, now)
                continue
            if speed >= self.cfg["bps"]:
                self.streak.pop(key, None)     # 抖动免疫：回高速清零
                continue
            since = self.streak.setdefault(key, now)
            held = now - since
            if held < self.cfg["win"]:
                self._skip(key, speed, qn, now)
                continue
            # ---- 条件 1 成立：检查条件 2（queue）与条件 3（上限）----
            if self.yields.get(key, 0) >= self.cfg["max"]:
                self._exhausted(key, speed, qn, held)
                continue
            if qn == 0:
                self._skip(key, speed, qn, now)
                continue
            self._trigger(key, speed, qn, now, held)
        # 让路等待中的条目：恢复 / 除名 / 让位
        for key, st in list(self.waiting.items()):
            e = self.mon.order.get(key)
            # 注意：“已暂停”同样置 e["final"]（mon.finish 既有语义），
            # 只有四种真终态（完成/已存在/失败/已跳过）与移除才除名
            if e is None or e.get("final") in (
                    "完成", "已存在", "失败", "已跳过"):
                # 终态/被移除：除名（让路计数与收割可见性保留在日志）
                self.waiting.pop(key, None)
                continue
            # 让位判据：三者全不成立才让位于外部处置（手动 resume/
            # 异常重入等重跑路径）：mon 已暂停 / sess.paused 存在 /
            # 让路时的 ctl 还在跑（→只是触发后 worker 收场中的短暂
            # 残留"下载中"帧，并非被外部恢复）
            still_yielding = (
                e["status"] == "已暂停"
                or key in self.sess.paused
                or self.sess.ctls.get(key) is st.get("ctl"))
            if not still_yielding:
                # 外部恢复：让位，计数保留、低速窗口从零重累计
                # （不发事件零打扰）；仅下一轮正常巡检重新观察
                self.waiting.pop(key, None)
                continue
            if now >= st["due"] and qn == 0:
                self.waiting.pop(key, None)
                self.sess._begin_resume(key, tail=True)
                _yield_log(
                    f"event=resume item=#{key[1]} speed_bps=0 "
                    f"win={int(now - st['at'])} queued={qn} "
                    f"count={self.yields.get(key, 0)}")
                print(f"[yield] #{key[1]} 让路冷却已满并等到队列空闲，"
                      f"自动恢复（回队尾，重新排队下载）")
        # 非活跃条目：低速累计/覆盖清零（等待让路中的不重算）
        for key in list(self.streak):
            if key not in active and key not in self.waiting:
                self.streak.pop(key, None)
        for key in list(self.cover):
            if key not in active and key not in self.waiting:
                self.cover.pop(key, None)

    # ---------- 边沿动作 ----------
    def _trigger(self, key, speed, qn, now, held):
        ctl = self.sess.ctls.get(key)
        if ctl is None:
            return                 # 条目已收场（终态竞态）：不触发
        ctl.pause.set()
        self.yields[key] = self.yields.get(key, 0) + 1
        # 记下让路时的 ctl 引用：区分“收场中”（同一 ctl 仍在跑）与
        # “已被外部恢复重跑”（新 worker 新 ctl）——让位判定的关键
        self.waiting[key] = {"due": now + self.cfg["resume"],
                             "at": now, "ctl": ctl}
        self.streak.pop(key, None)
        self.cover.pop(key, None)
        self.exhausted_seen.discard(key)
        _yield_log(
            f"event=pause item=#{key[1]} speed_bps={int(speed)} "
            f"win={int(held)} queued={qn} count={self.yields[key]}")
        print(f"[yield] #{key[1]} 持续低速（已连续 {int(held)}s 低于 "
              f"{human_speed(self.cfg['bps'])}），自动暂停让路"
              f"（第 {self.yields[key]}/{self.cfg['max']} 次，冷却 "
              f"{int(self.cfg['resume'])}s 后待队列空闲恢复）")

    def _skip(self, key, speed, qn, now):
        """低速监控中但触发条件未满足的状态行（覆盖不足/窗口未满/
        queue 空），≤1 行/10s/条目；win=当前低速已累计秒。"""
        if now - self.last_skip.get(key, 0.0) < 10.0:
            return
        self.last_skip[key] = now
        since = self.streak.get(key)
        held = int(now - since) if since is not None else 0
        _yield_log(
            f"event=skip_trigger item=#{key[1]} speed_bps={int(speed)} "
            f"win={held} queued={qn} count={self.yields.get(key, 0)}")

    def _exhausted(self, key, speed, qn, held):
        """上限用尽：同一满窗段一行，不再让路、照常下载到底。"""
        if key in self.exhausted_seen:
            return
        self.exhausted_seen.add(key)
        _yield_log(
            f"event=exhausted item=#{key[1]} speed_bps={int(speed)} "
            f"win={int(held)} queued={qn} "
            f"count={self.yields.get(key, 0)}")
        print(f"[yield] #{key[1]} 本会话已让路 {self.cfg['max']} 次"
              f"（上限），不再让路，照常下载到底")


# ---------------- T51 多账号池（AccountPool；TUI/GUI 唯一调度内核） ----------------

# 测试缝：模块级 client 工厂覆盖位（夹具注入伪工厂用；
# 生产路径保持 None，一律走真 Telethon 工厂）。
_CLIENT_FACTORY = None


class _ClientView(accounts_runtime._ClientView):
    def __init__(self, client, pool, acct, deny_convert=False):
        super().__init__(
            client, pool, acct, deny_convert,
            flood_error=lambda: FloodWaitError,
            private_names=lambda: PRIVATE_ERROR_NAMES)


class AccountPool(accounts_runtime.AccountPool):
    """Compatibility constructor; the independent account service owns state."""

    def __init__(self, event_cb=None, client_factory=None, policy=None):
        deps = accounts_runtime.AccountDependencies(
            load_policy=lambda *a, **kw: load_acct_policy(*a, **kw),
            alt_configured=lambda *a, **kw: alt_configured(*a, **kw),
            session_path=lambda *a, **kw: session_path_for(*a, **kw),
            load_config=lambda *a, **kw: load_config(*a, **kw),
            telegram_client=lambda *a, **kw: TelegramClient(*a, **kw),
            ask=lambda *a, **kw: ask(*a, **kw),
            sent_code_delivery=lambda *a, **kw: sent_code_delivery(*a, **kw),
            sent_code_hint=lambda *a, **kw: sent_code_hint(*a, **kw),
            paint=lambda *a, **kw: paint(*a, **kw),
            prompt_manual_api=lambda *a, **kw: prompt_manual_api(*a, **kw),
            validate_phone=lambda *a, **kw: validate_phone(*a, **kw),
            save_add_alt=lambda *a, **kw: save_accounts_add_alt(*a, **kw),
            save_remove_alt=lambda *a, **kw: save_accounts_remove_alt(*a, **kw),
            any_active=lambda *a, **kw: any_active(*a, **kw),
            alt_session_files=lambda *a, **kw: alt_session_files(*a, **kw),
            warm_sleep=lambda *a, **kw: _WARM_SLEEP(*a, **kw),
            warm_log=lambda *a, **kw: _wacct_log(*a, **kw),
            classify_error=lambda *a, **kw: classify_download_error(*a, **kw),
            human_speed=lambda *a, **kw: human_speed(*a, **kw),
            client_factory=lambda: _CLIENT_FACTORY,
            builtin_api_id=lambda: BUILTIN_API_ID,
            builtin_api_hash=lambda: BUILTIN_API_HASH,
            yellow=lambda: YELLOW,
            main_session_path=lambda: SESSION_PATH,
            hint_min_interval=lambda: ACCT_HINT_MIN_INTERVAL,
            cooldown_max=lambda: ACCT_COOLDOWN_MAX,
            warm_poll_sec=lambda: WARM_POLL_SEC,
            warm_hard_fail_max=lambda: WARM_HARD_FAIL_MAX,
            warm_unhealthy_backoff=lambda: WARM_UNHEALTHY_BACKOFF,
            warm_transient_backoff=lambda: WARM_TRANSIENT_BACKOFF,
            warm_transient_backoff_max=lambda: WARM_TRANSIENT_BACKOFF_MAX,
        )
        super().__init__(event_cb, client_factory, policy, deps=deps)


# 全部活动会话：task_id -> DownloadSession（不同任务独立，可并行）
ACTIVE_SESSIONS = {}

# T50 目录搬运中任务表：task_id 集合（TUI/GUI 共用，纯内存进程态，
# 不持久化）。change_folder(move_files=True) 进入即登记、finally 移出；
# open_download_session 在注册 ACTIVE_SESSIONS 之前的同步段检查拒绝
# （搬运中禁下载），GUI RPC/TUI 调用点反向检查 ACTIVE_SESSIONS
# （下载中禁搬）。
MOVING_TASKS = set()
_move_lock = threading.Lock()

# T49 终态墓碑：task_id -> (终态快照 dict, monotonic 时刻)。
# 会话结束后 3 秒内轮询（active_states）仍可见终态快照，前端能展示
# "完成/已中止/失败"；open 同 id 新会话时无条件清除（中止后立即可再继续）。
# 墓碑是只读快照，不参与控制（abort/item_action 仍只认 live 会话）。
SESSION_TOMBSTONES = {}
SESSION_TOMBSTONE_TTL = 3.0


_policy_pool = BoundedPool("download-policy", 2, 8)


async def _session_policy():
    import sqlite3
    from tvd_control import ControlError, ControlPlane

    plane = ControlPlane(DATA_DIR, schema_version=TASK_SCHEMA_VERSION)

    def read():
        return plane.policy() if plane.db.exists() else {}

    try:
        return await _policy_pool.run(read)
    except (Busy, ControlError, OSError, sqlite3.Error):
        # Keep legacy downloads usable, but never exceed a configured limit
        # we cannot currently read.
        print("[control] policy unavailable; using one slot")
        return {"max_parallel": 1}


def _application_dependencies(*, deliver_verified=None):
    # Bind one trusted session delivery without changing other application instances.
    from functools import partial
    download = (download_one if deliver_verified is None else
                partial(download_one, deliver_verified=deliver_verified))
    # A local spool is not proof of publication on its remote destination.
    reconcile = (reconcile_task if deliver_verified is None else
                 partial(reconcile_task, promote_local=False))
    return application_service.ApplicationDependencies(
        load_config=load_config,
        yield_config=_slow_yield_cfg,
        find_item=find_item,
        apply_pending_rename=apply_pending_rename,
        save_task=save_task,
        enable_vt=enable_vt,
        key_watch=KeyWatch,
        human=human,
        close_session=_close_session,
        reconcile_task=reconcile,
        record_key=_rec_key,
        pull_records=pull_records,
        describe_exception=describe_exception,
        retry_log=_retry_log,
        item_control=ItemCtl,
        client_view=_ClientView,
        refresh_record=refresh_record,
        download_one=download,
        yield_manager=SlowYieldManager,
        task_counts=task_counts,
        paint=paint,
        monitor=Monitor,
        session=DownloadSession,
        schedule_queue=download_scheduler.schedule,
        translate_keys=download_ui.translate_keys,
        show_summary=download_ui.show_summary,
        terminal_text=_tr,
        force_statuses=PERSIST_FORCE_STATUSES,
        terminal_phases=PHASE_TERMINAL,
        red=RED,
        default_source=SRC_CHANNEL,
        account_unavailable=AccountUnavailable,
        account_denied=AccountDenied,
        main_account=ACCT_MAIN,
        alt_account=ACCT_ALT,
        account_marks=ACCT_MARK,
        active_sessions=ACTIVE_SESSIONS,
        moving_tasks=MOVING_TASKS,
        tombstones=SESSION_TOMBSTONES,
        tombstone_ttl=SESSION_TOMBSTONE_TTL,
        requires_remote_delivery=deliver_verified is not None,
        scheduling_policy=_session_policy,
    )


def get_active_session(task_id):
    """Compatibility service lookup for a live session."""
    return ACTIVE_SESSIONS.get(task_id)


def is_task_active(task_id):
    return task_id in ACTIVE_SESSIONS


def is_task_moving(task_id):
    return task_id in MOVING_TASKS


def any_task_moving():
    return bool(MOVING_TASKS)


def get_session_tombstone(task_id):
    return SESSION_TOMBSTONES.get(task_id)


def active_states():
    return application_service.active_states(deps=_application_dependencies())


def any_active():
    return application_service.any_active(deps=_application_dependencies())


def _rec_key(it):
    return application_service.record_key(it, default_source=SRC_CHANNEL)


def build_planned(task, todo, lazy_statuses):
    return application_service.build_planned(
        task, todo, lazy_statuses, deps=_application_dependencies())


async def open_download_session(client, task, planned, parallel, *, gui=None,
                                lazy_statuses=None, phase_cb=None,
                                pool=None, event_cb=None):
    return await application_service.open_download_session(
        client, task, planned, parallel, gui=gui, lazy_statuses=lazy_statuses,
        phase_cb=phase_cb, pool=pool, event_cb=event_cb,
        deps=_application_dependencies())


async def _close_session(task_id, phase, detail, error=""):
    return await application_service.close_session(
        task_id, phase, detail, error, deps=_application_dependencies())


async def run_download_session(client, task, sess, *, gui=None,
                               lazy_statuses=None, delivery_resolver=None):
    deliver = None
    try:
        task_id = task["id"]
        if not isinstance(task_id, str) or not task_id or task_id != sess.task_id:
            raise ValueError("session/task mismatch")
        if task.get("smb_destination") is not None:
            if getattr(sess, "task", None) is not task:
                raise ValueError("session/task mismatch")
            from tvd_smb_task_delivery import check_scan_delivery, is_local_folder
            check_scan_delivery(task, getattr(sess, "smb_delivery", None))
            folder = pathlib.Path(task["folder"]).expanduser()
            resolved = folder.resolve()
            if (not folder.is_absolute() or resolved.name != task_id
                    or resolved.parent.name != "smb-spool"
                    or not is_local_folder(folder)):
                raise ValueError("spool_identity_mismatch")
            root = pathlib.Path(
                get_download_root(load_config())
            ).expanduser().resolve()
            try:
                folder.resolve().relative_to(root)
                inside_download_root = True
            except ValueError:
                inside_download_root = False
            if inside_download_root:
                raise ValueError("spool_inside_download_root")
            prebound = getattr(sess, "smb_delivery", None)
            if prebound is not None:
                if not callable(prebound):
                    raise TypeError("invalid delivery")
                deliver = prebound
            elif delivery_resolver is not None:
                deliver = delivery_resolver(task_id)
            if not callable(deliver):
                raise ValueError("missing verified delivery")
        elif delivery_resolver is not None:
            # This callable is injected at trusted startup, not supplied by RPC
            # or imported tasks. Only enrolled tasks may resolve a delivery.
            deliver = delivery_resolver(task_id)
            if deliver is not None and not callable(deliver):
                raise TypeError("invalid delivery")
    except (KeyError, OSError, ValueError, TypeError, ImportError):
        error = "Selected SMB destination is unavailable."
        await _close_session(sess.task_id, "error", error, error)
        return {"status": "error", "error": error, "counters": {}}
    return await application_service.run_download_session(
        client, task, sess, gui=gui, lazy_statuses=lazy_statuses,
        deps=_application_dependencies(deliver_verified=deliver))


def _tui_phase(detail):
    """Translate phase labels for the terminal only. Never change stored state."""
    phase, separator, note = detail.partition(" · ")
    wait = re.fullmatch(r"等待 (\d+)s(?:（(\d+) 项）)?", note)
    if wait:
        seconds, count = wait.groups()
        note = (_tr("等待 {0}s（{1} 项）", seconds, count)
                if count else _tr("等待 {0}s", seconds))
    elif note:
        note = " · ".join(_terminal_note(part) for part in note.split(" · "))
    return _tr(phase) + separator + note


def _terminal_note(note):
    """Translate known progress fields without formatting server or file text."""
    for pattern, template in _TERMINAL_FIELDS:
        match = pattern.fullmatch(note)
        if match:
            return _tr(template, *match.groups())
    return _tr(note) if note in _TERMINAL_NOTES else note


_TERMINAL_NOTES = frozenset({
    "未完成视频可随时继续", "已取消", "网络断开，等待自动恢复", "引用已刷新",
    "没有可下载条目", "核对原视频",
})
_TERMINAL_FIELDS = (
    (re.compile(r"需要约 (\d+(?:\.\d+)? [MG]B)，剩余 (\d+(?:\.\d+)? [MG]B)"), "需要约 {0}，剩余 {1}"),
    (re.compile(r"重置 (\d+) 条，补登 (\d+) 条，清理分片工件 (\d+) 个"), "重置 {0} 条，补登 {1} 条，清理分片工件 {2} 个"),
    (re.compile(r"已取 (\d+)/(\d+) 条"), "已取 {0}/{1} 条"),
    (re.compile(r"已取 (\d+) 条，开始下载"), "已取 {0} 条，开始下载"),
    (re.compile(r"等待服务器 (\d+)s"), "等待服务器 {0}s"),
    (re.compile(r"已用 (\d+)s"), "已用 {0}s"),
    (re.compile(r"补帧 (\d+)/(\d+)"), "补帧 {0}/{1}"),
)


def _tui_phase_cb():
    """TUI 默认阶段回调（§3.8）：进入每阶段 print 一行（paint 着色，
    根据终端语言展示 phase_text，不改变 GUI/WS 内容）；flood_wait 倒计时
    每秒一行递减。GUI 模式不安装（无控制台输出面板）。
    签名为 open_download_session 的 6 参 phase_cb 契约（snap 不消费）。"""
    last = [None]

    def cb(task_id, phase, detail, index, total, snap=None):
        if phase != last[0] or phase == "flood_wait":
            last[0] = phase
            print(paint(f"〔{_tui_phase(detail)}〕", CYAN))

    return cb


async def execute_downloads(client, task, todo, parallel, gui=None,
                            lazy_statuses=None, pool=None, event_cb=None):
    """下载 todo（含消息对象的记录），每完成一个就把状态写回任务清单。

    T49 起为薄包装：build_planned -> open_download_session ->
    run_download_session（同一下载内核，GUI/TUI 无第二套循环）。
    返回 {"status": "done"|"aborted"|"error", "error": str,
    "counters": {...}}；重复启动返回 aborted 等价语义（TUI 行为不变）。

    - 已完成/已存在的成品：download_one 内部按大小跳过，不重下
    - 下到一半的：.dl + .partN.done 分片级续传，只下没下完的分片
    - 暂停：立即停在断点并释放槽位，队列里下一个视频马上开始，可随时恢复
    - 关机/强杀：清单里仍为 pending 的，重启继续即可
    gui 非空：GUI 模式（无控制台按键/无交互输入），控制走 DownloadSession。
    lazy_statuses 非空：边读边下模式（todo 可为空），按状态筛选清单，
    消息分批从服务器拉取，取到即排队开下，不再一次性等完全部消息。
    pool/event_cb（T51，可选）：透传 open_download_session（账号池与
    acct_hint 出口）；不传即现状单主号行为，既有夹具零改。
    execute_downloads 走 TUI 下载路径（GUI 的 start_download/resume_task
    直接 open+run 并自带 pool 参数）。
    """
    planned = build_planned(task, todo, lazy_statuses)
    phase_cb = _tui_phase_cb() if gui is None else None
    sess = await open_download_session(
        client, task, planned, parallel, gui=gui,
        lazy_statuses=lazy_statuses, phase_cb=phase_cb,
        pool=pool, event_cb=event_cb,
    )
    if sess is None:
        return {"status": "aborted",
                "error": "该任务已有下载会话，忽略重复启动",
                "counters": {}}
    sess.queue_source = todo        # 非 lazy 模式的内存记录（run 入队用）
    return await run_download_session(
        client, task, sess, gui=gui, lazy_statuses=lazy_statuses,
    )


async def pull_records(client, task, statuses, progress=None, mon=None):
    from contextlib import aclosing
    async with aclosing(message_service.pull_records(
            client, task, statuses, progress, mon,
            hooks=_message_hooks(), src_channel=SRC_CHANNEL,
            src_comment=SRC_COMMENT, flood_error=FloodWaitError)) as records:
        async for record in records:
            yield record


async def fetch_records(client, task, statuses):
    return await message_service.fetch_records(
        client, task, statuses, hooks=_message_hooks(), src_channel=SRC_CHANNEL,
        src_comment=SRC_COMMENT, flood_error=FloodWaitError)


# ---------------- 终端 UI 基础设施（无第三方依赖） ----------------

def _supports_color():
    try:
        if os.environ.get("NO_COLOR"):
            return False
        return bool(sys.stdout.isatty())
    except Exception:
        return False


USE_COLOR = _supports_color()


def _esc(code):
    return f"\033[{code}m" if USE_COLOR else ""


RESET = _esc(0)
BOLD = _esc(1)
DIM = _esc(2)
RED = _esc(31)
GREEN = _esc(32)
YELLOW = _esc(33)
BLUE = _esc(34)
MAGENTA = _esc(35)
CYAN = _esc(36)
GRAY = _esc(90)
BR_CYAN = _esc(96)


def paint(text, *styles):
    if not styles or not USE_COLOR:
        return str(text)
    # T56 Bug2 防御：过滤 None 样式（历史 bug：ready 行传 None 位置参数
    # 导致 join 抛 TypeError；现在即使再传 None 也不炸）
    return "".join(s for s in styles if s) + str(text) + RESET


def clear_screen():
    if USE_COLOR:
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()


def term_size():
    try:
        w, h = os.get_terminal_size()
        return max(20, w), max(8, h)
    except Exception:
        return 80, 24


def hr(ch="─", color=None):
    w = term_size()[0]
    line = (ch * w)[:w]
    print(paint(line, color) if color else line)


def title_bar(title, sub=""):
    w = term_size()[0]
    # Reserve one terminal cell at the right edge to avoid automatic wraps.
    # Measure unstyled text in display cells, including full-width characters.
    sub = trunc_width(sub, w - 7)
    room = w - disp_width(sub) - (4 if sub else 3)
    label = trunc_width(" ".join(title.splitlines()), room)
    head = paint(" " + label + " ", BOLD, BR_CYAN)
    if sub:
        pad = w - disp_width(label) - disp_width(sub) - 3
        print(head + " " * pad + paint(sub, DIM))
    else:
        print(head)


def _tui_prompt(prompt):
    return prompt + (": " if _language.get() == "en" else "：")


def ask(prompt, default=""):
    suffix = _tr("（回车={0}）", default) if default else ""
    try:
        raw = input(_tui_prompt(prompt + suffix)).strip()
    except EOFError:
        return default
    return raw if raw else default


def ask_int(prompt, default=0, lo=None, hi=None):
    dflt = str(default) if default else ""
    for _ in range(3):
        raw = ask(prompt, dflt)
        try:
            v = int(raw)
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                raise ValueError
            return v
        except ValueError:
            print(paint(_tr(" 请输入有效数字"), YELLOW))
    return default


def ask_yesno(prompt, default_no=True):
    return ask(prompt, "n" if default_no else "y").lower().startswith("y")


def pause(msg="按回车键继续 …"):
    try:
        input(_tr(msg))
    except EOFError:
        pass


def choose_menu(title, options, prompt="请选择", *, invalid="选择无效"):
    """options: [(key, 标签, 是否可用)]；返回所选 key，无效返回 None。"""
    print()
    if title:
        print(paint(title, BOLD))
    for key, label, enabled in options:
        line = f"  [{key}] {label}"
        print(line if enabled else paint(line, DIM))
    try:
        raw = input(_tui_prompt(_tr(prompt))).strip()
    except EOFError:
        return None
    for key, _label, enabled in options:
        if enabled and raw == str(key):
            return key
    print(paint(" " + _tr(invalid), YELLOW))
    return None


def paged_view(title, rows, page_mark=""):
    """rows: [(行文本)]，自动按终端高度分页；n/p 翻页，q/回车 返回。"""
    if not rows:
        print(paint(_tr("\n 没有条目"), DIM))
        return
    per = max(3, term_size()[1] - 7)
    pages = (len(rows) + per - 1) // per
    page = 0
    while True:
        clear_screen()
        sub = _tr("{0} 第{1}/{2}页", page_mark, page + 1, pages).strip()
        title_bar(title, sub)
        start = page * per
        for i, line in enumerate(rows[start:start + per], start + 1):
            print(f"{i:>4} {line}")
        nav = []
        if page > 0:
            nav.append(_tr("n=上一页"))
        if page < pages - 1:
            nav.append(_tr("p=下一页"))
        nav.append(_tr("q=返回"))
        print(paint("  " + "  ".join(nav), DIM))
        try:
            raw = input(_tr("选择：")).strip().lower()
        except EOFError:
            return
        if raw in ("q", ""):
            return
        if raw == "n" and page > 0:
            page -= 1
        elif raw == "p" and page < pages - 1:
            page += 1


# ---------------- 菜单 ----------------

STATUS_COLOR = {"done": GREEN, "exists": GREEN, "pending": YELLOW,
                "failed": RED, "skipped": GRAY}
FILTER_GROUPS = [
    ("1", "全部", None), ("2", "已完成", DONE_STATUSES),
    ("3", "未下载", ("pending",)), ("4", "失败", ("failed",)),
    ("5", "跳过", ("skipped",)),
]


def _detail_row(ti, width):
    color = STATUS_COLOR.get(ti["status"], None)
    mark = paint(_tr("仅记录") if ti.get("history_only") is True and ti["status"] in DONE_STATUSES
                 else STATUS_MARK.get(ti["status"], "?"), color)
    src = paint(_tr(ti["src"]), MAGENTA) if ti.get("src") == SRC_COMMENT else "  "
    dur = ti.get("duration") or 0
    dur_s = f"{dur // 60}:{dur % 60:02d}" if dur else "  -- "
    left = (f"{mark} {src} #{ti['msg']}  {ti.get('date', '')}  "
            f"{dur_s}  {human(ti['size']):>9}  ")
    name = trunc_width(ti["name"], max(10, width - disp_width(left) - 2))
    line = left + name
    if ti["status"] == "failed" and ti.get("error"):
        line += paint("  ✗" + trunc_width(ti["error"], 40), RED)
    return line


def filtered_items(task, statuses):
    if statuses is None:
        return list(task["items"])
    return [ti for ti in task["items"] if ti["status"] in statuses]


def show_task_detail(task):
    """带状态筛选 + 分页的视频明细，交互与 GUI 筛选标签对应。"""
    while True:
        c = task_counts(task)
        counts = {"全部": c["total"], "已完成": c["finished"],
                  "未下载": c["pending"], "失败": c["failed"],
                  "跳过": c["skipped"]}
        opts = [(k, _tr("{0}（{1}）", _tr(label), counts[label]), True)
                for k, label, _st in FILTER_GROUPS]
        opts.append(("0", _tr("返回上级"), True))
        key = choose_menu(_tr("视频明细 — 选择筛选"), opts)
        if key in (None, "0"):
            return
        statuses = next(st for k, _lb, st in FILTER_GROUPS if k == key)
        label = next(lb for k, lb, _st in FILTER_GROUPS if k == key)
        items = filtered_items(task, statuses)
        rows = [_detail_row(ti, term_size()[0]) for ti in items]
        paged_view(f"{task['channel_title']} · {_tr(label)}", rows)


def _choose_acct_pref(pool):
    """只在已配置小号时询问，返回本次批次的账号偏好。"""
    if pool is None or not pool._alt_lazy_ok():
        return None
    raw = ask(_tr("本任务使用账号 1=自动（默认） 2=主号 3=小号"), "1").strip()
    return {"1": "auto", "2": "main", "3": "alt1"}.get(raw, "auto")


def _ask_acct_pref(pool, task):
    """续传时更新已有任务。无小号时保留已保存的偏好。"""
    pref = _choose_acct_pref(pool)
    if pref is None:
        return
    params = task.setdefault("params", {})
    if pref in ("main", "alt1"):
        params["acct_pref"] = pref
        save_task(task, force=True)
    elif "acct_pref" in params:
        params.pop("acct_pref", None)
        save_task(task, force=True)


async def resume_flow(client, task, statuses, pool=None):
    """statuses=('pending','failed') 继续全部；=('failed',) 只重试失败。"""
    n_sel = sum(1 for ti in task["items"] if ti["status"] in statuses)
    if not n_sel:
        print(paint(_tr(" 没有需要下载的视频"), DIM))
        return
    stored_par = int(task.get("params", {}).get("parallel") or 1)
    parallel = ask_int(_tr("同时下载几路（1-8）"), stored_par, 1, 8)
    _ask_acct_pref(pool, task)          # T51：已配置 alt 才问

    print(_tr("\n开始下载：共 {0} 个视频，将分批从服务器核对信息，读到即下 …", n_sel))
    result = await execute_downloads(client, task, [], parallel,
                                     lazy_statuses=statuses, pool=pool,
                                     event_cb=(_tui_acct_cb()
                                               if pool is not None else None))
    if isinstance(result, dict) and result.get("status") == "error":
        print(paint(_tr(" 下载失败：{0}", result.get('error', '')), RED))
    pause()


def _open_path(p):
    """跨平台“用系统默认方式打开”文件/目录；成功返回 True。"""
    try:
        if sys.platform == "win32":
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
        return True
    except Exception:
        return False


def _pick_items(task):
    """条目管理：先选范围 → 浏览分页明细 → 输入编号；返回选中的 key 列表。"""
    groups = {"1": (None, _tr("全部条目")), "2": (("pending", "failed"), _tr("未下载/失败")),
              "3": (("pending",), _tr("未下载")), "4": (("failed",), _tr("失败")),
              "5": (("skipped",), _tr("跳过"))}
    opts = [(k, label, True) for k, (_st, label) in groups.items()]
    opts.append(("0", _tr("取消"), True))
    key = choose_menu(_tr("条目管理 — 先选范围"), opts)
    if key in (None, "0"):
        return []
    statuses, label = groups[key]
    items = filtered_items(task, statuses)
    if not items:
        print(paint(_tr(" 该范围没有条目"), DIM))
        return []
    rows = [_detail_row(ti, term_size()[0]) for ti in items]
    paged_view(f"{task['channel_title']} · {_tr(label)}", rows)
    raw = ask(_tr("输入要操作的编号（如 1,3,5-8）"))
    if not raw or raw.lower() == "q":
        return []
    try:
        idxs = parse_excludes(raw, len(items))
    except ValueError:
        print(paint(_tr("编号无效，请输入 1 至 {0} 的编号或范围，输入 q 取消", len(items)), RED))
        return []
    return [item_key(items[i - 1]) for i in idxs]


async def item_manage_flow(client, task):
    keys = _pick_items(task)
    if not keys:
        return
    opts = [
        ("1", _tr("标记为待下载（重新下载）"), True),
        ("2", _tr("标记为跳过"), True),
        ("3", _tr("从任务清单移除（保留文件）"), True),
        ("4", _tr("从清单移除并删除本地文件"), True),
        ("5", _tr("打开所选文件"), True),
        ("0", _tr("取消"), True),
    ]
    act = choose_menu(_tr("对 {0} 个条目执行", len(keys)), opts)
    if act in (None, "0"):
        return
    if act == "1":
        print(_tr("已修改 {0} 个", set_items_status(task, keys, 'pending')))
    elif act == "2":
        print(_tr("已修改 {0} 个", set_items_status(task, keys, 'skipped')))
    elif act == "3":
        print(_tr("已移除 {0} 个条目", remove_items(task, keys)))
    elif act == "4":
        if not ask_yesno(_tr("将同时删除本地文件，确定移除所选条目？"), True):
            print(paint(_tr(" 已取消"), DIM))
        else:
            n = file_service.remove_task_media(
                task, keys, item_key=item_key, remove_items=remove_items)
            print(_tr("已移除 {0} 个条目并删除文件", n))
    elif act == "5":
        n = 0
        for ti in task["items"]:
            if item_key(ti) in keys:
                try:
                    p = taskport.resolve_item_path(
                        task["folder"], ti["name"])
                except ValueError:
                    continue
                if p.exists() and _open_path(str(p)):
                    n += 1
        print(_tr("已尝试打开 {0} 个文件", n))
    pause()


def _tui_move_progress():
    """T50 目录搬运 TUI 进度打印器（闭包捕获节流状态）。
    文件开始帧打印 [i/n] 文件名（i 从 1 起）；跨卷分块期间按 ≥0.2s
    节流追加字节拍 [i/n] 名 已搬/总。回调异常全部吞掉。"""
    st = {"name": None, "i": 0, "t": 0.0}

    def _fmt(n):
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
            n /= 1024
        return f"{n}B"

    def _cb(done, total, bytes_done, bytes_total, name):
        try:
            if not name:
                return
            now = time.monotonic()
            if name != st["name"]:          # 新文件开始
                st["name"] = name
                st["i"] = done + 1
                st["t"] = now
                print(f"[{st['i']}/{total}] {name[:80]}")
                return
            if now - st["t"] >= 0.2:         # 同一文件内字节拍（跨卷分块）
                st["t"] = now
                print(f"[{st['i']}/{total}] {name[:80]}"
                      f"  {_fmt(bytes_done)}/{_fmt(bytes_total)}")
        except Exception:
            pass

    return _cb


async def task_edit_flow(client, task):
    remote = "smb_destination" in task
    while True:
        cur_par = int(task.get("params", {}).get("parallel") or 1)
        opts = [
            ("1", _tr("修改显示名称：{0}", task['channel_title']), True),
            ("2", _tr("修改默认并行：{0} 路", cur_par), True),
            ("3", _tr("SMB 保存位置已锁定") if remote else
             _tr("修改保存目录：{0}", task['folder']), not remote),
            ("0", _tr("返回"), True),
        ]
        key = choose_menu(_tr("任务设置"), opts)
        if key in (None, "0"):
            return
        if key == "1":
            rename_task(task, ask(_tr("新的显示名称"), task["channel_title"]))
        elif key == "2":
            set_parallel(task, ask_int(_tr("默认并行路数（1-8）"), cur_par, 1, 8))
        elif key == "3" and not remote:
            newp = ask(_tr("新保存目录（绝对路径）"), task["folder"])
            move = ask_yesno(_tr("把已下载文件一起搬过去"), False)
            if task["id"] in ACTIVE_SESSIONS:
                print(paint(_tr(" 该任务正在下载中，无法移动目录"), YELLOW))
            else:
                r = None
                try:
                    if move:
                        r = change_folder(task, newp, True,
                                          progress=_tui_move_progress())
                    else:
                        r = change_folder(task, newp, False)
                except Exception as e:
                    print(paint(_tr(" 修改失败：{0}: {1}", type(e).__name__, e), YELLOW))
                    print(paint(_tr(" 未修改"), DIM))
                if r is not None:
                    if r.get("ok"):
                        if r.get("unchanged"):
                            print(_tr("目录未变化"))
                        else:
                            if move and r.get("skipped"):
                                print(paint(
                                    _tr("（{0} 个文件已在目标目录，自动跳过）", len(r['skipped'])), DIM))
                            print(_tr("已修改"))
                    else:
                        print(paint(_tr(" 移动失败：") + r.get("error", ""),
                                    YELLOW))
                        if r.get("moved"):
                            print(paint(
                                _tr("（已搬 ") + str(len(r["moved"])) + _tr(" 个：")
                                + _tr("、").join(r["moved"][:8])
                                + ("…" if len(r["moved"]) > 8 else "") + _tr("）"),
                                DIM))
                        for fn in r.get("pending") or []:
                            print(paint(_tr("  未搬：") + fn, YELLOW))
                        print(_tr("可再次执行，已存在文件自动跳过"))
                        print(paint(_tr(" 未修改"), DIM))
        pause()


async def task_menu(client, task, pool=None):
    remote = "smb_destination" in task
    r = reconcile_task(task)
    if r["changed"]:
        save_task(task, force=True)
        notes = []
        if r["reset"]:
            notes.append(_tr("{0} 条缺失/不符已重置为未下载", r['reset']))
        if r["promote"]:
            notes.append(_tr("{0} 条磁盘已有补记为已存在", r['promote']))
        if r["markers"] or r["stale_work"]:
            notes.append(_tr("残留分片工件已清理"))
        print(paint(_tr("（对账：{0}）", _tr("，").join(notes)), YELLOW))

    while True:
        c = task_counts(task)
        clear_screen()
        title_bar(f"{task['channel_title']}  @{task['channel']}",
                  _tr("{0}/{1} 完成", c['finished'], c['total']))
        print(paint(_tr(" 创建 {0}    未下载 {1}，失败 {2}，跳过 {3}",
            task['created'],
            c['pending'],
            c['failed'],
            c['skipped']), DIM))
        opts = [
            ("1", _tr("继续未完成（{0}）", c['unfinished']), bool(c["unfinished"])),
            ("2", _tr("仅重试失败（{0}）", c['failed']), bool(c["failed"])),
            ("3", _tr("查看视频明细"), True),
            ("4", _tr("条目管理（状态/删除/打开）"), True),
            ("5", _tr("任务设置（改名/并行）") if remote else
             _tr("任务设置（改名/并行/目录）"), True),
            ("6", _tr("追加视频"), True),
            ("7", _tr("打开 SMB 本地暂存目录") if remote else
             _tr("打开下载目录"), True),
            ("8", _tr("删除任务记录（保留视频）"), True),
            ("0", _tr("返回上级"), True),
        ]
        key = choose_menu(_tr("请选择操作"), opts)
        try:
            if key == "0":
                return
            elif key == "1":
                await resume_flow(client, task, ("pending", "failed"),
                                  pool=pool)
            elif key == "2":
                await resume_flow(client, task, ("failed",), pool=pool)
            elif key == "3":
                show_task_detail(task)
            elif key == "4":
                await item_manage_flow(client, task)
            elif key == "5":
                await task_edit_flow(client, task)
            elif key == "6":
                await append_flow(client, task)
            elif key == "7":
                if not _open_path(task["folder"]):
                    print(paint(_tr(" 目录不存在"), YELLOW))
                pause()
            elif key == "8":
                if ask_yesno(_tr("确定删除任务记录？视频文件保留"), True):
                    if delete_task(task):
                        return
                    print(paint(_tr(" 任务记录删除失败，请检查权限后重试"), RED))
                    pause()
        except Exception as e:
            print(paint(_tr("\n 操作中断：{0}: {1}", type(e).__name__, str(e)[:120]), RED))
            pause()


LOGOUT_BUSY_TEXT = "有下载任务正在进行，请先中止下载后再退出登录。"


async def logout_flow(client, pool=None):
    """退出登录（T55：TUI 与 GUI logout() 语义统一）。

    - busy 拒绝：ACTIVE_SESSIONS / MOVING_TASKS 非空时提示先停止
      （沿用 GUI busy 文案）并返回 False；
    - 确认后：Telegram log_out（异常时 disconnect 兜底）→ 池清理
      （shutdown_alts 断小号连接/清运行态——复用 T51 函数，小号
      session 文件/配置保留；shutdown_main_state 清池内主号态）
      → 删主号 session 两文件（既有清理逻辑，与 GUI
      _remove_session_files 同一文件集）→ cfg 清 phone；
    - 返回 True 表示已登出，**不再 SystemExit**：调用方（settings_
      menu/main_menu/run）向上冒泡回到登录入口，可重新 send_code
      登录；退出程序仍只由菜单项 0 承担。
    """
    if ACTIVE_SESSIONS or MOVING_TASKS:
        print(paint(" " + _tr(LOGOUT_BUSY_TEXT), YELLOW))
        return False
    if not ask_yesno(_tr("确定退出当前账号？退出后可重新接收验证码登录"), True):
        return False
    try:
        await client.log_out()
    except Exception:
        try:
            await client.disconnect()
        except Exception:
            pass
    if pool is not None:
        # 复用 T51 池清理（不写第二套）：小号断连清态、文件配置保留；
        # 主号池态对称清理（连接已由上方 log_out/disconnect 语义处理）
        try:
            await pool.shutdown_alts()
        except Exception:
            pass
        try:
            pool.shutdown_main_state()
        except Exception:
            pass
    for p in (SESSION_PATH + ".session", SESSION_PATH + ".session-journal"):
        try:
            os.remove(p)
        except OSError:
            pass
    cfg = load_config()
    if "phone" in cfg:
        cfg.pop("phone", None)
        save_config(cfg)
    print(paint(_tr(" 已退出登录，返回登录入口（可重新登录）"), GREEN))
    return True


async def settings_menu(client, pool=None):
    """设置菜单（T55：返回值语义）——False/None=正常返回上级；
    True=用户已退出登录（冒泡给 main_menu 回登录入口）。"""
    while True:
        cfg = load_config()
        cur_root = cfg.get("download_root") or str(DEFAULT_DOWNLOAD_ROOT)
        clear_screen()
        title_bar(_tr("设置"))
        print(paint(_tr(" 数据目录：{0}", DATA_DIR), DIM))
        print(paint(_tr(" 下载目录：{0}", cur_root), DIM))
        print(paint(f" api_id ：{cfg.get('api_id', _tr('(未设置)'))}", DIM))
        masked = _tr("(未设置)")
        if cfg.get("api_hash"):
            masked = cfg["api_hash"][:4] + "****" + cfg["api_hash"][-2:]
        print(paint(f" api_hash：{masked}", DIM))
        print(paint(_tr(" 手机号 ：{0}", cfg.get('phone', _tr('(未设置)'))), DIM))
        opts = [
            ("1", _tr("修改下载目录"), True),
            ("2", _tr("修改 API 凭证 / 手机号"), True),
            ("3", _tr("恢复下载目录为默认"), True),
            ("4", _tr("恢复使用内置登录凭证"), True),
            ("5", _tr("退出登录"), True),
            ("0", _tr("返回"), True),
        ]
        choice = choose_menu(_tr("请选择"), opts)

        if choice == "0":
            return
        elif choice == "1":
            raw = ask(_tr("新下载目录绝对路径（视频按频道名建子目录）"))
            if raw:
                try:
                    p = pathlib.Path(raw).expanduser()
                    p.mkdir(parents=True, exist_ok=True)
                    cfg["download_root"] = str(p.resolve())
                    save_config(cfg)
                    print(paint(_tr(" 已保存"), GREEN))
                except Exception as e:
                    print(paint(_tr(" 目录不可用：{0}: {1}", type(e).__name__, str(e)[:100]), RED))
            pause()
        elif choice == "2":
            raw_id = ask(f"api_id", str(cfg.get("api_id", "")))
            raw_hash = ask(_tr("api_hash（4位+****+2位显示）"), "")
            raw_phone = ask(_tr("手机号"), cfg.get("phone", ""))
            if raw_id:
                cfg["api_id"] = int(raw_id)
            if raw_hash:
                cfg["api_hash"] = raw_hash
            if raw_phone:
                cfg["phone"] = raw_phone
            save_config(cfg)
            print(paint(_tr(" 已保存（更换凭证后若登录失效，重启会重新要求验证码）"), GREEN))
            pause()
        elif choice == "3":
            cfg.pop("download_root", None)
            save_config(cfg)
            DEFAULT_DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
            print(paint(_tr(" 已恢复默认下载目录"), GREEN))
            pause()
        elif choice == "4":
            cfg["api_id"] = BUILTIN_API_ID
            cfg["api_hash"] = BUILTIN_API_HASH
            cfg["builtin_api"] = True
            save_config(cfg)
            print(paint(_tr(" 已恢复内置凭证（重启程序后生效）"), GREEN))
            pause()
        elif choice == "5":
            # T55：登出成功则冒泡 True（回登录入口）；被拒/取消时
            # 留在本菜单继续
            if await logout_flow(client, pool):
                return True


def _tui_acct_cb():
    """TUI 默认 acct_hint 回调（§2.6）：切号/回退/提示实时打印单行
    （YELLOW 着色），与 [acct] 决策日志同事件源；文本携带 seq，供
    验证与决策日志同一序号对齐。"""
    def cb(name, payload):
        try:
            if name != "acct_hint":
                return
            d = (payload or {}).get("data") or {}
            r = d.get("reason")
            seq = d.get("seq")
            mid = d.get("item_msg")
            if r == "channel_private":
                txt = _tr("〔回退〕seq={0} #{1} 小号无权限，回退主号", seq, mid)
            elif d.get("to_acct"):
                why = _tr("主号限速") if r == "flood_wait" else _tr("主号持续低速")
                txt = _tr("〔切号〕seq={0} #{1} 主号→小号（{2}）", seq, mid, why)
            else:
                txt = _tr("〔提示〕主号持续低速，登录小号可自动分流")
            print(paint(txt, YELLOW))
        except Exception:
            pass
    return cb


ACCT_STATE_CN = {
    "ready": "就绪", "has_session": "有登录信息",
    "logged_out": "未登录", "adding": "添加中", "error": "异常",
}
ACCT_FLAG_CN = {
    "ok": "正常", "flood": "限速", "slow": "低速", "denied": "无权限频道",
}


async def account_menu(pool):
    """T51 账号管理子菜单：① 列出账号（[主]/[小]、状态/忙闲/标记/
    手机号）；② 添加小号（手机号→验证码→（需要时）2FA，错误中文可
    重试）；③ 移除小号（ask_yesno 二次确认，忙时中文拒绝）。
    全部走 pool 同一协程（TUI/GUI 无第二套逻辑）。"""
    while True:
        clear_screen()
        title_bar(_tr("账号管理"))
        rows = pool.snapshot()
        for a in rows:
            st = ACCT_STATE_CN.get(a["state"], a["state"])
            flag = ACCT_FLAG_CN.get(a["flag"], a["flag"])
            me = a.get("me") or {}
            who = (a.get("phone") or me.get("phone") or "").strip()
            nm = me.get("name") or ""
            line = (_tr("  {0} {1}  {2}  {3}  忙 {4}  {5}",
                _tr(ACCT_MARK[a['id']]),
                nm,
                who,
                _tr(st),
                a['busy'],
                _tr(flag)))
            # T59 §2.3：行尾追加 health/invalid 短词标记（既有字段与
            # 顺序零改动，只在行尾追加；展示同源 snapshot 可选键，
            # NFR-13 TUI 跟进）
            if a.get("phone_invalid"):
                line += _tr("  手机号异常")
            if a.get("health") == "unhealthy":
                line += _tr("  不健康")
            print(line if a["state"] == "ready" else paint(line, DIM))
        if not any(a["id"] == ACCT_ALT for a in rows):
            print(paint(_tr("  （无小号）"), DIM))
        opts = [
            ("1", _tr("添加小号（第二手机号登录）"), True),
            ("2", _tr("移除小号"), True),
            ("0", _tr("返回"), True),
        ]
        key = choose_menu(_tr("请选择"), opts)
        if key in (None, "0"):
            return
        if key == "1":
            try:
                if any(a["id"] == ACCT_ALT and a["state"] == "ready"
                       for a in rows):
                    print(paint(_tr(" 小号已存在"), YELLOW))
                    pause()
                    continue
                phone = ask(_tr("小号手机号（含国家区号，不要加 +）"))
                if not phone:
                    continue
                r = await pool.add_start(ACCT_ALT, phone)
                if isinstance(r, dict) and r.get("stage") == "need_code":
                    info = r.get("delivery_info") or {}
                    print(paint(f" {sent_code_hint(info)}", YELLOW))
                    code = ask(_tr("收到的 Telegram 登录验证码"))
                    r = await pool.add_verify_code(ACCT_ALT, code)
                if r == "need_password":
                    pw = ask(_tr("两步验证密码（该账号设置了 2FA）"))
                    r = await pool.add_verify_password(ACCT_ALT, pw)
                if r == "ready":
                    print(paint(_tr(" 小号登录成功"), GREEN))
            except Exception as e:
                print(paint(
                    _tr(" 添加失败：{0}: {1}", type(e).__name__, str(e)[:120]), RED))
                print(paint(_tr(" 可重新进入本菜单再试"), DIM))
            pause()
        elif key == "2":
            if not any(a["id"] == ACCT_ALT for a in pool.snapshot()):
                print(paint(_tr(" 没有小号可移除"), YELLOW))
                pause()
                continue
            if ask_yesno(_tr("确定移除小号？会删除其本地登录信息"), False):
                try:
                    await pool.remove_account(ACCT_ALT)
                    print(paint(_tr(" 小号已移除"), GREEN))
                except AccountBusy:
                    print(paint(_tr(" 小号仍有下载任务，请先中止后再移除。"),
                                YELLOW))
                except Exception as e:
                    print(paint(
                        _tr(" 移除失败：{0}: {1}", type(e).__name__, str(e)[:120]),
                        RED))
            pause()


async def main_menu(client, pool=None):
    """主菜单（T55 返回值语义）：False=用户选 0 退出程序；
    True=已退出登录（冒泡给 run() 回登录入口，不退进程）。"""
    token = _language.set(config_service.portable_data_language())
    try:
        return await _main_menu(client, pool)
    finally:
        _language.reset(token)


async def _main_menu(client, pool):
    language = _language.get()

    def tr(zh, en, ja):
        return {"zh": zh, "en": en, "ja": ja}[language]

    while True:
        tasks = load_tasks()
        clear_screen()
        title_bar(tr("TG 视频下载器", "TG Video Downloader", "TG 動画ダウンローダー"),
                  tr(f"{len(tasks)} 个任务", f"Tasks: {len(tasks)}", f"タスク数: {len(tasks)}"))
        opts = [("1", tr("新建下载任务", "New download", "新規ダウンロード"), True)]
        for i, t in enumerate(tasks, 2):
            r = reconcile_task(t)
            if r["changed"]:
                save_task(t, force=True)
            c = task_counts(t)
            if c["unfinished"]:
                state = paint(tr(f"未完成 {c['unfinished']}（失败 {c['failed']}）",
                                 f"Incomplete {c['unfinished']} (failed {c['failed']})",
                                 f"未完了 {c['unfinished']}（失敗 {c['failed']}）"), YELLOW)
            elif c["skipped"]:
                state = paint(tr(f"已完成（另有 {c['skipped']} 个跳过）",
                                 f"Complete (skipped {c['skipped']})",
                                 f"完了（スキップ {c['skipped']}）"), GREEN)
            else:
                state = paint(tr("已完成", "Complete", "完了"), GREEN)
            print(f"  [{i}] {t['channel_title']}  {t['created']}  "
                  f"{c['finished']}/{c['total']}  {state}")
            opts.append((str(i), t["channel_title"], True))
        opts.append(("a", tr("账号管理（小号分流提速）", "Manage accounts", "アカウント管理"), True))
        opts.append(("c", tr("本地任务概览与并发设置", "Local tasks and parallel limit", "ローカルタスクと同時実行上限"), True))
        opts.append(("s", tr("设置（下载目录、账号凭证）", "Settings (downloads and account credentials)", "設定（保存先とアカウント認証情報）"), True))
        opts.append(("l", "中文 / English / 日本語", True))
        opts.append(("0", tr("退出", "Quit", "終了"), True))
        prompt = tr("请选择", "Choose an option", "選択してください")
        raw = choose_menu(prompt, opts, prompt, invalid=tr("选择无效", "Invalid choice", "無効な選択です"))

        if raw == "l":
            language = {"zh": "en", "en": "ja", "ja": "zh"}[language]
            _language.set(language)
            continue

        if raw == "0":
            return False          # 退出程序（唯一退出路径）
        if raw and raw.lower() == "a":
            await account_menu(pool)          # None 时仅列主号（旧数据）
            continue
        if raw and raw.lower() == "c":
            from tvd_agent import main as agent_main
            if agent_main(["--data-dir", str(DATA_DIR), "tui", "--language", language]):
                pause(tr("按回车键继续 …", "Press Enter to continue …", "Enter キーで続行 …"))
            continue
        if raw and raw.lower() == "s":
            if await settings_menu(client, pool):
                return True       # 已登出：冒泡，run() 回登录入口
            continue
        if raw == "1":
            try:
                await new_task_flow(client, pool=pool)
            except Exception as e:
                message = tr("任务中断", "Task interrupted", "タスクが中断されました")
                print(paint(f"\n {message}: {type(e).__name__}: {str(e)[:120]}", RED))
                pause(tr("按回车键继续 …", "Press Enter to continue …", "Enter キーで続行 …"))
            continue
        try:
            idx = int(raw) - 2
            if 0 <= idx < len(tasks):
                await task_menu(client, tasks[idx], pool=pool)
                continue
        except (ValueError, TypeError):
            pass
        print(paint(tr(" 选择无效，请重新输入", "Invalid choice. Try again.", "もう一度選択してください"), YELLOW))
        pause(tr("按回车键继续 …", "Press Enter to continue …", "Enter キーで続行 …"))


# ---------------- 新建任务 ----------------

def _ask_float(prompt):
    raw = ask(prompt)
    try:
        return float(raw)
    except ValueError:
        return 0.0


def _ask_date(prompt):
    for _ in range(3):
        raw = ask(prompt)
        if not raw:
            return ""
        if _parse_date(raw) is not None:
            return raw
        print(paint(_tr(" 日期格式应为 YYYY-MM-DD"), YELLOW))
    return ""


def gather_search_params():
    """交互式收集高级搜索参数（与 GUI 预览条件一一对应）。"""
    clear_screen()
    title_bar(_tr("搜索条件"))
    params = {"query": ask(_tr("关键词（逗号分隔，词首 - 排除）"))}
    mode = ask(_tr("匹配模式 all/phrase/any/fuzzy/regex"), "all").lower()
    params["mode"] = mode if mode in ("phrase", "all", "any", "fuzzy", "regex") else "all"
    params["limit"] = ask_int(_tr("结果数量上限"), 30, 1, 100000)
    params["min_mb"] = _ask_float(_tr("只保留大于多少 MB"))
    params["max_mb"] = _ask_float(_tr("只保留小于多少 MB"))
    params["date_from"] = _ask_date(_tr("起始日期 YYYY-MM-DD"))
    params["date_to"] = _ask_date(_tr("截止日期 YYYY-MM-DD"))
    scope = ask(_tr("搜索范围 channel/comments/both"), "channel").lower()
    params["scope"] = scope if scope in ("channel", "comments", "both") else "channel"
    sort = ask(_tr("排序方式 date/size"), "date").lower()
    params["sort"] = "size" if sort == "size" else "date"
    # 深度扫描开关：仅真实交互终端（TTY）提示。管道/脚本驱动（T47/T48
    # 冻结应答序、生产 stdin 重定向）不插入额外问题——该提示位于 14 行
    # 冻结序中段（sort 与 paged_view 之间），管道下提问会吃掉后续应答
    # 造成序列错位/挂死；非 TTY 缺省 deep_scan=0（GUI/web 走参数下发）。
    if sys.stdin.isatty():
        deep = ask(_tr("深度扫描（突破 5000 条扫描上限，大频道耗时显著变长）y/N"),
                   "n").lower()
        params["deep_scan"] = 1 if deep in ("y", "yes") else 0
    else:
        params["deep_scan"] = 0
    return params


# T47：record.match_in → 结果行来源标记（self/缺省不插标记）
REF_SOURCE_MARKS = {"reply": "[引用]", "album": "[相册]", "fwd": "[转发]"}


class _SearchWatch:
    """T48 搜索中止监听：后台线程监听按键，q → 置位 stop（threading.Event）。

    - 真实交互终端（stdout/stdin 均 isatty）：msvcrt / termios 原始模式
      daemon 线程（KeyWatch 同款思路；不带下载那套 p/r/s/x 语义）；
    - 管道读行模式（TG_TUI_FORCE_INTERACTIVE=1 测试钩子用）：daemon
      线程阻塞读行、只认仅含 q 的行。竞态说明：读行线程可能抢先读到
      父进程随后写入的 input() 答案行——由测试父进程按输出节拍写入
      规避（先观察到搜索进行中的输出再写 q；q 行之后才写后续答案，
      此时线程已退出，不再抢读）。生产真管道场景不启用本监听
      （见 preview_records：无中途输入语义，避免吞掉后续 input() 答案）。
    """

    def __init__(self, stop):
        self.stop = stop          # threading.Event：q 置位
        self._quit = False
        self._thread = None
        self._console = False

    def start_console(self):
        self._console = True
        target = self._listen_win if os.name == "nt" else self._listen_posix
        self._thread = threading.Thread(target=target, daemon=True)
        self._thread.start()

    def start_pipe(self):
        self._thread = threading.Thread(target=self._listen_pipe, daemon=True)
        self._thread.start()

    def stop_listen(self):
        """置退出标志：轮询型线程随即退出；阻塞读线程读到下一行后退出。
        线程为 daemon，进程退出不受未竟读取影响。"""
        self._quit = True
        if self._console and self._thread is not threading.current_thread():
            self._thread.join(timeout=0.3 if os.name == "nt" else None)

    def _listen_pipe(self):
        try:
            for line in sys.stdin:
                if self._quit:
                    break
                if line.strip().lower() == "q":
                    self.stop.set()
                    break
        except Exception:
            pass

    def _listen_win(self):
        import msvcrt
        while not self._quit:
            try:
                if msvcrt.kbhit():
                    ch = msvcrt.getch().decode("latin-1", errors="ignore")
                    if ch.lower() == "q":
                        self.stop.set()
                        return
            except Exception:
                pass
            time.sleep(0.05)

    def _listen_posix(self):
        def dispatch(key):
            if key.lower() == "q":
                self.stop.set()
                return True
            return False

        _console_keys_posix(self, dispatch)


async def preview_records(client, entity, title, params, auto_all):
    """T48：流式预览（消费 search_videos_stream，与 GUI 作业同一内核）。

    渲染分两支：
    - 交互模式（stdout/stdin 均 isatty，或 TG_TUI_FORCE_INTERACTIVE=1
      测试钩子）：单行 \\r 覆盖式进度（阶段/已扫描/已匹配/最早日期），
      消费侧节流最少 0.2s 刷一次；首批 items 到达即逐条打印命中行；
    - 非交互模式（管道/重定向）：禁止 \\r，进度按固定节拍写独立新行
      （≥1.0s 一行 / phase 切换 / scanned 新增 ≥500）。
    中止（q）→ 打印已收条数并干净返回上一级。
    """
    interactive = ((sys.stdout.isatty() and sys.stdin.isatty())
                   or os.environ.get("TG_TUI_FORCE_INTERACTIVE") == "1")
    forced = os.environ.get("TG_TUI_FORCE_INTERACTIVE") == "1"
    print(paint(_tr("\n 频道：{0}，正在搜索最多 {1} 个视频 …", title, params['limit']), DIM))

    stop = threading.Event()
    watch = _SearchWatch(stop)
    if forced:
        watch.start_pipe()     # 测试钩子：交互渲染 + 管道读行监听
    elif interactive:
        watch.start_console()  # 真实交互终端：msvcrt/termios 按键
    # 真管道（未设钩子）：不启监听线程——无中途输入语义，
    # 避免吞掉后续 input() 答案行

    arrived = 0
    printed = set()
    items, meta = [], {}
    partial = []
    last_tick = 0.0
    last_phase = ""
    last_scanned = -1
    prev_w = 0

    def _progress_line(ev):
        line = (_tr("搜索中 [")
                + _tr(SEARCH_PHASE_TEXT.get(ev["phase"], ev["phase"]))
                + _tr("] 已扫描 {0} · 已匹配 {1}", ev['scanned'], ev['matched']))
        if ev["earliest"]:
            line += _tr(" · 最早 {0}", ev['earliest'])
        return line + _tr("（q=中止）")

    def _clear_inline():
        nonlocal prev_w
        if prev_w:
            sys.stdout.write("\r" + " " * prev_w + "\r")
            sys.stdout.flush()
            prev_w = 0

    try:
        async for ev in search_videos_stream(client, entity, params,
                                             cancel=stop):
            k = ev["kind"]
            if k == "progress":
                now = time.time()
                if interactive:
                    if now - last_tick >= 0.2 or ev["phase"] != last_phase:
                        line = trunc_width(_progress_line(ev),
                                           term_size()[0] - 1)
                        pad = " " * max(0, prev_w - disp_width(line))
                        sys.stdout.write("\r" + line + pad)
                        sys.stdout.flush()
                        prev_w = disp_width(line)
                        last_tick = now
                        last_phase = ev["phase"]
                elif (now - last_tick >= 1.0 or ev["phase"] != last_phase
                        or ev["scanned"] - last_scanned >= 500):
                    print(paint(_progress_line(ev), DIM))
                    last_tick = now
                    last_phase = ev["phase"]
                    last_scanned = ev["scanned"]
            elif k == "items":
                for it in ev["items"]:
                    key = (it.get("src", SRC_CHANNEL), it["msg"].id)
                    if key in printed:
                        continue
                    printed.add(key)
                    arrived += 1
                    partial.append(it)
                    _clear_inline()
                    m = it["msg"]
                    mark = _tr(REF_SOURCE_MARKS.get(it.get("match_in") or "", ""))
                    print(paint("#" + str(m.id), CYAN)
                          + (paint(f" {mark}", CYAN) if mark else "")
                          + f"  {m.date:%Y-%m-%d}  {human(it['size']):>9}  "
                          + paint(_tr(it.get("src", "")), MAGENTA) + " "
                          + trunc_width(it["name"], 40))
            elif k == "done":
                items, meta = ev["records"], ev["meta"]
    except Exception as exc:
        info = describe_exception(exc, scope="scan")
        print(paint(_tr(" 扫描中断：{0}", info['message']), YELLOW))
        if partial:
            seen = set()
            items = []
            for it in partial:
                key = (it.get("src", SRC_CHANNEL), it["msg"].id)
                if key in seen:
                    continue
                seen.add(key)
                items.append(it)
            print(paint(_tr(" 已保留已找到的 {0} 条", len(items)), YELLOW))
        else:
            items = []
    finally:
        watch.stop_listen()
        _clear_inline()

    if stop.is_set():
        print(paint(_tr(" 已中止搜索，已收到 {0} 条", arrived), YELLOW))
        return []
    # 文案分流判据由调用侧参数计算（内核 meta 键集合冻结不变）：
    # use_server 口径 = terms 非空且 mode 属服务端可搜（与内核同式）
    _terms, _ex = parse_keywords(str(params.get("query", "")))
    _use_server = (bool(_terms)
                   and str(params.get("mode", "all"))
                   in ("phrase", "all", "any"))
    _deep_scan = str(params.get("deep_scan", "")).strip().lower() in (
        "1", "true", "yes", "y", "on")
    if not items:
        if meta.get("capped"):
            print(paint(
                _tr(" 没有找到符合条件的视频（已扫描最近 {0} 条消息仍触顶）", meta.get('scan_cap')),
                YELLOW))
            if _use_server:
                print(paint(
                    _tr(" 已走服务端搜索：加词已不能扩大覆盖，可填起始日期扩大扫描范围，或放宽大小/日期条件"), DIM))
            else:
                print(paint(_tr(" 可改用关键词走服务端搜索，或放宽大小/日期条件"), DIM))
        else:
            print(paint(_tr(" 没有找到符合条件的视频"), YELLOW))
        return []
    if meta.get("capped"):
        head = (_tr(" 本地扫描已达 {0} 条上限，更早的结果未覆盖：", meta.get('scan_cap'))
                if not _deep_scan else
                _tr(" 深度扫描已触 {0} 条安全上限，更早的结果未覆盖：", meta.get('scan_cap')))
        if _use_server:
            print(paint(head + _tr("已走服务端搜索，加词已不能扩大覆盖：可填起始日期扩大扫描范围"), DIM))
        elif meta.get("ref_matched") and meta.get("ref_matched") >= len(items):
            # 纯外部文本命中：关键词在引用/相册/转发原文里，服务端搜索
            # 只索引消息自身文本，加词走服务端对这类命中无效
            print(paint(head + _tr("命中均为外部文本（引用/相册/转发），加词走服务端搜索对这类命中无效：可填起始日期扩大扫描范围"), DIM))
        else:
            print(paint(head + _tr("加关键词可走服务端搜索"), DIM))
    before_d = len(items)
    items = dedup_records(items)
    if len(items) < before_d:
        print(paint(_tr(" 同名同大小去重：{0} → {1}（保留最新）", before_d, len(items)), DIM))
    # T47：外部文本（引用/相册/转发来源）命中汇总与补抓预算提示
    if meta.get("ref_matched"):
        print(paint(
            _tr(" 外部文本命中 {0} 条（引用/相册/转发；补抓 {1} 批取回 {2} 条，缓存命中 {3}）",
                meta['ref_matched'],
                meta.get('enrich_batches', 0),
                meta.get('enrich_fetched', 0),
                meta.get('enrich_cache_hits', 0)), DIM))
    if meta.get("truncated"):
        print(paint(
            _tr(" 外部文本补抓已达批次预算上限，更早消息的引用/相册文本可能未覆盖：可填起始日期缩小扫描窗口后重试"), YELLOW))
    rows = []
    for it in items:
        m = it["msg"]
        src = paint(_tr(it.get("src", "")), MAGENTA)
        mark = _tr(REF_SOURCE_MARKS.get(it.get("match_in") or "", ""))
        rows.append(
            paint("#" + str(m.id), CYAN)
            + (paint(f" {mark}", CYAN) if mark else "")
            + f"  {m.date:%Y-%m-%d}  {human(it['size']):>9}  "
            + src + " " + trunc_width(it["name"], 40)
        )
    paged_view(_tr("找到 {0} 个视频", len(items)), rows)
    if auto_all:
        return items
    # EOF is not consent to download everything. Keep the current results
    # available until a valid selection or an explicit cancellation.
    while True:
        try:
            raw = input(_tui_prompt(_tr("输入不要的编号（如 1,3,5-8，回车=全部下载，q=取消）"))).strip()
        except EOFError:
            return []
        if raw.lower() == "q":
            return []
        if not raw:
            return items
        try:
            if not all(part.strip() for part in raw.split(",")):
                raise ValueError
            excluded = parse_excludes(raw, len(items))
        except ValueError:
            print(paint(_tr("编号无效，请输入 1 至 {0} 的编号或范围，输入 q 取消", len(items)), RED))
            continue
        return [it for i, it in enumerate(items, 1) if i not in excluded]


async def append_flow(client, task):
    """同频道按新条件搜索并追加条目（自动去重）。"""
    params = gather_search_params()
    added, dup = await task_application.append_from_channel(
        client, task, params, search_videos=search_videos,
        append_records=append_records)
    print(paint(_tr(" 已追加 {0} 个新视频（{1} 个已在清单中）", added, dup), GREEN))
    pause()


async def new_task_flow(client, args=None, pool=None):
    args = args or []
    channel_in = args[0] if args else ask(
        _tr("频道用户名（@xxx 或 t.me/xxx 链接）"))

    channel_name = parse_channel(channel_in)
    try:
        entity = await client.get_entity(channel_name)
    except ValueError as e:
        info = describe_exception(e, scope="scan")
        if info["code"] == "telegram_unstable":
            print(paint(_tr(" 暂时无法解析频道：{0}", info['message']), YELLOW))
        else:
            print(paint(
                _tr(" 找不到频道「{0}」：用户名拼错或不是公开频道", channel_name),
                RED))
        pause()
        return
    except Exception as e:
        info = describe_exception(e, scope="scan")
        print(paint(_tr(" 解析频道失败：{0}", info['message']), RED))
        pause()
        return
    title = getattr(entity, "title", None) or channel_name

    if args:
        # 旧命令行参数兼容：channel 数量 最小MB 关键词 并行 [all]
        limit = int(args[1])
        min_mb = float(args[2]) if len(args) > 2 else 0
        kw_raw = args[3] if len(args) > 3 and args[3] != "all" else ""
        auto_all = args[-1] == "all"
        params = {"query": kw_raw, "mode": "all", "limit": limit,
                  "min_mb": min_mb, "max_mb": 0,
                  "date_from": "", "date_to": "",
                  "scope": "channel", "sort": "date"}
    else:
        auto_all = False
        params = gather_search_params()

    todo = await preview_records(client, entity, title, params, auto_all)
    if not todo:
        return

    parallel = ask_int(_tr("同时下载几路（1-8）"), 1, 1, 8)
    # Record once before splitting. Each saved task must carry the same
    # preference, including the shards that the user will start later.
    pref = _choose_acct_pref(pool)
    if pref in ("main", "alt1"):
        params = dict(params, acct_pref=pref)
    tasks, first_todo = task_application.prepare_terminal_tasks(
        channel_name, title, params, todo, parallel,
        root=get_download_root(load_config()), safe_name=safe_name,
        make_task_item=make_task_item, build_task_dicts=build_task_dicts,
        create_task=create_task, delete_task=delete_task)
    if len(tasks) > 1:
        print(paint(_tr("\n 任务较大，已自动拆分为 {0} 个任务（每个约 200GB、不超过 999 条），先下载第 1 个，其余在任务库中可随时继续。", len(tasks)), YELLOW))
    first = tasks[0]
    result = await execute_downloads(client, first, first_todo, parallel,
                                     pool=pool,
                                     event_cb=(_tui_acct_cb()
                                               if pool is not None else None))
    if isinstance(result, dict) and result.get("status") == "error":
        print(paint(_tr(" 下载失败：{0}", result.get('error', '')), RED))
    if not args:
        pause()


# ---------------- 入口 ----------------

async def run():
    args = sys.argv[1:]
    setup_console_utf8()
    if PORTABLE_DATA_AMBIGUOUS:
        print(_tr("发现多个已有数据目录；沿用原有优先目录，不自动合并。"))
    ensure_dirs_and_migrate()

    # T51：账号池（唯一调度内核）；T55：登录入口回路——主菜单
    # 退出登录后回到这里重新 setup_credentials + login_main_tui
    # （与 GUI 登出回登录卡对齐；退出程序只由菜单 0 承担）
    pool = AccountPool(event_cb=_tui_acct_cb())
    client = None
    try:
        while True:
            cfg = setup_credentials()
            had_phone = bool(cfg.get("phone"))
            client = await pool.login_main_tui(cfg)
            if not had_phone and cfg.get("phone"):
                # Only retain the explicitly entered login phone after success.
                latest = load_config()
                latest["phone"] = cfg["phone"]
                save_config(latest)
            if args:
                # 命令行参数模式：直接新建任务（兼容旧用法，一次即退）
                await new_task_flow(client, args, pool=pool)
                break
            if not await main_menu(client, pool):
                break               # 菜单 0：退出程序
            # 已登出：清引用后回到循环头重新登录（login_main_tui 会
            # 重新构造 client 并 adopt；cfg.phone 已被登出清理）
            client = None
    finally:
        try:
            await pool.shutdown_alts()
        except Exception:
            pass
        if client is not None:
            await client.disconnect()


if __name__ == "__main__":
    if not sys.argv[1:]:
        _language.set(config_service.portable_data_language())
    if sys.argv[1:] == ["--version"]:
        # Match the desktop health endpoint without opening a data directory
        # or entering the interactive Telegram login flow.
        sys.modules.setdefault("tg_video_dl", sys.modules[__name__])
        from server_config import build_info
        print(json.dumps(build_info(), ensure_ascii=False))
        raise SystemExit(0)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\n" + _tr("已取消，已下载内容保留，重启后可在菜单中选择该任务继续"))
    except Exception as e:
        print("\n" + _tr("出错：{0}", describe_exception(e, scope="task")["message"]))
        try:
            input(_tr("按回车键退出 …"))
        except EOFError:
            pass
