"""Task export/import without any media payload.

A task file stores metadata only (msg id, name, size, status...), never the
video itself, so "exporting a task" means writing a portable JSON bundle and
"importing" means recreating those task records on another instance.

The hard part is ``folder``: it is an absolute path baked for the machine
that created the task. Export therefore records the *shape* of the path
relative to the download root, and import re-anchors it under the target's
own root. That keeps a task created at ``/data/downloads/频道`` importable on
a Windows desktop whose root is ``D:/TG/downloads``.
"""
from __future__ import annotations

import json
import os
import pathlib
import stat
import time

from tvd_models import (
    Task, TaskBundle, TaskBundleItem, TaskBundleTask, validate_task,
)

# NAS workers register canonical roots once before starting any API threads.
_download_roots = {}
_nas_scope = None


def begin_nas_scope(roots):
    global _nas_scope
    _download_roots.clear()
    _nas_scope = set(roots)


def pin_download_root(folder):
    try:
        if (folder.resolve(strict=True) != folder or not folder.is_dir()
                or not os.access(folder, os.R_OK | os.W_OK | os.X_OK)):
            return False
        info = folder.stat()
        _download_roots[folder] = (info.st_dev, info.st_ino)
        if _nas_scope is not None:
            _nas_scope.add(folder)
        return True
    except (OSError, RuntimeError):
        return False


def nas_scope_active():
    return _nas_scope is not None


def check_download_root(folder):
    if _nas_scope is not None:
        resolved = folder.resolve()
        if not any(folder.is_relative_to(root) and resolved.is_relative_to(root)
                   for root in available_roots(_nas_scope)):
            raise PermissionError("下载目录不在已授权范围内")
    for root in _download_roots:
        if folder.is_relative_to(root) and (not tuple(available_roots((root,)))
                                            or not folder.resolve().is_relative_to(root)):
            raise PermissionError("下载目录授权已失效")


def available_roots(roots):
    for raw in roots:
        root = pathlib.Path(raw).expanduser()
        try:
            expected = _download_roots.get(root)
            if expected is not None:
                info = root.stat()
                if ((info.st_dev, info.st_ino) != expected or root.resolve(strict=True) != root
                        or not os.access(root, os.R_OK | os.W_OK | os.X_OK)):
                    continue
                yield root
            else:
                yield root.resolve()
        except (OSError, RuntimeError):
            continue


BUNDLE_VERSION = 1
# The shared RPC envelope limit is a transport constraint, not a task limit.
RPC_BODY_LIMIT_BYTES = 1024 * 1024
DEFAULT_SOURCE = "频道"
VALID_SOURCES = frozenset((DEFAULT_SOURCE, "评论"))


def normalize_source(value):
    if value is None or value == "":
        return DEFAULT_SOURCE
    if not isinstance(value, str) or value not in VALID_SOURCES:
        raise ValueError("任务条目来源必须为频道或评论")
    return value


def validate_import_rpc_size(bundle):
    """Reject an oversized whole bundle instead of silently truncating it."""
    try:
        encoded = json.dumps(
            {"method": "import_tasks", "params": [bundle]},
            ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("任务包包含不可传输的 JSON 数据") from exc
    if len(encoded) > RPC_BODY_LIMIT_BYTES:
        raise ValueError("任务包超过 1 MiB 导入请求上限；请分批选择任务，"
                         "单任务超限时请停机复制完整数据目录")

_WINDOWS_DEVICE_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    *(f"COM{i}" for i in "¹²³"),
    *(f"LPT{i}" for i in "¹²³"),
}
_WINDOWS_INVALID_CHARS = frozenset('<>:"/|?*') | {chr(92)}


def validate_media_name(name):
    """Accept one portable media filename, never a path or device alias."""
    if not isinstance(name, str) or not name:
        raise ValueError("媒体文件名必须是非空字符串")
    if name in (".", ".."):
        raise ValueError("媒体文件名不能是 . 或 ..")
    if chr(0) in name:
        raise ValueError("媒体文件名不能包含 NUL")
    if any(ord(ch) < 32 or ord(ch) == 127
           or ch in _WINDOWS_INVALID_CHARS for ch in name):
        raise ValueError("媒体文件名包含平台不允许的字符")
    win = pathlib.PureWindowsPath(name)
    posix = pathlib.PurePosixPath(name)
    if win.drive or win.is_absolute() or posix.is_absolute():
        raise ValueError("媒体文件名不能是绝对路径或包含盘符")
    if "/" in name or chr(92) in name:
        raise ValueError("媒体文件名不能包含路径分隔符")
    if name.endswith((" ", ".")):
        raise ValueError("媒体文件名不能以空格或句点结尾")
    device_stem = name.split(".", 1)[0].rstrip(" .").upper()
    if device_stem in _WINDOWS_DEVICE_NAMES:
        raise ValueError("媒体文件名不能使用 Windows 保留设备名")
    return name


