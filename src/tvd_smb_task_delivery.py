"""Resolve verified ordinary-SMB destinations for persisted download tasks.

This module is deliberately limited to task delivery resolution. Profile
transport, server authentication, file transfer and read-back live in
``tvd_smb_direct_delivery``.
"""
from __future__ import annotations

import ctypes
import os
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
import re
import stat
import time

import taskport
from tvd_smb import normalize_smb_subdir
from tvd_smb_delivery import require_unattempted_publish


_DIRECT_PIN = "direct-smb3-445"
_TARGET_ID = re.compile(r"smb-[a-f0-9]{64}")
_TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_CONTROL = frozenset(chr(value) for value in range(32)) | {chr(127)}
_FORBIDDEN = frozenset('<>:"/\\|?*')
_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{kind}{suffix}" for kind in ("COM", "LPT")
       for suffix in "123456789¹²³"}
)
_SCAN_KEYS = frozenset({
    "scan", "scan_token", "scan_task_id", "scan_group_info",
    "scan_base_title", "scan_date",
})
_BINDING_CHECK_SECONDS = 1.0


def _verified_profile_locked(store, target_id):
    if type(target_id) is not str or _TARGET_ID.fullmatch(target_id) is None:
        raise ValueError("unknown_smb_destination")
    matches = [
        profile for profile in store.profiles().values()
        if getattr(profile, "target_id", None) == target_id
    ]
    if len(matches) != 1:
        raise ValueError("unknown_smb_destination")
    profile = matches[0]
    if (
        getattr(profile, "is_direct", False) is not True
        or getattr(profile, "pin", None) != _DIRECT_PIN
        or getattr(profile, "port", None) != 445
        or getattr(profile, "state", None) != "verified"
        or type(getattr(profile, "key", None)) is not str
        or not getattr(profile, "key")
        or type(getattr(profile, "binding", None)) is not str
        or not getattr(profile, "binding")
    ):
        raise ValueError("unverified_smb_profile")
    return profile


def _verified_profile(store, target_id):
    lock = getattr(store, "lock", None)
    if lock is None or not callable(getattr(lock, "__enter__", None)):
        raise ValueError("invalid_smb_profile_store")
    with lock:
        return _verified_profile_locked(store, target_id)


def validate_destination(store, destination):
    """Validate one complete destination and return its canonical dict."""
    if (
        type(destination) is not dict
        or set(destination) != {"kind", "id", "subdir"}
        or destination.get("kind") != "smb"
    ):
        raise ValueError("invalid_smb_destination")
    target_id = destination.get("id")
    if type(target_id) is not str or _TARGET_ID.fullmatch(target_id) is None:
        raise ValueError("invalid_smb_destination")
    profile = _verified_profile(store, target_id)
    try:
        subdir = normalize_smb_subdir(destination.get("subdir"))
    except (TypeError, ValueError):
        raise ValueError("invalid_smb_subdir") from None
    return {"kind": "smb", "id": profile.target_id, "subdir": subdir}


def _windows_drive_type(root):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_drive_type = kernel32.GetDriveTypeW
    get_drive_type.argtypes = [ctypes.c_wchar_p]
    get_drive_type.restype = ctypes.c_uint
    return int(get_drive_type(root))


def _safe_component(value):
    return (
        type(value) is str
        and bool(value)
        and value not in {".", ".."}
        and value == value.strip()
        and not value.endswith((".", " "))
        and not any(char in _CONTROL or char in _FORBIDDEN for char in value)
        and value.split(".", 1)[0].rstrip(" .").upper() not in _DEVICES
    )


