"""Task application operations shared by desktop and Web RPC adapters."""
import pathlib
from dataclasses import dataclass
from typing import Any, Callable

from tvd_models import TaskBundle, TaskExportResult, TaskImportResult
from tvd_smb import normalize_smb_subdir
import taskport
import tvd_files
from tvd_task_summary import summary


@dataclass(frozen=True)
class TaskDependencies:
    active_session: Callable
    apply_item_rename: Callable
    create_task: Callable
    default_source: str
    delete_task: Callable
    download_root: Callable
    find_item: Callable
    load_one: Callable
    load_task: Callable
    load_tasks: Callable
    new_task_id: Callable
    remove_items: Callable
    rename_task: Callable
    restore_item_names: Callable
    save_task: Callable
    set_item_status: Callable
    set_items_status: Callable
    set_parallel: Callable
    sync_live_items: Callable
    task_counts: Callable
    task_id_exists: Callable
    load_summaries: Callable | None = None


_COMPLETION_STATUSES = frozenset({"done", "exists"})
_SMB_EDIT_FIELDS = frozenset({
    "folder", "folder_rel", "move_files", "smb_destination",
    "destination", "target", "target_id", "smb_target", "subdir",
})
_SMB_INVALID_DESTINATION = "SMB 目标元数据无效，已拒绝修改。"
_SMB_EDIT_DENIED = "SMB 任务的本地暂存目录和目标不能通过任务编辑修改。"
_SMB_MANUAL_COMPLETION_DENIED = (
    "SMB 条目只有在交付代码确认送达后才能标记为完成。"
)
_SMB_STATUS_CHANGE_DENIED = "SMB 条目状态只能由已验证的交付结果更新。"


def _valid_smb_subdir(value):
    try:
        return normalize_smb_subdir(value) == value
    except (TypeError, ValueError):
        return False


def _smb_task_state(task):
    """Return local/smb/invalid using only the persisted destination field."""
    if "smb_destination" not in task:
        return "local"
    destination = task["smb_destination"]
    if (not isinstance(destination, dict)
            or set(destination) != {"kind", "id", "subdir"}
            or destination.get("kind") != "smb"):
        return "invalid"
    destination_id = destination.get("id")
    if (type(destination_id) is not str or not destination_id
            or destination_id != destination_id.strip()
            or any(ord(char) < 32 or ord(char) == 127
                   for char in destination_id)
            or not _valid_smb_subdir(destination.get("subdir"))):
        return "invalid"
    return "smb"


def _smb_guard_error(task):
    state = _smb_task_state(task)
    if state == "invalid":
        return {"ok": False, "error": _SMB_INVALID_DESTINATION}
    return None


def _status_snapshot(items):
    return [(item, item.get("status")) for item in items]


def _restore_status_snapshot(snapshot):
    changed = False
    for item, status in snapshot:
        if item.get("status") != status:
            if status is None:
                item.pop("status", None)
            else:
                item["status"] = status
            changed = True
    return changed


def _smb_manual_completion_allowed(items, status):
    if status not in _COMPLETION_STATUSES:
        return True
    return all(item.get("status") in _COMPLETION_STATUSES for item in items)


def get_item_text(task_id, src, mid, *, deps):
    """按需取单条消息原文（轮询快照为省流量不再携带 text）。"""
    mid = int(mid)
    # 活动会话：直接从监控条目取，含最新文本
    sess = deps.active_session(task_id)
    if sess is not None:
        e = sess.mon.order.get((src, mid))
        if e is not None:
            return {"ok": True, "text": e.get("text", "")}
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    for ti in t["items"]:
        if ti["msg"] == mid and ti.get("src", deps.default_source) == src:
            return {"ok": True, "text": ti.get("text", "")}
    return {"ok": False, "error": "未找到该条目"}


def abort_task(task_id, *, deps):
    """中止任务（N-06 幂等）：会话已收尾/未开始不再报错，重复点击或
    连接重置后的重试都按“已停止”成功返回，避免前端把 ECONNRESET
    的补发调用当成失败。"""
    sess = deps.active_session(task_id)
    if sess is None:
        return {"ok": True, "already_stopped": True}
    sess.request_abort()
    return {"ok": True}


