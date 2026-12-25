"""Read-only directory selection in one already verified desktop SMB profile."""
from __future__ import annotations

import json
import multiprocessing
import os
import time
from types import SimpleNamespace

from tvd_smb import normalize_smb_subdir, parse_smb_target
from tvd_smb_task_delivery import _verified_profile_locked, validate_destination
from tvd_smb_direct_delivery import _authenticated_directory, _validated_credentials
from tvd_smb_supervised import _direct_channel
from tvd_smb_worker import _reap

_MAX_ROWS = 500
_MAX_PAGES = 32
_MAX_RESPONSE = 512 * 1024
_TIMEOUT = 20.0
_ERROR = {"ok": False, "error": "Could not browse the saved SMB location."}


def _relative_child(parent, name):
    if type(name) is not str or not name or name in (".", "..") or "/" in name or "\\" in name:
        return None
    try:
        candidate = "/".join(filter(None, (parent, name)))
        return candidate if len(candidate) <= 240 and normalize_smb_subdir(candidate) == candidate else None
    except (TypeError, ValueError):
        return None


def _directory_rows(tree, parts, relative, *, open_factory=None):
    """Open directories only. Keep ancestor handles open without share-delete.

    No file content, mutation, DFS referral, path outside the verified root,
    special directories, or reparse traversal.
    """
    from smbprotocol.open import (
        Open, CreateDisposition, CreateOptions, DirectoryAccessMask, FileAttributes,
        ImpersonationLevel, QueryDirectoryFlags, ShareAccess,
    )
    from smbprotocol.file_info import FileInformationClass
    from smbprotocol.exceptions import NoMoreFiles
    if tree.is_dfs_share:
        raise ValueError("DFS browsing unavailable")
    open_factory = open_factory or Open
    opened = []
    dirs = {}
    truncated = False
    count = 0
    try:
        # Hold the root and each ancestor against deletion/rename until
        # the listing is finished; do not traverse through a reparse point.
        for length in range(len(parts) + 1):
            handle = open_factory(tree, "\\".join(parts[:length]))
            handle.create(
                ImpersonationLevel.Impersonation,
                DirectoryAccessMask.FILE_READ_ATTRIBUTES | (DirectoryAccessMask.FILE_LIST_DIRECTORY
                    if length == len(parts) else DirectoryAccessMask.FILE_TRAVERSE),
                FileAttributes.FILE_ATTRIBUTE_NORMAL,
                ShareAccess.FILE_SHARE_READ | ShareAccess.FILE_SHARE_WRITE,
                CreateDisposition.FILE_OPEN,
                CreateOptions.FILE_DIRECTORY_FILE | CreateOptions.FILE_OPEN_REPARSE_POINT,
            )
            opened.append(handle)
            attr = handle.file_attributes
            if (type(attr) is not int or not (attr & FileAttributes.FILE_ATTRIBUTE_DIRECTORY)
                    or attr & FileAttributes.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("unsafe SMB directory")
        current = opened[-1]
        for page in range(_MAX_PAGES):
            try:
                rows = current.query_directory(
                    "*", FileInformationClass.FILE_DIRECTORY_INFORMATION,
                    flags=QueryDirectoryFlags.SMB2_RESTART_SCANS if page == 0 else 0,
                    max_output=65536,
                )
            except NoMoreFiles:
                break
            if not rows:
                break
            for row in rows:
                count += 1
                if count > _MAX_ROWS:
                    truncated = True
                    break
                attr = row["file_attributes"].get_value()
                if (not attr & FileAttributes.FILE_ATTRIBUTE_DIRECTORY
                        or attr & FileAttributes.FILE_ATTRIBUTE_REPARSE_POINT):
                    continue
                name = row["file_name"].get_value().decode("utf-16-le", errors="strict")
                path = _relative_child(relative, name)
                if path is not None:
                    dirs.setdefault(name.casefold(), {"name": name, "path": path})
            if truncated:
                break
        else:
            truncated = True
        return sorted(dirs.values(), key=lambda item: item["name"].casefold()), truncated
    finally:
        cleanup = None
        for handle in reversed(opened):
            try:
                handle.close()
            except Exception as exc:
                cleanup = exc
        if cleanup is not None:
            raise OSError("SMB directory cleanup failed") from None


def _browse_child(pipe, target, relative):
    try:
        import logging
        logging.disable(logging.CRITICAL)
        os.environ.pop("SSLKEYLOGFILE", None)
        with _direct_channel(target) as connection:
            pipe.send_bytes(b"ready")
            raw = pipe.recv_bytes(4096)
            account, password = raw.decode("utf-8").split("\0")
            del raw
            try:
                parts = (*target.directories, *relative.split("/")) if relative else target.directories
                scope = SimpleNamespace(target=target, directory=parts)
                with _authenticated_directory(connection, scope, account, password) as directory:
                    rows, truncated = _directory_rows(directory.tree, tuple(parts), relative)
            finally:
                del account, password
        result = json.dumps({"dirs": rows, "truncated": truncated}, ensure_ascii=False).encode("utf-8")
        if len(result) <= _MAX_RESPONSE:
            pipe.send_bytes(result)
    except Exception:
        # Never expose SMB names/paths, credentials, or raw exceptions to logs.
        return
    finally:
        pipe.close()


def _run_browser(target, relative, credentials, still_current):
    account, password = _validated_credentials(credentials)
    payload = bytearray(account + "\0" + password, "utf-8")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_browse_child, args=(child, target, relative),
                              name="tvd-smb-directory-browser", daemon=True)
    result = None
    try:
        if not still_current():
            return None
        process.start()
        child.close()
        deadline = time.monotonic() + _TIMEOUT
        sent = False
        while time.monotonic() < deadline and still_current():
            if parent.poll(0.05):
                data = parent.recv_bytes(_MAX_RESPONSE)
                if not sent:
                    if data != b"ready" or not still_current():
                        break
                    parent.send_bytes(payload)
                    payload[:] = bytes(len(payload))
                    sent = True
                else:
                    result = json.loads(data.decode("utf-8"))
                    process.join(1.5)
                    if process.exitcode != 0 or not still_current():
                        result = None
                    break
            elif not process.is_alive():
                break
    except Exception:
        result = None
    finally:
        payload[:] = bytes(len(payload))
        parent.close()
        child.close()
        try:
            if process.pid is not None:
                _reap(process, 1.5)
            process.close()
        except Exception:
            result = None
    return result