def is_local_folder(path):
    """Return true only for an existing native local directory.

    UNC/device paths and mapped network drives fail without opening the remote
    target. Symlink/reparse traversal is rejected as well.
    """
    try:
        if not isinstance(path, (str, os.PathLike)):
            return False
        raw = os.fspath(path)
        if type(raw) is not str or not raw or any(char in _CONTROL for char in raw):
            return False
        parsed = PureWindowsPath(raw)
        if raw.startswith(("\\\\", "//")) or str(parsed.drive).startswith("\\\\"):
            return False
        candidate = Path(raw)
        if not candidate.is_absolute():
            return False
        if os.name == "nt":
            if re.fullmatch(r"[A-Za-z]:", candidate.drive) is None:
                return False
            # DRIVE_REMOTE (4), DRIVE_NO_ROOT_DIR (1), CD-ROM and unknown
            # mappings are not writable local download folders.
            if _windows_drive_type(candidate.drive + "\\") not in {2, 3, 6}:
                return False
            parts = candidate.parts[1:]
        else:
            if str(candidate).startswith(("/dev/", "/proc/", "/sys/")):
                return False
            parts = candidate.parts[1:]
        if any(not _safe_component(part) for part in parts):
            return False
        current = Path(candidate.anchor)
        for part in parts:
            current /= part
            if not current.exists():
                return False
            info = current.lstat()
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if (
                stat.S_ISLNK(info.st_mode)
                or bool(getattr(info, "st_file_attributes", 0) & reparse)
                or not stat.S_ISDIR(info.st_mode)
            ):
                return False
        return os.access(candidate, os.R_OK | os.X_OK)
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def _scan_origin(task):
    params = task.get("params")
    return (
        any(key in task for key in _SCAN_KEYS)
        or (isinstance(params, Mapping) and any(key in params for key in _SCAN_KEYS))
    )


def validate_scan_origin(store, task, source_loader=None):
    """Accept only a persisted scan batch inherited from the same SMB source.

    Generic delivery callers still reject scan-origin metadata. The trusted
    application supplies its own task loader; client-provided paths, tokens,
    credentials and destination overrides never authorize delivery.
    """
    if not _scan_origin(task):
        return
    params = task.get("params")
    if (not callable(source_loader) or not isinstance(params, Mapping)
            or any(key in task for key in _SCAN_KEYS)
            or any(key in params for key in ("scan", "scan_token", "scan_group_info"))):
        raise ValueError("scan_destination_not_allowed")
    source_id = params.get("scan_task_id")
    if (type(source_id) is not str or _TASK_ID.fullmatch(source_id) is None
            or source_id == task.get("id")):
        raise ValueError("scan_destination_not_allowed")
    source = source_loader(source_id)
    if (not isinstance(source, Mapping) or source.get("id") != source_id
            or source.get("channel") != task.get("channel")
            or "smb_destination" not in source):
        raise ValueError("scan_destination_not_allowed")
    # Both definitions must identify the currently verified identical saved
    # profile and canonical subdirectory. Never trust the local spool path.
    inherited = validate_destination(store, source["smb_destination"])
    current = validate_destination(store, task.get("smb_destination"))
    if inherited != current or current != task.get("smb_destination"):
        raise ValueError("scan_destination_not_allowed")


def _task_registration(task):
    if not isinstance(task, Mapping):
        raise ValueError("invalid_task")
    task_id = task.get("id")
    folder = task.get("folder")
    items = task.get("items")
    if (
        type(task_id) is not str
        or _TASK_ID.fullmatch(task_id) is None
        or type(folder) is not str
        or type(items) is not list
        or not items
        or is_local_folder(folder) is not True
    ):
        raise ValueError("invalid_task")
    registered = {}
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("invalid_task")
        message_id = item.get("msg")
        source = item.get("src")
        name = item.get("name")
        rename = item.get("rename")
        if (
            type(message_id) is not int
            or (source is not None and type(source) is not str)
            or type(name) is not str
            or (rename is not None and type(rename) is not str)
        ):
            raise ValueError("invalid_task")
        try:
            taskport.validate_media_name(name)
            if rename is not None:
                taskport.validate_media_name(rename)
        except ValueError:
            raise ValueError("invalid_task") from None
        key = (source, message_id)
        if key in registered:
            raise ValueError("invalid_task")
        registered[key] = (name, rename)
    return task_id, Path(folder), registered


def _match_item(item, registered):
    if not isinstance(item, Mapping):
        raise ValueError("source_not_registered")
    message_id = item.get("mid")
    message = item.get("msg")
    if type(message_id) is not int:
        message_id = message if type(message) is int else getattr(message, "id", None)
    source = item.get("src")
    name = item.get("name")
    if type(message_id) is not int or type(name) is not str:
        raise ValueError("source_not_registered")
    registered_name, rename = registered.get((source, message_id), (None, None))
    if registered_name != name:
        raise ValueError("source_not_registered")
    final = rename or name
    try:
        final = taskport.validate_media_name(final)
    except ValueError:
        raise ValueError("invalid_destination_filename") from None
    return name, final


