"""Typed task contracts, validation and explicit state transitions."""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal, TypedDict

from tvd_smb import normalize_smb_subdir


_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")
_SMB_TARGET_ID_RE = re.compile(r"smb-[a-f0-9]{64}")


class ItemStatus(str, Enum):
    PENDING = "pending"
    DONE = "done"
    EXISTS = "exists"
    FAILED = "failed"
    SKIPPED = "skipped"
    # Historical/crash residues. Readable for reconciliation, not new writes.
    DOWNLOADING = "downloading"
    CANCELLED = "cancelled"


class SessionPhase(str, Enum):
    PREPARING = "preparing"
    DISK_CHECK = "disk_check"
    FETCHING = "fetching"
    REFRESHING = "refreshing"
    DOWNLOADING = "downloading"
    FLOOD_WAIT = "flood_wait"
    RECONCILING = "reconciling"
    DONE = "done"
    ABORTED = "aborted"
    ERROR = "error"


class _TaskItemRequired(TypedDict):
    msg: int
    name: str
    size: int
    status: str


class TaskItem(_TaskItemRequired, total=False):
    history_only: bool
    src: str
    date: str
    text: str
    ref_text: str
    duration: int
    error: str
    rename: str
    orig_name: str
    acct: str


class _TaskRequired(TypedDict):
    id: str
    items: list[TaskItem]


class Task(_TaskRequired, total=False):
    preserve_folder: bool
    schema_version: int
    created: str
    channel: str | int
    channel_title: str
    folder: str
    params: dict[str, Any]
    last_msg_id: int
    smb_destination: dict[str, str]


class PlannedItem(TypedDict):
    mid: int
    src: str
    name: str
    size: int
    date: str


class SessionSnapshot(TypedDict, total=False):
    task_id: str
    task_total: int
    task_finished: int
    phase: str
    phase_detail: str
    phase_index: int
    phase_total: int
    health: dict[str, Any] | None


class _TaskBundleItemRequired(TypedDict):
    msg: int
    name: str
    size: int


class TaskBundleItem(_TaskBundleItemRequired, total=False):
    rename: str
    src: str
    date: str
    duration: int
    text: str
    ref_text: str
    status: str


class _TaskBundleTaskRequired(TypedDict):
    folder_rel: str
    items: list[TaskBundleItem]


class TaskBundleTask(_TaskBundleTaskRequired, total=False):
    id: str
    created: str
    channel: str | int
    channel_title: str
    params: dict[str, Any]
    item_count: int


class TaskBundle(TypedDict):
    format: Literal["tgvd-task-bundle"]
    version: int
    tasks: list[TaskBundleTask]
    count: int
    exported_at: str


class TaskImportFailure(TypedDict, total=False):
    id: str | None
    stage: str


class TaskImportResult(TypedDict, total=False):
    ok: bool
    partial: bool
    count: int
    tasks: list[dict[str, str]]
    failed: TaskImportFailure | None
    error: str


class TaskExportResult(TypedDict, total=False):
    ok: bool
    bundle: TaskBundle
    filename: str
    count: int
    error: str


class DownloadSessionResult(TypedDict):
    status: Literal["done", "aborted", "error"]
    error: str
    counters: dict[str, int]


# Keep the existing phase table byte-for-byte in meaning.
_PHASE_NEXT = {
    "preparing": frozenset({"disk_check", "error", "aborted"}),
    # done 仅是"零记录/空计划的正常收尾"边：fetching 一批记录都没入队
    # （全部条目已删除）或空 planned 直接结束；不得再放宽其它边。
    "disk_check": frozenset(
        {"reconciling", "fetching", "downloading", "done", "error", "aborted"}),
    "reconciling": frozenset(
        {"fetching", "downloading", "error", "aborted"}),
    "fetching": frozenset(
        {"downloading", "flood_wait", "done", "error", "aborted"}),
    "downloading": frozenset(
        {"refreshing", "flood_wait", "done", "error", "aborted"}),
    "refreshing": frozenset({"downloading", "error", "aborted"}),
    "flood_wait": frozenset({"fetching", "downloading", "error", "aborted"}),
    "done": frozenset(),
    "aborted": frozenset(),
    "error": frozenset(),
}


def phase_transition_ok(old: str, new: str) -> bool:
    return isinstance(old, str) and isinstance(new, str) and new in _PHASE_NEXT.get(old, ())


