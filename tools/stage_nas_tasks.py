"""Stage stopped Docker task metadata for a NAS. No media or credentials are copied."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import taskport
import tvd_storage


class Refusal(ValueError):
    """Safe reason code, without paths or task contents."""


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Refusal("duplicate_key")
        result[key] = value
    return result


def directory(path):
    if (not path.is_absolute() or path == path.parent or path.resolve(strict=True) != path
            or taskport.is_reparse_point(path) or not stat.S_ISDIR(path.lstat().st_mode)):
        raise Refusal("unsafe_directory")
    if not os.access(path, os.R_OK | os.X_OK):
        raise Refusal("unreadable_directory")
    return path.stat().st_dev


def inspect_path(path, device, *, folder=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    kind = stat.S_ISDIR if folder else stat.S_ISREG
    if not kind(info.st_mode) or info.st_dev != device or taskport.is_reparse_point(path):
        raise Refusal("unsafe_entry")
    if not os.access(path, os.R_OK | os.W_OK | (os.X_OK if folder else 0)):
        raise Refusal("inaccessible_entry")
    return True


def remap(task, media, device, keep_cleaned):
    raw = task.get("folder", "")
    if "smb_destination" in task or not isinstance(raw, str) or not raw.startswith("/data/downloads/"):
        raise Refusal("unsupported_destination")
    path = media
    for leaf in raw.split("/")[3:]:
        path /= taskport.validate_media_name(leaf)
        present = inspect_path(path, device, folder=True)
        if not present and not keep_cleaned:
            raise Refusal("missing_directory")
    if present:
        for entry in path.iterdir():
            if re.fullmatch(r".+[.]dl(?:[.]meta|[.]part[0-9]+(?:[.]done)?)?", entry.name):
                if not inspect_path(entry, device):
                    raise Refusal("partial_changed")
    retained = matched = 0
    for item in task["items"]:
        name = taskport.validate_media_name(item["name"])
        target = path / name
        exists = inspect_path(target, device)
        if item["status"] not in ("done", "exists"):
            continue
        if exists:
            matched += int(item["size"] > 0)
            if item["size"] and target.stat().st_size != item["size"]:
                raise Refusal("completed_size_mismatch")
        else:
            if not keep_cleaned:
                raise Refusal("missing_completed_file")
            item["history_only"] = True
            retained += 1
    task["folder"] = str(path)
    task["preserve_folder"] = True
    return retained, not present, matched


def stage(source, media, output=None, *, keep_cleaned=False):
    """Seed a fresh recovery baseline from validated primaries. Leave old backups in place."""
    directory(source)
    device = directory(media)
    if not os.access(media, os.W_OK):
        raise Refusal("unwritable_media_root")
    if source == media or source in media.parents or media in source.parents:
        raise Refusal("overlapping_paths")
    if output is not None:
        directory(output.parent)
        if output.exists() or output.is_symlink() or any(
                output == p or p in output.parents for p in (source, media)):
            raise Refusal("unsafe_output")
    plan = {}
    stats = dict(tasks=0, old_backups_left_in_place=0, history_only=0, missing_folders=0, matched=0)
    names = {entry.name for entry in source.iterdir()}
    for filename in sorted(names):
        file = source / filename
        match = re.fullmatch(r"([a-zA-Z0-9_-]{1,100})[.]json([.]bak[123])?", file.name)
        if not match or not stat.S_ISREG(file.lstat().st_mode) or taskport.is_reparse_point(file):
            raise Refusal("unexpected_metadata")
        if match[2]:
            stats["old_backups_left_in_place"] += 1
            continue
        task, issue, _, raw = tvd_storage._read_task_payload(file, match[1], schema_version=1)
        if issue or not task or task != json.loads(raw, object_pairs_hook=unique):
            raise Refusal("invalid_task")
        if "preserve_folder" in task or any("history_only" in i for i in task["items"]):
            raise Refusal("already_migrated")
        retained, missing, matched = remap(task, media, device, keep_cleaned)
        stats["tasks"] += 1
        stats["history_only"] += retained
        stats["missing_folders"] += int(missing)
        stats["matched"] += matched
        plan[file.name] = (raw, task)
    if not plan or ((stats["history_only"] or stats["missing_folders"]) and not stats["matched"]):
        raise Refusal("no_confirmed_media")
    if output is not None:
        output.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(dir=output) as tmp:
            pending = Path(tmp) / "pending"
            pending.mkdir(mode=0o700)
            for name, (raw, task) in plan.items():
                # Never restore a pre-cleanup pending state from a legacy backup.
                dest = pending / name
                with dest.open("x", encoding="utf8") as f:
                    json.dump(task, f, ensure_ascii=False, allow_nan=False)
                    f.flush()
                    os.fsync(f.fileno())
                if json.loads(dest.read_bytes()) != task:
                    raise Refusal("verification_failed")
                backup = pending / (name + ".bak1")
                with backup.open("xb") as f:
                    f.write(dest.read_bytes())
                    f.flush()
                    os.fsync(f.fileno())
                if backup.read_bytes() != dest.read_bytes():
                    raise Refusal("backup_verification_failed")
            if (names != {f.name for f in source.iterdir()}
                    or any(not stat.S_ISREG((source / name).lstat().st_mode)
                           or (source / name).read_bytes() != pair[0]
                           for name, pair in plan.items())):
                raise Refusal("source_changed")
            pending.rename(output / "tasks")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--downloads", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="New private staging directory. Omit to inspect only.")
    parser.add_argument("--keep-cleaned", action="store_true",
                        help="Only after confirming manual cleanup and checking the media mount.")
    args = parser.parse_args()
    try:
        print(json.dumps(stage(args.tasks, args.downloads, args.output,
                               keep_cleaned=args.keep_cleaned)))
    except Refusal as exc:
        parser.exit(1, str(exc) + "\n")
    except (OSError, ValueError, TypeError, RuntimeError):
        parser.exit(1, "invalid_or_inaccessible_input\n")