def _source_path(target, folder, final):
    try:
        requested = Path(os.fspath(target))
        if not requested.is_absolute():
            raise ValueError
        source = taskport.resolve_item_path(folder, final)
        if requested.resolve(strict=False) != source:
            raise ValueError
        if taskport.is_reparse_point(source):
            raise ValueError
        if not source.exists() or not source.is_file():
            raise ValueError
        return source
    except (OSError, RuntimeError, TypeError, ValueError):
        raise ValueError("source_not_registered") from None


def _session_cancel(store, expected_profile, state, cancelled, task_id):
    session = state.get("session") if isinstance(state, Mapping) else None
    live_task = getattr(session, "task", None)
    if isinstance(live_task, Mapping) and live_task.get("id") != task_id:
        raise ValueError("task_session_changed")
    abort = getattr(session, "abort", None)
    state_cancel = state.get("cancelled") if isinstance(state, Mapping) else None
    expected = expected_profile.target_id, expected_profile.binding
    last_check = time.monotonic()

    def binding_changed():
        nonlocal last_check
        now = time.monotonic()
        if now - last_check < _BINDING_CHECK_SECONDS:
            return False
        last_check = now
        with store.lock:
            matches = [
                profile for profile in store.profiles().values()
                if getattr(profile, "target_id", None) == expected[0]
            ]
        if len(matches) != 1:
            return True
        return (matches[0].target_id, matches[0].binding) != expected

    def requested():
        return bool(
            cancelled()
            or (callable(state_cancel) and state_cancel())
            or (abort is not None and abort.is_set())
            or binding_changed()
        )

    return requested


class _ScanDelivery:
    """Bind a validated scan to one task and recheck its source before use."""

    def __init__(self, store, task, source_loader, deliver):
        self.store = store
        self.task = task
        self.loader = source_loader
        self.deliver = deliver
        self.binding = self._identity(task)

    @staticmethod
    def _identity(task):
        return (task["id"], task["folder"], task["channel"],
                task["params"]["scan_task_id"], dict(task["smb_destination"]))

    def check(self, task):
        if task is not self.task or self.binding != self._identity(task):
            raise ValueError("scan_destination_not_allowed")
        validate_scan_origin(self.store, task, self.loader)

    def __call__(self, *args, **kwargs):
        self.check(self.task)
        return self.deliver(*args, **kwargs)


def check_scan_delivery(task, delivery):
    if _scan_origin(task) or isinstance(delivery, _ScanDelivery):
        if not isinstance(delivery, _ScanDelivery):
            raise ValueError("scan_destination_not_allowed")
        delivery.check(task)


def resolve_delivery(store, task, *, source_loader=None):
    """Return a per-item delivery callback, or None for a trusted local task.

    The top-level field absent means local only after the task ID, local spool,
    and members validate. A present but malformed destination always fails
    closed. Scan-origin batches need trusted persisted source validation.
    """
    task_id, folder, registered = _task_registration(task)
    if "smb_destination" not in task:
        return None
    validate_scan_origin(store, task, source_loader)
    destination = validate_destination(store, task.get("smb_destination"))
    expected_profile = _verified_profile(store, destination["id"])

    def deliver_verified(
        target,
        item,
        state,
        *,
        cancelled=lambda: False,
    ):
        if not callable(cancelled):
            raise TypeError("cancelled must be callable")
        cancel = _session_cancel(
            store, expected_profile, state, cancelled, task_id,
        )
        if cancel():
            return False
        name, final = _match_item(item, registered)
        source = _source_path(target, folder, name)
        require_unattempted_publish(source)

        with store.lock:
            profile = _verified_profile_locked(store, destination["id"])
            if (
                profile.target_id != expected_profile.target_id
                or profile.binding != expected_profile.binding
            ):
                raise ValueError("destination_changed")
            try:
                credentials = store.vault.load(profile.binding)
            except Exception:
                raise OSError("smb_credentials_unavailable") from None
        if credentials is None or cancel():
            return False

        try:
            from tvd_smb_direct_delivery import deliver
        except ImportError:
            raise OSError("smb_delivery_unavailable") from None
        try:
            delivered = deliver(
                profile,
                credentials,
                destination["subdir"],
                source,
                final,
                cancel,
            ) is True
        except (OSError, TypeError, ValueError):
            require_unattempted_publish(source)
            raise OSError("smb_delivery_failed") from None
        if not delivered:
            require_unattempted_publish(source)
        return delivered

    if _scan_origin(task):
        return _ScanDelivery(store, task, source_loader, deliver_verified)
    return deliver_verified


__all__ = ["is_local_folder", "resolve_delivery", "validate_destination"]
