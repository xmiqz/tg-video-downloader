"""Download target safety, atomic publication and integrity metadata."""
import asyncio
import hashlib
import json
import os
import pathlib
import re
import uuid

import taskport
from tvd_download_errors import DeterministicDownloadError
from tvd_io import run_blocking


def _validate_download_target(target, item, state=None):
    """Revalidate the final filename and canonical path immediately pre-I/O."""
    session = (state or {}).get("session")
    task = getattr(session, "task", None)
    if isinstance(task, dict) and task.get("folder"):
        folder = task["folder"]
    else:
        folder = pathlib.Path(os.fspath(target)).parent
    if isinstance(item, dict):
        name = item.get("name")
    else:
        name = pathlib.Path(os.fspath(target)).name
    if not isinstance(name, str) or not name:
        raise DeterministicDownloadError(
            "任务条目缺少有效媒体文件名，已拒绝下载")
    try:
        safe = taskport.resolve_item_path(folder, name)
        supplied = pathlib.Path(target).resolve(strict=False)
        if supplied != safe:
            raise ValueError("调用方目标路径与任务文件名不一致")
        return str(safe)
    except (ValueError, OSError, RuntimeError) as exc:
        raise DeterministicDownloadError(
            f"目标路径不安全，已拒绝下载：{exc}") from exc


DOWNLOAD_META_DIR = ".tgvd-meta"
DOWNLOAD_META_VERSION = 1


def download_identity(item, state, target, *, default_source):
    """Stable Telegram media identity stored beside a completed local file."""
    msg = item["msg"]
    session = (state or {}).get("session")
    task = getattr(session, "task", None)
    document = getattr(msg, "document", None)
    message_id: int | str
    try:
        message_id = int(msg.id)
    except (TypeError, ValueError):
        message_id = str(msg.id)
    return {
        "channel": str(task.get("channel") or "")
        if isinstance(task, dict) else "",
        "source": str(item.get("src", default_source) or default_source),
        "message_id": message_id,
        "document_id": str(getattr(document, "id", "") or ""),
        "size": int(item.get("size") or 0),
        "name": pathlib.Path(target).name,
    }


def _download_meta_paths(target):
    name = pathlib.Path(target).name
    key = hashlib.sha256(name.encode("utf-8")).hexdigest()
    directory = pathlib.Path(target).parent / DOWNLOAD_META_DIR
    return directory, directory / f"{key}.json"


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_download_metadata(path):
    if taskport.is_reparse_point(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream)
        if (not isinstance(value, dict)
                or value.get("version") != DOWNLOAD_META_VERSION
                or not isinstance(value.get("identity"), dict)
                or not isinstance(value.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", value["sha256"])):
            return None
        return value
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def _publish_no_replace(source, target):
    """Atomically publish a completed same-volume file without clobbering."""
    try:
        os.link(source, target)
    except FileExistsError:
        return False
    except OSError:
        if os.name != "nt":
            raise
        try:
            # Windows rename refuses an existing destination; unlike replace,
            # it preserves an unrelated file created after the preflight check.
            os.rename(source, target)
        except FileExistsError:
            return False
    else:
        try:
            os.unlink(source)
        except OSError:
            pass
    return True


def _new_simple_download_temp(target):
    parent = pathlib.Path(target).parent
    for _attempt in range(10):
        path = parent / f".tgvd-download-{uuid.uuid4().hex}.part"
        try:
            # O_EXCL reserves a unique same-directory temporary file while
            # preserving the platform's normal 0o666/umask creation mode.
            fd = os.open(
                str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            continue
        os.close(fd)
        return str(path)
    raise OSError("无法分配唯一下载临时文件")


async def existing_download_matches(target, item, state, *, identity_for, hash_file, metadata_paths, read_metadata):
    """Only skip an existing file when its identity and content hash verify."""
    meta_dir, meta_path = metadata_paths(target)
    if await run_blocking(taskport.is_reparse_point, meta_dir):
        return False
    if not await run_blocking(meta_path.is_file):
        return False
    if await run_blocking(taskport.is_reparse_point, meta_path):
        return False
    metadata = await run_blocking(read_metadata, meta_path)
    if metadata is None:
        return False
    identity = identity_for(item, state, target)
    if metadata.get("identity") != identity:
        return False
    expected_size = identity["size"]
    try:
        stat_result = await run_blocking(pathlib.Path(target).stat)
        if expected_size and stat_result.st_size != expected_size:
            return False
        actual_hash = await run_blocking(hash_file, target)
    except OSError:
        return False
    return actual_hash == metadata["sha256"]


def write_download_metadata(target, identity, digest, *, publish, metadata_paths, read_metadata, version):
    """Create an identity record atomically; never replace another record."""
    meta_dir, meta_path = metadata_paths(target)
    if taskport.is_reparse_point(meta_dir):
        raise OSError("下载身份目录是符号链接或重解析点")
    meta_dir.mkdir(parents=True, exist_ok=True)
    if taskport.is_reparse_point(meta_dir) or not meta_dir.is_dir():
        raise OSError("下载身份目录不可用")
    payload = {
        "version": version,
        "identity": identity,
        "sha256": digest,
    }
    if meta_path.exists():
        return read_metadata(meta_path) == payload
    if taskport.is_reparse_point(meta_path):
        raise OSError("下载身份文件是符号链接或重解析点")
    tmp = meta_dir / f".{meta_path.name}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        if publish(tmp, meta_path):
            return True
        return read_metadata(meta_path) == payload
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
