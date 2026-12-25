"""TVD 3.0.2 browser file-click regression: temporary synthetic .bin files only."""
import asyncio
import concurrent.futures
import pathlib
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import gui
import server_app
from server_config import RuntimeConfig


AUTH = {"Authorization": "Bearer local-qa-token"}
SIZE = 256 * 1024 ** 2 + 7


def _fixture(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    blob = allowed / "qa.bin"
    with blob.open("wb") as f:
        f.write(b"0123456789")
        f.seek(SIZE - 3)
        f.write(b"END")
    outside = tmp_path / "other"
    outside.mkdir()
    (outside / "private.bin").write_bytes(b"outside scope")
    (allowed / "empty.bin").touch()
    (allowed / "tiny.bin").write_bytes(b"tiny")
    entries = {"ok": (allowed, "qa.bin"), "empty": (allowed, "empty.bin"),
               "small": (allowed, "tiny.bin"), "outside": (outside, "private.bin"),
               "missing": (allowed, "missing.bin"), "bad": (allowed, "../other/private.bin"),
               "link": (allowed, "link.bin")}
    # The only fake is the task index; the real GUI item resolver, headless
    # open-file RPC, authentication, middleware and media endpoint are used.
    api = gui.Api.__new__(gui.Api)
    api.cfg = {}
    def load(task):
        if task not in entries:
            return None
        folder, name = entries[task]
        return {"id": task, "folder": str(folder),
                "items": [{"msg": 1, "src": "qa", "name": name}]}
    api._load_one = load
    cfg = RuntimeConfig(data_dir=tmp_path / "state", host="0.0.0.0", allowed_roots=(allowed,))
    app = server_app.create_app(cfg, api=api, engine=object(), token="local-qa-token")
    return SimpleNamespace(app=app, api=api, allowed=allowed, outside=outside)


def _url(task="ok", mid="1"):
    return f"/media/file?task={task}&src=qa&mid={mid}"


@pytest.fixture
def fx(tmp_path):
    return _fixture(tmp_path)


def test_taskedit_rpc_opens_only_the_requested_bytes(fx, monkeypatch):
    with TestClient(fx.app) as client:
        assert client.get("/taskedit.html", headers=AUTH).status_code == 200
        r = client.post("/rpc", headers=AUTH,
                        json={"method": "open_item_file", "params": ["ok", "qa", "1"]})
        assert r.status_code == 200 and r.json()["headless"]
        assert r.json()["url"] == _url()
        def forbidden(*args):
            pytest.fail("no Path.read_bytes on media-delivery path")
        monkeypatch.setattr(pathlib.Path, "read_bytes", forbidden)
        r = client.get(r.json()["url"], headers={**AUTH, "Range": "bytes=2-5"})
        assert r.status_code == 206 and r.content == b"2345"
        assert r.headers["content-range"] == f"bytes 2-5/{SIZE}"
        assert r.headers["content-length"] == "4" and r.headers["accept-ranges"] == "bytes"
        assert r.headers["content-type"] == "application/octet-stream"


@pytest.mark.parametrize(("value", "content", "first"), [
    (f"bytes={SIZE-3}-", b"END", SIZE-3), ("bytes=-3", b"END", SIZE-3),
    (f"bytes={SIZE-1}-{SIZE+99}", b"D", SIZE-1), ("bytes=0-0", b"0", 0),
])
def test_valid_ranges(fx, value, content, first):
    with TestClient(fx.app) as client:
        r = client.get(_url(), headers={**AUTH, "Range": value})
    assert r.status_code == 206 and r.content == content
    assert r.headers["content-range"] == f"bytes {first}-{first+len(content)-1}/{SIZE}"


@pytest.mark.parametrize("value", [f"bytes={SIZE}-", "bytes=3-2", "bytes=-", "bytes=-0",
                                    "bytes=0-0,2-2", "bytes=1", "bytes=+1-9", "bits=0-1",
                                    "bytes=0-"+"9"*150])
def test_invalid_and_multiple_ranges(fx, value):
    with TestClient(fx.app) as client:
        r = client.get(_url(), headers={**AUTH, "Range": value})
    assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{SIZE}"
    assert str(fx.allowed) not in r.text


def test_duplicate_header_empty_and_full_and_if_range(fx):
    with TestClient(fx.app) as client:
        r = client.get(_url(), headers=list(AUTH.items()) + [("Range","bytes=0-0"),("Range","bytes=1-1")])
        assert r.status_code == 416
        r = client.get(_url("empty"), headers={**AUTH, "Range": "bytes=0-0"})
        assert r.status_code == 416 and r.headers["content-range"] == "bytes */0"
        for task, content in (("empty", b""), ("small", b"tiny")):
            r = client.get(_url(task), headers=AUTH)
            assert r.status_code == 200 and r.content == content
        r = client.get(_url("small"), headers={**AUTH, "Range":"bytes=-99"})
        assert r.status_code == 206 and r.content == b"tiny"
        r = client.get(_url("small"), headers={**AUTH, "Range":"bytes=1-1", "If-Range":r.headers["etag"]})
        assert r.status_code == 206 and r.content == b"i"
        r = client.get(_url("small"), headers={**AUTH, "Range":"bytes=1-1", "If-Range":'"old"'})
        assert r.status_code == 200 and r.content == b"tiny"


def test_auth_missing_path_and_active_allowed_roots(fx):
    with TestClient(fx.app) as client:
        assert client.get(_url()).status_code == 401
        for url in (_url("outside"), _url("bad"), _url("missing"), _url("unknown"), _url(mid="abc")):
            r = client.get(url, headers=AUTH)
            assert r.status_code == 404 and str(fx.allowed.parent) not in r.text


def test_symlink_not_served(fx):
    try:
        (fx.allowed / "link.bin").symlink_to(fx.outside / "private.bin")
    except OSError:
        pytest.skip("symlinks unavailable")
    with TestClient(fx.app) as client:
        assert client.get(_url("link"), headers=AUTH).status_code == 404


@pytest.mark.parametrize("stall", ["open", "read"])
def test_healthz_unblocked_during_slow_storage(fx, monkeypatch, stall):
    entered, release = threading.Event(), threading.Event()
    opened = server_app._open_media
    requests = []
    def pause():
        entered.set()
        assert release.wait(5), "storage worker blocked the health endpoint"
    def instrument(*args):
        if stall == "open":
            pause()
        f, meta, name = opened(*args)
        class Spy:
            seek = f.seek
            close = f.close
            def read(self, n):
                requests.append(n)
                if stall == "read" and len(requests) == 1:
                    pause()
                return f.read(n)
        return Spy(), meta, name
    monkeypatch.setattr(server_app, "_open_media", instrument)
    with TestClient(fx.app) as client, concurrent.futures.ThreadPoolExecutor(1) as pool:
        download = pool.submit(client.get, _url(), headers={**AUTH,"Range":"bytes=0-131074"})
        try:
            assert entered.wait(5)
            assert client.get("/healthz").json()["ok"] is True
            assert not download.done()
        finally:
            release.set()
        r = download.result(timeout=5)
    assert r.status_code == 206 and len(r.content) == 131075
    assert requests == [65536, 65536, 3]


def test_peer_disconnect_closes_real_descriptor(fx, monkeypatch):
    closed = threading.Event()
    opened = server_app._open_media
    def instrument(*args):
        f, meta, name = opened(*args)
        class Spy:
            seek = f.seek
            read = f.read
            def close(self):
                f.close()
                closed.set()
        return Spy(), meta, name
    monkeypatch.setattr(server_app, "_open_media", instrument)
    async def simulate():
        scope = {"type":"http","asgi":{"version":"3.0","spec_version":"2.3"},
                 "http_version":"1.1","method":"GET","scheme":"http","path":"/media/file",
                 "root_path":"","query_string":b"task=ok&src=qa&mid=1",
                 "headers":[(b"authorization",b"Bearer local-qa-token")],
                 "server":("qa.invalid",80),"client":("127.0.0.1",1)}
        first = asyncio.Event()
        statuses = []
        async def receive():
            await first.wait()
            return {"type":"http.disconnect"}
        async def send(message):
            if message["type"] == "http.response.start":
                statuses.append(message["status"])
            elif message.get("body"):
                first.set()
                await asyncio.sleep(0)
        await asyncio.wait_for(fx.app(scope, receive, send), 5)
        assert statuses == [200] and first.is_set()
    asyncio.run(simulate())
    assert closed.is_set()


@pytest.mark.parametrize("phase", ["opening", "headers"])
def test_cancel_before_first_byte_closes_even_late_open(fx, monkeypatch, phase):
    started, release, closed = threading.Event(), threading.Event(), threading.Event()
    opened = server_app._open_media
    def instrument(*args):
        f, meta, name = opened(*args)
        class Spy:
            read = f.read
            seek = f.seek
            def close(self):
                f.close()
                closed.set()
        if phase == "opening":
            started.set()
            assert release.wait(3)
        return Spy(), meta, name
    monkeypatch.setattr(server_app, "_open_media", instrument)
    async def simulate():
        scope = {"type":"http","method":"GET","path":"/media/file",
                 "asgi":{"version":"3.0","spec_version":"2.4"}}
        resp = server_app._MediaFile(fx.api, ("ok","qa","1"),
                        SimpleNamespace(allowed_roots=(fx.allowed,), desktop_mode=False),
                        server_app.Request({**scope,"headers":[]}).headers, asyncio.Semaphore(1))
        async def receive():
            await asyncio.Event().wait()
        async def send(message):
            if message["type"] == "http.response.start":
                started.set()
                await asyncio.Event().wait()
        t = asyncio.create_task(resp(scope, receive, send))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            t.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(t, 1)
        finally:
            release.set()
        assert await asyncio.to_thread(closed.wait, 3)
    asyncio.run(simulate())


def test_eight_slow_streams_leave_service_responsive(fx, monkeypatch):
    gate, at_limit = threading.Event(), threading.Event()
    lock = threading.Lock()
    opened = server_app._open_media
    count = peak = 0
    def instrument(*args):
        nonlocal count, peak
        with lock:
            count += 1
            peak = max(peak, count)
            if count == 8:
                at_limit.set()
        try:
            assert gate.wait(5)
            return opened(*args)
        finally:
            with lock:
                count -= 1
    monkeypatch.setattr(server_app, "_open_media", instrument)
    with TestClient(fx.app) as client, concurrent.futures.ThreadPoolExecutor(9) as pool:
        jobs = [pool.submit(client.get, _url("small"), headers=AUTH) for _ in range(9)]
        try:
            assert at_limit.wait(5)
            assert client.get("/healthz").status_code == 200
            assert not any(job.done() for job in jobs)
        finally:
            gate.set()
        assert all(job.result(timeout=5).content == b"tiny" for job in jobs)
    assert peak == 8
