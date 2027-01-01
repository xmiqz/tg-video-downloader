"""Explicit, offline updates for portable TVD binaries.

A trusted, independently supplied catalog digest is required. Never launch a
downloaded program. Only replace a named application binary after an explicit
apply, and keep its previous bytes until the user chooses to discard them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import stat
import sys
import tempfile
from pathlib import Path

_DIGEST = re.compile(r"[a-f0-9]{64}")
_VERSION = re.compile(r"v?(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})"
                      r"(?:-(dev|rc)(?:\.([1-9]\d{0,5}))?)?")
_MAX_BYTES = 1024 * 1024 * 1024


class UpdateError(Exception):
    pass


def _require(ok, code):
    if not ok:
        raise UpdateError(code)


def _version(value):
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    _require(match, "invalid_version")
    a, b, c, phase, number = match.groups()
    return int(a), int(b), int(c), {"dev": 0, "rc": 1, None: 2}[phase], int(number or 0)


def latest_stable():
    """Read public release metadata only. No redirects, cookies or user input."""
    import http.client

    connection = http.client.HTTPSConnection("api.github.com", timeout=7)
    try:
        connection.request("GET", "/repos/xmiqz/tg-video-downloader/releases/latest",
                           headers={"Accept": "application/vnd.github+json",
                                    "User-Agent": "TVD-Update-Check"})
        response = connection.getresponse()
        _require(response.status == 200, "release_unavailable")
        raw = response.read(524289)
        _require(len(raw) <= 524288, "invalid_release")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        _require(isinstance(data, dict) and data.get("draft") is False
                 and data.get("prerelease") is False, "invalid_release")
        tag = data.get("tag_name")
        _require(_version(tag)[3] == 2, "invalid_release")
        return tag
    finally:
        connection.close()


def compare_stable(current, latest):
    installed = _version(current)
    release = _version(latest)
    _require(release[3] == 2, "invalid_release")
    return {"current": current, "latest": latest, "available": release > installed}


def target_name(kind):
    _require(kind in ("gui", "tui"), "unsupported_target")
    machine = platform.machine().lower()
    if sys.platform == "win32":
        # Match the architecture of the installed interpreter, including
        # an x64 portable executable on an ARM64 Windows host.
        import sysconfig
        machine = {"win-amd64": "amd64", "win-arm64": "arm64"}.get(sysconfig.get_platform(), "")
    _require(machine in ("amd64", "x86_64", "arm64", "aarch64"), "unsupported_architecture")
    arm = machine in ("aarch64", "arm64")
    if sys.platform == "win32":
        suffix = "_TUI" if kind == "tui" else ""
        return "TG视频下载器" + suffix + ("_ARM64" if arm else "") + ".exe"
    _require(kind == "tui" and sys.platform in ("darwin", "linux"), "unsupported_target")
    return "TG视频下载器" + ("_mac_" if sys.platform == "darwin" else "_linux_") + ("arm64" if arm else "x64")


def _names(target):
    # Local builds and published downloads differ only in this fixed prefix.
    return (target, target.replace("TG视频下载器", "TGVideoDownloader", 1))


def _installed_name(home, target):
    names = [name for name in _names(target) if os.path.lexists(home / name)]
    _require(len(names) <= 1, "ambiguous_installation")
    _require(names, "installation_not_found")
    return names[0]


def _plain(path, directory=False):
    # Do not follow a redirect into a different installation or data directory.
    _require(path.is_absolute() and not str(path).startswith(("\\\\", "//")), "local_path_required")
    for p in (path, *path.parents):
        st = p.lstat()
        _require(not stat.S_ISLNK(st.st_mode) and
                 not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                 "redirected_path")
    if directory:
        _require(path.is_dir(), "directory_required")
    else:
        _require(path.is_file() and 0 < path.stat().st_size <= _MAX_BYTES, "invalid_file")
    return path


def _digest(path):
    with _plain(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _unique(pairs):
    data = {}
    for key, value in pairs:
        _require(key not in data, "duplicate_field")
        data[key] = value
    return data


def select(catalog, digest, target, current, channel):
    _require(_DIGEST.fullmatch(digest), "invalid_catalog_hash")
    with _plain(catalog).open("rb") as stream:
        raw = stream.read(262145)
    _require(len(raw) <= 262144 and hashlib.sha256(raw).hexdigest() == digest, "untrusted_catalog")
    root = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _require(isinstance(root, dict) and set(root) == {"schema", "releases"}
             and type(root["schema"]) is int and root["schema"] == 1
             and isinstance(root["releases"], list), "invalid_catalog")
    installed = _version(current)
    candidates = {}
    for row in root["releases"]:
        _require(isinstance(row, dict) and set(row) == {"version", "file", "sha256", "size", "build"}
                 and isinstance(row["file"], str)
                 and isinstance(row["sha256"], str) and _DIGEST.fullmatch(row["sha256"])
                 and isinstance(row["build"], str) and re.fullmatch("[a-f0-9]{40}", row["build"])
                 and type(row["size"]) is int and 0 < row["size"] <= _MAX_BYTES, "invalid_release")
        key = _version(row["version"])
        if (row["file"] in _names(target) and key > installed
                and key[3] >= {"stable": 2, "rc": 1, "dev": 0}[channel]):
            _require(key not in candidates, "ambiguous_release")
            candidates[key] = row
    return candidates[max(candidates)] if candidates else None


def _copy_verified(source, dest, expected, *, replace_hash=None, mode=0o700):
    """Keep incomplete bytes invisible and preserve an existing binary on errors."""
    with _plain(source).open("rb") as src:
        fd, name = tempfile.mkstemp(prefix=".tvd-update-", dir=dest.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as out:
                size = 0
                while block := src.read(1024 * 1024):
                    size += len(block)
                    _require(size <= _MAX_BYTES, "file_too_large")
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
            _require(_digest(tmp) == expected, "hash_mismatch")
            tmp.chmod(mode & 0o777)
            if replace_hash is None:
                # Never overwrite a previous backup or unrecognized staging file.
                if os.name == "nt":
                    os.rename(tmp, dest)
                else:
                    os.link(tmp, dest)
            else:
                _require(_digest(dest) == replace_hash, "installed_binary_changed")
                os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)


def run(options):
    target = target_name(options.kind)
    action = options.action
    if action != "rollback":
        catalog = Path(options.catalog).absolute()
        row = select(catalog, options.catalog_sha256, target, options.current, options.channel)
        if action == "check":
            return {"available": row is not None, "target": row["file"] if row else target, "release": row}
        _require(row, "no_matching_update")
    home = _plain(Path(options.install_dir).absolute(), directory=True)
    target = _installed_name(home, target)
    live = home / target
    before = _digest(live)
    mode = live.stat().st_mode
    if action == "stage":
        source = catalog.parent / row["file"]
        _require(_plain(source).stat().st_size == row["size"], "size_mismatch")
        _require(row["sha256"] != before, "already_installed")
    else:
        _require(_DIGEST.fullmatch(options.installed_sha256) and before == options.installed_sha256,
                 "installed_binary_changed")
    staging = home / ".tvd-updates"
    if action == "stage":
        staging.mkdir(mode=0o700, exist_ok=True)
    _plain(staging, directory=True)
    if action == "rollback":
        after = options.backup_sha256
        _require(_DIGEST.fullmatch(after), "invalid_backup_hash")
        staged = staging / (target + "." + after + ".previous")
    else:
        after = row["sha256"]
        staged = staging / (target + "." + after + ".next")
    if action == "stage":
        if not staged.exists():
            _copy_verified(source, staged, after, mode=0o600)
        _require(_digest(staged) == after, "hash_mismatch")
        return {"staged": row, "installed_sha256": before}
    _require(after != before and _digest(staged) == after, "invalid_staged_binary")
    backup = staging / (target + "." + before + ".previous")
    if not backup.exists():
        _copy_verified(live, backup, before, mode=0o600)
    _require(_digest(backup) == before, "backup_changed")
    _copy_verified(staged, live, after, replace_hash=before, mode=mode)
    return {"installed_sha256": after, "backup_sha256": before, "action": action}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="--agent update", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "stage", "apply", "rollback"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--kind", choices=("gui", "tui"), required=True)
        if action != "rollback":
            cmd.add_argument("--catalog", required=True)
            cmd.add_argument("--catalog-sha256", required=True)
            cmd.add_argument("--channel", choices=("stable", "rc", "dev"), default="stable")
            cmd.add_argument("--current", required=True)
        if action != "check":
            cmd.add_argument("--install-dir", required=True)
        if action in ("apply", "rollback"):
            cmd.add_argument("--installed-sha256", required=True)
        if action == "rollback":
            cmd.add_argument("--backup-sha256", required=True)
    try:
        result = run(parser.parse_args(argv))
    except (UpdateError, OSError, ValueError, RecursionError) as exc:
        print(json.dumps({"ok": False, "error": str(exc) if isinstance(exc, UpdateError)
                          else "invalid_catalog_or_file_unavailable"}))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0
