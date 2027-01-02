"""Local TVD control plane. JSON remains authoritative for download tasks.

Transactions serialize observations, leases and append-only journal entries.
Never persist task bodies, message text, account data or media paths here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import stat
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import taskport
import tvd_storage
from tvd_models import ItemStatus

SCHEMA = 2
APPLICATION_ID = 0x54564443  # TVDC
MAX_PAGE = 200
ITEM_STATUSES = tuple(status.value for status in ItemStatus)
MAX_QUEUED = 32
TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
KEY = re.compile(r"[0-9a-f]{32}")
CURSOR = re.compile(r"([0-9a-f]{32}):([0-9]{1,19})")
SERVICE_TTL = 15
QUEUE_TTL = 45
CLAIM_TTL = 120
BUSY_SECONDS = 2
BOOTSTRAP_SECONDS = 8


class ControlError(Exception):
    """Public machine-readable failure, safe to pass to CLI and HTTP clients."""


def _check(value, pattern=TASK_ID):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ControlError("invalid_argument")
    return value


def _page_size(value):
    if type(value) is not int or not 1 <= value <= MAX_PAGE:
        raise ControlError("invalid_limit")
    return value


def _unlinked(path, *, directory=False):
    """Reject indirect files and non-regular endpoints before opening them."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except ValueError:
        raise ControlError("unsafe_path") from None
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
        raise ControlError("unsafe_path")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ControlError("unsafe_path")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ControlError("unsafe_path")
    return info


_SCHEMA = (
    """CREATE TABLE settings (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1), epoch TEXT NOT NULL,
        max_parallel INTEGER NOT NULL CHECK(max_parallel BETWEEN 1 AND 8),
        adaptive INTEGER NOT NULL CHECK(adaptive IN (0,1)), revision INTEGER NOT NULL)""",
    """CREATE TABLE task_index (
        task_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, digest TEXT NOT NULL,
        summary TEXT NOT NULL, stamp TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE journal (
        revision INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL,
        kind TEXT NOT NULL, payload TEXT NOT NULL)""",
    """CREATE TABLE service (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
        owner TEXT NOT NULL, expires INTEGER NOT NULL)""",
    """CREATE TABLE requests (
        request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, expected TEXT NOT NULL,
        failed_only INTEGER NOT NULL, owner TEXT NOT NULL, state TEXT NOT NULL,
        created INTEGER NOT NULL, expires INTEGER NOT NULL, updated INTEGER NOT NULL,
        reason TEXT NOT NULL)""",
    """CREATE UNIQUE INDEX one_dispatch ON requests(task_id)
        WHERE state IN ('queued', 'dispatching', 'unknown')""",
    "CREATE INDEX queue_order ON requests(state, created)",
)