def item_action(task_id, action, keys, *, deps):
    """单项/批量操作。action: pause/resume/skip/remove。
    任务下载中：走会话控制（暂停释放槽位、恢复优先调度）；
    非下载中：remove 直接删条目，skip/resume 直接改持久状态。"""
    ks = [(k.get("src", deps.default_source), int(k["mid"]))
          for k in keys]
    sess = deps.active_session(task_id)
    if sess is not None:
        sess.request(action, ks)
        return {"ok": True}
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    guard = _smb_guard_error(t)
    if guard is not None and action != "remove":
        return guard
    # N-05：小文件常常在用户点“暂停”前就已完成——给明确提示，而不是
    # 静默改状态（既不误导也不误报失败）。
    if action == "pause":
        counts = deps.task_counts(t)
        finished = (counts.get("done", 0) + counts.get("exists", 0)
                    + counts.get("skipped", 0))
        if finished >= counts.get("total", 0):
            return {"ok": False, "completed": True,
                    "error": "任务已完成，无需暂停"}
    if action == "remove":
        return {"ok": True, "removed": deps.remove_items(t, ks)}
    conflict = tvd_files.history_conflict(t, ks, deps.default_source)
    if conflict:
        return {"ok": False, "error": conflict}
    changed = 0
    target = "skipped" if action == "skip" else "pending"
    for k in ks:
        if deps.set_item_status(t, k, target):
            changed += 1
    return {"ok": True, "changed": changed}


def list_tasks(*, deps):
    load = getattr(deps, "load_summaries", None)
    rows = load() if load else (summary(t, deps.task_counts(t)) for t in deps.load_tasks())
    # Activity changes without disk I/O. Never store it in the summary cache.
    return [dict(row, active=deps.active_session(row["id"]) is not None) for row in rows]


DETAIL_PAGE_SIZE = 80
DETAIL_QUERY_MAX = 512


