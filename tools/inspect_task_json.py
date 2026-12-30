"""Read-only task JSON inventory for offline verification; no Telegram login."""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
import taskport
from tvd_storage import _read_task_payload

_ARTIFACT = re.compile(r"^(.+)\.json\.(bak[123]|previous-.+|corrupt-.+)$")


def inspect(data_dir):
    root = pathlib.Path(data_dir) / "tasks"
    if not root.is_dir():
        raise ValueError("tasks directory not found")
    records = []
    for path in sorted(root.iterdir(), key=lambda value: value.name):
        match = _ARTIFACT.fullmatch(path.name)
        if path.suffix == ".json":
            expected_id, kind = path.stem, "main"
        elif match:
            expected_id, kind = match.groups()
        else:
            continue
        row = {"file": path.name, "kind": kind}
        try:
            if taskport.is_reparse_point(path) or not path.is_file():
                row["status"] = "unsafe_path"
            else:
                raw = path.read_bytes()
                row["sha256"] = hashlib.sha256(raw).hexdigest()
                task, reason, _, _ = _read_task_payload(
                    path, expected_id, schema_version=1)
                row["status"] = reason or "valid"
                if task is not None:
                    row["items"] = len(task["items"])
                    row["unknown_sources"] = sum(
                        item.get("src") not in (None, "", "频道", "评论")
                        for item in task["items"])
        except (OSError, ValueError):
            row["status"] = "read_error"
        records.append(row)
    mains = [row for row in records if row["kind"] == "main"]
    invalid = sum(row["status"] != "valid" or row.get("unknown_sources", 0) > 0
                  for row in mains)
    return {"main_count": len(mains), "main_invalid_or_unknown_source": invalid,
            "records": records}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=pathlib.Path)
    args = parser.parse_args(argv)
    try:
        report = inspect(args.data_dir)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 1 if report["main_invalid_or_unknown_source"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