def is_reparse_point(path):
    """Return True for symlinks and Windows reparse points without following."""
    try:
        info = pathlib.Path(path).lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ValueError(f"无法检查目标路径：{exc}") from exc
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    attrs = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attrs & reparse_flag)


def resolve_item_path(folder, name):
    """Resolve one validated filename beneath its trusted task folder.

    The configured folder itself may intentionally be a symlink; it is
    canonicalized first. Item-level symlinks/reparse points are rejected.
    """
    validate_media_name(name)
    try:
        root = pathlib.Path(folder)
        check_download_root(root)
        root = root.resolve(strict=False)
        if root.exists() and not root.is_dir():
            raise ValueError("任务保存目录不是目录")
        target = root / name
        if is_reparse_point(target):
            raise ValueError("目标文件是符号链接或重解析点")
        resolved = target.resolve(strict=False)
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError("最终目标路径越出任务保存目录") from exc
        if resolved.parent != root:
            raise ValueError("最终目标必须是任务保存目录的直接子项")
        if resolved.exists() and not resolved.is_file():
            raise ValueError("目标路径已存在但不是普通文件")
        return resolved
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"无法安全解析目标路径：{exc}") from exc


def _norm(p):
    return str(pathlib.Path(str(p or "")).as_posix())


def relative_folder(folder, root):
    """Return ``folder`` as a posix path relative to ``root``.

    Falls back to the last path component when the folder is not under the
    root (e.g. the user picked an unrelated directory), so the import side
    still gets something usable instead of an absolute path from another
    machine.
    """
    f = pathlib.Path(str(folder or "")).resolve()
    r = pathlib.Path(str(root or "")).resolve()
    try:
        rel = f.relative_to(r)
        return rel.as_posix()
    except ValueError:
        return f.name


def resolve_folder(rel, root):
    """Re-anchor an exported relative folder under this instance's root.

    Existing symlink/reparse-point components are rejected, and the final
    resolved directory must remain beneath the canonical download root.
    """
    try:
        root_p = pathlib.Path(str(root or "")).resolve()
        raw_rel = str(rel or "")
        win_rel = pathlib.PureWindowsPath(raw_rel)
        posix_rel = pathlib.PurePosixPath(raw_rel)
        if win_rel.drive or win_rel.root or posix_rel.is_absolute():
            raise ValueError("导入目录必须是相对路径，不能包含盘符")
        rel = raw_rel.replace(chr(92), "/")
        if ".." in rel.split("/"):
            raise ValueError("导入目录不能包含 ..")
        parts = [p for p in rel.split("/") if p and p != "."]
        candidate = root_p
        for part in parts:
            validate_media_name(part)
            candidate = candidate / part
            if is_reparse_point(candidate):
                raise ValueError("导入目录不能经过符号链接或重解析点")
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(root_p)
        except ValueError as exc:
            raise ValueError("导入目录最终路径越出下载根目录") from exc
        return resolved
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"无法安全解析导入目录：{exc}") from exc


def export_task(task: Task, root, *, keep_status: bool = True) -> TaskBundleTask:
    """Convert one validated stored task into its portable JSON form.

    Media is never included: items carry no file bytes and no absolute path.
    """
    issue = validate_task(task)
    if issue is not None:
        raise ValueError(f"任务数据无效：{issue}")
    items = []
    for ti in task["items"]:
        item: TaskBundleItem = {
            "msg": ti["msg"],
            "src": normalize_source(ti.get("src")),
            "name": ti["name"],
            "size": ti["size"],
            "date": str(ti.get("date") or ""),
            "duration": ti.get("duration", 0),
            "text": str(ti.get("text") or ""),
            # 引用文本属文本元数据（reply/album/fwd 外部命中），不含媒体与
            # 路径；带上它导入后才能继续拟名（T61c）
            "ref_text": str(ti.get("ref_text") or ""),
            # "done" means "the file was on the old machine" and is
            # meaningless after import, so it is reset to pending.
            "status": ("pending" if ti["status"] == "done" else ti["status"])
            if keep_status else "pending",
        }
        if ti.get("rename") not in (None, ""):
            item["rename"] = validate_media_name(ti["rename"])
        items.append(item)
    return {
        "id": task.get("id", ""),
        "created": task.get("created", ""),
        "channel": task.get("channel", ""),
        "channel_title": task.get("channel_title", ""),
        "params": dict(task.get("params") or {}),
        "folder_rel": relative_folder(task.get("folder"), root),
        "item_count": len(items),
        "items": items,
    }

