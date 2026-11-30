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

from tvd_models import ImportTaskDraft, ImportTaskItem, ItemStatus

BUNDLE_VERSION = 1
EXPORT_LIMIT_ITEMS = 5000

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
        root = pathlib.Path(folder).resolve(strict=False)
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
        parts = [p for p in rel.split("/") if p and p not in (".", "..")]
        candidate = root_p
        for part in parts:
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


def export_task(task, root, *, keep_status=True):
    """Convert one stored task into its portable form.

    Media is never included: items carry no file bytes and no absolute path.
    """
    items = []
    for ti in task.get("items") or []:
        if not isinstance(ti, dict):
            continue
        items.append({
            "msg": ti.get("msg"),
            "src": ti.get("src", ""),
            "name": str(ti.get("name") or ""),
            "size": ti.get("size", 0),
            "date": str(ti.get("date") or ""),
            "duration": ti.get("duration", 0),
            "text": str(ti.get("text") or "")[:400],
            # 引用文本属文本元数据（reply/album/fwd 外部命中），不含媒体与
            # 路径；带上它导入后才能继续拟名（T61c）
            "ref_text": str(ti.get("ref_text") or "")[:120],
            # "done" means "the file was on the old machine" and is
            # meaningless after import, so it is reset to pending.
            "status": ("pending"
                       if str(ti.get("status")) == "done"
                       else str(ti.get("status") or "pending"))
            if keep_status else "pending",
        })
    return {
        "id": str(task.get("id") or ""),
        "created": str(task.get("created") or ""),
        "channel": str(task.get("channel") or ""),
        "channel_title": str(task.get("channel_title") or ""),
        "params": dict(task.get("params") or {}),
        "folder_rel": relative_folder(task.get("folder"), root),
        "items": items[:EXPORT_LIMIT_ITEMS],
    }


def build_bundle(tasks, root, *, keep_status=True):
    return {
        "format": "tgvd-task-bundle",
        "version": BUNDLE_VERSION,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(tasks),
        "tasks": [export_task(t, root, keep_status=keep_status)
                  for t in tasks],
    }


def _optional_string(obj, key, default=""):
    value = obj.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须是字符串")
    return value


def _nonnegative_int(obj, key, *, default=None):
    if key not in obj:
        if default is not None:
            return default
        raise ValueError(f"{key} 缺失")
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{key} 必须是非负整数")
    return value


def _normalize_import_task(raw, index):
    if not isinstance(raw, dict):
        raise ValueError(f"tasks[{index}] 必须是对象")
    for key in ("id", "created"):
        if key in raw and raw[key] is not None and not isinstance(raw[key], str):
            raise ValueError(f"tasks[{index}].{key} 必须是字符串")
    channel = _optional_string(raw, "channel")
    title = _optional_string(raw, "channel_title")
    folder_rel = _optional_string(raw, "folder_rel")
    params = raw.get("params", {})
    # v1 bundles historically omitted params or stored null; migrate both to {}.
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError(f"tasks[{index}].params 必须是对象")
    try:
        json.dumps(params, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"tasks[{index}].params 不是有效 JSON 数据") from exc

    raw_items = raw.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError(f"任务包里没有可用任务：tasks[{index}].items 缺失或为空")
    items: list[ImportTaskItem] = []
    for item_index, item in enumerate(raw_items):
        prefix = f"tasks[{index}].items[{item_index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{prefix} 必须是对象")
        msg = item.get("msg")
        if isinstance(msg, bool) or not isinstance(msg, int) or msg < 1:
            raise ValueError(f"{prefix}.msg 必须是正整数")
        name = validate_media_name(item.get("name"))
        # v1 exports always wrote size; older hand-edited bundles without it
        # are explicitly migrated to zero, matching the historical importer.
        size = _nonnegative_int(item, "size", default=0)
        if "status" in item:
            try:
                ItemStatus(item["status"])
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{prefix}.status 未知或无效") from exc
        duration = _nonnegative_int(item, "duration", default=0)
        items.append({
            "msg": msg,
            "size": size,
            "name": name,
            "date": _optional_string(item, "date"),
            "status": "pending",
            "src": _optional_string(item, "src"),
            "text": _optional_string(item, "text"),
            "ref_text": _optional_string(item, "ref_text")[:120],
            "duration": duration,
        })
    return {
        "channel": channel,
        "channel_title": title,
        "params": dict(params),
        "folder_rel": folder_rel,
        "items": items,
    }


def parse_bundle(payload):
    """Validate and normalize a v1 task bundle; never silently drop bad rows."""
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
        if isinstance(count, bool) or not isinstance(count, int) or count != len(tasks):
            raise ValueError("任务包 count 与 tasks 数量不一致")
    if "exported_at" in payload and not isinstance(payload["exported_at"], str):
        raise ValueError("任务包 exported_at 必须是字符串")
    out: list[ImportTaskDraft] = []
    for index, raw in enumerate(tasks):
        out.append(_normalize_import_task(raw, index))
    return out


def _unique_id(base, taken):
    cand = base
    n = 1
    while cand in taken:
        n += 1
        cand = f"{base}_{n}"
    return cand


def materialize(parsed, root, *, new_task_id, now=None, id_exists=None):
    """Build saveable task dicts from validated, portable import drafts.

    The public function revalidates drafts even if parse_bundle was bypassed.
    Source-machine absolute paths never survive; folders are re-anchored.
    """
    if not isinstance(parsed, list) or not parsed:
        raise ValueError("没有可导入的任务")
    normalized = [
        _normalize_import_task(raw, index)
        for index, raw in enumerate(parsed)
    ]
    id_count = len(normalized)
    stamp = None
    for _attempt in range(100):
        candidate = str(new_task_id())
        candidate_ids = [
            candidate if id_count == 1 else f"{candidate}_{n}"
            for n in range(1, id_count + 1)
        ]
        if (id_exists is None
                or not any(id_exists(tid) for tid in candidate_ids)):
            stamp = candidate
            break
    if stamp is None:
        raise ValueError("无法分配不冲突的任务 ID，请重试")
    taken = set()
    out = []
    created = (now or time.strftime)("%Y-%m-%d %H:%M:%S")
    for n, task in enumerate(normalized, 1):
        tid = stamp if len(normalized) == 1 else f"{stamp}_{n}"
        tid = _unique_id(tid, taken)
        taken.add(tid)
        folder = resolve_folder(task.get("folder_rel"), root)
        items = [dict(item) for item in task["items"]]
        out.append({
            "id": tid,
            "created": created,
            "channel": task.get("channel", ""),
            "channel_title": task.get("channel_title", ""),
            "params": dict(task.get("params") or {}),
            "folder": str(folder),
            "items": items,
        })
    return out


def safe_bundle_filename(stamp=None):
    s = stamp or time.strftime("%Y%m%d-%H%M%S")
    return f"tgvd-tasks-{s}.json"


def write_bundle(path, bundle):
    pathlib.Path(path).write_text(
        json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return path