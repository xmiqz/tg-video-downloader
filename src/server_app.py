# -*- coding: utf-8 -*-
"""TG 视频下载器 v2.4 HTTP/WS service.

The same application factory serves the Windows WebView2 shell and headless
Linux/Docker deployments. Authentication has two distinct layers:

* the desktop shell keeps its per-process bearer token;
* remote browser installations use a single administrator password and an
  HttpOnly session cookie.

Telegram phone/code/2FA login remains in gui.Api.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import pathlib
import re
import secrets
import socket
import stat
import sys
import threading
import time
from contextlib import asynccontextmanager

import anyio
import fastapi
import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import (FileResponse, JSONResponse, StreamingResponse,
                             RedirectResponse)
from fastapi.staticfiles import StaticFiles

import gui
import server_auth
import taskport
import tg_video_dl as core
import wallpaper
from server_config import RuntimeConfig, build_info, is_loopback_host
from tvd_agent_jobs import LocalJobs
from tvd_control import ControlError, ControlPlane, ControlService
from tvd_execution import Busy, ExecutionLanes

from tvd_preview_thumbnail import (PreviewThumbnailService, ThumbnailRequest,
    ThumbnailError, principal as thumbnail_principal)
from tvd_preview_draft import MAX_BYTES as DRAFT_LIMIT, PreviewDraft
from tvd_item_media import CopyFile, ItemMedia, ItemRequest, MediaError
from tvd_smb import SmbProbeStatus
from tvd_smb_registry import SmbConnector, SmbDestinationRegistry
from tvd_smb_task_selection import SelectionConflict, SmbTaskSelections
import sqlite3


log = logging.getLogger("server_app")


# Namespacing the directory (rather than adding a query string) also versions
# every relative ES module import and CSS asset without editing their URLs.
_WEB_ASSET_DIRS = ("assets", "css", "js")
_WEB_ASSET_ATTR = re.compile(
    rb'((?:\b(?:href|src)=|\bimport\()\s*["\'])(?:/|\./)?'
    rb'((?:(?:assets|css|js)/[^"\']+)|favicon\.svg)(?=["\'])'
)


def _web_asset_prefix(root):
    """Fingerprint the entire packaged browser asset graph once per startup."""
    root = pathlib.Path(root)
    digest = hashlib.sha256()
    paths = [root / "favicon.svg"]
    for name in _WEB_ASSET_DIRS:
        paths.extend((root / name).rglob("*"))
    for path in sorted(paths):
        if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            continue
        name = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(name + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return "/_tvd-assets/" + digest.hexdigest()[:24]


class _VersionedWebAssets(StaticFiles):
    async def get_response(self, path, scope):
        parts = pathlib.Path(path).parts
        if not parts or (
            parts[0] not in _WEB_ASSET_DIRS and parts != ("favicon.svg",)
        ):
            return Response(status_code=404, headers={"Cache-Control": "no-store"})
        response = await super().get_response(path, scope)
        if response.status_code in (200, 206, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


class _JsonResponse(JSONResponse):
    """JSON 响应统一声明 charset=utf-8。

    Starlette 只对 ``text/*`` 补 charset，``application/json`` 默认不带；
    中文错误文案/phase_detail 在部分客户端会被按 Latin-1 解码成乱码，
    这里显式声明编码（N-02 附带修复）。"""

    media_type = "application/json; charset=utf-8"


RPC_METHODS = frozenset({
    "abort_task", "account_add_start", "account_list",
    "account_add_qr_start", "account_add_qr_poll",
    "account_add_qr_password", "account_add_qr_cancel",
    "account_remove", "account_verify_code", "account_verify_password",
    "active_states", "browse_folders", "choose_folder", "connect", "delete_task",
    "disk_space",
    "edit_task", "editor_data", "editor_remove", "editor_save",
    "editor_set_status", "get_appearance", "get_item_text", "get_settings",
    "get_task", "is_active", "item_action", "items_file_info", "job_cancel",
    "job_state", "jobs_state", "list_tasks",
    "login_state", "logout", "me", "open_editor", "open_folder",
    "open_item_file", "preview", "preview_cancel", "remove_items",
    "resume_task", "scan_append", "scan_prefill", "scan_release",
    "send_code", "set_appearance",
    "set_api_credentials", "set_download_root", "set_guest", "set_item",
    "start_download",
    "qr_login_start", "qr_login_status", "qr_login_poll",
    "qr_login_cancel", "qr_login_password",
    "verify_code", "verify_password",
    # Bing photo-of-the-day wallpaper (cached under data_dir/cache)
    "wallpaper_status", "wallpaper_refresh", "wallpaper_history",
    "wallpaper_select", "wallpaper_delete", "set_wallpaper_history",
    # Task export/import (metadata only, never media)
    "tasks_exportable", "export_tasks", "import_tasks",
})

_DESKTOP_SMB_METHODS = frozenset({"browse_smb_folders"})
_T45_TEST_METHODS = frozenset({"t45_demo_job"})

AUTH_TIMEOUT_SECS = 10.0
WS_SESSION_CHECK_SECS = 1.0
STARTUP_TIMEOUT_SECS = 15.0
SERVER_THREAD_JOIN_SECS = 15.0
ENGINE_STOP_SECS = 5.0
MAX_RPC_BODY_BYTES = taskport.RPC_BODY_LIMIT_BYTES
BODY_READ_CONCURRENCY = 4
BODY_READ_SLOT_TIMEOUT_SECS = 2.0
BODY_READ_IDLE_TIMEOUT_SECS = 10.0
BODY_READ_TOTAL_TIMEOUT_SECS = 30.0
WALLPAPER_BODY_READ_TIMEOUT_SECS = 90.0
EVENT_QUEUE_SIZE = 512


def _active_delta(previous, current):
    """Diff only the active view. Structural changes replace one task."""
    old = {s["task_id"]: s for s in previous or ()}
    packet = {"type": "active_delta", "reset": previous is None,
              "order": [s["task_id"] for s in current], "tasks": []}
    for state in current:
        tid = state["task_id"]
        prior = old.get(tid)
        if prior == state:
            continue
        rows = state.get("items", [])
        before = prior.get("items", []) if prior else []
        if (prior is None or len(before) != len(rows)
                or any((a.get("src"), a.get("mid")) != (b.get("src"), b.get("mid"))
                       for a, b in zip(before, rows))):
            packet["tasks"].append({"full": state})
        else:
            packet["tasks"].append({
                "meta": {k: v for k, v in state.items() if k != "items"},
                "length": len(rows),
                "edits": [[i, row] for i, row in enumerate(rows) if row != before[i]],
            })
    return packet


class _ClientGone(Exception):
    pass


class _SessionExpired(Exception):
    """A cookie-authenticated event stream lost its authorization."""


class _EventHub:
    """Thread-safe sequenced event fan-out with bounded per-browser queues.

    Delivery policy:
    - job_update / dl_phase are full state snapshots and may be coalesced.
    - acct_hint / _setBackdrop are transient; only the newest same-key frame
      matters and they may be coalesced.
    - search_items is append-only and must not be coalesced. If any event is
      dropped under pressure, the sequence gap forces a full state resync;
      recent search snapshots contain all accumulated items for each retained job.
    """

    COALESCIBLE_EVENTS = frozenset({
        "job_update", "dl_phase", "acct_hint", "_setBackdrop",
    })
    RELIABLE_EVENTS = frozenset({"search_items"})

    def __init__(self, loop):
        self._loop = loop
        self._lock = threading.Lock()
        self._queues = set()
        self._seq = 0

    def bind(self, queue):
        """Bind a client and return the sequence baseline for auth_ok."""
        with self._lock:
            self._queues.add(queue)
            return self._seq

    def unbind(self, queue):
        with self._lock:
            self._queues.discard(queue)

    def current_sequence(self):
        with self._lock:
            return self._seq

    def push(self, name, params):
        # Allocate and schedule under one lock: callbacks from different
        # worker threads enter the event loop in the same order as their seq.
        with self._lock:
            self._seq += 1
            message = {
                "seq": self._seq,
                "event": str(name),
                "params": params,
            }
            queues = list(self._queues)
            if queues:
                with contextlib.suppress(RuntimeError):
                    self._loop.call_soon_threadsafe(
                        self._fanout, queues, message)
            return self._seq

    def close_all(self):
        with self._lock:
            queues = list(self._queues)
            self._queues.clear()
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._put_sentinels, queues)

    def enqueue_snapshot(self, queue, seq, snapshot):
        """Put a consistent resync marker before events newer than seq.

        Events already delivered to the browser are buffered there while it
        waits for this marker. Queued events <= seq are covered by the
        snapshot; queued events > seq must follow it. If this bounded queue
        cannot retain all newer events, overflow=True makes the browser take
        another snapshot rather than silently accepting an incomplete stream.
        """
        with self._lock:
            if queue not in self._queues:
                return False

        pending = []
        while not queue.empty():
            try:
                message = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if (isinstance(message, dict)
                    and isinstance(message.get("seq"), int)
                    and message["seq"] > seq):
                pending.append(message)

        max_pending = max(0, queue.maxsize - 1) if queue.maxsize else len(pending)
        overflow = len(pending) > max_pending
        if overflow:
            pending = pending[:max_pending]

        queue.put_nowait({
            "type": "state_snapshot",
            "seq": int(seq),
            "snapshot": snapshot if isinstance(snapshot, dict) else {},
            "overflow": overflow,
        })
        for message in pending:
            queue.put_nowait(message)
        return True

    @classmethod
    def _coalesce_key(cls, message):
        if not isinstance(message, dict):
            return None
        name = message.get("event")
        if name not in cls.COALESCIBLE_EVENTS:
            return None
        params = message.get("params")
        payload = params[0] if isinstance(params, list) and params else {}
        if not isinstance(payload, dict):
            payload = {}
        if name == "job_update":
            key = payload.get("job_id")
            return (name, key) if key else None
        if name == "dl_phase":
            key = payload.get("task_id")
            return (name, key) if key else None
        if name == "acct_hint":
            data = payload.get("data") or {}
            if not isinstance(data, dict):
                data = {}
            key = (payload.get("task_id"), data.get("reason"))
            return (name,) + key if key[0] else None
        if name == "_setBackdrop":
            return (name,)
        return None

    @staticmethod
    def _drop_one(queue, predicate):
        items = []
        while not queue.empty():
            try:
                items.append(queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        index = next(
            (i for i, item in enumerate(items) if predicate(item)), None)
        if index is None:
            for item in items:
                queue.put_nowait(item)
            return False
        items.pop(index)
        for item in items:
            queue.put_nowait(item)
        return True

    @classmethod
    def _fanout(cls, queues, message):
        key = cls._coalesce_key(message)
        for queue in queues:
            if queue.full():
                removed = False
                if key is not None:
                    removed = cls._drop_one(
                        queue, lambda old: cls._coalesce_key(old) == key)
                if not removed:
                    # Coalescible state frames are expendable under pressure;
                    # preserve append-only search frames when possible.
                    removed = cls._drop_one(
                        queue, lambda old: cls._coalesce_key(old) is not None)
                if (not removed and isinstance(message, dict)
                        and message.get("event") in cls.RELIABLE_EVENTS):
                    # If the queue contains only reliable search deltas, the
                    # oldest one may be evicted only with a sequence gap; the
                    # complete search snapshot is the recovery guarantee.
                    removed = cls._drop_one(
                        queue,
                        lambda old: isinstance(old, dict)
                        and old.get("event") in cls.RELIABLE_EVENTS,
                    )
                if not removed:
                    # Keep a pending snapshot at the head of the protocol:
                    # dropping it would leave a resyncing browser waiting
                    # forever. Prefer evicting ordinary event frames first.
                    removed = cls._drop_one(
                        queue,
                        lambda old: not (
                            isinstance(old, dict)
                            and old.get("type") == "state_snapshot"),
                    )
                if not removed:
                    # A size-1 queue containing only the snapshot cannot
                    # accept another frame. Mark it incomplete; the client
                    # will request another snapshot after applying it.
                    try:
                        marker = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        marker = None
                    if (isinstance(marker, dict)
                            and marker.get("type") == "state_snapshot"):
                        marker["overflow"] = True
                        queue.put_nowait(marker)
                    continue
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(message)

    @staticmethod
    def _put_sentinels(queues):
        for queue in queues:
            # Shutdown must wake a writer even when the queue is full.
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)


class ServerHandle:
    def __init__(self, base_url, token, api, auth, config, server, thread,
                 engine, hub):
        self._base_url = base_url
        self._token = token
        self._api = api
        self._auth = auth
        self._config = config
        self._server = server
        self._thread = thread
        self._engine = engine
        self._hub = hub
        self._closed = threading.Event()

    @property
    def base_url(self):
        return self._base_url

    @property
    def token(self):
        return self._token

    @property
    def api(self):
        return self._api

    @property
    def config(self):
        return self._config

    def push_event(self, name, params):
        if not self._closed.is_set() and self._hub is not None:
            self._hub.push(name, params)

    def shutdown(self):
        if self._closed.is_set():
            return
        self._closed.set()
        if self._hub is not None:
            self._hub.close_all()
        self._server.should_exit = True
        self._thread.join(SERVER_THREAD_JOIN_SECS)
        if self._thread.is_alive():
            log.error("server thread did not exit within %ss",
                      SERVER_THREAD_JOIN_SECS)
        _disconnect_clients(self._api, self._engine)
        _stop_engine_loop(self._engine)


def _disconnect_clients(api, engine):
    """Flush authorized sessions on their owning loop without logging out."""
    loop = engine.loop
    if not isinstance(loop, asyncio.AbstractEventLoop) or not loop.is_running():
        return

    async def disconnect():
        manager = getattr(api, "_qr_login", None)
        if manager is not None:
            manager.cancel()
        pool = getattr(api, "_pool", None)
        if pool is not None:
            pool.stop_sampler()
        clients = {}
        for client in (getattr(api, "client", None), getattr(api, "_qr_client", None)):
            if client is not None:
                clients[id(client)] = client
        operations = [client.disconnect() for client in clients.values()]
        if pool is not None:
            operations.append(pool.shutdown_alts())
        results = await asyncio.gather(*operations, return_exceptions=True)
        if any(isinstance(r, BaseException) for r in results):
            log.warning("Telegram client disconnect incomplete")

    coro = disconnect()
    try:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
    except RuntimeError:
        coro.close()
        return
    try:
        future.result(timeout=ENGINE_STOP_SECS)
    except Exception as exc:
        future.cancel()
        log.warning("Telegram shutdown interrupted (%s)", type(exc).__name__)


def _stop_engine_loop(engine):
    loop = engine.loop
    if loop is None:
        return
    if loop.is_running():
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(loop.stop)
        deadline = time.monotonic() + ENGINE_STOP_SECS
        while loop.is_running() and time.monotonic() < deadline:
            time.sleep(0.02)
    if not loop.is_closed():
        with contextlib.suppress(Exception):
            loop.close()


_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".m4v": "video/mp4",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _guess_media_type(name):
    """Pick a Content-Type from the file suffix (octet-stream otherwise)."""
    suffix = pathlib.Path(str(name)).suffix.lower()
    return _MEDIA_TYPES.get(suffix, "application/octet-stream")


_MEDIA_CHUNK = 64 * 1024
_MEDIA_CONCURRENCY = 8
_INLINE_MEDIA_IDLE = 3600
_SINGLE_RANGE = re.compile(r"bytes=([0-9]*)-([0-9]*)", re.ASCII | re.IGNORECASE)


class _InlineMedia:
    """Per-app, item-scoped grants. Only touched by the ASGI event loop."""

    def __init__(self):
        self.grants = {}

    def issue(self, key):
        # Video elements cannot set Authorization. Never put the desktop
        # RPC bearer, a file path or a message identifier in their URLs.
        if len(self.grants) >= _MEDIA_CONCURRENCY:
            self.grants.pop(next(iter(self.grants)))
        ticket = secrets.token_urlsafe(32)
        self.grants[ticket] = (key, time.monotonic() + _INLINE_MEDIA_IDLE)
        return "/media/inline/" + ticket

    def resolve(self, ticket, *, close):
        entry = self.grants.pop(ticket, None)
        now = time.monotonic()
        if entry is None or entry[1] <= now:
            return None
        key = entry[0]
        if not close:
            # Scrubbing sends multiple Range requests for the same item.
            self.grants[ticket] = (key, now + _INLINE_MEDIA_IDLE)
        return key


def _byte_interval(value, size):
    """Return inclusive bounds; reject malformed, unsatisfiable or multiple ranges."""
    match = _SINGLE_RANGE.fullmatch(value.strip()) if len(value) <= 128 else None
    if not match or not size:
        raise ValueError
    first, last = match.groups()
    if not first:
        if not last or int(last) == 0:
            raise ValueError
        return max(0, size - int(last)), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start > end:
        raise ValueError
    return start, end


def _open_media(api, key, config, *, complete=False):
    """Resolve a registered item (never a URL path); size and bytes use the same fd."""
    info = api.item_file_info(*key)
    if not info.get("exists"):
        raise FileNotFoundError
    if complete and (info.get("partial") or str(info["path"]).startswith(("\\\\", "//"))):
        raise FileNotFoundError
    path = pathlib.Path(info["path"])
    taskport.check_download_root(path)
    # Task records can outlive a change to TGDL_ALLOWED_ROOTS.
    if taskport.is_reparse_point(path):
        raise FileNotFoundError
    path = path.resolve(strict=True)
    roots = tuple(taskport.available_roots(config.allowed_roots))
    if not config.desktop_mode and not any(path.is_relative_to(root) for root in roots):
        raise FileNotFoundError
    # Reject special files without blocking on FIFO open. O_NOFOLLOW and the
    # descriptor identity check also reject an item swapped during resolution.
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise FileNotFoundError
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_BINARY", 0))
    with contextlib.ExitStack() as cleanup:
        file = cleanup.enter_context(os.fdopen(os.open(path, flags), "rb", buffering=0))
        meta = os.fstat(file.fileno())
        if not stat.S_ISREG(meta.st_mode) or not os.path.samestat(before, meta):
            raise FileNotFoundError
        if not config.desktop_mode and not any(
            path.resolve(strict=True).is_relative_to(root) for root in roots
        ):
            raise FileNotFoundError
        cleanup.pop_all()
        return file, meta, path.name


class _CopyResponse(StreamingResponse):
    """Hold the single copy slot until streaming ends, including disconnects."""
    def __init__(self, result, headers):
        self.result = result

        async def chunks():
            while data := await asyncio.to_thread(result.file.read, _MEDIA_CHUNK):
                yield data

        super().__init__(chunks(), media_type="video/mp4", headers={
            **headers, "Content-Length": str(result.size),
            "Content-Disposition": 'attachment; filename="video.2x.mp4"',
        })

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.result.close()


class _MediaFile(Response):
    """A single, backpressured descriptor; no new download and no NAS credentials."""
    def __init__(self, api, key, config, headers, slots):
        super().__init__()
        self.lookup = (api, key, config)
        self.ranges = headers.getlist("range")
        self.if_range = headers.get("if-range")
        self.slots = slots
        self.lock = threading.Lock()
        self.closed = False
        self.file = None

    def _claim(self):
        result = _open_media(*self.lookup)
        with self.lock:
            if not self.closed:
                self.file = result[0]
                return result
        result[0].close()  # Cancelled while the NAS was still opening the file.
        raise FileNotFoundError

    def _close(self):
        with self.lock:
            self.closed = True
            file, self.file = self.file, None
        if file is not None:
            file.close()

    async def __call__(self, scope, receive, send):
        async with self.slots:
            try:
                return await self._send_file(scope, receive, send)
            finally:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(self._close)

    async def _send_file(self, scope, receive, send):
        try:
            file, meta, name = await anyio.to_thread.run_sync(self._claim)
        except (OSError, ValueError, KeyError, OverflowError, RuntimeError):
            return await _json_error("文件不存在或不可读取", 404)(scope, receive, send)

        size = meta.st_size
        # Use Starlette's existing cache validators without reopening the
        # path, sending it to a proxy, or relying on an ASGI extension.
        validators = FileResponse(name, media_type=_guess_media_type(name),
                                  stat_result=meta).headers
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600",
                   "Last-Modified": validators["last-modified"], "ETag": validators["etag"]}
        status, start, end = 200, 0, size - 1
        if self.ranges and (not self.if_range or self.if_range in
                            (headers["Last-Modified"], headers["ETag"])):
            try:
                if len(self.ranges) != 1:
                    raise ValueError
                start, end = _byte_interval(self.ranges[0], size)
            except ValueError:
                denied = _json_error("Range 非法", 416)
                denied.headers["Content-Range"] = f"bytes */{size}"
                denied.headers["Accept-Ranges"] = "bytes"
                return await denied(scope, receive, send)
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        length = end - start + 1
        headers["Content-Length"] = str(length)

        async def chunks():
            if start:
                await anyio.to_thread.run_sync(file.seek, start)
            remaining = length
            while remaining:
                chunk = await anyio.to_thread.run_sync(file.read, min(remaining, _MEDIA_CHUNK))
                if not chunk:
                    raise OSError("media changed during transfer")
                remaining -= len(chunk)
                yield chunk

        await StreamingResponse(chunks(), status_code=status, media_type=_guess_media_type(name),
                                headers=headers)(scope, receive, send)


