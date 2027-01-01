"""Local-only Agent commands. The authenticated service owns all live previews."""
import hashlib
import json
import re
import time

from tvd_control import ControlError, TASK_ID

COMMANDS = ("search", "destinations", "create", "result")
ID = re.compile("[0-9a-f]{32}")
SMB = re.compile("smb-[0-9a-f]{64}")


def register(commands):
    for name, text in zip(COMMANDS, (
            "Search a public channel through the logged-in service",
            "List verified desktop SMB IDs",
            "Start selected search positions (one-based)",
            "Poll an existing local operation")):
        p = commands.add_parser(name, allow_abbrev=False, help=text)
        p.add_argument("--wait", type=int, default=0, help="Wait 0 to 60 seconds")
        if name == "result":
            p.add_argument("request_id")
        else:
            p.add_argument("--request-id", required=True, help="Unique lowercase UUID hex")
        if name == "search":
            p.add_argument("--channel", required=True)
            p.add_argument("--query", default="")
            p.add_argument("--limit", type=int, default=30)
        if name == "create":
            p.add_argument("--search-id", required=True)
            p.add_argument("--positions", required=True, help="Example 1,4,5")
            p.add_argument("--parallel", type=int, default=1)
            p.add_argument("--smb-id", default="")
            p.add_argument("--subdir", default="")


def _validate(data):
    op = data["operation"]
    if op == "search":
        if (set(data) == {"operation", "channel", "query", "limit"}
                and re.fullmatch("@[a-zA-Z][a-zA-Z0-9_]{3,31}", data["channel"])
                and type(data["limit"]) is int and 1 <= data["limit"] <= 100
                and re.fullmatch(r"[^\x00-\x1f]{0,256}", data["query"])):
            return
    elif op == "destinations" and len(data) == 1:
        return
    elif op == "create":
        if (set(data) == {"operation", "search_id", "positions", "parallel", "smb_id", "subdir"}
                and ID.fullmatch(data["search_id"])
                and type(data["parallel"]) is int and 1 <= data["parallel"] <= 8
                and re.fullmatch(r"[1-9][0-9]{0,2}(,[1-9][0-9]{0,2}){0,99}", data["positions"])):
            positions = data["positions"].split(",")
            if len(set(positions)) != len(positions):
                raise ControlError("duplicate_selection")
            if data["smb_id"] == "" and data["subdir"] == "":
                return
            if SMB.fullmatch(data["smb_id"]) and len(data["subdir"]) <= 240:
                from tvd_smb import normalize_smb_subdir
                try:
                    normalize_smb_subdir(data["subdir"])
                    return
                except ValueError:
                    pass
    raise ControlError("invalid_arguments")


def _receipt(plane, rid, payload=None):
    with plane._transaction(deferred=payload is None) as db:
        now = int(plane.clock())
        owner = plane._owner(db, now)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_jobs'").fetchone():
            raise ControlError("service_unavailable")
        row = db.execute("SELECT * FROM agent_jobs WHERE id=?", (rid,)).fetchone()
        digest = hashlib.sha256(payload.encode()).hexdigest() if payload else None
        if row:
            if digest and digest != row["digest"]:
                raise ControlError("request_id_conflict")
            state = row["state"]
            if state == "queued" and row["expires"] <= now:
                state = "expired"
            if state in ("queued", "dispatching") and row["owner"] != owner:
                state = "expired" if state == "queued" else "unknown"
            return dict(request_id=rid, state=state, **json.loads(row["result"]))
        if not payload:
            raise ControlError("request_not_found")
        if not owner or not db.execute("SELECT 1 FROM agent_service WHERE owner=?", (owner,)).fetchone():
            raise ControlError("service_unavailable")
        if db.execute("SELECT count(*) FROM agent_jobs WHERE state IN ('queued','dispatching')").fetchone()[0] >= 8:
            raise ControlError("queue_full")
        db.execute("INSERT INTO agent_jobs VALUES(?,?,?,?,?,'queued',?,'{}')",
                   (rid, owner, now, digest, payload, now + 60))
        return dict(request_id=rid, state="queued")


