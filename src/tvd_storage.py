"""Human-readable JSON task storage, atomic publication, validation and recovery.

The application owns the writer queue and shared I/O lock; disk operations here
take the root, schema version and callbacks explicitly.
"""
import json
import os
import pathlib
import re
import shutil
import time
import uuid

import taskport
from tvd_models import validate_task, validate_task_header, validate_task_items


def task_id_exists(task_id, *, root):
    """Return whether a task ID is already occupied on disk."""
    value = str(task_id or "")
    if (not value or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value)):
        return True
    path = root / f"{value}.json"
    return path.exists() or path.is_symlink()


def new_task_id(*, exists):
    """Sortable, high-entropy ID; old timestamp-only IDs remain readable."""
    for _attempt in range(100):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        candidate = f"{stamp}_{uuid.uuid4().hex}"
        if not exists(candidate):
            return candidate
    raise RuntimeError("无法生成唯一任务 ID")


def task_file_path(task, *, root):
    issue = validate_task_header(task)
    if issue is not None:
        raise ValueError(f"invalid task header: {issue}")
    return root / f"{task['id']}.json"


def _sync_directory(path):
    """Best-effort directory fsync; Windows lacks this portable primitive."""
    if os.name != "nt":
        try:
            fd = os.open(str(path), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass


def _write_new_file(path, data):
    with open(path, "xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _bak_rotate(path, tid, previous):
    """Publish a staged previous generation only after main replacement.

    Each rename is atomic, not the entire three-file rotation. If interrupted,
    the staged previous generation remains available for manual recovery.
    """
    path = pathlib.Path(path)
    backups = [pathlib.Path(str(path) + f".bak{n}") for n in (1, 2, 3)]
    for backup in backups:
        if taskport.is_reparse_point(backup):
            raise ValueError("backup is a reparse point")
        if backup.exists():
            _, reason, _, _ = _read_task_payload(backup, tid, schema_version=1)
            if reason == "future_version":
                raise ValueError("backup uses a future schema")
    for source, target in ((backups[1], backups[2]), (backups[0], backups[1])):
        if source.exists():
            os.replace(source, target)
    os.replace(previous, backups[0])
    _sync_directory(path.parent)


def write_task(task, force, *, root, path_for, log, rotate, schema_version=1):
    """Publish one validated task; failed publication never rotates backups."""
    issue = validate_task(task)
    if issue is not None or task.get("schema_version", 1) != schema_version:
        tid = task.get("id", "?") if isinstance(task, dict) else "?"
        log(f"validation_error id={tid} force={1 if force else 0} "
            f"detail={issue or 'unsupported schema version'}")
        return False
    path = pathlib.Path(path_for(task))
    tid = task["id"]
    try:
        data = json.dumps(task, ensure_ascii=False, indent=2).encode("utf-8")
    except (TypeError, ValueError, RecursionError, UnicodeError) as exc:
        log(f"serialize_error id={tid} force={1 if force else 0} "
            f"exc={type(exc).__name__}")
        return False

    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    previous = None
    published = False
    try:
        root.mkdir(parents=True, exist_ok=True)
        if taskport.is_reparse_point(path):
            log(f"write_reject id={tid} reason=reparse_point")
            return False
        if path.exists():
            old, reason, _, raw = _read_task_payload(
                path, tid, schema_version=schema_version)
            if old is None:
                # Never destroy damaged or future-version files using a stale
                # in-memory snapshot. The ordinary read/recovery path is
                # responsible for preserving and repairing damaged originals.
                log(f"write_reject id={tid} reason={reason}")
                return False
            previous = path.with_name(
                f"{path.name}.previous-{uuid.uuid4().hex}")
            _write_new_file(previous, raw)
            _sync_directory(path.parent)
        _write_new_file(temp, data)
        for attempt in range(12):
            try:
                os.replace(temp, path)
                published = True
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(0.025)
        _sync_directory(path.parent)
        if previous is not None:
            try:
                rotate(path, tid, previous)
            except (OSError, ValueError) as exc:
                # Main publication succeeded. Keep the staged generation,
                # rather than deleting the only copy of the prior main.
                log(f"rotate_error id={tid} exc={type(exc).__name__} "
                    f"preserved={previous.name}")
        return True
    except (OSError, ValueError) as exc:
        log(f"write_error id={tid} force={1 if force else 0} "
            f"exc={type(exc).__name__}")
        return False
    finally:
        for residual in (temp, previous if not published else None):
            if residual is not None:
                try:
                    residual.unlink(missing_ok=True)
                except OSError:
                    pass


def create_task(task, *, root, exists, log, schema_version=1):
    """Create a task file exactly once; never replace an existing task ID.

    The complete JSON is fsynced to a unique same-directory temporary file.
    os.link then publishes that already-complete inode under the final name
    atomically and fails if another process has claimed the ID. This is
    deliberately separate from save_task(), which remains the update path.
    """
    tmp = None
    issue = validate_task(task)
    if issue is not None or task.get("schema_version", 1) != schema_version:
        tid = task.get("id", "?") if isinstance(task, dict) else "?"
        log(f"validation_error id={tid} detail={issue or 'unsupported schema version'}")
        return False
    tid = task["id"]
    if exists(tid):
        return False
    path = root / f"{tid}.json"
    try:
        data = json.dumps(task, ensure_ascii=False, indent=2)
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f".{tid}.{uuid.uuid4().hex}.tmp"
        with open(tmp, "x", encoding="utf-8") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Hard-link creation is atomic and, unlike os.replace, never
        # overwrites a concurrently-created destination. Some Windows
        # removable filesystems do not support hard links; os.rename on
        # Windows is also atomic and refuses an existing destination.
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise
        except OSError:
            if os.name != "nt":
                raise
            os.rename(tmp, path)
        _sync_directory(root)
        return True
    except FileExistsError:
        return False
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        log(
            f"create_error id={tid} exc={type(exc).__name__} msg={exc}")
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _read_task_payload(path, expected_id, *, schema_version):
    """Read and validate one task file; missing schema_version means legacy v1."""
    try:
        raw = pathlib.Path(path).read_bytes()
        task = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        return None, "parse_error", type(exc).__name__, None
    if (not isinstance(task, dict) or not task.get("id")
            or not isinstance(task.get("items"), list)):
        return None, "invalid_shape", None, raw
    if task.get("id") != expected_id:
        return None, "id_mismatch", task.get("id"), raw
    version = task.get("schema_version", 1)
    if isinstance(version, bool) or not isinstance(version, int):
        return None, "invalid_version", version, raw
    if version > schema_version:
        return None, "future_version", version, raw
    if version != schema_version:
        return None, "incompatible_version", version, raw
    issue = validate_task_header(task)
    if issue is not None:
        return None, "invalid_header", issue, raw
    issue = validate_task_items(task)
    if issue is not None:
        return None, "invalid_item", issue, raw
    return task, None, None, raw


def _recover_task_from_backups(path, expected_id, main_reason, main_detail=None, *, read_payload, log):
    """Restore the newest valid backup without overwriting the damaged original."""
    path = pathlib.Path(path)
    if main_reason == "future_version":
        log(
            f"recovery_skipped id={expected_id} reason=future_version "
            f"version={main_detail}")
        return None
    for suffix in (".bak1", ".bak2", ".bak3"):
        backup = pathlib.Path(str(path) + suffix)
        if not backup.exists():
            continue
        try:
            is_reparse = taskport.is_reparse_point(backup)
        except ValueError:
            log(
                f"backup_reject id={expected_id} source={suffix} "
                "reason=path_check_error")
            continue
        if is_reparse:
            log(
                f"backup_reject id={expected_id} source={suffix} "
                "reason=reparse_point")
            continue
        task, reason, detail, raw = read_payload(backup, expected_id)
        if task is None:
            log(
                f"backup_reject id={expected_id} source={suffix} "
                f"reason={reason} detail={detail or '-'}")
            # A newer writer's backup is evidence of a future schema. Do not
            # fall back to an older snapshot and silently downgrade the task.
            if reason == "future_version":
                log(
                    f"recovery_skipped id={expected_id} "
                    f"reason=future_backup_version version={detail}")
                return None
            continue

        preserved = None
        temp = path.with_name(
            f".{path.name}.{uuid.uuid4().hex}.restore.tmp")
        try:
            if os.path.lexists(path):
                preserved = path.with_name(
                    f"{path.name}.corrupt-{uuid.uuid4().hex}")
                # Preserve the exact damaged bytes before replacing the main file.
                shutil.copy2(path, preserved)
            with open(temp, "xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
            _sync_directory(path.parent)
        except OSError as exc:
            try:
                os.remove(temp)
            except OSError:
                pass
            log(
                f"recovery_error id={expected_id} source={suffix} "
                f"exc={type(exc).__name__}")
            return None

        preserved_name = preserved.name if preserved is not None else "-"
        log(
            f"recovered id={expected_id} source={suffix} "
            f"preserved={preserved_name}")
        return task

    log(
        f"recovery_unavailable id={expected_id} reason={main_reason}")
    return None


def load_task_path(path, expected_id, *, read_payload, recover, log):
    path = pathlib.Path(path)
    try:
        is_reparse = taskport.is_reparse_point(path)
    except ValueError:
        log(
            f"load_reject id={expected_id} reason=path_check_error")
        return None
    if is_reparse:
        log(
            f"load_reject id={expected_id} reason=reparse_point")
        return None
    # A task listed just before deletion may be missing by the time its
    # read acquires the I/O lock. Do not resurrect it from retained backups.
    if not path.exists():
        return None
    task, reason, detail, _raw = read_payload(path, expected_id)
    if task is None:
        log(
            f"load_invalid id={expected_id} reason={reason} "
            f"detail={detail or '-'}")
        task = recover(path, expected_id, reason, detail)
    if task is not None:
        for item in task["items"]:
            # Historical imports emitted an explicit empty source. Normalize
            # only the in-memory view; a normal save can later persist it.
            if item.get("src") == "":
                item["src"] = taskport.DEFAULT_SOURCE
                log(f"legacy_source_default id={expected_id} msg={item['msg']}")
    return task


def load_tasks(*, root, load_path):
    """读取任务清单；坏文件记录诊断，并从最近有效备份安全恢复。"""
    if not root.exists():
        return []
    out = []
    for path in root.glob("*.json"):
        task = load_path(path, path.stem)
        if task is not None:
            out.append(task)
    out.sort(key=lambda task: task.get("id", ""), reverse=True)
    return out


def load_task(task_id, *, root, load_path):
    """按 id 直读单个任务；坏文件尝试从有效备份恢复，保持 T49 热路径。"""
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", task_id):
        return None
    path = root / f"{task_id}.json"
    if not path.exists():
        return None
    return load_path(path, str(task_id))


def delete_task(task, *, io_lock, path_for, log):
    """Delete one task file; return True only when it is absent afterwards."""
    with io_lock:
        try:
            os.remove(path_for(task))
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            log(
                f"delete_error id={task.get('id', '?')} "
                f"exc={type(exc).__name__} msg={exc}")
            return False