def _json_error(message, status_code, retry_after=0):
    headers = {"Cache-Control": "no-store"}
    if retry_after:
        headers["Retry-After"] = str(int(retry_after))
    return _JsonResponse(
        {"ok": False, "error": message},
        status_code=status_code,
        headers=headers,
    )


def _rpc_error_text(exc):
    """Known transport failures get the same user copy as the desktop UI."""
    try:
        info = core.describe_exception(exc, scope="rpc")
        if info["code"] in ("telegram_unstable", "network_stalled",
                            "network_timeout", "flood_wait"):
            return info["message"]
    except Exception:
        pass
    return f"{type(exc).__name__}: {exc}"


def _request_bearer(request):
    value = request.headers.get("authorization", "")
    prefix = "Bearer "
    if value.startswith(prefix):
        return value[len(prefix):]
    return ""


def _session_valid(request, auth):
    """Cookie-session check that binds remember tokens to the request UA.

    The cookie shape is unchanged; validation now also passes the
    request's User-Agent so ``AuthManager.session_valid`` can compare it
    against the UA fingerprint embedded in r2/r3 remember tokens (a stolen
    cookie replayed from another browser no longer authenticates).
    """
    return auth.session_valid(
        request.cookies.get(server_auth.COOKIE_NAME, ""),
        request.headers.get("user-agent", ""),
    )


