"""Process-local task summaries. Callers serialize disk access with the writer's I/O lock."""
import stat
from typing import NamedTuple


class _Entry(NamedTuple):
    stamp: tuple
    fields: tuple


def _stamp(path):
    try:
        info = path.lstat()
    except OSError:
        return None
    if (not stat.S_ISREG(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return None
    return (info.st_mtime_ns, info.st_size, info.st_dev, info.st_ino, info.st_ctime_ns)


def summary(task, counts):
    return {
        "id": task["id"], "channel_title": task.get("channel_title", ""),
        "channel": task.get("channel", ""), "created": task.get("created", ""),
        "finished": counts["finished"], "total": counts["total"],
        "pending": counts["pending"], "failed": counts["failed"],
        "skipped": counts["skipped"], "total_bytes": counts["total_bytes"],
        "done_bytes": counts["done_bytes"],
        "acct": (task.get("params") or {}).get("acct_pref") or "auto",
    }


class SummaryCache:
    """Only immutable scalar fields, never the task or its mutable items."""

    def __init__(self):
        self._entries = {}

    def discard(self, path):
        if type(self._entries) is not dict:
            self._entries = {}
        self._entries.pop(path, None)

    def published(self, path, task, count):
        # A failed cache update must never turn a durable save into a failed save.
        try:
            self.discard(path)
            stamp = _stamp(path)
            if stamp is not None:
                self._remember(path, stamp, summary(task, count(task)))
        except Exception:
            self._entries = {}

    def _remember(self, path, stamp, row):
        if all(isinstance(v, (str, int, float, type(None))) for v in row.values()):
            self._entries[path] = _Entry(stamp, tuple(row.items()))

    def _read(self, path, load, count):
        before = _stamp(path)
        if before is None:
            self.discard(path)
            return None
        try:
            entry = self._entries.get(path)
            if isinstance(entry, _Entry) and entry.stamp == before:
                row = dict(entry.fields)
                if row["id"] == path.stem and len(row) == 12:
                    return row
        except Exception:
            self._entries = {}
        self.discard(path)
        task = load(path, path.stem)
        if task is None:
            return None
        row = summary(task, count(task))
        if before == _stamp(path):
            self._remember(path, before, row)
        return row

    def rows(self, root, io_lock, load, count):
        paths = set(root.glob("*.json"))
        with io_lock:
            if type(self._entries) is not dict:
                self._entries = {}
            for path in self._entries.keys() - paths:
                self.discard(path)
        # Never keep the writer blocked while processing the entire library.
        for path in sorted(paths, key=lambda p: p.stem, reverse=True):
            with io_lock:
                row = self._read(path, load, count)
            if row is not None:
                yield row
