"""One short-lived desktop search draft. A draft never authorizes a download."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
import uuid
from pathlib import Path

MAX_BYTES = 1024 * 1024
MAX_ROWS = 10000
LIFETIME = 24 * 3600
_KEY = re.compile(r"(?:频道|评论)\|[1-9][0-9]{0,15}")
_PARAMS = ("channel", "query", "limit", "mode", "sort", "scope", "min_mb", "max_mb",
           "min_duration", "max_duration", "date_from", "date_to", "deep_scan", "name_wide")
_SORTS = ("original", "date", "size", "duration", "name")
_CHOICES = {"rows", "selected", "submitted", "renameEdits", "renameOff", "nameMode",
            "scannedMode", "expanded", "sort", "options", "open", "splits", "manualSplits",
            "filter", "scroll", "page", "namingOpen"}


def _require(valid):
    if not valid:
        raise ValueError("invalid_draft")


def _text(value, limit=1024):
    _require(type(value) is str and len(value) <= limit and "\0" not in value)
    value.encode("utf-8")
    return value


def _list(values):
    _require(type(values) is list and len(values) <= MAX_ROWS)
    return values


def _params(data):
    _require(type(data) is dict and set(data) <= set(_PARAMS))
    _require(_text(data.get("channel")).strip())
    for value in data.values():
        if type(value) is str:
            _text(value)
        else:
            _require(type(value) in (bool, int, float) and abs(value) <= 10**12)
    return data


def _choices(data):
    _require(type(data) is dict and set(data) == _CHOICES)
    _require(data["nameMode"] in ("off", "rename", "wide"))
    _require(data["scannedMode"] in ("off", "rename", "wide"))
    _require(data["sort"] in _SORTS and type(data["namingOpen"]) is bool)
    _text(data["filter"])
    for key in ("scroll", "page"):
        _require(type(data[key]) is int and 0 <= data[key] <= 10**7)
    allowed = set()
    for item in _list(data["rows"]):
        _require(type(item) is list and len(item) == 5)
        key, size, duration, date, in_task = item
        _require(_KEY.fullmatch(_text(key, 24)) and key not in allowed)
        allowed.add(key)
        for value in (size, duration):
            _require(value is None or (type(value) in (int, float) and 0 <= value <= 2**53 - 1))
        _require(date is None or re.fullmatch(r"[0-9-]{0,10}", _text(date, 10)))
        _require(type(in_task) is bool)
    _require(allowed)

    def members(keys):
        _require(all(_text(k, 24) in allowed for k in _list(keys)))
        _require(len(keys) == len(set(keys)))

    options = data["options"]
    _require(type(options) is dict and set(options) == {
        "mergeExact", "mergeSuspected", "separatedKeys", "manualGroups"})
    _require(type(options["mergeExact"]) is bool and type(options["mergeSuspected"]) is bool)
    members(options["separatedKeys"])
    for key in ("selected", "submitted", "renameOff", "expanded", "manualSplits"):
        members(data[key])
    for item in _list(data["renameEdits"]):
        _require(type(item) is list and len(item) == 2 and _text(item[0], 24) in allowed)
        _text(item[1])
    for collection in (options["manualGroups"], data["splits"]):
        used = set()
        for group in _list(collection):
            members(group)
            _require(len(group) > 1 and used.isdisjoint(group))
            used.update(group)
    for group_id in _list(data["open"]):
        kind, _, keys = _text(group_id, MAX_BYTES).partition(":")
        _require(kind in ("exact", "suspected", "manual"))
        members(json.loads(keys))
    return data


def _owner(api):
    """Only a currently adopted, verified primary account may see its choices."""
    client, account = getattr(api, "_draft_account", (None, None))
    _require(client is not None and getattr(api, "client", None) is client and
             not getattr(api, "guest", True) and type(account) is int and account > 0)
    return hashlib.sha256(("tvd-preview-v1:" + str(account)).encode()).hexdigest()


class PreviewDraft:
    def __init__(self, directory):
        self.path = Path(directory) / "preview-choices.json"
        self.lock = threading.RLock()

    def _file(self):
        try:
            st = self.path.lstat()
        except FileNotFoundError:
            return False
        _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and
                 not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return True

    def clear(self):
        with self.lock:
            if self._file():
                self.path.unlink()

    def discard(self, api, revision):
        """A late completion may only discard its own saved revision."""
        _require(isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{32}", revision))
        with self.lock:
            draft = self.read(api)
            if draft and draft["revision"] == revision:
                self.clear()
                return True
            return False

    def read(self, api):
        with self.lock:
            owner = _owner(api)
            if not self._file():
                return None
            with self.path.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            _require(len(raw) <= MAX_BYTES)
            d = json.loads(raw.decode("utf-8"))
            _require(type(d) is dict and d.get("schema") == 1 and type(d.get("time")) is int)
            if not 0 <= int(time.time()) - d["time"] < LIFETIME:
                self.clear()
                return None
            if d.get("owner") != owner:
                return None
            # Legacy records predate per-save revisions. Preserve their format.
            revision = d.get("revision", hashlib.sha256(raw).hexdigest()[:32])
            _require(isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{32}", revision))
            result = {"params": _params(d.get("params")), "choices": _choices(d.get("choices")),
                      "revision": revision}
            _require(_owner(api) == owner)
            return result

    def save(self, api, job_id, choices):
        # Use the same authenticated preview as the result screen. Never persist
        # a scan capability, client object, path, request token or message text.
        with self.lock:
            owner = _owner(api)
            with api._preview_lock:
                state = api._search_event_state.get(job_id)
                _require(state and state.get("final") is True and
                         state.get("thumbnail_initial_client") is api.client and
                         job_id == api._last_search_job_id and
                         "dedup_scan_binding" not in state)
                params = state.get("params") or {}
                _require(not any(key.startswith("scan_") for key in params))
                params = _params({k: params[k] for k in _PARAMS if k in params})
                rows = tuple(state.get("items") or ())
            _choices(choices)
            _require(len(rows) == len(choices["rows"]))
            for item, stamp in zip(rows, choices["rows"]):
                _require(isinstance(item, dict))
                src = {"channel": "频道", "cmt": "评论"}.get(item.get("src"), item.get("src"))
                _require(stamp == [f"{src}|{item.get('mid')}", item.get("size"),
                                   item.get("duration"), item.get("date"), item.get("in_task") is True])
            record = dict(schema=1, owner=owner, time=int(time.time()), params=params,
                          choices=choices, revision=uuid.uuid4().hex)
            data = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            _require(len(data) <= MAX_BYTES and json.loads(data) == record)
            self._file()
            tmp = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".preview-", delete=False)
            try:
                with tmp:
                    tmp.write(data)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                _require(_owner(api) == owner)
                os.replace(tmp.name, self.path)
                return record["revision"]
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(tmp.name)