def build_bundle(tasks: list[Task], root, *,
                 keep_status: bool = True) -> TaskBundle:
    return {
        "format": "tgvd-task-bundle",
        "version": BUNDLE_VERSION,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(tasks),
        "tasks": [export_task(t, root, keep_status=keep_status)
                  for t in tasks],
    }


def parse_bundle(payload: object) -> list[TaskBundleTask]:
    """Validate an uploaded bundle without silently dropping malformed records."""
    if not isinstance(payload, dict):
        raise ValueError("不是有效的 JSON 对象")
    if payload.get("format") != "tgvd-task-bundle":
        raise ValueError("不是本应用导出的任务包")
    version = payload.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("任务包版本无效")
    if version > BUNDLE_VERSION:
        raise ValueError(f"任务包版本 {version} 高于本程序支持的 {BUNDLE_VERSION}")
    tasks = payload.get("tasks")
    if not isinstance(tasks, list):
        raise ValueError("任务包缺少 tasks 列表")
    if not tasks:
        raise ValueError("任务包里没有任务")
    if "count" in payload:
        count = payload["count"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("任务包 count 字段无效")
        if count != len(tasks):
            raise ValueError("任务包 count 与 tasks 数量不一致")
    if "exported_at" in payload and not isinstance(payload["exported_at"], str):
        raise ValueError("任务包 exported_at 字段无效")

    def text_field(value, field):
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError(f"任务包 {field} 必须是文本")
        return value

    out: list[TaskBundleTask] = []
    for task_index, raw in enumerate(tasks):
        if not isinstance(raw, dict):
            raise ValueError(f"任务包 tasks[{task_index}] 必须是对象")
        raw_items = raw.get("items")
        if not isinstance(raw_items, list):
            raise ValueError(f"任务包 tasks[{task_index}].items 必须是列表")
        if "item_count" in raw:
            count = raw["item_count"]
            if (type(count) is not int or count < 0
                    or count != len(raw_items)):
                raise ValueError(f"任务包 tasks[{task_index}].item_count 与 items 数量不一致")
        items = []
        for item_index, ti in enumerate(raw_items):
            if not isinstance(ti, dict):
                raise ValueError(
                    f"任务包 tasks[{task_index}].items[{item_index}] 必须是对象")
            msg = ti.get("msg")
            if isinstance(msg, bool) or not isinstance(msg, int):
                raise ValueError(
                    f"任务包 tasks[{task_index}].items[{item_index}].msg 无效")
            size = ti.get("size", 0)
            if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                raise ValueError(
                    f"任务包 tasks[{task_index}].items[{item_index}].size 无效")
            duration = ti.get("duration", 0)
            if duration is None:
                duration = 0
            if (isinstance(duration, bool) or not isinstance(duration, int)
                    or duration < 0):
                raise ValueError(
                    f"任务包 tasks[{task_index}].items[{item_index}].duration 无效")
            name = validate_media_name(ti.get("name"))
            item: TaskBundleItem = {
                "msg": msg,
                "size": size,
                "name": name,
                "date": text_field(ti.get("date"), "date"),
                "status": "pending",  # 导入后一律重新下载
                "src": normalize_source(ti.get("src")),
                "text": text_field(ti.get("text"), "text"),
                "ref_text": text_field(ti.get("ref_text"), "ref_text"),
                "duration": duration,
            }
            if ti.get("rename") not in (None, ""):
                item["rename"] = validate_media_name(ti["rename"])
            items.append(item)
        params = raw.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ValueError(f"任务包 tasks[{task_index}].params 必须是对象")
        channel = raw.get("channel")
        if channel is None:
            channel = ""
        if isinstance(channel, bool) or not isinstance(channel, (str, int)):
            raise ValueError(f"任务包 tasks[{task_index}].channel 无效")
        out.append({
            "channel": channel,
            "channel_title": text_field(raw.get("channel_title"), "channel_title"),
            "params": dict(params),
            "folder_rel": text_field(raw.get("folder_rel"), "folder_rel"),
            "items": items,
        })
    if not out:
        raise ValueError("任务包里没有可用任务")
    return out

def _unique_id(base, taken):
    cand = base
    n = 1
    while cand in taken:
        n += 1
        cand = f"{base}_{n}"
    return cand


def materialize(parsed: list[TaskBundleTask], root, *,
                new_task_id, now=None, id_exists=None) -> list[Task]:
    """Build fully validated saveable task dicts from a parsed bundle."""
    if not isinstance(parsed, list) or not parsed:
        raise ValueError("任务包里没有可导入任务")
    for index, task in enumerate(parsed):
        if not isinstance(task, dict):
            raise ValueError(f"导入任务[{index}] 必须是对象")
        if not isinstance(task.get("items"), list):
            raise ValueError(f"导入任务[{index}] 缺少 items 列表")
        if not isinstance(task.get("params", {}), dict):
            raise ValueError(f"导入任务[{index}].params 必须是对象")
        if not isinstance(task.get("folder_rel", ""), str):
            raise ValueError(f"导入任务[{index}].folder_rel 必须是文本")

    # IDs are unique within the bundle and checked against the persistent
    # task store when the caller supplies id_exists. Retry the whole stamp so
    # split-task suffixes are checked as one reservation set.
    id_count = len(parsed)
    stamp = None
    for _attempt in range(100):
        candidate = str(new_task_id())
        candidate_ids = [
            candidate if id_count == 1 else f"{candidate}_{n}"
            for n in range(1, id_count + 1)
        ]
        for candidate_id in candidate_ids:
            if validate_task({"id": candidate_id, "items": []}) is not None:
                raise ValueError("生成的任务 ID 无效")
        if (id_exists is None
                or not any(id_exists(tid) for tid in candidate_ids)):
            stamp = candidate
            break
    if stamp is None:
        raise ValueError("无法分配不冲突的任务 ID，请重试")
    taken = set()
    out: list[Task] = []
    created = (now or time.strftime)("%Y-%m-%d %H:%M:%S")
    for n, task in enumerate(parsed, 1):
        tid = stamp if len(parsed) == 1 else f"{stamp}_{n}"
        tid = _unique_id(tid, taken)
        taken.add(tid)
        folder = resolve_folder(task.get("folder_rel", ""), root)
        items = []
        for item_index, raw_item in enumerate(task["items"]):
            if not isinstance(raw_item, dict):
                raise ValueError(f"导入条目[{item_index}] 必须是对象")
            msg = raw_item.get("msg")
            if isinstance(msg, bool) or not isinstance(msg, int):
                raise ValueError(f"导入条目[{item_index}].msg 无效")
            size = raw_item.get("size", 0)
            if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                raise ValueError(f"导入条目[{item_index}].size 无效")
            item = dict(raw_item)
            item["msg"] = msg
            item["size"] = size
            item["name"] = validate_media_name(item.get("name"))
            item["src"] = normalize_source(item.get("src"))
            resolve_item_path(folder, item["name"])
            if item.get("rename") in (None, ""):
                item.pop("rename", None)
            else:
                item["rename"] = validate_media_name(item["rename"])
                resolve_item_path(folder, item["rename"])
            for field in ("date", "text", "ref_text"):
                value = item.get(field, "")
                if value is None:
                    value = ""
                if not isinstance(value, str):
                    raise ValueError(f"导入条目[{item_index}].{field} 必须是文本")
                item[field] = value
            duration = item.get("duration", 0)
            if duration is None:
                duration = 0
            if (isinstance(duration, bool) or not isinstance(duration, int)
                    or duration < 0):
                raise ValueError(f"导入条目[{item_index}].duration 无效")
            item["duration"] = duration
            # The imported file is not on this machine; always start pending.
            item["status"] = "pending"
            items.append(item)
        channel = task.get("channel", "")
        if isinstance(channel, bool) or not isinstance(channel, (str, int)):
            raise ValueError("导入任务 channel 必须是文本或整数")
        channel_title = task.get("channel_title", "")
        if not isinstance(channel_title, str):
            raise ValueError("导入任务 channel_title 必须是文本")
        materialized: Task = {
            "id": tid,
            "created": created,
            "channel": channel,
            "channel_title": channel_title,
            "params": dict(task.get("params") or {}),
            "folder": str(folder),
            "items": items,
        }
        issue = validate_task(materialized)
        if issue is not None:
            raise ValueError(f"导入任务数据无效：{issue}")
        out.append(materialized)
    return out

def safe_bundle_filename(stamp: str | None = None) -> str:
    s = stamp or time.strftime("%Y%m%d-%H%M%S")
    return f"tgvd-tasks-{s}.json"


def write_bundle(path: str | pathlib.Path, bundle: TaskBundle) -> str | pathlib.Path:
    pathlib.Path(path).write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    return path