def execute(plane, options):
    rid = options.request_id
    if not ID.fullmatch(rid) or not 0 <= options.wait <= 60:
        raise ControlError("invalid_arguments")
    payload = None
    if options.operation != "result":
        data = {k: v for k, v in vars(options).items() if k not in ("request_id", "wait", "data_dir")}
        _validate(data)
        payload = json.dumps(data, sort_keys=True)
    result = _receipt(plane, rid, payload)
    end = time.monotonic() + options.wait
    while result["state"] in ("queued", "dispatching") and time.monotonic() < end:
        time.sleep(.25)
        result = _receipt(plane, rid)
    return result


class _CreationGuard:
    """Fence the original account and keep a durable ID even if startup fails."""

    def __init__(self, service, owner, client, rid):
        self.service = service
        self.owner = owner
        self.client = client
        self.rid = rid
        self.task_id = self.reserved_id = None

    def active(self):
        service = self.service
        plane = service.plane
        with plane._transaction(deferred=True) as db:
            return (service._owner == self.owner == plane._owner(db, int(plane.clock()))
                    and db.execute("""SELECT 1 FROM agent_jobs WHERE id=? AND owner=?
                                      AND state='dispatching'""", (self.rid, self.owner)).fetchone() is not None
                    and not service._stop.is_set() and service.current_client() is self.client)

    def reserve(self, tid):
        # Publish the lookup key before the task writer can notify observers.
        # An unknown receipt is not proof that the manifest was committed.
        if not TASK_ID.fullmatch(tid):
            raise ValueError("invalid_task_id")
        service = self.service
        plane = service.plane
        with plane._transaction() as db:
            if (service._stop.is_set() or service.current_client() is not self.client
                    or service._owner != self.owner or plane._owner(db, int(plane.clock())) != self.owner):
                return False
            updated = db.execute("""UPDATE agent_jobs SET result=? WHERE id=? AND owner=?
                                    AND state='dispatching'""",
                                 (json.dumps({"task_id": tid}), self.rid, self.owner))
            if updated.rowcount != 1:
                return False
        self.reserved_id = tid
        return self.active()

    def saved(self, tid):
        if tid != self.reserved_id:
            raise ValueError("task_id_changed")
        self.task_id = tid


