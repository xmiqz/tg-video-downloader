"""Resumable file generations and completion markers; no engine state."""
import glob
import json
import os

import taskport
from tvd_download_errors import DeterministicDownloadError


RESUME_MANIFEST_VERSION = 1


def _resume_identity(task, msg_id, src, name, *, default_source):
    """Stable task/media identity for a resumable temporary download."""
    task = task if isinstance(task, dict) else {}
    try:
        msg_id = int(msg_id)
    except (TypeError, ValueError):
        msg_id = str(msg_id)
    return {
        "task_id": str(task.get("id") or ""),
        "channel": str(task.get("channel") or ""),
        "source": str(src or default_source),
        "message_id": msg_id,
        "name": os.path.basename(str(name)),
    }


def _resume_manifest_payload(identity, size, part_size, part_count,
                             generation):
    return {
        "version": RESUME_MANIFEST_VERSION,
        "generation": generation,
        "identity": identity,
        "size": size,
        "part_size": part_size,
        "part_count": part_count,
    }


def _resume_manifest_matches(manifest, identity, size, part_size,
                             part_count):
    if not isinstance(manifest, dict):
        return False
    generation = manifest.get("generation")
    return (
        manifest.get("version") == RESUME_MANIFEST_VERSION
        and isinstance(generation, str)
        and len(generation) == 32
        and all(c in "0123456789abcdef" for c in generation)
        and manifest.get("identity") == identity
        and manifest.get("size") == size
        and manifest.get("part_size") == part_size
        and manifest.get("part_count") == part_count
    )


def _resume_marker_payload(manifest, part_index, offset, length):
    return {
        "version": RESUME_MANIFEST_VERSION,
        "generation": manifest["generation"],
        "identity": manifest["identity"],
        "size": manifest["size"],
        "part_size": manifest["part_size"],
        "part_count": manifest["part_count"],
        "part_index": part_index,
        "offset": offset,
        "length": length,
    }


def _read_resume_json(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def _write_resume_json(path, payload):
    """Write a small resume record durably; partial JSON is rejected on read."""
    if taskport.is_reparse_point(path):
        raise DeterministicDownloadError(
            "续传标记不能写入符号链接或重解析点")
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, sort_keys=True,
                  separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())


def _remove_resume_file(path):
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def prepare_resume_state(work, ranges, identity, size, *, part_size):
    """Validate the .dl generation or start a fresh generation safely."""
    meta_path = work + ".meta"
    if taskport.is_reparse_point(work):
        raise DeterministicDownloadError(
            "临时下载文件不能是符号链接或重解析点")
    if taskport.is_reparse_point(meta_path):
        raise DeterministicDownloadError(
            "续传 manifest 不能是符号链接或重解析点")
    part_count = len(ranges)
    try:
        work_ok = os.path.isfile(work) and os.path.getsize(work) == size
    except OSError:
        work_ok = False
    manifest = _read_resume_json(meta_path) if work_ok else None
    if not _resume_manifest_matches(
            manifest, identity, size, part_size, part_count):
        # Old zero-byte markers, markers from another media item, and markers
        # from a previous .dl incarnation are never trusted in a new generation.
        for old_mark in glob.glob(glob.escape(work) + ".part*.done"):
            if taskport.is_reparse_point(old_mark):
                raise DeterministicDownloadError(
                    "分片标记不能是符号链接或重解析点")
            _remove_resume_file(old_mark)
        if not work_ok:
            _remove_resume_file(meta_path)
            with open(work, "wb") as stream:
                stream.truncate(size)
                stream.flush()
                os.fsync(stream.fileno())
        generation = os.urandom(16).hex()
        manifest = _resume_manifest_payload(
            identity, size, part_size, part_count, generation)
        _write_resume_json(meta_path, manifest)
    return manifest