def _task_detail_page(task, query, counts, active):
    # Filter the persisted order without retaining all matches in memory.
    scope = query.get("filter", "all")
    search = query.get("q", "")
    requested = query.get("page", 0)
    if (not isinstance(scope, str)
            or scope not in {"all", "done", "pending", "failed", "skipped"}
            or not isinstance(search, str) or len(search) > DETAIL_QUERY_MAX
            or type(requested) is not int or not 0 <= requested <= 2**31 - 1):
        return {"ok": False, "error": "invalid_task_detail_query"}
    needle = search.strip().lower()
    rows, last_rows = [], []
    total = 0
    for row in task.get("items") or ():
        if not isinstance(row, dict):
            continue
        status = row.get("status")
        if scope != "all" and not (
                (scope == "done" and status in ("done", "exists")) or status == scope):
            continue
        if needle and needle not in (
                str(row.get("name") or "") + str(row.get("error") or "")).lower():
            continue
        block = total // DETAIL_PAGE_SIZE
        if total % DETAIL_PAGE_SIZE == 0:
            last_rows = []
        last_rows.append(row)
        if block == requested:
            rows.append(row)
        total += 1
    last_page = max(0, (total - 1) // DETAIL_PAGE_SIZE)
    page = min(last_page, requested)
    if requested > last_page:
        rows = last_rows
    header = {k: task[k] for k in ("id", "channel", "channel_title", "created", "folder") if k in task}
    return {"ok": True, "task": header | {"items": rows, "active": active}, "counts": counts,
            "detail": {"page": page, "last_page": last_page, "total": total,
                       "filter": scope, "q": search}}


def get_task(task_id, detail_query=None, *, deps):
    # T53b：按 id 直读单个任务（deps.load_task 单文件读），不再
    # 全目录解析——滑层 2s 轮询的每次拍打都是这条热路径（与
    # resume_task 的 T49 单读语义一致；坏文件/不存在/穿越 id
    # 均返"任务不存在"，与旧全扫过滤语义等价）。
    t = deps.load_task(task_id)
    if t is None or t.get("id") != task_id:
        return {"ok": False, "error": "任务不存在"}
    if detail_query is None:
        return {"ok": True, "task": t, "counts": deps.task_counts(t)}
    if not isinstance(detail_query, dict) or set(detail_query) - {"page", "filter", "q"}:
        return {"ok": False, "error": "invalid_task_detail_query"}
    return _task_detail_page(t, detail_query, deps.task_counts(t),
                             deps.active_session(task_id) is not None)


def delete_task(task_id, *, deps):
    for t in deps.load_tasks():
        if t["id"] == task_id:
            if deps.active_session(task_id) is not None:
                return {"ok": False, "error": "请先停止下载再删除任务"}
            if not deps.delete_task(t):
                return {"ok": False, "error": "任务记录删除失败，请检查权限后重试"}
            return {"ok": True}
    return {"ok": False, "error": "任务不存在"}


def _sync_live_items(task_id, task, keys, *, title=None, deps):
    """live 会话同步：只覆盖本次涉及的条目，避免下载中旧快照
    force 保存回退改名；新对象已移除的键同时清掉残留。

    下载线程的 force 保存都在会话事件循环线程里执行。这里把
    同步也投递到同一循环并立即回写一次，保证任何保存顺序的最后
    一次落盘都携带新名称（而不是在 RPC 线程与保存并发交错）。
    """
    sess = deps.active_session(task_id)
    if sess is None:
        return

    def _apply():
        for key in keys:
            live_ti = deps.find_item(sess.task, key)
            if live_ti is None:
                continue
            new_ti = deps.find_item(task, key)
            if new_ti is None:
                for field in ("name", "rename", "orig_name"):
                    live_ti.pop(field, None)
                continue
            for field in ("name", "rename", "orig_name"):
                if field in new_ti:
                    live_ti[field] = new_ti[field]
                else:
                    live_ti.pop(field, None)
        if title is not None:
            sess.task["channel_title"] = title
        try:
            deps.save_task(sess.task, force=True)
        except Exception:
            pass

    loop = getattr(sess, "loop", None)
    if loop is not None and not loop.is_closed():
        try:
            loop.call_soon_threadsafe(_apply)
            return
        except Exception:
            pass
    _apply()


def set_item(task_id, src, mid, status, *, deps):
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    guard = _smb_guard_error(t)
    if guard is not None:
        return guard
    if _smb_task_state(t) == "smb" and status in _COMPLETION_STATUSES:
        item = deps.find_item(t, (src, int(mid)))
        if item is None or not _smb_manual_completion_allowed([item], status):
            return {"ok": False, "error": _SMB_MANUAL_COMPLETION_DENIED}
    conflict = tvd_files.history_conflict(t, [(src, int(mid))], deps.default_source)
    if conflict:
        return {"ok": False, "error": conflict}
    ok = deps.set_item_status(t, (src, int(mid)), status)
    return {"ok": ok}


def remove_items(task_id, keys, *, deps):
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    ks = [(k.get("src", deps.default_source), int(k["mid"])) for k in keys]
    sess = deps.active_session(task_id)
    if sess is not None:
        # 下载中：取消正在下的条目并从清单删除，槽位随之释放
        sess.request("remove", ks)
        return {"ok": True, "removed": len(ks)}
    n = deps.remove_items(t, ks)
    return {"ok": True, "removed": n}


def editor_set_status(task_id, keys, status, *, deps):
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    guard = _smb_guard_error(t)
    if guard is not None:
        return guard
    ks = [(k.get("src", deps.default_source), int(k["mid"])) for k in keys]
    if _smb_task_state(t) == "smb" and status in _COMPLETION_STATUSES:
        items = [deps.find_item(t, key) for key in ks]
        if (any(item is None for item in items)
                or not _smb_manual_completion_allowed(items, status)):
            return {"ok": False, "error": _SMB_MANUAL_COMPLETION_DENIED}
    conflict = tvd_files.history_conflict(t, ks, deps.default_source)
    if conflict:
        return {"ok": False, "error": conflict}
    n = deps.set_items_status(t, ks, status)
    return {"ok": True, "n": n}


def item_file_info(task_id, src, mid, *, deps):
    """条目对应本地文件信息：是否存在/路径/大小"""
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False}
    ti = deps.find_item(t, (src, int(mid)))
    if ti is None or ti.get("history_only") is True:
        return {"ok": False}
    try:
        p = taskport.resolve_item_path(t["folder"], ti["name"])
        partial = pathlib.Path(str(p) + ".dl")
        if taskport.is_reparse_point(partial):
            raise ValueError("临时下载文件是符号链接或重解析点")
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "exists": p.exists(),
            "path": str(p), "st_size": (p.stat().st_size if p.exists() else 0),
            "partial": partial.exists()}


