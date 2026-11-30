"""Typed persistence contracts, runtime snapshots, RPC DTOs and state policies.

Persisted tasks remain ordinary UTF-8 JSON dictionaries. Runtime session
objects live in tvd_session; the DTO builders below create detached,
JSON-compatible response objects and never expose live mutable state.
"""
from __future__ import annotations

import copy
import re
from enum import Enum
from typing import Any, Literal, Mapping, TypedDict, cast


class ItemStatus(str, Enum):
    PENDING = "pending"
    DONE = "done"
    EXISTS = "exists"
    FAILED = "failed"
    SKIPPED = "skipped"
    # Historical/crash residues: accepted when reading and repairing v1 JSON.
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


class PersistedTaskItem(_TaskItemRequired, total=False):
    src: str
    date: str
    text: str
    ref_text: str
    duration: int
    error: str
    rename: str
    orig_name: str
    acct: str


# Backwards-compatible name used by existing core modules.
TaskItem = PersistedTaskItem


class _TaskRequired(TypedDict):
    id: str
    items: list[PersistedTaskItem]


class PersistedTask(_TaskRequired, total=False):
    schema_version: int
    created: str
    channel: str
    channel_title: str
    folder: str
    params: dict[str, Any]
    last_msg_id: int


Task = PersistedTask


class PlannedItem(TypedDict):
    mid: int
    src: str
    name: str
    size: int
    date: str


class SessionSnapshot(TypedDict, total=False):
    """Detached runtime/session snapshot exposed to UI and RPC consumers."""
    task_id: str
    task_total: int
    task_finished: int
    health: dict[str, Any] | None
    phase: str
    phase_detail: str
    phase_index: int
    phase_total: int


class TaskItemDTO(PersistedTaskItem):
    """RPC-safe item projection; status is always a plain JSON string."""


class _TaskDTORequired(TypedDict):
    id: str
    items: list[TaskItemDTO]


class TaskDTO(_TaskDTORequired, total=False):
    """Detached task detail DTO. Unknown JSON extension keys are preserved."""
    schema_version: int
    created: str
    channel: str
    channel_title: str
    folder: str
    params: dict[str, Any]
    last_msg_id: int


class TaskCountsDTO(TypedDict):
    total: int
    done: int
    exists: int
    pending: int
    failed: int
    skipped: int
    total_bytes: int
    done_bytes: int
    finished: int
    unfinished: int


class TaskSummaryDTO(TypedDict):
    id: str
    channel_title: str
    channel: str
    created: str
    finished: int
    total: int
    pending: int
    failed: int
    skipped: int
    total_bytes: int
    done_bytes: int
    acct: str


class TaskDetailResponseDTO(TypedDict, total=False):
    ok: bool
    task: TaskDTO
    counts: TaskCountsDTO
    error: str


class TaskListItemDTO(TypedDict):
    id: str
    channel_title: str
    channel: str
    created: str
    finished: int
    total: int
    pending: int
    failed: int
    skipped: int
    total_bytes: int
    done_bytes: int
    acct: str


class TaskExportableDTO(TypedDict):
    id: str
    title: str
    channel: str
    created: str
    count: int
    done: int


class EditorTaskDTO(TypedDict):
    id: str
    channel_title: str
    channel: str
    folder: str
    parallel: int
    created: str
    name_wide: str
    retries: int | str


class EditorDataResponseDTO(TypedDict, total=False):
    ok: bool
    task: EditorTaskDTO
    items: list[TaskItemDTO]
    counts: TaskCountsDTO
    error: str


class ImportTaskItem(TypedDict):
    msg: int
    name: str
    size: int
    status: str
    src: str
    date: str
    text: str
    ref_text: str
    duration: int


class ImportTaskDraft(TypedDict):
    channel: str
    channel_title: str
    params: dict[str, Any]
    folder_rel: str
    items: list[ImportTaskItem]