def _is_rpc_authorized(request, config, token, auth):
    bearer = _request_bearer(request)
    if bearer and token and server_auth.tokens_equal(bearer, token):
        return True
    if auth is not None and _session_valid(request, auth):
        return server_auth.same_origin(request)
    if config.loopback and not config.desktop_mode:
        return True
    return False


def _smb_desktop_authorized(request, config, token):
    """Use the existing desktop bearer, without RPC's headless or cookie fallback."""
    if (
        not config.desktop_mode
        or not config.loopback
        or request.client is None
        or not is_loopback_host(request.client.host)
        or not is_loopback_host(request.url.hostname)
        or not server_auth.tokens_equal(_request_bearer(request), token)
    ):
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
    return origin.lower() == expected.lower() and server_auth.same_origin(request)


def _asset_authorized(request, config, token, auth):
    """Authorize a GET that a browser cannot attach headers to.

    ``<img src>`` and CSS ``background-image: url(...)`` never carry an
    Authorization header, and the desktop shell has no session cookie - its
    only credential is the per-process bearer token embedded in the page URL
    hash. Without the ``?t=`` fallback below, every wallpaper request from the
    packaged desktop build returned 401 and the daily theme silently rendered
    nothing.
    """
    if config.loopback and not config.desktop_mode:
        return True
    if auth is not None and _session_valid(request, auth):
        return True
    bearer = _request_bearer(request)
    if bearer and token and server_auth.tokens_equal(bearer, token):
        return True
    query_token = request.query_params.get("t", "")
    return bool(query_token and token
                and server_auth.tokens_equal(query_token, token))