def items_file_info(task_id, *, deps, keys=None):
    """Probe only requested task members. Legacy callers may omit keys."""
    if keys is not None:
        if (type(keys) is not list or len(keys) > 80
                or any(type(k) is not str or len(k) > 1024 for k in keys)):
            return {"ok": False}
        remaining = set(keys)
        if not remaining:
            return {"ok": True, "items": {}}
    t = deps.load_one(task_id)
    if t is None:
        return {"ok": False}
    folder = pathlib.Path(t["folder"])
    out = {}
    for ti in t["items"]:
        key = f"{ti.get('src', deps.default_source)}|{ti['msg']}"
        if keys is not None:
            if not remaining:
                break
            if key not in remaining:
                continue
            remaining.remove(key)
        if ti.get("history_only") is True:
            out[key] = {"exists": False, "partial": False}
            continue
        try:
            p = taskport.resolve_item_path(folder, ti["name"])
            partial = pathlib.Path(str(p) + ".dl")
            partial_ok = (not taskport.is_reparse_point(partial)
                          and partial.exists())
            out[key] = {"exists": p.exists(), "partial": partial_ok}
        except ValueError:
            out[key] = {"exists": False, "partial": False}
    return {"ok": True, "items": out}


def tasks_exportable(*, deps):
    """List tasks the user can pick for export."""
    out = []
    for t in deps.load_tasks():
        items = t.get("items") or []
        out.append({
            "id": str(t.get("id") or ""),
            "title": str(t.get("channel_title") or ""),
            "channel": str(t.get("channel") or ""),
            "created": str(t.get("created") or ""),
            "count": len(items),
            "done": sum(1 for i in items
                        if str(i.get("status")) == "done"),
        })
    return {"ok": True, "tasks": out}


def export_tasks(ids: list[str] | None, keep_status: bool = True, *,
                 deps) -> TaskExportResult:
    """Build a portable bundle for the selected task ids."""
    wanted = [str(x) for x in (ids or [])]
    if not wanted:
        return {"ok": False, "error": "没有选择任务"}
    root = deps.download_root()
    picked = [t for t in deps.load_tasks()
              if str(t.get("id")) in wanted]
    if {str(t["id"]) for t in picked} != set(wanted):
        return {"ok": False, "error": "部分或全部所选任务不存在或无法读取；未导出任何任务"}
    try:
        bundle = taskport.build_bundle(picked, root,
                                       keep_status=bool(keep_status))
        # The emitted bundle must pass the same validation as an import.
        taskport.parse_bundle(bundle)
        for task in bundle["tasks"]:
            taskport.resolve_folder(task["folder_rel"], root)
        taskport.validate_import_rpc_size(bundle)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": f"任务导出失败：{exc}"}
    return {"ok": True, "bundle": bundle,
            "filename": taskport.safe_bundle_filename(),
            "count": len(bundle["tasks"])}