class LocalJobs:
    def __init__(self, api):
        self.api = api
        self.previews = {}

    def attach(self, db, owner):
        self.previews = {}
        db.execute("CREATE TABLE IF NOT EXISTS agent_service(owner TEXT PRIMARY KEY)")
        db.execute("INSERT INTO agent_service VALUES(?)", (owner,))
        db.execute("""CREATE TABLE IF NOT EXISTS agent_jobs(
            id TEXT PRIMARY KEY, owner TEXT, created INTEGER, digest TEXT,
            payload TEXT, state TEXT, expires INTEGER, result TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS agent_state ON agent_jobs(state,created)")

    @staticmethod
    def claim(db, owner, now):
        db.execute("UPDATE agent_jobs SET state='expired',payload='' WHERE state='queued' AND expires<=?", (now,))
        row = db.execute("SELECT * FROM agent_jobs WHERE state='queued' AND owner=? ORDER BY created,rowid LIMIT 1",
                         (owner,)).fetchone()
        if row:
            db.execute("UPDATE agent_jobs SET state='dispatching',payload='' WHERE id=?", (row["id"],))
            return {"agent_job": row}

    def dispatch(self, service, owner, client, row):
        plane = service.plane

        guard = _CreationGuard(service, owner, client, row["id"])
        try:
            data = json.loads(row["payload"])
            _validate(data)
            if not guard.active():
                raise ControlError("session_changed")
            result = self._run(owner, client, row["id"], data, guard)
            state = "done"
        except ControlError as exc:
            state, result = "failed", {"reason": str(exc)}
        except Exception:
            state, result = "unknown", {"reason": "dispatch_uncertain"}
        if state == "unknown" and guard.reserved_id:
            result["task_id"] = guard.reserved_id
        if guard.task_id:
            result["task_id"] = guard.task_id
            if state == "failed":
                result["reason"] = "task_saved"
        with plane._transaction() as db:
            db.execute("UPDATE agent_jobs SET state=?,result=? WHERE id=? AND owner=? AND state='dispatching'",
                       (state, json.dumps(result), row["id"], owner))

    def _run(self, owner, client, rid, data, guard):
        active = guard.active
        previews = self.previews
        api = self.api
        op = data.pop("operation")
        if op == "destinations":
            store = getattr(api, "_desktop_smb_profiles", None)
            ids = []
            if store and api.runtime_mode == "desktop":
                for profile in store.profiles().values():
                    if profile.state == "verified" and SMB.fullmatch(profile.target_id):
                        try:
                            api._validate_smb_destination({"kind": "smb", "id": profile.target_id, "subdir": ""})
                        except (ValueError, OSError):
                            continue
                        ids.append(profile.target_id)
            return {"smb_ids": sorted(set(ids))}
        if op == "search":
            ack = api.preview(data)
            if not ack.get("ok"):
                raise ControlError("search_rejected")
            job = ack["job_id"]
            deadline = time.monotonic() + 120
            while active():
                state = (api.jobs.snapshot(job) or {}).get("state")
                if state == "done":
                    break
                if state in (None, "cancelled", "error"):
                    raise ControlError("search_failed")
                if time.monotonic() >= deadline:
                    api.preview_cancel(job)
                    raise ControlError("search_timeout")
                time.sleep(.25)
            else:
                raise ControlError("session_changed")
        else:
            previous = previews.get((owner, data["search_id"]))
            if not previous:
                raise ControlError("search_expired")
            job, original = previous
        with api._preview_lock:
            snapshot = api._search_event_state.get(job)
            if (not snapshot or not snapshot.get("final")
                    or snapshot.get("thumbnail_record_client") is not client
                    or snapshot.get("thumbnail_initial_client") is not client):
                raise ControlError("search_expired")
            items = list(snapshot["items"])
            channel, title = snapshot["channel"], snapshot["title"]
            query = snapshot["params"].get("query", "")
        keys = tuple((item["src"], item["mid"]) for item in items)
        if op == "search":
            previews[owner, rid] = job, keys
            while len(previews) > 8:
                previews.pop(next(iter(previews)))
            return {"items": [dict(position=i, source={"频道": "channel", "评论": "comment"}[item["src"]],
                                   mid=int(item["mid"]), size=int(item.get("size") or 0),
                                   duration=int(item["duration"]) if item.get("duration") is not None else None) for i, item in enumerate(items, 1)]}
        positions = [int(x) for x in data["positions"].split(",")]
        if original != keys or max(positions) > len(keys):
            raise ControlError("selection_changed")
        selected = [dict(src=keys[i-1][0], mid=keys[i-1][1]) for i in positions]
        dest = None
        if data["smb_id"]:
            try:
                dest = api._validate_smb_destination(dict(kind="smb", id=data["smb_id"], subdir=data["subdir"]))
            except (OSError, ValueError, TypeError):
                raise ControlError("destination_unavailable") from None
        if not active():
            raise ControlError("session_changed")
        ack = api._start_download_impl(channel, title, selected, data["parallel"], job_id=job,
                                       query=query, destination=dest, agent=guard)
        if not ack.get("ok"):
            raise ControlError("create_rejected")
        if not TASK_ID.fullmatch(ack["task_id"]):
            raise ValueError()
        return {"task_id": ack["task_id"]}