# Keep the existing phase table byte-for-byte in meaning.
_PHASE_NEXT = {
    "preparing": frozenset({"disk_check", "error", "aborted"}),
    # done is only a normal close for an empty plan.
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
    return (isinstance(old, str) and isinstance(new, str)
            and new in _PHASE_NEXT.get(old, ()))


_ALL_ITEM_STATUSES = frozenset(status.value for status in ItemStatus)
_TRANSITIONS: dict[str, dict[str, frozenset[str]]] = {
    # A deliberate user action may reset any valid persisted state.
    "manual": {
        "pending": _ALL_ITEM_STATUSES,
        "skipped": _ALL_ITEM_STATUSES,
    },
    # Worker outcomes may only settle an item that was eligible/in-flight.
    "download": {
        "done": frozenset({"pending", "failed", "downloading", "cancelled"}),
        "exists": frozenset({"pending", "failed", "downloading", "cancelled"}),
        "failed": frozenset({"pending", "failed", "downloading", "cancelled"}),
        "skipped": frozenset({"pending", "downloading", "cancelled"}),
    },
    # Telegram fetch can refresh failed/pending records or mark them missing.
    "fetch": {
        "pending": frozenset({"pending", "failed"}),
        "failed": frozenset({"pending", "failed"}),
    },
    # Resume may explicitly re-queue any non-active or historical state.
    "resume": {
        "pending": _ALL_ITEM_STATUSES,
    },
    # Reconciliation is a disk-fact repair, not a user/download transition.
    "reconcile": {
        "pending": frozenset({"done", "exists", "failed", "downloading", "cancelled"}),
        "exists": frozenset({"pending", "failed", "downloading"}),
        "failed": frozenset({"pending", "done", "exists", "downloading", "cancelled"}),
    },
}
TransitionCause = Literal["manual", "download", "fetch", "resume", "reconcile"]


def transition_item(
    item: TaskItem, target: str, *, cause: TransitionCause
) -> None:
    """Validate both source and destination before mutating a persisted item."""
    try:
        old = ItemStatus(item.get("status")).value
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("unknown current item status") from exc
    try:
        new = ItemStatus(target).value
    except (ValueError, TypeError) as exc:
        raise ValueError("unknown item status") from exc
    allowed_sources = _TRANSITIONS.get(cause, {}).get(new)
    if allowed_sources is None:
        raise ValueError(f"invalid item transition cause/target: {cause} -> {new}")
    # Same-state outcomes are idempotent; all other edges are actor-specific.
    if old != new and old not in allowed_sources:
        raise ValueError(f"invalid item transition: {cause}: {old} -> {new}")
    item["status"] = new


_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")


def validate_task_header(
    task: Any, *, expected_id: str | None = None, schema_version: int = 1
) -> str | None:
    """Validate the persisted task envelope without rewriting legacy fields.

    Only id/items are mandatory in v1; historical optional header fields remain
    optional, but when present they must have the shape consumed by the core.
    Unknown extension keys are intentionally retained for forward compatibility.
    """
    if not isinstance(task, dict):
        return "task: expected object"
    task_id = task.get("id")
    if not isinstance(task_id, str) or not _TASK_ID_RE.fullmatch(task_id):
        return "id: expected safe nonempty task id"
    if expected_id is not None and task_id != expected_id:
        return "id: does not match filename"
    if not isinstance(task.get("items"), list):
        return "items: expected list"
    version = task.get("schema_version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return "schema_version: expected positive integer"
    if version > schema_version:
        return f"schema_version: unsupported future version {version}"
    for key in ("created", "channel", "channel_title", "folder"):
        if key in task and not isinstance(task[key], str):
            return f"{key}: expected string"
    if "params" in task and not isinstance(task["params"], dict):
        return "params: expected object"
    if "last_msg_id" in task:
        value = task["last_msg_id"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return "last_msg_id: expected nonnegative integer"
    return None


def validate_task_items(task: Any) -> str | None:
    """Validate all persisted item fields, allowing unknown extension keys."""
    if not isinstance(task, dict) or not isinstance(task.get("items"), list):
        return "items: expected list"
    string_fields = (
        "src", "date", "text", "ref_text", "error", "rename", "orig_name", "acct",
    )
    for index, item in enumerate(task["items"]):
        prefix = f"items[{index}]"
        if not isinstance(item, dict):
            return f"{prefix}: expected object"
        mid = item.get("msg")
        if isinstance(mid, bool) or not isinstance(mid, int) or mid < 1:
            return f"{prefix}.msg: expected positive integer"
        name = item.get("name")
        if not isinstance(name, str) or not name:
            return f"{prefix}.name: expected nonempty string"
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            return f"{prefix}.size: expected nonnegative integer"
        try:
            ItemStatus(item.get("status"))
        except (ValueError, TypeError):
            return f"{prefix}.status: unknown or missing"
        for key in string_fields:
            if key in item and not isinstance(item[key], str):
                return f"{prefix}.{key}: expected string"
        if "duration" in item:
            duration = item["duration"]
            if (isinstance(duration, bool) or not isinstance(duration, int)
                    or duration < 0):
                return f"{prefix}.duration: expected nonnegative integer"
    return None


def validate_task(
    task: Any, *, expected_id: str | None = None, schema_version: int = 1
) -> str | None:
    """Validate a complete v1 persisted task for read/write/create boundaries."""
    issue = validate_task_header(
        task, expected_id=expected_id, schema_version=schema_version)
    if issue is not None:
        return issue
    return validate_task_items(task)


def to_task_item_dto(item: Mapping[str, Any]) -> TaskItemDTO:
    """Return a detached RPC-safe item copy; keep extension keys and strings."""
    return cast(TaskItemDTO, copy.deepcopy(dict(item)))


def to_task_dto(task: Mapping[str, Any]) -> TaskDTO:
    """Return a detached RPC-safe task copy, never the mutable runtime dict."""
    return cast(TaskDTO, copy.deepcopy(dict(task)))


def to_task_counts_dto(counts: Mapping[str, Any]) -> TaskCountsDTO:
    """Return a detached task-count projection for an RPC response."""
    return cast(TaskCountsDTO, copy.deepcopy(dict(counts)))