def import_tasks(bundle: TaskBundle | dict[str, Any], *,
                 deps) -> TaskImportResult:
    """Import tasks with explicit all-or-nothing persistence reporting."""
    try:
        parsed = taskport.parse_bundle(bundle)
        root = deps.download_root()
        tasks = taskport.materialize(
            parsed, root, new_task_id=deps.new_task_id,
            id_exists=deps.task_id_exists)
        # Re-check imported folder components immediately before mkdir;
        # a symlink/reparse point must not redirect creation outside root.
        for raw_task, task in zip(parsed, tasks):
            safe_folder = taskport.resolve_folder(
                raw_task.get("folder_rel"), root)
            if pathlib.Path(task["folder"]) != safe_folder:
                raise ValueError("导入目录最终路径与校验结果不一致")
            task["folder"] = str(safe_folder)
    except (ValueError, OSError, RuntimeError) as exc:
        return {
            "ok": False, "partial": False, "count": 0, "tasks": [],
            "failed": {"stage": "validate"},
            "error": f"任务包校验失败：{exc}",
        }

    saved = []
    created_tasks = []

    def _rollback():
        remaining = []
        for created_task in reversed(created_tasks):
            if not deps.delete_task(created_task):
                remaining.append({
                    "id": created_task["id"],
                    "title": created_task["channel_title"],
                })
        return list(reversed(remaining))

    def _failure(task, stage, message):
        remaining = _rollback()
        return {
            "ok": False,
            "partial": bool(remaining),
            "count": len(remaining),
            "tasks": remaining,
            "failed": {
                "id": task.get("id") if task else None,
                "stage": stage,
            },
            "error": message,
        }

    for raw_task, t in zip(parsed, tasks):
        try:
            safe_folder = taskport.resolve_folder(raw_task["folder_rel"], root)
            if pathlib.Path(t["folder"]) != safe_folder:
                raise ValueError("导入目录在校验后发生变化")
            for item in t["items"]:
                taskport.resolve_item_path(safe_folder, item["name"])
                if item.get("rename"):
                    taskport.resolve_item_path(safe_folder, item["rename"])
            safe_folder.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError) as exc:
            return _failure(
                t, "folder",
                "导入目录创建失败（"
                f"{type(exc).__name__}）。请检查目录权限和磁盘空间。")

        if not deps.create_task(t):
            if deps.task_id_exists(t["id"]):
                message = "任务 ID 已存在，未覆盖原任务；请重新导入。"
            else:
                message = (
                    "任务清单写入失败。请检查任务数据目录权限、"
                    "磁盘可用空间及文件系统状态后重试。")
            return _failure(t, "persist", message)

        created_tasks.append(t)
        saved.append({"id": t["id"], "title": t["channel_title"]})

    return {
        "ok": True, "partial": False,
        "count": len(saved), "tasks": saved, "failed": None,
    }


def scan_content_key(item):
    """Unknown sizes and empty labels cannot establish a duplicate."""
    name, size = item.get("name"), item.get("size")
    if isinstance(name, str) and name.strip() and type(size) is int and size > 0:
        return name, size
    return None


def can_retry_copy(item):
    return (item.get("history_only") is not True and item.get("status") == "done" and
            item.get("interpolation") in ("pending", "cancelled", "failed", "conflict",
                                          "changed", "unavailable", "limit", "unsupported"))


def save_interpolation_option(t, fields, save_task):
    """Commit only after the editor has accepted the destination."""
    if "interpolate_downloads" not in fields:
        return True
    updated = dict(t)
    if fields["interpolate_downloads"] is True:
        updated["interpolate_downloads"] = True
    else:
        updated.pop("interpolate_downloads", None)
    if save_task(updated, force=True) is False:
        return False
    if "interpolate_downloads" in updated:
        t["interpolate_downloads"] = True
    else:
        t.pop("interpolate_downloads", None)
    return True


_RENAME_SAVE_FAILED = "任务清单保存失败，请检查写入权限和可用空间，并核对磁盘文件名后再重试。"