def _set_session_cookie(response, auth, session_token, *, max_age=None,
                         secure=None):
    """Set the session cookie; ``max_age=None`` keeps the session TTL default.

    ``secure=None`` keeps the pre-T61-followup behaviour (the manager
    default, i.e. TGDL_COOKIE_SECURE). Remote call sites pass
    ``config.cookie_secure or request_is_https(...)`` so an HTTPS
    reverse proxy behind a trusted address can also mark the cookie
    Secure without the explicit override.
    """
    response.set_cookie(
        value=session_token,
        **auth.cookie_kwargs(max_age=max_age, secure=secure),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _dsm_frame_origin(request):
    """Only DSM on the exact service hostname and default desktop port."""
    endpoint = request.scope.get("server")
    if not endpoint:
        return None
    host = request.headers.get("host", "")
    if request.scope.get("scheme") == "https":
        # The package TLS portal preserves Host. Only a loopback proxy
        # supplies the HTTPS scheme, never a direct remote client.
        name, _, port = host.partition(":")
        if (endpoint[0] == "127.0.0.1" and port == str(endpoint[1] + 1)
                and re.fullmatch(r"[a-z0-9-]+(?:[.][a-z0-9-]+)*", name)):
            return f"https://{name}:5001"
        return None
    return _lan_desktop_origin(request, 5000)


def _fnos_frame_origin(request):
    return _lan_desktop_origin(request, 5666)


def _lan_desktop_origin(request, port):
    """Allow only the local desktop on the same private IPv4 address."""
    from ipaddress import IPv4Address

    endpoint = request.scope.get("server")
    if not endpoint or request.scope.get("scheme") != "http":
        return None
    try:
        address = IPv4Address(endpoint[0])
    except ValueError:
        return None
    # Never derive trusted origins from forwarded headers or arbitrary Host values.
    if request.headers.get("host") != f"{address}:{endpoint[1]}":
        return None
    if not (address.packed[0] == 10 or address.packed[:2] == bytes((192, 168))
            or (address.packed[0] == 172 and 16 <= address.packed[1] <= 31)):
        return None
    return f"http://{address}:{port}"


def create_app(config, *, engine, api, token="", auth=None,
               smb_registry: SmbDestinationRegistry | None = None,
               smb_connector: SmbConnector | None = None,
               preview_thumbnail_provider=None, fnos_desktop=False, dsm_desktop=False):
    """Build the ASGI app without taking ownership of the process lifecycle."""
    config = config.normalized()
    core.configure_data_dir(config.data_dir)
    api.runtime_mode = "desktop" if config.desktop_mode else "headless"
    api.allowed_roots = tuple(config.allowed_roots)

    if os.environ.get("TG_T45_TEST_HOOK") == "1":
        effective_methods = RPC_METHODS | _T45_TEST_METHODS
    else:
        effective_methods = RPC_METHODS

    if config.desktop_mode and config.loopback:
        effective_methods = effective_methods | _DESKTOP_SMB_METHODS

    shared = {"hub": None}
    plane = ControlPlane(config.data_dir, schema_version=core.TASK_SCHEMA_VERSION)
    lanes = ExecutionLanes()

    def current_client():
        if (core.DATA_DIR != plane.root or getattr(api, "guest", False)
                or getattr(api, "_code_sent", False)
                or getattr(api, "_qr_pending_password", False)):
            return None
        return getattr(api, "client", None)

    preview_thumbnails = PreviewThumbnailService(provider=preview_thumbnail_provider)
    item_media = ItemMedia()
    preview_drafts = PreviewDraft(config.data_dir) if config.desktop_mode and config.loopback else None
    if preview_drafts is not None:
        api._preview_drafts = preview_drafts

    def _effective_cookie_secure(request):
        """TGDL_COOKIE_SECURE=1 OR a trusted proxy reporting an HTTPS hop."""
        return config.cookie_secure or server_auth.request_is_https(
            request, config.trust_proxy, config.trusted_proxies)

    @asynccontextmanager
    async def lifespan(app):
        hub = _EventHub(asyncio.get_running_loop())
        shared["hub"] = hub
        app.state.hub = hub
        api.push_event = hub.push
        service = None
        if callable(getattr(api, "resume_task", None)):
            service = ControlService(plane, current_client, api.resume_task,
                                     local_jobs=LocalJobs(api),
                                     checked_resume=getattr(api, "_resume_checked", None))
            core.control_observer = service
            service.start()
        try:
            yield
        finally:
            if service is not None:
                if core.control_observer is service:
                    core.control_observer = None
                await asyncio.to_thread(service.close)
            lanes.close()
            hub.close_all()
            api.push_event = None
            shared["hub"] = None
            app.state.hub = None

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    # One shared cap across RPC/auth JSON and image uploads. A request holds
    # one slot only while consuming its body, not while executing the handler.
    app.state.body_read_semaphore = asyncio.Semaphore(BODY_READ_CONCURRENCY)
    app.state.execution_lanes = lanes
    # Bound open files and simultaneous offloaded NAS calls per server worker.
    media_slots = asyncio.Semaphore(_MEDIA_CONCURRENCY)
    inline_media = _InlineMedia()

    def has_inline_player():
        return (config.desktop_mode and config.loopback and bool(token)
                and getattr(api, "inline_media", False) is True)

    web_dir = gui.resource_dir()
    asset_prefix = _web_asset_prefix(web_dir)
    encoded_asset_prefix = asset_prefix.encode("ascii")

    def web_document(request, name):
        path = pathlib.Path(web_dir, name)
        if not path.is_file():
            return Response(status_code=404, headers={"Cache-Control": "no-store"})
        body = _WEB_ASSET_ATTR.sub(
            lambda m: m[1] + request.scope.get("tvd_prefix", b"") + encoded_asset_prefix + b"/" + m[2],
            path.read_bytes(),
        )
        # A new loopback port starts with empty browser storage. Supply only
        # the selected built-in theme, before the document's first paint.
        if name == "index.html" and config.desktop_mode and config.loopback:
            prefs = getattr(api, "cfg", None)
            mode = prefs.get("appearance", "dark") if isinstance(prefs, dict) else None
            if mode in ("dark", "light", "liquid", "bing"):
                body = body.replace(b'data-start-appearance=""',
                                    b'data-start-appearance="' + mode.encode("ascii") + b'"', 1)
        return Response(body, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        ancestor = None
        if fnos_desktop and config.auth_required and not config.desktop_mode:
            ancestor = "'self'" if request.scope.get("tvd_prefix") else _fnos_frame_origin(request)
        elif dsm_desktop and config.auth_required and not config.desktop_mode:
            ancestor = "'self'" if request.scope.get("tvd_prefix") else _dsm_frame_origin(request)
        if not ancestor:
            response.headers.setdefault("X-Frame-Options", "DENY")
            ancestor = "'none'"
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            # The optional "daily wallpaper" theme fetches the Bing image list
            # from bing.biturl.top (it serves Access-Control-Allow-Origin: *)
            # and renders the photo from www.bing.com. Both are read-only,
            # image/JSON only, and the theme is opt-in.
            "default-src 'self'; "
            "img-src 'self' data: https://www.bing.com; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; "
            "connect-src 'self' ws: wss: https://bing.biturl.top; "
            "object-src 'none'; "
            f"base-uri 'none'; frame-ancestors {ancestor}",
        )
        if request.url.path.startswith(("/control/v1/", "/media/inline/")) or request.url.path in ("/rpc", "/auth/status", "/auth/setup",
                             "/auth/login", "/auth/logout", "/", "/setup", "/login",
                             "/storage/smb/destinations", "/storage/smb/probe") or request.url.path.startswith("/storage/smb/task-target/"):
            response.headers["Cache-Control"] = "no-store"
        # Legacy URLs remain readable by already-open pages and raw previews,
        # but must never be cached as though they referred to a fixed release.
        if (request.url.path.startswith(tuple("/" + d + "/" for d in _WEB_ASSET_DIRS))
                or request.url.path == "/favicon.svg"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def service_build_info():
        info = build_info()
        # Unstamped 3.2 source runs must be identifiable to paired clients.
        # Keep explicit versions and packaged stamps authoritative.
        if (info["version"] == "dev" and not os.environ.get("TGDL_VERSION", "").strip()
                and not getattr(sys, "frozen", False)):
            return {**info, "version": "v3.2.0-dev"}
        return info

    @app.get("/healthz")
    async def healthz():
        return _JsonResponse(
            {"ok": True, "service": "tg-video-downloader", **service_build_info()},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/auth/status")
    async def auth_status(request: Request):
        authenticated = False
        if auth is not None:
            authenticated = _session_valid(request, auth)
        elif config.loopback and not config.desktop_mode:
            authenticated = True
        bearer = _request_bearer(request)
        if bearer and token and server_auth.tokens_equal(bearer, token):
            authenticated = True
        return _JsonResponse(
            {
                "ok": True,
                "setup_required": bool(auth is not None and not auth.configured),
                "configured": bool(auth is None or auth.configured),
                "authenticated": authenticated,
                "auth_required": bool(config.auth_required),
                "desktop": bool(config.desktop_mode),
                **service_build_info(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/auth/setup")
    async def auth_setup(request: Request):
        if auth is None:
            return _json_error("当前运行模式不需要管理员密码", 409)
        if not server_auth.same_origin(request):
            return _json_error("请求来源无效", 403)
        body = await _read_json_object(request, app.state.body_read_semaphore)
        if isinstance(body, JSONResponse):
            return body
        result = await lanes.pools["cpu"].run(
            auth.setup,
            body.get("bootstrap_token", ""),
            body.get("password", ""),
            request.headers.get("user-agent", ""),
        )
        if not result.ok:
            return _json_error(result.error, 400, result.retry_after)
        return _set_session_cookie(
            _JsonResponse({"ok": True}), auth, result.session_token,
            secure=_effective_cookie_secure(request),
        )

    @app.post("/auth/login")
    async def auth_login(request: Request):
        if auth is None:
            return _json_error("当前运行模式不需要管理员密码", 409)
        if not server_auth.same_origin(request):
            return _json_error("请求来源无效", 403)
        body = await _read_json_object(request, app.state.body_read_semaphore)
        if isinstance(body, JSONResponse):
            return body
        # Only a JSON boolean ``true`` enables the 7-day remember cookie;
        # any other value keeps the regular session TTL.
        remember = body.get("remember") is True
        result = await lanes.pools["cpu"].run(
            auth.login,
            body.get("password", ""),
            server_auth.client_key(
                request, config.trust_proxy, config.trusted_proxies),
            remember=remember,
            user_agent=request.headers.get("user-agent", ""),
        )
        if not result.ok:
            status = 429 if result.retry_after else 401
            return _json_error(result.error, status, result.retry_after)
        return _set_session_cookie(
            _JsonResponse({"ok": True}), auth, result.session_token,
            max_age=auth.remember_seconds if remember else auth.session_seconds,
            secure=_effective_cookie_secure(request),
        )

    @app.post("/auth/logout")
    async def auth_logout(request: Request):
        if not server_auth.same_origin(request):
            return _json_error("请求来源无效", 403)
        if auth is not None:
            auth.logout(
                request.cookies.get(server_auth.COOKIE_NAME, ""),
                request.headers.get("user-agent", ""),
            )
        response = _JsonResponse({"ok": True})
        response.delete_cookie(server_auth.COOKIE_NAME, path="/")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    async def root(request: Request):
        if auth is not None:
            if not auth.configured:
                return RedirectResponse("/setup", status_code=303)
            if not _session_valid(request, auth):
                return RedirectResponse("/login", status_code=303)
        return web_document(request, "index.html")

    @app.get("/setup")
    async def setup_page(request: Request):
        if auth is None:
            return RedirectResponse("/", status_code=303)
        if auth.configured:
            return RedirectResponse("/login", status_code=303)
        return web_document(request, "setup.html")

    @app.get("/login")
    async def login_page(request: Request):
        if auth is None:
            return RedirectResponse("/", status_code=303)
        if not auth.configured:
            return RedirectResponse("/setup", status_code=303)
        if _session_valid(request, auth):
            return RedirectResponse("/", status_code=303)
        return web_document(request, "setup.html")

    @app.api_route("/index.html", methods=["GET", "HEAD"])
    @app.api_route("/setup.html", methods=["GET", "HEAD"])
    @app.api_route("/taskedit.html", methods=["GET", "HEAD"])
    async def direct_web_document(request: Request):
        return web_document(request, request.url.path.lstrip("/"))

    @app.get("/storage/smb/destinations")
    async def smb_destinations(request: Request):
        if not _smb_desktop_authorized(request, config, token):
            return _json_error("unauthorized_smb", 401)
        if smb_registry is None:
            return _json_error("smb_not_configured", 404)
        return _JsonResponse({
            "ok": True,
            "can_probe": smb_connector is not None,
            "destinations": [
                {"id": option.id, "label": option.label}
                for option in smb_registry.options()
            ],
        })

    @app.post("/storage/smb/probe")
    async def smb_probe(request: Request):
        if not _smb_desktop_authorized(request, config, token):
            return _json_error("unauthorized_smb", 401)
        if smb_registry is None or smb_connector is None:
            return _json_error("smb_not_configured", 404)
        raw = await _read_limited_body(
            request, 512, app.state.body_read_semaphore,
            too_large_message="invalid_smb_request",
        )
        if isinstance(raw, JSONResponse):
            return raw
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return _json_error("invalid_smb_request", 400)
        if (
            not isinstance(body, dict)
            or body.keys() != {"id"}
            or not isinstance(body["id"], str)
        ):
            return _json_error("invalid_smb_request", 400)
        try:
            status = await lanes.pools["external"].run(smb_registry.probe, body["id"], smb_connector)
        except Busy:
            return _json_error("service_busy", 503, 1)
        except ValueError:
            return _json_error("unknown_smb_destination", 400)
        except Exception:
            # A connector exception may contain an endpoint or credential.
            return _json_error("smb_probe_failed", 500)
        return _JsonResponse({"ok": status is SmbProbeStatus.WRITABLE, "status": status.value})

    @app.api_route("/storage/smb/task-target/{task_id}", methods=["GET","POST"])
    async def smb_task_target(request: Request, task_id: str):
        if not _smb_desktop_authorized(request, config, token):
            return _json_error("unauthorized_smb",401)
        choices = getattr(api, "_smb_selections", None)
        if not isinstance(choices, SmbTaskSelections):
            return _json_error("smb_not_configured",404)
        try:
            if request.method == "GET":
                return _JsonResponse(await lanes.pools["io"].run(choices.describe, task_id))
            if request.headers.get("origin") is None or not server_auth.same_origin(request):
                return _json_error("unauthorized_smb",401)
            raw = await _read_limited_body(request, 512, app.state.body_read_semaphore,
                                           too_large_message="invalid_smb_request")
            if isinstance(raw, JSONResponse):
                return raw
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body,dict) or body.keys() != {"id"}:
                return _json_error("invalid_smb_request",400)
            return _JsonResponse(await lanes.pools["io"].run(choices.assign, task_id, body["id"]))
        except SelectionConflict:
            return _json_error("smb_task_not_assignable",409)
        except LookupError:
            return _json_error("task_not_found",404)
        except (ValueError, RecursionError):
            return _json_error("invalid_smb_request",400)
        except (OSError,sqlite3.Error):
            return _json_error("smb_settings_unavailable",503)

    @app.exception_handler(Busy)
    async def busy(request: Request, error: Busy):
        return _json_error("service_busy", 503, 1)

    # A manual check is informational only. Installation stays outside HTTP.
    update_lock = asyncio.Lock()
    update_cache = {}

    @app.post("/updates/check")
    async def check_update(request: Request):
        import http.client
        import tvd_update

        if not _is_rpc_authorized(request, config, token, auth):
            return _json_error("unauthorized", 401)
        if request.headers.get("content-type") != "application/json":
            return _json_error("invalid_argument", 400)
        raw = await _read_limited_body(request, 16, app.state.body_read_semaphore,
                                       too_large_message="invalid_argument")
        if isinstance(raw, JSONResponse):
            return raw
        if raw.strip() != b"{}":
            return _json_error("invalid_argument", 400)
        clock = asyncio.get_running_loop().time
        async with update_lock:
            if clock() >= update_cache.get("until", 0):
                try:
                    tag = await asyncio.wait_for(asyncio.to_thread(tvd_update.latest_stable), 10)
                except (OSError, http.client.HTTPException, ValueError, RecursionError,
                        tvd_update.UpdateError):
                    tag = None
                update_cache.update(tag=tag, until=clock() + (300 if tag else 15))
        if not update_cache["tag"]:
            return _json_error("release_unavailable", 503, 15)
        try:
            result = tvd_update.compare_stable(service_build_info()["version"], update_cache["tag"])
        except tvd_update.UpdateError:
            return _json_error("unknown_version", 409)
        return _JsonResponse({"ok": True, **result}, headers={"Cache-Control": "no-store"})

    @app.post("/control/v1/{operation}")
    async def control_read(request: Request, operation: str):
        # Only local CLI calls can enqueue or mutate a policy. Web clients
        # share RPC authentication and can consume a bounded read model.
        if not _is_rpc_authorized(request, config, token, auth):
            return _json_error("unauthorized", 401)
        if getattr(api, "guest", False):
            return _json_error("guest", 403)
        commands = {
            "capabilities": (plane.capabilities, set(), set()),
            "policy": (plane.policy, set(), set()),
            "snapshot": (plane.snapshot, set(), {"limit", "after", "cursor"}),
            "show": (plane.show, {"task_id"}, set()),
            "changes": (plane.changes, {"cursor"}, {"limit"}),
            "request": (plane.request, {"request_id"}, set()),
            "pending": (plane.pending, set(), {"task_id", "limit"}),
        }
        if operation not in commands:
            return _json_error("unknown_operation", 404)
        raw = await _read_limited_body(request, 4096, app.state.body_read_semaphore,
                                       too_large_message="invalid_argument")
        if isinstance(raw, JSONResponse):
            return raw
        command, required, optional = commands[operation]
        try:
            params = json.loads(raw.decode("utf-8"))
            if not isinstance(params, dict) or not required <= params.keys() <= required | optional:
                return _json_error("invalid_argument", 400)
            result = await lanes.pools["control"].run(command, **params)
            if not _is_rpc_authorized(request, config, token, auth) or getattr(api, "guest", False):
                return _json_error("unauthorized", 401)
            return _JsonResponse(result)
        except ControlError as error:
            code = str(error)
            status = {"task_not_found": 404, "request_not_found": 404,
                      "snapshot_changed": 409, "snapshot_required": 409,
                      "unsafe_path": 503, "unsupported_index": 503}.get(code, 400)
            return _json_error(code, status)
        except (ValueError, RecursionError):
            return _json_error("invalid_argument", 400)
        except (sqlite3.Error, OSError):
            return _json_error("control_unavailable", 503)

    @app.post("/rpc")
    async def rpc(request: Request):
        if not _is_rpc_authorized(request, config, token, auth):
            return _json_error("未授权或会话已过期", 401)
        body = await _read_json_object(request, app.state.body_read_semaphore)
        if isinstance(body, JSONResponse):
            return body

        method = body.get("method")
        params = body.get("params", [])
        if not isinstance(method, str) or not method:
            return _json_error("method 缺失或不是字符串", 400)
        if not isinstance(params, list):
            return _json_error("params 必须是数组", 400)
        if method.startswith("_") or method not in effective_methods:
            return _json_error(f"未知方法：{method}", 400)

        if method in _DESKTOP_SMB_METHODS:
            if not _smb_desktop_authorized(request, config, token):
                return _json_error("SMB directory browser unavailable", 401)
            if len(params) != 2 or any(type(value) is not str for value in params):
                return _json_error("Invalid SMB directory request", 400)
        handler = getattr(api, method)
        try:
            owner = (thumbnail_principal(request, config, token, auth, preview_thumbnails.key)
                     if method in ("preview", "start_download") else None)
            result = await lanes.rpc(method, handler, params)
            if has_inline_player() and isinstance(result, dict):
                if method == "get_settings":
                    result = {**result, "inline_media": True}
                elif (method == "open_item_file" and len(params) == 3
                      and result.get("headless") and result.get("url")):
                    # Issue only after the authenticated item resolver found
                    # the file. The stream resolves the same registered key.
                    key = tuple(str(value) for value in params)
                    result = {"ok": True, "inline_media": True,
                              "url": inline_media.issue(key)}
            if owner is not None and type(result) is dict and result.get("ok") is True and (
                thumbnail_principal(request,config,token,auth,preview_thumbnails.key)==owner
            ):
                if method == "preview":
                    preview_thumbnails.bind(result.get("job_id"), owner)
                elif len(params) > 5:
                    item_media.bind(owner, result.get("task_id"), params[5])
            return _JsonResponse(result)
        except Busy:
            return _json_error("service_busy", 503, 1)
        except OSError as exc:
            # N-01：目录不可写/不存在等属于可预期的环境问题，按既有
            # “业务错误”语义返回 HTTP 200 + ok:false，不再统一变 500。
            log.warning("RPC environment error: %s (%s)", method,
                        type(exc).__name__)
            return _json_error(_rpc_error_text(exc), 200)
        except Exception as exc:
            # Do not log exception text: Telegram/config exceptions can contain
            # user-entered identifiers. The authenticated caller still gets it.
            log.error("RPC failed: %s (%s)", method, type(exc).__name__)
            return _json_error(_rpc_error_text(exc), 500)

    @app.websocket("/events")
    async def events(ws: WebSocket):
        if not server_auth.websocket_same_origin(ws):
            await ws.close(code=1008)
            return
        await ws.accept()

        # Preserve the trusted loopback and desktop bearer modes. Only a
        # cookie-authenticated connection is tied to a revocable web session.
        cookie_token = ws.cookies.get(server_auth.COOKIE_NAME, "")
        user_agent = ws.headers.get("user-agent", "")
        cookie_authenticated = (
            auth is not None and auth.session_valid(cookie_token, user_agent)
        )
        authenticated = (
            (config.loopback and not config.desktop_mode)
            or cookie_authenticated
        )
        if not authenticated:
            try:
                first = await asyncio.wait_for(
                    ws.receive_json(), timeout=AUTH_TIMEOUT_SECS
                )
            except Exception:
                with contextlib.suppress(Exception):
                    await ws.close(code=4401)
                return
            supplied = str(first.get("token", "")) if isinstance(first, dict) else ""
            authenticated = bool(
                token and supplied and server_auth.tokens_equal(supplied, token)
            )
        if not authenticated:
            with contextlib.suppress(Exception):
                await ws.close(code=4401)
            return

        queue = asyncio.Queue(maxsize=EVENT_QUEUE_SIZE)
        hub = shared["hub"]
        if hub is None:
            await ws.close(code=1011)
            return
        baseline = hub.bind(queue)
        try:
            # Bind first; auth_ok establishes the sequence baseline. The
            # browser immediately requests a snapshot after this handshake.
            await ws.send_json({"type": "auth_ok", "seq": baseline})
        except BaseException:
            hub.unbind(queue)
            raise

        active_watch = asyncio.Event()
        watch_key = None
        sending = asyncio.Lock()

        async def read_loop():
            nonlocal watch_key
            while True:
                message = await ws.receive()
                if message.get("type") == "websocket.disconnect":
                    raise _ClientGone
                raw = message.get("text")
                if not raw:
                    continue
                try:
                    control = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(control, dict):
                    continue
                if control.get("type") == "active_watch":
                    check_session()
                    if control.get("enabled") is True and callable(getattr(api, "active_states", None)):
                        watch_key = object()
                        active_watch.set()
                    else:
                        watch_key = None
                        active_watch.clear()
                    continue
                if control.get("type") != "resync":
                    continue
                if active_watch.is_set():
                    watch_key = object()
                # Capture the high-water mark before reading state. Mutations
                # after this point carry larger seq values and are retained
                # behind the snapshot marker (or cause a second resync).
                snapshot_seq = hub.current_sequence()
                snapshot_fn = getattr(api, "events_snapshot", None)
                try:
                    # Search snapshots can contain many accumulated results.
                    # Keep serialization/copy work off the event loop so one
                    # resync cannot stall every connected WebSocket client.
                    snapshot = (
                        await asyncio.to_thread(snapshot_fn)
                        if callable(snapshot_fn) else {}
                    )
                except Exception as exc:
                    log.warning(
                        "WebSocket state snapshot failed: %s",
                        type(exc).__name__,
                    )
                    snapshot = {}
                hub.enqueue_snapshot(queue, snapshot_seq, snapshot)

        def check_session():
            # Check the exact session that authenticated this socket, not
            # another user's session or the browser's current cookie.
            if (cookie_authenticated
                    and not auth.session_valid(cookie_token, user_agent)):
                raise _SessionExpired

        async def write_loop():
            while True:
                payload = await queue.get()
                if payload is None:
                    raise _ClientGone
                # Never deliver a queued event after a known revocation,
                # even if the periodic idle-session check has not run.
                async with sending:
                    check_session()
                    await ws.send_json(payload)

        async def active_loop():
            # This optional stream exists only while the active view is visible.
            # WebSocket ordering provides continuity. Reconnect/resync resets it.
            previous = None
            key = None
            heartbeat = 0.0
            while True:
                if not active_watch.is_set():
                    previous = None
                    await active_watch.wait()
                check_session()
                if key is not watch_key:
                    key, previous = watch_key, None
                try:
                    states = await asyncio.to_thread(api.active_states)
                    delta = _active_delta(previous, states)
                except Exception:
                    previous = None
                    await asyncio.sleep(2)
                    continue
                now = asyncio.get_running_loop().time()
                if (previous is None or previous != states or now >= heartbeat):
                    async with sending:
                        if key is watch_key:
                            check_session()
                            await ws.send_json(delta)
                            heartbeat = now + (2 if states else 8)
                            previous = states
                await asyncio.sleep(1)

        async def session_loop():
            while True:
                check_session()
                await asyncio.sleep(WS_SESSION_CHECK_SECS)

        tasks = [asyncio.create_task(read_loop()),
                 asyncio.create_task(write_loop()), asyncio.create_task(active_loop())]
        if cookie_authenticated:
            tasks.append(asyncio.create_task(session_loop()))
        close_code = 1000
        cancelled = False
        try:
            done, _ = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED)
            # Prioritize unauthorized closure if a revocation and a
            # disconnect/sentinel were observed in the same iteration.
            for finished in done:
                if (not finished.cancelled()
                        and isinstance(finished.exception(), _SessionExpired)):
                    close_code = 4401
        except asyncio.CancelledError:
            # ASGI servers and Starlette's test client may cancel the endpoint
            # as the peer disconnects. Consume that cancellation only after
            # the child tasks have been drained below.
            cancelled = True
        finally:
            hub.unbind(queue)
            for child in tasks:
                child.cancel()
            # A second cancellation can arrive while draining children. Do not
            # let it skip cleanup or turn a normal peer close into a test error.
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            except asyncio.CancelledError:
                cancelled = True
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.gather(*tasks, return_exceptions=True)
            if not cancelled:
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await ws.close(code=close_code)

    @app.api_route("/media/inline/{ticket}", methods=["GET", "DELETE"])
    async def inline_file(request: Request, ticket: str):
        # A scoped grant can only read or retire its own item. It is never
        # an RPC credential. Browser and Windows paths use their existing auth.
        if (not has_inline_player() or not is_loopback_host(request.url.hostname)
                or not server_auth.same_origin(request)
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            return Response(status_code=404)
        close = request.method == "DELETE"
        key = inline_media.resolve(ticket, close=close)
        if key is None:
            return Response(status_code=404)
        if close:
            return Response(status_code=204)
        return _MediaFile(api, key, config, request.headers, media_slots)

    @app.post("/preview/choices")
    async def preview_choices(request: Request):
        """Desktop only, opt-in, view state only. Restoring requires a fresh search."""
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                   "Cross-Origin-Resource-Policy": "same-origin"}

        def reply(status=200, **fields):
            return _JsonResponse({"ok": status == 200, **fields}, status_code=status, headers=headers)

        def principal():
            return thumbnail_principal(request, config, token, auth, preview_thumbnails.key)

        owner = principal()
        if preview_drafts is None or not owner or not _smb_desktop_authorized(request, config, token):
            return reply(401)
        if request.headers.getlist("content-type") != ["application/json"]:
            return reply(400)
        raw = await _read_limited_body(request, DRAFT_LIMIT, app.state.body_read_semaphore,
                                       too_large_message="draft_too_large", total_timeout=5)
        if isinstance(raw, JSONResponse):
            return reply(raw.status_code)
        try:
            body = json.loads(raw.decode("utf-8"))
            if type(body) is not dict:
                return reply(400)
            if body == {"action": "read"}:
                draft = await asyncio.to_thread(preview_drafts.read, api)
                if principal() != owner:
                    return reply(401)
                return reply(draft=draft)
            if body == {"action": "forget"}:
                await asyncio.to_thread(preview_drafts.clear)
                return reply()
            if set(body) == {"action", "revision"} and body["action"] == "forget":
                removed = await asyncio.to_thread(preview_drafts.discard, api, body["revision"])
                return reply(removed=removed)
            if (set(body) != {"action", "job_id", "choices"} or body["action"] != "save"
                    or type(body["job_id"]) is not str
                    or not preview_thumbnails.owns(body["job_id"], owner)):
                return reply(400)
            revision = await asyncio.to_thread(preview_drafts.save, api, body["job_id"], body["choices"])
            return reply(revision=revision)
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
            return reply(409)
        except OSError:
            return reply(503)

    @app.post("/preview/thumbnail")
    async def preview_thumbnail(request: Request):
        # Distinct secure fetch (no asset query token/anonymous loopback or
        # user URL/path/file id). Only an exact bound preview owner may ask.
        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
                 "Referrer-Policy":"no-referrer","Cross-Origin-Resource-Policy":"same-origin"}
        def error(code,status):
            return _JsonResponse({"ok":False,"error":code},status_code=status,headers=headers)
        owner=thumbnail_principal(request,config,token,auth,preview_thumbnails.key)
        if owner is None:
            return error("thumbnail_unauthorized",401)
        content_type=request.headers.getlist("content-type")
        if len(content_type)!=1 or content_type[0].split(";",1)[0].strip().lower()!="application/json":
            return error("thumbnail_invalid",400)
        raw=await _read_limited_body(request,512,app.state.body_read_semaphore,
                                     too_large_message="thumbnail_invalid",total_timeout=3)
        if isinstance(raw,JSONResponse):
            return error("thumbnail_invalid",raw.status_code)
        def unique(pairs):
            result={}
            for k,v in pairs:
                if k in result: raise ValueError("duplicate_key")
                result[k]=v
            return result
        try:
            req=ThumbnailRequest.parse(json.loads(raw.decode("utf-8"),object_pairs_hook=unique))
        except (ValueError,TypeError,UnicodeError,ThumbnailError,RecursionError):
            return error("thumbnail_invalid",400)
        try:
            data=await asyncio.to_thread(preview_thumbnails.get,api,req,owner)
        except ThumbnailError as exc:
            code=str(exc)
            statuses={"thumbnail_unavailable":404,"thumbnail_busy":429,
                      "thumbnail_timeout":503,"thumbnail_invalid_image":422,
                      "thumbnail_too_large":422}
            return error(code if code in statuses else "thumbnail_unavailable",statuses.get(code,404))
        # Session may be revoked while the bounded provider was pending.
        if thumbnail_principal(request,config,token,auth,preview_thumbnails.key)!=owner:
            return error("thumbnail_unauthorized",401)
        return Response(data,media_type="image/jpeg",headers=headers)

    @app.post("/media/item")
    async def process_item(request: Request):
        return await item_operation(request, finish=False)

    @app.post("/media/item/copy")
    async def finish_copy(request: Request):
        return await item_operation(request, finish=True)

    async def item_operation(request, *, finish):
        copies = getattr(api, "_native_media_copies", None) if has_inline_player() else None
        if finish and copies is None:
            return _json_error("media_missing", 404)

        def principal():
            return thumbnail_principal(request, config, token, auth, preview_thumbnails.key)

        owner = principal()
        if owner is None:
            return _json_error("media_unauthorized", 401)
        types = request.headers.getlist("content-type")
        if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
            return _json_error("media_invalid", 400)
        raw = await _read_limited_body(
            request, 512, app.state.body_read_semaphore,
            too_large_message="media_invalid", total_timeout=3)
        if isinstance(raw, JSONResponse):
            return raw
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                   "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin"}
        if finish:
            if principal() != owner:
                return _json_error("media_unauthorized", 401)
            try:
                result = await asyncio.to_thread(copies.finish, owner, raw)
            except (ValueError, TypeError, RecursionError):
                return _json_error("media_invalid", 400)
            except KeyError:
                return _json_error("media_copy_expired", 410)
            except BlockingIOError:
                return _json_error("media_busy", 429)
            except OSError:
                return _json_error("media_save_failed", 507)
            return _JsonResponse(result, headers=headers)
        try:
            req = ItemRequest.parse(raw)
        except (ValueError, TypeError, RecursionError):
            return _json_error("media_invalid", 400)

        def open_item(key):
            return _open_media(api, key, config, complete=True)

        def preview_image(job, src, mid):
            try:
                return preview_thumbnails.get(api, ThumbnailRequest(job, src, mid), owner)
            except ThumbnailError as exc:
                code = "media_busy" if str(exc) == "thumbnail_busy" else "media_missing"
                raise MediaError(code) from None

        def discard(task):
            if not task.cancelled() and task.exception() is None:
                unused = task.result()
                if isinstance(unused, CopyFile):
                    unused.close()

        cancel = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(
            item_media.process, req, owner, api, open_item, preview_image, cancel))
        # The full request body has already been consumed. Keep a pending
        # receive: is_disconnected() can miss events behind HTTP middleware.
        async def wait_disconnect():
            while (await request.receive())["type"] != "http.disconnect":
                await asyncio.sleep(0)

        disconnect = asyncio.create_task(wait_disconnect())
        try:
            while not worker.done():
                done, _ = await asyncio.wait(
                    {worker, disconnect}, timeout=0.3, return_when=asyncio.FIRST_COMPLETED)
                if disconnect in done or (not done and principal() != owner):
                    return _json_error("media_unauthorized", 401)
            result = worker.result()
            if principal() != owner:
                return _json_error("media_unauthorized", 401)
            if isinstance(result, CopyFile):
                if copies is not None:
                    # The desktop retains a private descriptor. The usual
                    # cleanup below releases the original and encoder slot.
                    try:
                        return _JsonResponse(copies.stage(owner, result), headers=headers)
                    except OSError:
                        return _json_error("media_save_failed", 507)
                response = _CopyResponse(result, headers)
                worker = None  # Response owns the temporary file.
                return response
            if isinstance(result, bytes):
                return Response(result, media_type="image/jpeg", headers=headers)
            return _JsonResponse(result, headers=headers)
        except MediaError as exc:
            code = str(exc)
            status = {"media_busy": 429, "media_timeout": 503, "media_missing": 404,
                      "media_changed": 409, "media_unavailable": 503}.get(code, 422)
            return _json_error(code, status)
        finally:
            cancel.set()
            disconnect.cancel()
            if worker is not None:
                worker.add_done_callback(discard)
            await asyncio.gather(disconnect, return_exceptions=True)

    @app.get("/media/file")
    async def media_file(request: Request, task: str = "", src: str = "",
                         mid: str = ""):
        """Stream a downloaded item to the browser (same-origin).

        Headless mode cannot open files on the server desktop, so the UI gets
        this URL instead and lets the browser play/save it. Range is honoured
        because video scrubbing needs it. Path resolution goes through the
        same helpers the rest of the API uses, so TGDL_ALLOWED_ROOTS still
        applies.
        """
        if not _asset_authorized(request, config, token, auth):
            return _json_error("未授权或会话已过期", 401)
        return _MediaFile(api, (task, src, mid), config, request.headers, media_slots)

    @app.post("/wallpaper/upload")
    async def wallpaper_upload(request: Request):
        """Accept a user background image (multipart or raw body).

        Kept out of /rpc on purpose: the 1 MiB RPC body cap is far below a
        photo. This endpoint has its own, larger limit.
        """
        if not _asset_authorized(request, config, token, auth):
            return _json_error("未授权或会话已过期", 401)
        # Raw body + ?name=... instead of multipart: python-multipart is not a
        # dependency of this image, and adding it just for one upload is not
        # worth the extra wheel. The browser sends the File via fetch(Blob).
        filename = str(request.query_params.get("name", "") or "")
        blob = await _read_limited_body(
            request,
            wallpaper.MAX_BYTES,
            app.state.body_read_semaphore,
            too_large_message="图片超过 8 MB",
            total_timeout=WALLPAPER_BODY_READ_TIMEOUT_SECS,
        )
        if isinstance(blob, JSONResponse):
            return blob
        if not blob:
            return _json_error("没有收到图片", 400)
        wp = getattr(api, "_wallpaper_cache", None)
        if wp is None:
            wp = wallpaper.WallpaperCache(config.data_dir)
            api._wallpaper_cache = wp
        result = wp.import_image(blob, filename=filename)
        return _JsonResponse(result, status_code=200 if result.get("ok") else 400)

    @app.get("/wallpaper/{name}")
    async def wallpaper_image(name: str, request: Request):
        """Serve a cached Bing image from the data dir (same-origin).

        Serving it ourselves means the page never has to reach www.bing.com,
        so the wallpaper still renders offline and needs no cross-origin
        image exception once the file is cached.
        """
        if not _asset_authorized(request, config, token, auth):
            return _json_error("未授权或会话已过期", 401)
        wp = getattr(api, "_wallpaper_cache", None)
        if wp is None:
            wp = wallpaper.WallpaperCache(config.data_dir)
            api._wallpaper_cache = wp
        path = wp.image_path(name)
        if path is None:
            return _json_error("壁纸不存在", 404)
        return FileResponse(
            path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    app.mount(asset_prefix, _VersionedWebAssets(directory=web_dir), name="versioned-web")
    app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    app.state.runtime_config = config
    app.state.auth = auth
    app.state.api = api
    app.state.engine = engine
    app.state.rpc_methods = effective_methods
    return app


async def _read_limited_body(
        request, max_bytes, semaphore=None, *,
        too_large_message="请求体过大",
        total_timeout=None):
    """Read an ASGI body incrementally with byte, time, and concurrency caps."""
    declared = request.headers.get("content-length")
    declared_len = None
    if declared is not None:
        declared = str(declared).strip()
        if not declared.isdecimal():
            return _json_error("Content-Length 非法", 400)
        declared_len = int(declared)
        if declared_len > max_bytes:
            return _json_error(too_large_message, 413)

    acquired = False
    try:
        if semaphore is not None:
            try:
                await asyncio.wait_for(
                    semaphore.acquire(), timeout=BODY_READ_SLOT_TIMEOUT_SECS)
            except asyncio.TimeoutError:
                return _json_error("请求繁忙，请稍后重试", 503)
            acquired = True

        loop = asyncio.get_running_loop()
        if total_timeout is None:
            total_timeout = BODY_READ_TOTAL_TIMEOUT_SECS
        deadline = loop.time() + total_timeout
        iterator = request.stream().__aiter__()
        body = bytearray()
        total = 0
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return _json_error("请求体读取超时", 408)
            try:
                chunk = await asyncio.wait_for(
                    iterator.__anext__(),
                    timeout=min(BODY_READ_IDLE_TIMEOUT_SECS, remaining),
                )
            except StopAsyncIteration:
                break
            except asyncio.TimeoutError:
                return _json_error("请求体读取超时", 408)
            except Exception:
                return _json_error("请求体读取失败", 400)

            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                return _json_error("请求体读取失败", 400)
            chunk_size = len(chunk)
            if total + chunk_size > max_bytes:
                return _json_error(too_large_message, 413)
            if chunk_size:
                body.extend(chunk)
                total += chunk_size

        if declared_len is not None and total != declared_len:
            return _json_error("Content-Length 与实际请求体不符", 400)
        return bytes(body)
    except Exception:
        return _json_error("请求体读取失败", 400)
    finally:
        if acquired:
            semaphore.release()


async def _read_json_object(request, semaphore=None):
    raw = await _read_limited_body(
        request, MAX_RPC_BODY_BYTES, semaphore,
        too_large_message="请求体过大",
    )
    if isinstance(raw, JSONResponse):
        return raw
    try:
        import json
        body = json.loads(raw.decode("utf-8"))
    except Exception:
        return _json_error("请求体不是合法 JSON", 400)
    if not isinstance(body, dict):
        return _json_error("请求体必须是 JSON 对象", 400)
    return body


def _prepare_runtime(config):
    config = config.normalized()
    core.configure_data_dir(config.data_dir)
    core.ensure_dirs_and_migrate()
    engine = gui.EngineLoop()
    engine.start()
    try:
        api = gui.Api(engine)
        api.data_dir = config.data_dir
        api.cfg = core.load_config()
        # Session restore must never sit on the window/server startup critical
        # path: Telethon can block for the full connect timeout when the
        # network is slow or a stale session is present. Desktop lets the
        # first login_state/connect RPC do the restore after the window is up;
        # headless starts one background restore so a container is immediately
        # reachable while Telegram reconnects.
        if not getattr(config, "desktop_mode", False):
            _start_background_restore(api)
        auth = None
        if config.auth_required:
            auth = server_auth.AuthManager(
                config.data_dir,
                session_hours=config.session_hours,
                cookie_secure=config.cookie_secure,
                bootstrap_token_file=config.bootstrap_token_file,
            )
        return config, engine, api, auth
    except Exception:
        _stop_engine_loop(engine)
        raise


def _start_background_restore(api):
    """Restore a saved Telegram session without blocking server startup."""

    def _run():
        try:
            restored = api.connect()
        except Exception as exc:  # noqa: BLE001 - boot thread must not crash
            log.warning("后台恢复 Telegram 会话失败：%s", exc)
            return
        stage = restored.get("stage") if isinstance(restored, dict) else None
        if stage == "ready":
            log.info("已从本地会话恢复 Telegram 登录")
        elif stage == "need_phone":
            log.info("本地会话未授权，等待浏览器完成登录")
        else:
            log.warning("后台恢复 Telegram 会话未就绪：%s", restored)

    thread = threading.Thread(target=_run, name="telegram-session-restore",
                              daemon=True)
    thread.start()
    return thread


def _make_listener(host, port):
    infos = socket.getaddrinfo(
        host, port, socket.AF_UNSPEC, socket.SOCK_STREAM,
        socket.IPPROTO_TCP, socket.AI_PASSIVE,
    )
    if not infos:
        raise OSError(f"无法解析监听地址：{host}")
    family, socktype, proto, _, sockaddr = infos[0]
    listener = socket.socket(family, socktype, proto)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(sockaddr)
    return listener


def start_in_thread(config, *, fnos_desktop=False, gateway=None, dsm_desktop=False):
    """Start the service in a background thread for the Windows shell."""
    config = config.normalized()
    token = secrets.token_urlsafe(24)
    config, engine, api, auth = _prepare_runtime(config)
    try:
        app = create_app(config, engine=engine, api=api, token=token, auth=auth,
                         fnos_desktop=fnos_desktop, dsm_desktop=dsm_desktop)
        if gateway is not None and not ((fnos_desktop or dsm_desktop) and config.auth_required and not config.desktop_mode):
            raise ValueError("The gateway requires an authenticated NAS service")
        listener = _make_listener(config.host, config.port)
    except Exception:
        _stop_engine_loop(engine)
        raise
    actual_port = listener.getsockname()[1]
    base_url = config.base_url.rsplit(":", 1)[0] + f":{actual_port}"
    # The desktop-compatible service is also used without a native window.
    # Bind navigation to the same local credential before any editor RPC runs.
    if config.desktop_mode:
        api.base_url = base_url
        api.token = token

    sockets = [listener]
    if gateway is not None:
        sockets.append(gateway.listener)
    uv_config = uvicorn.Config(
        gateway.wrap(app) if gateway is not None else app,
        forwarded_allow_ips=("127.0.0.1" if gateway is None else "") if dsm_desktop else None,
        host=config.host,
        port=actual_port,
        log_level="warning",
        access_log=False,
        # On Windows a WebView reset can interrupt Proactor socket cleanup
        # before Server.wait_closed sees the detach. Scope the selector to
        # the desktop HTTP thread, leaving the download engine untouched.
        loop=("asyncio:SelectorEventLoop"
              if sys.platform == "win32" and config.desktop_mode and config.loopback
              else "auto"),
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(uv_config)
    server.install_signal_handlers = lambda: None

    def _serve():
        try:
            server.run(sockets=sockets)
        except Exception:
            log.exception("server thread failed")

    thread = threading.Thread(target=_serve, name="server_app-uvicorn")
    thread.start()
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECS
    while not server.started:
        if not thread.is_alive():
            with contextlib.suppress(Exception):
                listener.close()
            _stop_engine_loop(engine)
            raise RuntimeError("服务线程在启动完成前退出")
        if time.monotonic() > deadline:
            server.should_exit = True
            thread.join(5)
            with contextlib.suppress(Exception):
                listener.close()
            _stop_engine_loop(engine)
            raise RuntimeError("服务启动超时")
        time.sleep(0.02)

    print(f"[server_app] listening on {base_url} "
          f"(fastapi {fastapi.__version__}, uvicorn {uvicorn.__version__})")
    return ServerHandle(
        base_url, token, api, auth, config, server, thread, engine,
        getattr(app.state, "hub", None),
    )


def start(data_dir=None):
    """Compatibility entry used by the Windows desktop shell."""
    path = data_dir if data_dir is not None else core.APP_DIR / core.DATA_DIR_NAME
    config = RuntimeConfig(
        data_dir=path,
        host="127.0.0.1",
        port=0,
        desktop_mode=True,
    ).normalized()
    return start_in_thread(config)


def run_blocking(config):
    """Run the headless service in the main thread with normal signal handling."""
    config = config.normalized()
    if os.name != "nt":
        os.umask(0o077)
    config, engine, api, auth = _prepare_runtime(config)
    try:
        app = create_app(config, engine=engine, api=api, token="", auth=auth)
        print(
            f"[server_app] data={config.data_dir} "
            f"listen={config.host}:{config.port} "
            f"auth={'required' if config.auth_required else 'loopback'}"
        )
        if auth is not None and not auth.configured:
            print(
                "[server_app] 首次启动：请从 "
                f"{config.bootstrap_token_file} 读取一次性初始化令牌"
            )
        if config.auth_required and not config.cookie_secure:
            print(
                "[server_app] 警告：远程访问当前使用 HTTP。跨不可信网络访问时"
                "请置于 HTTPS 反向代理之后并设置 TGDL_COOKIE_SECURE=1；"
                "若由反代提供 HTTPS，也可设置 TGDL_TRUST_PROXY=1 与"
                " TGDL_TRUSTED_PROXIES=<反代地址>，由服务按 X-Forwarded-Proto "
                "自动加 Secure"
            )

        uv_config = uvicorn.Config(
            app,
            host=config.host,
            port=config.port,
            log_level="info",
            access_log=True,
            timeout_graceful_shutdown=10,
        )
        server = uvicorn.Server(uv_config)
        server.run()
    finally:
        _disconnect_clients(api, engine)
        _stop_engine_loop(engine)


def _configure_logging():
    """Route warnings/errors to stdout so container logs show them.

    Without this, log.warning() calls in gui.jobs and server_app are dropped
    by the root handler-less logger, which hid a boot-time connect failure
    behind an apparently silent service.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="[%(name)s] %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    for name in ("server_app", "gui.jobs"):
        logging.getLogger(name).setLevel(logging.INFO)


def main(argv=None):
    from server_config import load_runtime_config
    _configure_logging()
    try:
        config = load_runtime_config(argv)
        run_blocking(config)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"[server_app] 启动失败：{exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