# Edges are keyed by both actor/cause and the current state. This prevents a
# late worker callback from overwriting an explicit user skip, and keeps
# reconciliation from changing the user's skipped terminal intent.
_ALL_ITEM_STATES = frozenset(status.value for status in ItemStatus)
_TRANSITION_EDGES = {
    "manual": {
        state: frozenset({"pending", "skipped"})
        for state in _ALL_ITEM_STATES
    },
    "download": {
        "pending": frozenset({"done", "exists", "failed", "skipped"}),
        "downloading": frozenset({"done", "exists", "failed", "skipped"}),
        "skipped": frozenset({"skipped"}),
    },
    "fetch": {
        "pending": frozenset({"pending", "failed"}),
        "failed": frozenset({"pending", "failed"}),
        "skipped": frozenset({"pending", "failed"}),
    },
    # Explicit resume is user/worker intent and may reset any known state.
    "resume": {
        state: frozenset({"pending"})
        for state in _ALL_ITEM_STATES
    },
    # Disk facts may repair stale states, but skipped is deliberately absent.
    "reconcile": {
        "pending": frozenset({"failed", "exists"}),
        "done": frozenset({"pending", "failed"}),
        "exists": frozenset({"pending", "failed"}),
        "failed": frozenset({"pending", "exists"}),
        "downloading": frozenset({"pending", "exists", "failed"}),
        "cancelled": frozenset({"pending", "failed"}),
        "skipped": frozenset(),
    },
}
TransitionCause = Literal["manual", "download", "fetch", "resume", "reconcile"]


def transition_item(item: TaskItem, target: str, *, cause: TransitionCause) -> None:
    """Validate the source/cause/target edge before mutating the JSON dict."""
    if not isinstance(item, dict):
        raise ValueError("invalid task item")
    try:
        value = ItemStatus(target).value
    except (ValueError, TypeError) as exc:
        raise ValueError("unknown item status") from exc
    current = item.get("status")
    if type(current) is not str:
        raise ValueError("unknown current item status")
    try:
        old = ItemStatus(current).value
    except (ValueError, TypeError) as exc:
        raise ValueError("unknown current item status") from exc
    edges = _TRANSITION_EDGES.get(cause)
    if edges is None or value not in edges.get(old, frozenset()):
        raise ValueError(f"invalid item transition: {cause}: {old} -> {value}")
    if cause == "manual":
        item.pop("history_only", None)
    item["status"] = value


def validate_task_header(task: Any) -> str | None:
    """Validate the task envelope without rejecting unknown extension fields."""
    if not isinstance(task, dict):
        return "task: expected object"
    task_id = task.get("id")
    if not isinstance(task_id, str) or _TASK_ID_RE.fullmatch(task_id) is None:
        return "id: expected a safe 1-100 character task ID"
    if not isinstance(task.get("items"), list):
        return "items: expected list"
    for field in ("created", "channel_title", "folder"):
        if field in task and not isinstance(task[field], str):
            return f"{field}: expected string"
    if "channel" in task:
        channel = task["channel"]
        if not (isinstance(channel, str)
                or (isinstance(channel, int) and not isinstance(channel, bool))):
            return "channel: expected string or integer"
    if "params" in task and not isinstance(task["params"], dict):
        return "params: expected object"
    if "schema_version" in task:
        version = task["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            return "schema_version: expected positive integer"
    if "last_msg_id" in task:
        last_msg_id = task["last_msg_id"]
        if (isinstance(last_msg_id, bool) or not isinstance(last_msg_id, int)
                or last_msg_id < 0):
            return "last_msg_id: expected nonnegative integer"
    if "smb_destination" in task:
        destination = task["smb_destination"]
        if (
            type(destination) is not dict
            or set(destination) != {"kind", "id", "subdir"}
            or destination.get("kind") != "smb"
            or not isinstance(destination.get("id"), str)
            or _SMB_TARGET_ID_RE.fullmatch(destination["id"]) is None
            or not isinstance(destination.get("subdir"), str)
        ):
            return "smb_destination: invalid destination"
        try:
            normalized = normalize_smb_subdir(destination["subdir"])
        except (TypeError, ValueError):
            return "smb_destination: invalid subdir"
        if normalized != destination["subdir"]:
            return "smb_destination: subdir must use normalized forward slashes"
    return None


def validate_task_items(task: Any) -> str | None:
    """Validate core item fields while retaining optional/unknown legacy metadata."""
    if not isinstance(task, dict) or not isinstance(task.get("items"), list):
        return "items: expected list"
    for index, item in enumerate(task["items"]):
        if not isinstance(item, dict):
            return f"items[{index}]: not an object"
        mid = item.get("msg")
        if isinstance(mid, bool) or not isinstance(mid, int):
            return f"items[{index}].msg: expected integer"
        name = item.get("name")
        if not isinstance(name, str) or not name:
            return f"items[{index}].name: expected nonempty string"
        size = item.get("size", 0)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            return f"items[{index}].size: expected nonnegative integer"
        if "size" not in item:
            return f"items[{index}].size: missing"
        status = item.get("status")
        if type(status) is not str:
            return f"items[{index}].status: expected plain string"
        try:
            ItemStatus(status)
        except (ValueError, TypeError):
            return f"items[{index}].status: unknown or missing"
        if "src" in item and not isinstance(item["src"], str):
            return f"items[{index}].src: expected string"
    return None


def validate_task(task: Any) -> str | None:
    """Validate the full persisted task envelope and its core item contracts."""
    issue = validate_task_header(task)
    if issue is not None:
        return issue
    return validate_task_items(task)