def edit_task_fields(task_id, fields, t, *, deps):
    """批量修改任务属性：title/parallel/folder（+move_files）。
    T50：目录有变化且勾选搬文件 → 建 move_folder 作业异步搬运，
    立即返回 {"ok": True, "job_id": ...}（请求线程只做 makedirs 与
    stat 级规划，不做任何文件搬运 IO）；纯路径修改仍瞬时同步。"""
    guard = _smb_guard_error(t)
    if guard is not None:
        return guard
    if _smb_task_state(t) == "smb" and _SMB_EDIT_FIELDS.intersection(fields):
        return {"ok": False, "error": _SMB_EDIT_DENIED}
    if "interpolate_downloads" in fields:
        enabled = fields["interpolate_downloads"]
        if type(enabled) is not bool or "smb_destination" in t:
            return {"ok": False, "error": "仅本地下载支持自动补帧"}
        if deps.active_session(task_id) is not None:
            return {"ok": False, "error": "请在任务停止后更改自动补帧设置"}
    if fields.get("title"):
        deps.rename_task(t, fields["title"])
        # live 会话同步：下载中的 force 保存用 sess.task 旧快照，
        # 不同步标题会把改名写回旧值。
        deps.sync_live_items(
            task_id, t, (), title=t.get("channel_title", ""))
    if fields.get("parallel"):
        deps.set_parallel(t, int(fields["parallel"]))
    # T51：账号偏好（不加新 RPC；T52 经 edit_task 切换任务偏好）。
    # 仅接受 main/alt1/auto；非法值不落盘。auto 时 pop 键；live
    # 会话存在时同步就地更新 sess.task（排队条目立即生效，不动
    # 正在下载的条目）。
    pref = fields.get("acct_pref")
    if pref is not None:
        if pref not in ("main", "alt1", "auto"):
            return {"ok": False,
                    "error": "acct_pref 仅支持 main/alt1/auto"}
        params = t.setdefault("params", {})
        if pref == "auto":
            params.pop("acct_pref", None)
        else:
            params["acct_pref"] = pref
        deps.save_task(t)
        sess = deps.active_session(task_id)
        if sess is not None:
            sp = sess.task.setdefault("params", {})
            if pref == "auto":
                sp.pop("acct_pref", None)
            else:
                sp["acct_pref"] = pref
    # T22：任务级重试次数（不加新 RPC；可选字段 params.retries，
    # 位于 acct_pref 块之后、folder 块之前）。字段存在才处理：
    # 仅接受 0..8 整数（bool/float/字符串均拒绝且不落盘）；
    # null/空串=恢复默认（pop 键）。合法值写 params、force 落盘、
    # live sess.task 同步——正在下载的条目下次重试生效
    # （download_one 每个 attempt 头经 sess.task 重取）。
    if "retries" in fields:
        raw = fields["retries"]
        if raw is None or raw == "":
            params = t.setdefault("params", {})
            params.pop("retries", None)
            deps.save_task(t, force=True)
            sess = deps.active_session(task_id)
            if sess is not None:
                sess.task.setdefault("params", {}).pop("retries", None)
        elif (isinstance(raw, int) and not isinstance(raw, bool)
                and 0 <= raw <= 8):
            params = t.setdefault("params", {})
            params["retries"] = raw
            deps.save_task(t, force=True)
            sess = deps.active_session(task_id)
            if sess is not None:
                sess.task.setdefault("params", {})["retries"] = raw
        else:
            return {"ok": False,
                    "error": "retries 仅支持 0..8 的整数"}
    # 2.3 智能重命名（不加新 RPC；与 T52 同走 edit_task，单发语义）：
    # renames=[{src,mid,name}]——已下载条目立即落盘改名（重名
    # ' (N)' 后缀、orig_name 记原名），未下载条目登记 ti["rename"]
    # 待下载完成即按此命名；restore=[{src,mid}]——多选还原命名
    # （回到 orig_name）。任一存在即返回本块结果（不与 folder 混用）。
    if "renames" in fields:
        rows = fields["renames"]
        if not isinstance(rows, list):
            return {"ok": False, "error": "renames 必须为列表"}
        renamed = recorded = 0
        warnings = []
        touched_keys = set()
        is_smb = _smb_task_state(t) == "smb"
        statuses = _status_snapshot(t["items"]) if is_smb else ()
        status_changed = False
        try:
            for row in rows:
                if not isinstance(row, dict):
                    return {"ok": False, "error": "renames 条目必须为对象"}
                try:
                    key = (row.get("src", deps.default_source),
                           int(row.get("mid")))
                except (TypeError, ValueError):
                    return {"ok": False, "error": "renames 条目 mid 无效"}
                ti = deps.find_item(t, key)
                if ti is None:
                    warnings.append(f"条目不存在：{key[1]}")
                    continue
                name = str(row.get("name") or "").strip()
                if not name:
                    continue
                touched_keys.add(key)
                r = deps.apply_item_rename(t, ti, name)
                if not r["ok"]:
                    detail = "改名失败" if is_smb else r["error"]
                    warnings.append(f"#{key[1]} {detail}")
                elif r["renamed"]:
                    renamed += 1
                else:
                    recorded += 1
        finally:
            if is_smb:
                status_changed = _restore_status_snapshot(statuses)
        if deps.save_task(t, force=True) is False:
            return {"ok": False, "error": _RENAME_SAVE_FAILED}
        deps.sync_live_items(task_id, t, touched_keys)
        if status_changed:
            return {"ok": False, "error": _SMB_STATUS_CHANGE_DENIED}
        return {"ok": True, "renamed": renamed, "recorded": recorded,
                "warnings": warnings}
    if "restore" in fields:
        rows = fields["restore"]
        if not isinstance(rows, list):
            return {"ok": False, "error": "restore 必须为列表"}
        rkeys = []
        for row in rows:
            if not isinstance(row, dict):
                return {"ok": False, "error": "restore 条目必须为对象"}
            try:
                rkeys.append((row.get("src", deps.default_source),
                              int(row.get("mid"))))
            except (TypeError, ValueError):
                return {"ok": False, "error": "restore 条目 mid 无效"}
        is_smb = _smb_task_state(t) == "smb"
        statuses = _status_snapshot(t["items"]) if is_smb else ()
        status_changed = False
        try:
            out = deps.restore_item_names(t, rkeys)
        finally:
            if is_smb:
                status_changed = _restore_status_snapshot(statuses)
        if is_smb and out.get("errors"):
            out = dict(out)
            out["errors"] = ["还原命名失败"] * len(out["errors"])
        if deps.save_task(t, force=True) is False:
            return {"ok": False, "error": _RENAME_SAVE_FAILED}
        deps.sync_live_items(task_id, t, rkeys)
        if status_changed:
            return {"ok": False, "error": _SMB_STATUS_CHANGE_DENIED}
        return out
    return None