def browse_saved_directory(store, target_id, subdir="", *, browser=_run_browser):
    """Only a verified stored profile ID and normalized share-relative path."""
    try:
        destination = validate_destination(store, {"kind": "smb", "id": target_id, "subdir": subdir})
        relative = destination["subdir"]
        if len(relative) > 240:
            return dict(_ERROR)
        with store.lock:
            profile = _verified_profile_locked(store, destination["id"])
            if not profile.checked:
                return dict(_ERROR)
            binding = profile.binding
            target = parse_smb_target(profile.unc)
            if len(target.directories) + len(relative.split("/")) > 32:
                return dict(_ERROR)
            # The same canonical share boundary validation as delivery.
            parse_smb_target(profile.unc + ("\\" + relative.replace("/", "\\") if relative else ""))
            credentials = store.vault.load(binding)
        def still_current():
            with store.lock:
                try:
                    now = _verified_profile_locked(store, destination["id"])
                    return now.binding == binding and now.checked == profile.checked
                except (TypeError, ValueError):
                    return False
        if credentials is None or not still_current():
            return dict(_ERROR)
        result = browser(target, relative, credentials, still_current)
        if not still_current() or not isinstance(result, dict) or not isinstance(result.get("dirs"), list):
            return dict(_ERROR)
        rows = result["dirs"]
        if len(rows) > _MAX_ROWS:
            return dict(_ERROR)
        clean = []
        for entry in rows:
            if not isinstance(entry, dict) or set(entry) != {"name", "path"}:
                return dict(_ERROR)
            path = _relative_child(relative, entry["name"])
            if path is None or path != entry["path"]:
                return dict(_ERROR)
            clean.append({"name": entry["name"], "path": path})
        return {"ok": True, "id": destination["id"], "path": relative,
                "parent": relative.rpartition("/")[0] if relative else None,
                "dirs": clean, "selectable": True,
                "truncated": result.get("truncated") is True}
    except Exception:
        return dict(_ERROR)