class ControlPlane:
    def __init__(self, data_dir, *, schema_version=1, clock=time.time, retention=4096):
        self.root = Path(data_dir).expanduser().resolve()
        self.tasks = self.root / "tasks"
        self.db = self.root / "control" / "index.sqlite3"
        self.schema_version = schema_version
        self.clock = clock
        self.retention = retention
        if type(retention) is not int or retention < 1:
            raise ValueError("invalid retention")

    @contextmanager
    def _transaction(self, *, deferred=False, readonly=False):
        if not readonly:
            self.db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _unlinked(self.db.parent, directory=True)
        info = _unlinked(self.db)
        for suffix in ("-journal", "-wal", "-shm"):
            _unlinked(self.db.with_name(self.db.name + suffix))
        # A first CLI reader may meet a service writing the schema, and vice
        # versa. Give only initialization more time than a normal transaction.
        # SQLite waits for the same lock. Never replay a submitted operation.
        bootstrap = not info or info.st_size == 0
        if readonly:
            if bootstrap:
                raise ControlError("snapshot_required")
            db = sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True,
                                 isolation_level=None, timeout=BUSY_SECONDS)
        else:
            db = sqlite3.connect(self.db, isolation_level=None,
                                 timeout=BOOTSTRAP_SECONDS if bootstrap else BUSY_SECONDS)
        db.row_factory = sqlite3.Row
        try:
            def header():
                return (db.execute("PRAGMA application_id").fetchone()[0],
                        db.execute("PRAGMA user_version").fetchone()[0])

            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN DEFERRED" if deferred or readonly else "BEGIN IMMEDIATE")
            app, version = header()
            if readonly and (app, version) != (APPLICATION_ID, SCHEMA):
                raise ControlError("unsupported_index")
            if deferred and (app, version) in ((0, 0), (APPLICATION_ID, 1)):
                # Initial creation/migration still requires a serialized writer.
                # Another process could initialize the database while we wait.
                db.rollback()
                if not bootstrap:
                    db.execute(f"PRAGMA busy_timeout={BOOTSTRAP_SECONDS * 1000}")
                db.execute("BEGIN IMMEDIATE")
                app, version = header()
            if (app, version) == (0, 0) and not db.execute(
                    "SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                for sql in _SCHEMA:
                    db.execute(sql)
                db.execute("INSERT INTO settings VALUES(1, ?, 8, 1, 0)", (uuid.uuid4().hex,))
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                db.execute(f"PRAGMA user_version={SCHEMA}")
            elif (app, version) == (APPLICATION_ID, 1):
                # An empty stamp forces a one-time revalidation. Preserve
                # the old epoch, task revisions, policy, receipts and journal.
                db.execute("ALTER TABLE task_index ADD COLUMN stamp TEXT NOT NULL DEFAULT ''")
                db.execute(f"PRAGMA user_version={SCHEMA}")
            elif (app, version) != (APPLICATION_ID, SCHEMA):
                raise ControlError("unsupported_index")
            yield db
            db.commit()
        finally:
            db.close()  # Roll back incomplete changes on any error.

    def _append(self, db, kind, payload):
        rev = db.execute(
            "INSERT INTO journal(created,kind,payload) VALUES(?,?,?)",
            (int(self.clock()), kind, json.dumps(payload, separators=(",", ":"))),
        ).lastrowid
        db.execute("DELETE FROM journal WHERE revision<=?", (rev - self.retention,))
        return rev

    @staticmethod
    def _epoch(db):
        return db.execute("SELECT epoch FROM settings").fetchone()[0]

    def _head(self, db):
        return self._epoch(db) + ":" + str(
            db.execute("SELECT COALESCE(MAX(revision),0) FROM journal").fetchone()[0])

    @staticmethod
    def _stamp(identity, digest, summary):
        return identity + ":" + hashlib.sha256((digest + summary).encode()).hexdigest()

    def _observe(self, db, task_id, *, cached=False):
        previous = db.execute("SELECT digest,stamp,summary FROM task_index WHERE task_id=?",
                              (task_id,)).fetchone()
        path = self.tasks / (task_id + ".json")
        if not cached:
            _unlinked(self.tasks, directory=True)
        identity = ""
        try:
            info = _unlinked(path)
        except ControlError:
            # A single unsafe entry cannot hide other tasks; never follow it.
            task, reason, raw = None, "unsafe_entry", None
        else:
            if not info:
                if previous is not None:
                    db.execute("DELETE FROM task_index WHERE task_id=?", (task_id,))
                    self._append(db, "task.deleted", {"id": task_id})
                    return True
                return False
            # A listing can reuse a validated projection. Single-task reads,
            # explicit sync, durable notifications and every dispatch still
            # check the full source bytes, even if timestamps were preserved.
            identity = str((info.st_dev, info.st_ino, info.st_size,
                            info.st_mtime_ns, info.st_ctime_ns))
            if (cached and previous and isinstance(previous["digest"], str)
                    and previous["digest"].startswith("valid:")
                    and isinstance(previous["summary"], str)
                    and previous["stamp"] == self._stamp(
                        identity, previous["digest"], previous["summary"])):
                return False
            task, reason, _, raw = tvd_storage._read_task_payload(
                path, task_id, schema_version=self.schema_version)
        digest = hashlib.sha256(raw).hexdigest() if raw is not None else ""
        digest = (reason or "valid") + ":" + digest
        summary = {"id": task_id, "valid": task is not None}
        if task is None:
            summary["reason"] = reason
        else:
            items = task["items"]
            counts = Counter(item["status"] for item in items)
            summary.update(total=len(items), counts=dict(counts),
                           size=sum(item["size"] for item in items),
                           completed=counts["done"] + counts["exists"],
                           destination="smb" if "smb_destination" in task else "local")
        encoded = json.dumps(summary)
        stamp = self._stamp(identity, digest, encoded)
        if previous and previous["digest"] == digest:
            # Repair damaged derived metadata without changing a valid
            # source revision or invalidating a pending request.
            if previous["stamp"] != stamp or previous["summary"] != encoded:
                db.execute("UPDATE task_index SET stamp=?,summary=? WHERE task_id=?",
                           (stamp, encoded, task_id))
            return False
        revision = self._append(db, "task.changed", summary)
        db.execute("INSERT OR REPLACE INTO task_index VALUES(?,?,?,?,?)",
                   (task_id, revision, digest, encoded, stamp))
        return True

    def _scan(self, db, *, cached=False):
        self._expire(db, int(self.clock()))
        ids = {row[0] for row in db.execute("SELECT task_id FROM task_index")}
        if _unlinked(self.tasks, directory=True):
            ids.update(path.stem for path in self.tasks.iterdir()
                       if path.suffix == ".json" and TASK_ID.fullmatch(path.stem))
        return sum(self._observe(db, task_id, cached=cached) for task_id in sorted(ids))

    def sync(self, *, rebuild=False):
        """Reconcile without invoking backup recovery or changing a task file."""
        with self._transaction() as db:
            if rebuild:
                self._expire(db, int(self.clock()))
                if db.execute("""SELECT 1 FROM requests WHERE state IN
                              ('queued','dispatching','unknown') LIMIT 1""").fetchone():
                    raise ControlError("dispatch_pending")
                db.execute("DELETE FROM task_index")
                epoch = uuid.uuid4().hex
                revision = self._append(db, "index.rebuilt", {})
                db.execute("UPDATE settings SET epoch=?,revision=?", (epoch, revision))
                # Old events used a different epoch. Never replay across it.
                db.execute("DELETE FROM journal WHERE revision<?", (revision,))
            changed = self._scan(db)
            return {"cursor": self._head(db), "changed": changed,
                    "tasks": db.execute("SELECT COUNT(*) FROM task_index").fetchone()[0],
                    "invalid": db.execute(
                        "SELECT COUNT(*) FROM task_index WHERE digest NOT LIKE 'valid:%'"
                    ).fetchone()[0]}

    def observe(self, task_ids):
        with self._transaction() as db:
            return sum(self._observe(db, _check(tid)) for tid in task_ids)

    def _entry(self, db, row):
        if row is None:
            raise ControlError("task_not_found")
        return dict(json.loads(row["summary"]),
                    revision=f'{self._epoch(db)}:{row["revision"]}')

    def _task(self, db, task_id):
        self._observe(db, task_id)
        return self._entry(db, db.execute(
            "SELECT * FROM task_index WHERE task_id=?", (task_id,)).fetchone())

    def show(self, task_id):
        with self._transaction() as db:
            return self._task(db, _check(task_id))

    def items(self, task_id, expected, *, status=None, after=0, limit=50):
        """A bounded, metadata-only page from one validated manifest revision.

        Never enqueue, repair, index or migrate on this read. The task revision
        binds both the index epoch and the digest of the original JSON bytes.
        Positions are one-based, in manifest order, before status filtering.
        """
        _check(task_id)
        _check(expected, CURSOR)
        _page_size(limit)
        if type(after) is not int or after < 0:
            raise ControlError("invalid_argument")
        if status is not None and (type(status) is not str or status not in ITEM_STATUSES):
            raise ControlError("invalid_argument")
        with self._transaction(readonly=True) as db:
            row = db.execute("SELECT revision,digest FROM task_index WHERE task_id=?",
                             (task_id,)).fetchone()
            if row is None:
                raise ControlError("task_not_found")
            if expected != f'{self._epoch(db)}:{row["revision"]}':
                raise ControlError("revision_conflict")
            if not isinstance(row["digest"], str) or not row["digest"].startswith("valid:"):
                raise ControlError("invalid_task")
            path = self.tasks / (task_id + ".json")
            if not _unlinked(self.tasks, directory=True) or not _unlinked(path):
                raise ControlError("task_not_found")
            task, _, _, raw = tvd_storage._read_task_payload(
                path, task_id, schema_version=self.schema_version)
            if task is None or "valid:" + hashlib.sha256(raw).hexdigest() != row["digest"]:
                raise ControlError("revision_conflict")

        records = task["items"]
        if after > len(records):
            raise ControlError("invalid_argument")
        result = []
        next_after = None
        for index in range(after, len(records)):
            item = records[index]
            if status is not None and item["status"] != status:
                continue
            if len(result) == limit:
                next_after = result[-1]["position"]
                break
            # Never project the original item, name, source, IDs or diagnostics.
            entry = {"position": index + 1, "status": item["status"], "size": item["size"]}
            if item.get("history_only") is True and item["status"] in ("done", "exists"):
                entry["history_only"] = True
            result.append(entry)
        return {"id": task_id, "revision": expected, "status": status,
                "items": result, "after": next_after}

    def snapshot(self, *, limit=50, after="", cursor=None):
        _page_size(limit)
        if after != "":
            _check(after)
            if not cursor:
                raise ControlError("cursor_required")
        with self._transaction() as db:
            self._scan(db, cached=True)
            head = self._head(db)
            if cursor is not None and head != _check(cursor, CURSOR):
                raise ControlError("snapshot_changed")
            rows = db.execute(
                "SELECT * FROM task_index WHERE task_id>? ORDER BY task_id LIMIT ?",
                (after, limit + 1)).fetchall()
            return {"cursor": head, "tasks": [self._entry(db, r) for r in rows[:limit]],
                    "after": rows[limit - 1]["task_id"] if len(rows) > limit else ""}

    def changes(self, cursor, *, limit=50):
        _page_size(limit)
        epoch, rev = _check(cursor, CURSOR).split(":")
        with self._transaction() as db:
            self._scan(db, cached=True)
            first, head = db.execute(
                "SELECT MIN(revision),MAX(revision) FROM journal").fetchone()
            if (epoch != self._epoch(db) or int(rev) < (first or 1) - 1
                    or int(rev) > (head or 0)):
                raise ControlError("snapshot_required")
            rows = db.execute(
                "SELECT * FROM journal WHERE revision>? ORDER BY revision LIMIT ?",
                (int(rev), limit + 1)).fetchall()
            events = [{"revision": f'{epoch}:{r["revision"]}', "kind": r["kind"],
                       "created": r["created"], "data": json.loads(r["payload"])}
                      for r in rows[:limit]]
            return {"events": events, "more": len(rows) > limit,
                    "cursor": events[-1]["revision"] if events else cursor}

    def policy(self, *, max_parallel=None, adaptive=None, expected=None):
        if ((max_parallel is not None and
             (type(max_parallel) is not int or not 1 <= max_parallel <= 8))
                or (adaptive is not None and type(adaptive) is not bool)):
            raise ControlError("invalid_policy")
        with self._transaction() as db:
            row = db.execute("SELECT * FROM settings").fetchone()
            revision = f'{row["epoch"]}:{row["revision"]}'
            result = {"max_parallel": row["max_parallel"], "adaptive": bool(row["adaptive"])}
            if max_parallel is not None or adaptive is not None:
                if expected != revision:
                    raise ControlError("revision_conflict")
                if max_parallel is not None:
                    result["max_parallel"] = max_parallel
                if adaptive is not None:
                    result["adaptive"] = adaptive
                rev = self._append(db, "policy.updated", result)
                db.execute("UPDATE settings SET max_parallel=?, adaptive=?, revision=?",
                           (result["max_parallel"], result["adaptive"], rev))
                revision = f'{row["epoch"]}:{rev}'
            return dict(result, revision=revision)

    @staticmethod
    def _request(row):
        if row is None:
            raise ControlError("request_not_found")
        return {"request_id": row["request_id"], "task_id": row["task_id"],
                "revision": row["expected"], "failed_only": bool(row["failed_only"]),
                "created": row["created"], "updated": row["updated"],
                "state": row["state"], "reason": row["reason"]}

    def _change(self, db, request_id, state, reason="", expires=0):
        db.execute("""UPDATE requests SET state=?,reason=?,expires=?,updated=?
                   WHERE request_id=?""", (state, reason, expires, int(self.clock()), request_id))
        out = self._request(db.execute("SELECT * FROM requests WHERE request_id=?",
                                       (request_id,)).fetchone())
        self._append(db, "request." + state, out)
        return out

    def _expire(self, db, now):
        rows = db.execute("""SELECT request_id,state FROM requests
                           WHERE state IN ('queued','dispatching') AND expires<=?""",
                          (now,)).fetchall()
        for row in rows:
            if row["state"] == "dispatching":
                self._change(db, row["request_id"], "unknown", "claim_expired")
            else:
                self._change(db, row["request_id"], "expired", "queue_expired")

    def _owner(self, db, now):
        row = db.execute("SELECT owner FROM service WHERE expires>?", (now,)).fetchone()
        return row[0] if row else None

    def capabilities(self):
        with self._transaction(deferred=True) as db:
            return {"schema": SCHEMA, "cursor": self._head(db),
                    "task_schema": self.schema_version, "page_limit": MAX_PAGE,
                    "retention": self.retention, "queue_limit": MAX_QUEUED,
                    "local_only": True, "telemetry": False,
                    "service_available": bool(self._owner(db, int(self.clock()))),
                    "commands": ["resume", "retry_failed", "cancel_queued", "acknowledge"]}

    def enqueue(self, task_id, expected, *, failed_only=False, request_id=None):
        """Only queue for the currently serving process. Never replay on restart."""
        _check(task_id)
        _check(expected, CURSOR)
        if type(failed_only) is not bool:
            raise ControlError("invalid_argument")
        rid = uuid.uuid4().hex if request_id is None else _check(request_id, KEY)
        with self._transaction() as db:
            now = int(self.clock())
            self._expire(db, now)
            existing = db.execute("SELECT * FROM requests WHERE request_id=?", (rid,)).fetchone()
            if existing:
                if (task_id, expected, failed_only) != (
                        existing["task_id"], existing["expected"], existing["failed_only"]):
                    raise ControlError("request_id_conflict")
                return self._request(existing)
            owner = self._owner(db, now)
            if not owner:
                raise ControlError("service_unavailable")
            task = self._task(db, task_id)
            if task["revision"] != expected:
                raise ControlError("revision_conflict")
            if not task["valid"]:
                raise ControlError("invalid_task")
            if db.execute("""SELECT 1 FROM requests WHERE task_id=?
                          AND state IN ('queued','dispatching','unknown')""",
                          (task_id,)).fetchone():
                raise ControlError("dispatch_pending")
            if db.execute("SELECT COUNT(*) FROM requests WHERE state='queued'").fetchone()[0] >= MAX_QUEUED:
                raise ControlError("queue_full")
            db.execute("""INSERT INTO requests VALUES(?,?,?,?,?,'queued',?,?,?,'')""",
                       (rid, task_id, expected, failed_only, owner, now, now + QUEUE_TTL, now))
            return self._change(db, rid, "queued", expires=now + QUEUE_TTL)

    def pending(self, *, task_id=None, limit=50):
        _page_size(limit)
        if task_id is not None:
            _check(task_id)
        with self._transaction() as db:
            self._expire(db, int(self.clock()))
            rows = db.execute("""SELECT * FROM requests WHERE state IN
                              ('queued','dispatching','unknown')
                              AND (? IS NULL OR task_id=?)
                              ORDER BY created,rowid LIMIT ?""",
                              (task_id, task_id, limit + 1)).fetchall()
            return {"requests": [self._request(row) for row in rows[:limit]],
                    "more": len(rows) > limit}

    def request(self, request_id, *, action=None):
        _check(request_id, KEY)
        if action is None:
            # A waiting CLI should be able to read the last committed receipt
            # while the service holds a reserved writer lock on a slow disk.
            with self._transaction(deferred=True) as db:
                row = db.execute("SELECT * FROM requests WHERE request_id=?",
                                 (request_id,)).fetchone()
                if (not row or row["state"] not in ("queued", "dispatching")
                        or row["expires"] > int(self.clock())):
                    return self._request(row)
            # Never upgrade a read transaction. Reload under the writer lock
            # to resolve a concurrent cancellation or completion before expiry.
        with self._transaction() as db:
            self._expire(db, int(self.clock()))
            current = self._request(db.execute(
                "SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone())
            if action is None:
                return current
            if action == "cancel" and current["state"] == "queued":
                return self._change(db, request_id, "cancelled")
            if action == "acknowledge" and current["state"] == "unknown":
                return self._change(db, request_id, "acknowledged")
            raise ControlError("request_state_conflict")

    @staticmethod
    def _end_agent_session(db):
        # A service can renew using the same identifier after sleep. Invalidate
        # the old lease's commands before a new lease becomes visible.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_jobs'").fetchone():
            db.execute("""UPDATE agent_jobs SET payload='', state=CASE state
                WHEN 'queued' THEN 'expired' ELSE 'unknown' END
                WHERE state IN ('queued','dispatching')""")
            db.execute("DELETE FROM agent_service")

    def heartbeat(self, owner, *, local_jobs=None):
        """Elect a single local service. Old queued work cannot change owners."""
        _check(owner, KEY)
        with self._transaction() as db:
            now = int(self.clock())
            self._expire(db, now)
            if self._owner(db, now) not in (None, owner):
                return False
            previous = db.execute("SELECT owner,expires FROM service").fetchone()
            if not previous or previous["expires"] <= now:
                for row in db.execute("SELECT request_id FROM requests WHERE state='queued'").fetchall():
                    self._change(db, row[0], "expired", "service_restarted")
                self._end_agent_session(db)
                if local_jobs:
                    local_jobs.attach(db, owner)
                self._append(db, "service.started", {})
            db.execute("INSERT OR REPLACE INTO service VALUES(1,?,?)", (owner, now + SERVICE_TTL))
            return True

    def unregister(self, owner):
        with self._transaction() as db:
            if db.execute("DELETE FROM service WHERE owner=?", (_check(owner, KEY),)).rowcount:
                for row in db.execute("""SELECT request_id FROM requests WHERE owner=?
                                      AND state='queued'""", (owner,)).fetchall():
                    self._change(db, row[0], "expired", "service_stopped")
                self._end_agent_session(db)
                self._append(db, "service.stopped", {})

    def claim(self, owner, *, local_jobs=None):
        """Issue one fenced dispatch lease, rechecking the exact source revision."""
        _check(owner, KEY)
        with self._transaction() as db:
            now = int(self.clock())
            if self._owner(db, now) != owner:
                raise ControlError("lease_lost")
            self._expire(db, now)
            row = db.execute("""SELECT * FROM requests WHERE state='queued' AND owner=?
                             ORDER BY created,rowid LIMIT 1""", (owner,)).fetchone()
            if not row:
                return local_jobs.claim(db, owner, now) if local_jobs else None
            rid, tid = _check(row["request_id"], KEY), _check(row["task_id"])
            self._observe(db, tid)
            # A cold disk can consume the queue or service lifetime while
            # validating the source. Never issue a claim from the old clock.
            now = int(self.clock())
            if row["expires"] <= now:
                self._change(db, rid, "expired", "queue_expired")
                return None
            if self._owner(db, now) != owner:
                self._change(db, rid, "expired", "service_restarted")
                return None
            source = db.execute("SELECT * FROM task_index WHERE task_id=?", (tid,)).fetchone()
            if not source or self._entry(db, source)["revision"] != row["expected"]:
                self._change(db, rid, "rejected", "revision_conflict")
                return None
            if not self._entry(db, source)["valid"]:
                self._change(db, rid, "rejected", "invalid_task")
                return None
            return self._change(db, rid, "dispatching", expires=now + CLAIM_TTL)

    def accepts_source(self, owner, request, loaded):
        """Also verify the application's initial, normalized in-memory task."""
        return self._check_dispatch(owner, request, loaded=loaded, compare=True)

    def _check_dispatch(self, owner, request, *, loaded=None, compare=False):
        """Read outside the write lock, then fence against the live claim."""
        tid = _check(request["task_id"])
        path = self.tasks / (tid + ".json")
        if not _unlinked(self.tasks, directory=True):
            return False
        before = _unlinked(path)
        if not before:
            return False
        task, _, _, raw = tvd_storage._read_task_payload(
            path, tid, schema_version=self.schema_version)
        if task is None:
            return False
        digest = "valid:" + hashlib.sha256(raw).hexdigest()
        if compare:
            # Mirror the storage reader's historical source normalization.
            for item in task["items"]:
                if item.get("src") == "":
                    item["src"] = taskport.DEFAULT_SOURCE
            if task != loaded:
                return False
        with self._transaction(deferred=True) as db:
            now = int(self.clock())
            if self._owner(db, now) != owner:
                return False
            lease = db.execute("""SELECT expected FROM requests WHERE request_id=?
                               AND owner=? AND task_id=? AND state='dispatching'
                               AND expires>?""", (request["request_id"], owner, tid, now)).fetchone()
            source = db.execute("SELECT * FROM task_index WHERE task_id=?", (tid,)).fetchone()
            if (not lease or not source or digest != source["digest"]
                    or self._entry(db, source)["revision"] != lease["expected"]):
                return False
        # This includes replacements while waiting for the SQLite writer.
        if not _unlinked(self.tasks, directory=True):
            return False
        after = _unlinked(path)
        attrs = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        return bool(after and all(getattr(before, attr) == getattr(after, attr) for attr in attrs))

    def finish(self, owner, request_id, result):
        """Record RPC acceptance only. A lost response never triggers a retry."""
        _check(owner, KEY)
        _check(request_id, KEY)
        with self._transaction() as db:
            now = int(self.clock())
            row = db.execute("""SELECT expires FROM requests WHERE request_id=?
                             AND owner=? AND state='dispatching'""", (request_id, owner)).fetchone()
            if row is None:
                raise ControlError("lease_lost")
            if row[0] <= now or not isinstance(result, dict) or type(result.get("ok")) is not bool:
                return self._change(db, request_id, "unknown", "outcome_uncertain")
            if result["ok"]:
                return self._change(db, request_id, "accepted")
            reason = "need_login" if result.get("need_login") else "service_refused"
            if result.get("code") == "revision_conflict":
                reason = "revision_conflict"
            return self._change(db, request_id, "rejected", reason)


class _DispatchGuard:
    """Bind a single dispatch attempt to the owner and client that claimed it."""

    def __init__(self, service, owner, client, request):
        self.service = service
        self.owner = owner
        self.client = client
        self.request = request
        self.deadline = request["updated"] + CLAIM_TTL

    def active(self):
        """Cheap check for the engine thread. Never touch disk or SQLite here."""
        service = self.service
        return (not service._stop.is_set() and service._owner == self.owner
                and service.current_client() is self.client
                and service.plane.clock() < self.deadline)

    def __call__(self, task):
        return (self.active()
                and self.service.plane.accepts_source(self.owner, self.request, task)
                and self.active())

    def revalidate(self):
        # Folder resolution and reconciliation may change the working copy.
        # Recheck the original bytes and lease, not that in-memory projection.
        return (self.active()
                and self.service.plane._check_dispatch(self.owner, self.request)
                and self.active())


class ControlService:
    """One background dispatcher per host. Never open a Telegram session."""

    def __init__(self, plane, current_client, resume, *, checked_resume=None, local_jobs=None):
        self.plane = plane
        self.current_client = current_client
        self.resume = resume
        self.checked_resume = checked_resume
        self.local_jobs = local_jobs
        self._client = None
        self._owner = None
        self._next_pulse = 0
        self._dirty = set()
        self._rescan = True
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._worker = None
        self._thread = threading.Thread(target=self._run, name="tvd-control", daemon=True)

    def start(self):
        self._thread.start()

    def close(self):
        self._stop.set()
        self._wake.set()
        deadline = time.monotonic() + 2
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=max(0, deadline - time.monotonic()))

    def notify(self, task_root, tid):
        """Called by the durable writer. No filesystem I/O or unbounded queue."""
        if task_root != self.plane.tasks or not isinstance(tid, str) or not TASK_ID.fullmatch(tid):
            return
        with self._lock:
            if len(self._dirty) >= 512:
                self._dirty.clear()
                self._rescan = True
            elif not self._rescan:
                self._dirty.add(tid)
        self._wake.set()

    def _release(self):
        owner, self._owner = self._owner, None
        self._client = None
        self._next_pulse = 0
        if owner:
            self.plane.unregister(owner)

    def _tick(self, *, background=False):
        if self._stop.is_set():
            return
        client = self.current_client()
        if self._client is not client:
            self._release()
            if client is not None:
                self._owner = uuid.uuid4().hex
                self._client = client
                self._rescan = True
        if client is None:
            return
        now = time.monotonic()
        if now >= self._next_pulse:
            options = {"local_jobs": self.local_jobs} if self.local_jobs else {}
            if not self.plane.heartbeat(self._owner, **options):
                return
            self._next_pulse = now + SERVICE_TTL / 3
        with self._lock:
            scan, ids = self._rescan, self._dirty
            self._rescan, self._dirty = False, set()
        if scan:
            self.plane.sync()
        elif ids:
            self.plane.observe(ids)
        if (self._stop.is_set() or client is not self.current_client()
                or (self._worker is not None and self._worker.is_alive())):
            return
        owner = self._owner
        request = (self.plane.claim(owner, local_jobs=self.local_jobs) if self.local_jobs
                   else self.plane.claim(owner))
        if request is None:
            return
        # Keep exactly one in-flight dispatch. Slow destination checks must
        # never prevent the service thread renewing or revoking its identity.
        if not background:
            self._dispatch(owner, client, request)
            return
        self._worker = threading.Thread(target=self._dispatch_worker,
                                        args=(owner, client, request),
                                        name="tvd-control-dispatch", daemon=True)
        self._worker.start()

    def _dispatch_worker(self, owner, client, request):
        try:
            self._dispatch(owner, client, request)
        except (ControlError, OSError, sqlite3.Error, ValueError) as error:
            logging.getLogger("tvd.control").warning("Control dispatch unavailable (%s)",
                                                     type(error).__name__)
        finally:
            self._wake.set()

    def _dispatch(self, owner, client, request):
        if "agent_job" in request:
            return self.local_jobs.dispatch(self, owner, client, request["agent_job"])
        guard = _DispatchGuard(self, owner, client, request)
        result = {"ok": False}
        if guard.active():
            try:
                if self.checked_resume is not None:
                    result = self.checked_resume(request["task_id"],
                                                 only_failed=request["failed_only"],
                                                 source_check=guard)
                else:
                    result = self.resume(request["task_id"], only_failed=request["failed_only"])
            except Exception as exc:
                # An exception after job registration leaves acceptance unknown.
                self.plane.finish(owner, request["request_id"], None)
                raise ControlError("dispatch_uncertain") from exc
        self.plane.finish(owner, request["request_id"], result)

    def _run(self):
        log = logging.getLogger("tvd.control")
        warned = False
        try:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    self._tick(background=True)
                    warned = False
                except (ControlError, OSError, sqlite3.Error, ValueError) as error:
                    if not warned:
                        log.warning("Control sync unavailable (%s)", type(error).__name__)
                    warned = True
                    self._rescan = True
                    self._next_pulse = 0
                self._wake.wait(1 if not warned else 5)
        finally:
            try:
                self._release()
            except (ControlError, OSError, sqlite3.Error):
                pass  # Expiring service identity still fences pending requests.
