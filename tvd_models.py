"""Typed task contracts and explicit state transitions.

The JSON wire format remains dictionaries containing plain strings. Runtime
sessions and RPC snapshots have separate types; no serialized Enum objects.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal, TypedDict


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
    schema_version: int
    created: str
    channel: str
    channel_title: str
    folder: str
    params: dict[str, Any]
    last_msg_id: int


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


# Mutations are authorized by the actor, rather than treating all statuses
# as an unrestricted graph. Disk reconciliation may repair stale states;
# explicit user actions may intentionally reset even a completed item.
_TRANSITION_TARGETS = {
    "manual": frozenset({"pending", "skipped"}),
    "download": frozenset({"done", "exists", "failed", "skipped"}),
    "fetch": frozenset({"pending", "failed"}),
    "resume": frozenset({"pending"}),
    "reconcile": frozenset({"pending", "exists", "failed"}),
}
TransitionCause = Literal["manual", "download", "fetch", "resume", "reconcile"]


def transition_item(item: TaskItem, target: str, *, cause: TransitionCause) -> None:
    """Reject unknown/unsupported targets before mutating the original dict."""
    try:
        value = ItemStatus(target).value
    except (ValueError, TypeError) as exc:
        raise ValueError("unknown item status") from exc
    if value not in _TRANSITION_TARGETS.get(cause, ()):
        raise ValueError(f"invalid item transition: {cause} -> {value}")
    item["status"] = value


def validate_task_items(task: Task) -> str | None:
    """Validate fields consumed by core loops, without changing legacy bytes.

    Optional metadata and unknown extension fields are retained. Historical
    downloading/cancelled states remain readable for repair. Full task-header
    and import validation are staged separately.
    """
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
        try:
            ItemStatus(item.get("status"))
        except (ValueError, TypeError):
            return f"items[{index}].status: unknown or missing"
        if "src" in item and not isinstance(item["src"], str):
            return f"items[{index}].src: expected string"
    return None
