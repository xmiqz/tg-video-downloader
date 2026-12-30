"""Private, bounded thumbnails for an authenticated, already-authorized preview.

No arbitrary URLs, paths, file IDs, credentials or full-document fallback.
Production provider calls the public Telethon thumbnail API with a selected
static thumb object and a bounded memory stream; tests use synthetic media.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from hmac import new as hmac_new
import io
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from PIL import Image
from telethon.tl import types
import server_auth
from server_config import is_loopback_host

MAX_BYTES = 128 * 1024
MAX_SIDE = 512
MAX_OUTPUT_SIDE = 320
CACHE_TTL = 120.0
BIND_TTL = 1800.0
MAX_CACHE = 16
MAX_JOBS = 64
_MAX_JOB = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_THUMB_TYPE = re.compile(r"[A-Za-z0-9]{1,8}\Z")
_SOURCE = ("频道", "评论")
_MAX_ID = 2**53-1


class ThumbnailError(Exception):
    """Only stable codes; never include raw endpoint, message or exception."""


def _fail(code="thumbnail_unavailable"):
    raise ThumbnailError(code)


def _one(request, name):
    values=request.headers.getlist(name)
    if len(values)>1:
        _fail("thumbnail_unauthorized")
    return values[0] if values else None


def _same_origin(request, config):
    if request.method!="POST" or request.url.query:
        return False
    origin,host=_one(request,"origin"),_one(request,"host")
    if not origin or not host or len(origin)>300 or len(host)>270:
        return False
    if any(ord(c)<33 or ord(c)==127 for c in origin+host) or any(c in host for c in "@/\\%?#"):
        return False
    if _one(request,"sec-fetch-site") not in (None,"same-origin"):
        return False
    p=urlsplit(origin)
    if (p.scheme not in ("http","https") or not p.netloc or p.username is not None
            or p.password is not None or p.path or p.query or p.fragment
            or "?" in origin or "#" in origin or p.netloc.lower()!=host.lower()):
        return False
    # Reject invalid/ambiguous authority syntax, and verify effective scheme
    # using the existing explicit trusted-proxy policy, never forwarded Host.
    hostname=p.hostname
    _=p.port
    if not hostname or host.endswith(":") or "\\" in origin or "%" in host:
        return False
    direct=str(getattr(request.url,"scheme","")).lower()=="https"
    https=server_auth.request_is_https(request,config.trust_proxy,config.trusted_proxies)
    if https and not direct and _one(request,"x-forwarded-proto").lower()!="https":
        return False
    return p.scheme==("https" if https else "http")


def principal(request,config,token,auth,key):
    """Opaque per-process HMAC of the exact current authorized session."""
    try:
        if not _same_origin(request,config):
            return None
        header=_one(request,"authorization")
        if header is not None:
            if (not config.desktop_mode or not config.loopback or request.client is None
                or not is_loopback_host(request.client.host)
                or not is_loopback_host(request.url.hostname)
                or not header.startswith("Bearer ") or
                not server_auth.tokens_equal(header[7:],token)):
                return None
            material="desktop\0"+header[7:]
        else:
            if auth is None:
                return None
            cookie=request.cookies.get(server_auth.COOKIE_NAME,"")
            ua=_one(request,"user-agent") or ""
            if not cookie or not auth.session_valid(cookie,ua):
                return None
            material="web\0"+cookie
        return hmac_new(key,material.encode("utf-8"),sha256).hexdigest()
    except (ThumbnailError,ValueError,TypeError,UnicodeError,AttributeError):
        return None


@dataclass(frozen=True)
class ThumbnailRequest:
    job_id:str
    src:str
    mid:int

    @classmethod
    def parse(cls, body):
        if (type(body) is not dict or set(body)!={"job_id","src","mid"}
            or type(body["job_id"]) is not str or not _MAX_JOB.fullmatch(body["job_id"])
            or type(body["src"]) is not str or body["src"] not in _SOURCE
            or type(body["mid"]) is not int or not 0<body["mid"]<=_MAX_ID):
            _fail("thumbnail_invalid")
        return cls(body["job_id"],body["src"],body["mid"])


def pick_static_thumb(document):
    """Only explicit static PhotoSize/CachedSize. No video, progressive,
    stripped, path(SVG), negative-index, largest-index, or None fallback."""
    if type(document) is not types.Document:
        _fail()
    thumbs=getattr(document,"thumbs",None)
    if type(thumbs) not in (list,tuple) or not 1<=len(thumbs)<=64:
        _fail()
    candidates=[]
    for thumb in thumbs:
        if type(thumb) is types.PhotoSize:
            size=thumb.size
        elif type(thumb) is types.PhotoCachedSize and type(thumb.bytes) is bytes:
            size=len(thumb.bytes)
        else:
            continue
        if (type(size) is not int or not 0<size<=MAX_BYTES or
            type(thumb.type) is not str or not _THUMB_TYPE.fullmatch(thumb.type) or
            type(thumb.w) is not int or type(thumb.h) is not int or
            not 0<thumb.w<=MAX_SIDE or not 0<thumb.h<=MAX_SIDE):
            continue
        candidates.append((thumb, size))
    if not candidates:
        _fail()
    return max(candidates,key=lambda pair:(pair[0].w*pair[0].h,-pair[1]))


@dataclass(frozen=True,repr=False)
class Source:
    request:ThumbnailRequest
    client:object
    document:object
    thumb:object
    expected:int

    def cache_key(self):
        # Internal only; no secret, access hash, file-reference bytes or URL.
        return (self.request,id(self.client),id(self.document),id(self.thumb),self.expected)


def lookup_source(api,req):
    """Only already emitted server-owned preview records from same client.
    No Telegram call, document lookup by raw ID, global preview fallback or path."""
    try:
        with api._preview_lock:
            client=api.client
            state=api._search_event_state.get(req.job_id)
            pool=api._search_previews.get(req.job_id)
            if (client is None or type(state) is not dict or type(pool) is not dict or
                state.get("thumbnail_initial_client") is not client or
                state.get("thumbnail_record_client") is not client):
                _fail()
            record=pool.get((req.src,req.mid))
            if type(record) is not dict or record.get("src")!=req.src:
                _fail()
            msg=record.get("msg")
            if type(getattr(msg,"id",None)) is not int or msg.id!=req.mid:
                _fail()
            # Ensure the identity was actually represented in this server
            # preview, not merely in an unmaterialized raw store.
            items=state.get("items")
            if type(items) is not list or len(items)>100_000:
                _fail()
            matches=sum(1 for item in items if type(item) is dict
                        and item.get("src")==req.src and type(item.get("mid")) is int and item["mid"]==req.mid)
            if matches!=1:
                _fail()
            document=getattr(msg,"document",None)
            if record.get("doc") is not document:
                _fail()
            thumb,expected=pick_static_thumb(document)
            return Source(req,client,document,thumb,expected)
    except ThumbnailError:
        raise
    except (AttributeError,KeyError,TypeError,ValueError):
        _fail()


def _current(api,source):
    try:
        current=lookup_source(api,source.request)
        return (current.client is source.client and current.document is source.document
                and current.thumb is source.thumb and current.expected==source.expected)
    except ThumbnailError:
        return False


class BoundedBuffer(io.BytesIO):
    def write(self,data):
        if self.tell()+len(data)>MAX_BYTES:
            _fail("thumbnail_too_large")
        return super().write(data)


class TelethonThumbnailProvider:
    """Explicit thumb-only public API. Socket/runtime behavior awaits live
    acceptance. Permit is owned by the actual Telegram loop coroutine until it
    exits; hung cancellation fails closed rather than admitting more work."""
    def __init__(self):
        self.slots=threading.BoundedSemaphore(2)

    def fetch(self,source,engine,still_current):
        # Validate again at the actual provider boundary, not merely on UI.
        thumb,expected=pick_static_thumb(source.document)
        if thumb is not source.thumb or expected!=source.expected:
            _fail()
        if not self.slots.acquire(blocking=False):
            _fail("thumbnail_busy")
        async def run():
            try:
                if not still_current():
                    _fail()
                with BoundedBuffer() as buffer:
                    # Never call download_media with thumb=None/index or
                    # file=bytes/path. Exact static object, bounded stream.
                    await asyncio.wait_for(source.client.download_media(source.document,file=buffer,thumb=source.thumb),timeout=5)
                    raw=buffer.getvalue()
                if len(raw)!=expected or not still_current():
                    _fail()
                return raw
            finally:
                self.slots.release()
        coro=run()
        try:
            future=asyncio.run_coroutine_threadsafe(coro,engine.loop)
        except Exception:
            coro.close();self.slots.release();_fail()
        try:
            return future.result(timeout=6)
        except concurrent.futures.TimeoutError:
            future.cancel();_fail("thumbnail_timeout")
        except ThumbnailError:
            raise
        except Exception:
            _fail()


def normalize_static(raw,expected):
    """Validate a real thumbnail image; strip metadata and render a bounded
    JPEG from it. No generated substitute and no other media formats."""
    if type(raw) is not bytes or len(raw)!=expected or not 0<len(raw)<=MAX_BYTES:
        _fail("thumbnail_invalid_image")
    try:
        with Image.open(io.BytesIO(raw),formats=("JPEG","PNG")) as im:
            if im.format not in ("JPEG","PNG") or getattr(im,"n_frames",1)!=1 or not (
                0<im.width<=MAX_SIDE and 0<im.height<=MAX_SIDE):
                _fail("thumbnail_invalid_image")
            im.verify()
        with Image.open(io.BytesIO(raw),formats=("JPEG","PNG")) as im:
            im.load()
            im=im.convert("RGB")
            im.thumbnail((MAX_OUTPUT_SIDE,MAX_OUTPUT_SIDE))
            with BoundedBuffer() as output:
                im.save(output,format="JPEG",quality=82,optimize=False)
                return output.getvalue()
    except ThumbnailError:
        raise
    except Exception:
        _fail("thumbnail_invalid_image")


class PreviewThumbnailService:
    """Memory-only owner/job binding, bounded cache and no queued requests.
    One request per session, two total. Provider slot additionally guards
    actual Telegram loop lifecycle across cancellation/HTTP disconnect.
    """
    def __init__(self,provider=None,clock=time.monotonic):
        self.provider=TelethonThumbnailProvider() if provider is None else provider
        self.key=secrets.token_bytes(32)
        self.clock=clock
        self.lock=threading.Lock()
        self.jobs=OrderedDict()
        self.cache=OrderedDict()
        self.active=set()

    def _prune(self):
        now=self.clock()
        for job,(owner,expires) in list(self.jobs.items()):
            if expires<=now:
                self.jobs.pop(job,None)
        for key,(data,expires) in list(self.cache.items()):
            if expires<=now or key[1][0].job_id not in self.jobs:
                self.cache.pop(key,None)

    def bind(self,job,owner):
        if type(job) is not str or not _MAX_JOB.fullmatch(job) or type(owner) is not str:
            return
        with self.lock:
            self._prune()
            previous=self.jobs.get(job)
            if previous is not None and previous[0]!=owner:
                return
            self.jobs[job]=(owner,self.clock()+BIND_TTL)
            self.jobs.move_to_end(job)
            while len(self.jobs)>MAX_JOBS:
                self.jobs.popitem(last=False)
            self._prune()

    def _owns(self,job,owner):
        entry=self.jobs.get(job)
        return entry is not None and entry[0]==owner and entry[1]>self.clock()

    def owns(self, job, owner):
        with self.lock:
            return self._owns(job, owner)

    def get(self,api,req,owner):
        with self.lock:
            self._prune()
            if not self._owns(req.job_id,owner):
                _fail()
        source=lookup_source(api,req)
        key=(owner,source.cache_key())
        with self.lock:
            self._prune()
            if not self._owns(req.job_id,owner):_fail()
            hit=self.cache.get(key)
            if hit is not None:self.cache.move_to_end(key)
            else:
                if owner in self.active or len(self.active)>=2:_fail("thumbnail_busy")
                self.active.add(owner)
        if hit is not None:
            if not _current(api,source):_fail()
            return hit[0]
        try:
            raw=self.provider.fetch(source,api.engine,lambda:_current(api,source))
            if not _current(api,source):_fail()
            data=normalize_static(raw,source.expected)
            if not _current(api,source):_fail()
            with self.lock:
                self._prune()
                if not self._owns(req.job_id,owner):_fail()
                self.cache[key]=(data,self.clock()+CACHE_TTL)
                while len(self.cache)>MAX_CACHE:self.cache.popitem(last=False)
            return data
        except ThumbnailError:
            raise
        except Exception:
            _fail()
        finally:
            with self.lock:self.active.discard(owner)