async def append_from_channel(client, task, params, *, search_videos,
                              append_records):
    """Search the task's channel and append only new records."""
    entity = await client.get_entity(task["channel"])
    records, _meta = await search_videos(client, entity, params)
    added = append_records(task, records)
    return added, len(records) - added


def create_task_group(tasks, *, create_task, delete_task):
    """Compensating rollback, not a crash-atomic multi-file transaction."""
    created = []
    for task in tasks:
        if not create_task(task):
            remaining = []
            for prior in reversed(created):
                if not delete_task(prior):
                    remaining.append(prior["id"])
            return {
                "ok": False, "partial": bool(remaining),
                "remaining_task_ids": list(reversed(remaining)),
                "failed_task_id": task["id"],
                "error": ("任务清单创建失败；部分已创建记录无法回滚，请检查任务库"
                          if remaining else "任务 ID 冲突或任务清单无法安全创建，请重试"),
            }
        created.append(task)
    return {"ok": True}


def records_for_task(task, todo, default_source=taskport.DEFAULT_SOURCE):
    """Match the records of one shard by source and message, in dispatch order."""
    # Channel posts and comments have independent numeric ID sequences.
    keys = {(item.get("src", default_source), item["msg"]) for item in task["items"]}
    return [r for r in todo if (r.get("src", default_source), r["msg"].id) in keys]


def prepare_terminal_tasks(channel, title, params, todo, parallel, *,
                           root, safe_name, make_task_item, build_task_dicts,
                           create_task, delete_task):
    """Create the task group without overwriting existing records."""
    folder = root / safe_name(title, channel)
    folder.mkdir(parents=True, exist_ok=True)
    items = [make_task_item(it) for it in todo]
    tasks = build_task_dicts(channel, title, dict(params, parallel=parallel),
                             str(folder), items)
    result = create_task_group(tasks, create_task=create_task,
                               delete_task=delete_task)
    if not result["ok"]:
        detail = ", ".join(result["remaining_task_ids"])
        raise RuntimeError(result["error"] + (f"：{detail}" if detail else ""))
    return tasks, records_for_task(tasks[0], todo)
