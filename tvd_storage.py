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


def _bak_rotate(path, tid):
    """best-effort 3 份 .bak 轮转：replace 成功后把上一版正式内容滚入
    bak1（copy 而非 move，绝不删/截断当前正式文件），bak1→bak2→bak3，
    删 bak4。轮转失败只记机读日志、不影响正式写成功。"""
    p = str(path)
    b1, b2, b3, b4 = p + ".bak1", p + ".bak2", p + ".bak3", p + ".bak4"
    if os.path.exists(b3):
        os.replace(b3, b4)
    if os.path.exists(b2):
        os.replace(b2, b3)
    if os.path.exists(b1):
        os.replace(b1, b2)
    if os.path.exists(b4):
        os.remove(b4)
    if os.path.exists(path):
        shutil.copyfile(path, b1)


def write_task(task, force, *, root, path_for, log, rotate):
    """单任务原子落盘；无效模型不得触碰正式文件或备份。"""
    issue = validate_task(task)
    if issue is not None:
        tid = task.get("id", "?") if isinstance(task, dict) else "?"
        log(f"validation_error id={tid} force={1 if force else 0} detail={issue}")
        return False
    path = path_for(task)
    tid = task["id"]
    try:
        data = json.dumps(task, ensure_ascii=False, indent=2)
    except (TypeError, ValueError, RecursionError) as e:
        # 不可序列化：丢弃该次脏值，正式与 bak 一律不动，不阻塞后续好写
        log(f"serialize_error id={tid} "
                     f"force={1 if force else 0} "
                     f"exc={type(e).__name__} msg={e}")
        return False
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        log(f"write_error id={tid} force={1 if force else 0} "
                     f"attempt=0 exc={type(e).__name__} msg={e}")
        return False
    tmp = str(path) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        log(f"write_error id={tid} force={1 if force else 0} "
                     f"attempt=0 exc={type(e).__name__} msg={e}")
        return False
    ok = False
    # 先轮转（把 replace 前正式内容滚入 bak1，bak1→bak2→bak3，绝不碰正式）
    try:
        rotate(path, tid)
    except OSError as e:
        log(f"rotate_error id={tid} exc={type(e).__name__} "
                     f"msg={e}")
    for attempt in range(12):
        try:
            os.replace(tmp, path)
            ok = True
            break
        except PermissionError:
            if attempt == 11:
                log(
                    f"write_error id={tid} force={1 if force else 0} "
                    f"attempt={attempt + 1} exc=PermissionError "
                    f"msg=replace 12 次仍被占用")
                return False
            time.sleep(0.025)
        except OSError as e:
            log(f"write_error id={tid} force={1 if force else 0} "
                         f"attempt={attempt + 1} exc={type(e).__name__} "
                         f"msg={e}")
            return False
    return ok


def create_task(task, *, root, exists, log):
    """Create a task file exactly once; never replace an existing task ID.

    The complete JSON is fsynced to a unique same-directory temporary file.
    os.link then publishes that already-complete inode under the final name
    atomically and fails if another process has claimed the ID. This is
    deliberately separate from save_task(), which remains the update path.
    """
    tmp = None
    issue = validate_task(task)
    if issue is not None:
        tid = task.get("id", "?") if isinstance(task, dict) else "?"
        log(f"validation_error id={tid} detail={issue}")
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
        if os.name != "nt":
            try:
                fd = os.open(str(root), os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                pass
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
    task, reason, detail, _raw = read_payload(path, expected_id)
    if task is not None:
        return task
    log(
        f"load_invalid id={expected_id} reason={reason} "
        f"detail={detail or '-'}")
    return recover(
        path, expected_id, reason, detail)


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
    if not task_id or pathlib.Path(task_id).name != str(task_id):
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
