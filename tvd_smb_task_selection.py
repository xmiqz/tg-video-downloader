"""Private desktop task destination selection, enabled only by trusted startup.

Bindings and routes come from a trusted transport policy, not HTTP or imported
task metadata. A saved binding must resolve to the same authorized target.
"""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from threading import RLock

import taskport
from tvd_smb import SmbTarget


_TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_TARGET_ID = re.compile(r"smb-[a-f0-9]{32}")


class SelectionConflict(ValueError):
    pass


@dataclass(frozen=True)
class ApprovedChoice:
    id: str
    label: str
    target: SmbTarget
    policy_identity: str

    def fingerprint(self):
        return sha256((self.target.unc + "\0" + self.policy_identity).encode("utf-8")).hexdigest()


class SmbTaskSelections:
    def __init__(self, *, private_dir, verify_private, list_approved, build_delivery,
                 load_task, is_active, is_moving):
        self.root = Path(private_dir)
        self.verify_private = verify_private
        self.list_approved = list_approved
        self.build_delivery = build_delivery
        self.load_task = load_task
        self.is_active = is_active
        self.is_moving = is_moving
        self.lock = RLock()

    def _db(self):
        # Caller must independently enforce isolation/ACL, including on Windows.
        path=self.root / "smb-task-target.sqlite3"
        if (not self.root.is_absolute() or not self.root.is_dir()
                or taskport.is_reparse_point(self.root)
                or taskport.is_reparse_point(path)
                or (path.exists() and not path.is_file())
                or self.verify_private(self.root) is not True):
            raise OSError("Unsafe SMB settings storage")
        return sqlite3.connect(path, timeout=1)

    @staticmethod
    def _setup(db):
        db.execute("CREATE TABLE IF NOT EXISTS selection (task TEXT PRIMARY KEY, target TEXT NOT NULL, fingerprint TEXT NOT NULL)")

    @staticmethod
    def _key(task_id):
        if type(task_id) is not str or not _TASK_ID.fullmatch(task_id):
            raise ValueError("Invalid task id")
        return task_id

    def _task(self, task_id):
        task=self.load_task(self._key(task_id))
        if not task or task.get("id")!=task_id:
            raise LookupError("Unknown task")
        return task

    def _approved(self):
        out={}
        for choice in self.list_approved():
            if (not isinstance(choice, ApprovedChoice) or not _TARGET_ID.fullmatch(choice.id)
                    or not 1<=len(choice.label)<=80 or not choice.policy_identity
                    or choice.id in out or len(out)>=32):
                raise ValueError("Invalid SMB approval")
            out[choice.id]=choice
        return out

    def _read(self, task_id):
        try:
            with closing(self._db()) as db, db:
                self._setup(db)
                return db.execute("SELECT target, fingerprint FROM selection WHERE task=?", (self._key(task_id),)).fetchone()
        except sqlite3.Error as exc:
            raise OSError("SMB settings storage unavailable") from exc

    def _match(self, row, choices):
        choice=choices.get(row[0])
        if choice is None or choice.fingerprint()!=row[1]:
            raise ValueError("Selected SMB target is no longer approved")
        return choice

    def describe(self, task_id):
        with self.lock:
            self._task(task_id)
            row=self._read(task_id)
            approved=self._approved()
            state="local"
            if row is not None:
                try:
                    self._match(row,approved)
                    state="selected"
                except ValueError:
                    state="unavailable"
            return {"selected":row[0] if row else None, "state":state,
                    "choices":[{"id":a.id,"label":a.label} for a in approved.values()]}

    def assign(self, task_id, target_id):
        with self.lock:
            task=self._task(task_id)
            if self.is_active(task_id) or self.is_moving(task_id):
                raise SelectionConflict("Task is busy")
            if any(item.get("status")!="pending" for item in task.get("items",())):
                raise SelectionConflict("Only a pending task may be assigned")
            if type(target_id) is not str or not _TARGET_ID.fullmatch(target_id):
                raise ValueError("Invalid SMB destination")
            choice=self._approved().get(target_id)
            if choice is None: raise ValueError("Unknown SMB destination")
            record=(target_id,choice.fingerprint())
            with closing(self._db()) as db, db:
                self._setup(db)
                db.execute("BEGIN IMMEDIATE")
                row=db.execute("SELECT target, fingerprint FROM selection WHERE task=?",(task_id,)).fetchone()
                if row and row!=record:
                    raise SelectionConflict("Task already has a different SMB destination")
                if not row:
                    db.execute("INSERT INTO selection VALUES (?,?,?)",(task_id,*record))
            return {"selected":target_id,"state":"selected"}

    def resolve(self, task_id):
        with self.lock:
            row=self._read(self._key(task_id))
            if row is None:
                return None
            self._match(row,self._approved())
        def deliver(path,item,state):
            # Toasts, imports or stale queued sessions cannot re-target this file.
            with self.lock:
                choice=self._match(row,self._approved())
                route=self.build_delivery(task_id,choice)
            if not callable(route): raise ValueError("SMB transport unavailable")
            return route(path,item,state)
        return deliver
