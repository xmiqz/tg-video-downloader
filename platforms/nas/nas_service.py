"""Package-user supervisor shared by fnOS and DSM 7.

A private control socket belongs to the live worker, avoiding PID-file races
during restart and upgrade. Power loss may leave the socket inode behind.
"""
from __future__ import annotations

import contextlib
import fcntl
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
PORT = 8787
# Cold imports on a low-power NAS can take longer than a warm restart.
# Only return success when this exact build answers on the service socket.
START_TIMEOUT = 90
# On ARM DSM the bundled interpreter and modules may still be loading after
# 90 seconds on a cold volume. Keep the shorter limit for fnOS.
DSM_START_TIMEOUT = 240


def _control(path, operation):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as control:
        control.settimeout(4)
        try:
            control.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            return b"absent"
        try:
            control.sendall(operation)
            return control.recv(16)
        except OSError:
            return b"busy"


def _healthy():
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
    try:
        connection.request("GET", "/healthz")
        response = connection.getresponse()
        data = json.loads(response.read(4096))
        return (response.status == 200 and data.get("ok") is True
                and data.get("service") == "tg-video-downloader"
                and data.get("version") == os.environ["TGDL_VERSION"]
                and data.get("build") == os.environ["TGDL_BUILD"])
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _status(path):
    # An older process can still own this socket during an interrupted
    # upgrade. Its self-check describes the old build, so compare the HTTP
    # identity to the invoking package before accepting it.
    result = _control(path, b"status")
    if result == b"ready" and not _healthy():
        return b"unexpected"
    return result


def _desktop_origins():
    """Package pins take precedence over the optional fnOS config wizard."""
    pins = ROOT / "fnos-origins.json"
    if pins.exists():
        origins = json.loads(pins.read_bytes())
        if not isinstance(origins, list):
            raise ValueError("Expected a list of fnOS desktop origins")
        return origins
    return [os.environ[key].removesuffix("/").lower()
            for key in ("tvd_desktop_primary", "tvd_desktop_alternate") if os.environ.get(key)]


class DesktopGateway:
    """Only requests arriving through the package socket enter the desktop adapter."""

    dsm = False

    prefix = "/app/TVD"

    def __init__(self, path, desktop_origins=()):
        import re
        from urllib.parse import urlsplit

        self.path = path
        self.desktop_origins = {}
        for value in desktop_origins:
            parsed = urlsplit(value)
            if (not re.fullmatch(r"https?://[a-z0-9_-]+(?:\.[a-z0-9_-]+)*(?::[1-9][0-9]{0,4})?", value)
                    or not parsed.hostname):
                raise ValueError("Invalid fnOS desktop origin")
            # urlsplit validates the port range on access. Browsers omit
            # default ports in the Origin header even if entered explicitly.
            authority = parsed.netloc
            if (parsed.scheme, parsed.port) in (("https", 443), ("http", 80)):
                authority = parsed.hostname
            self.desktop_origins[parsed.scheme + "://" + authority] = authority

    def __enter__(self):
        # Called under the service lock. Never replace a regular file or link.
        try:
            if not stat.S_ISSOCK(self.path.lstat().st_mode):
                raise RuntimeError("Unexpected gateway socket file")
            self.path.unlink()
        except FileNotFoundError:
            pass
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.listener.bind(str(self.path))
            if self.dsm:
                # DSM nginx runs outside the package account. This socket accepts
                # ordinary authenticated TVD requests, never a DSM login assertion.
                self.path.chmod(0o666)
            self.listener.listen(128)
        except BaseException:
            self.listener.close()
            raise
        return self

    def __exit__(self, *_):
        self.listener.close()
        self.path.unlink(missing_ok=True)

    def wrap(self, app):
        from starlette.datastructures import Headers, MutableHeaders
        from starlette.responses import PlainTextResponse
        from starlette.requests import cookie_parser
        from server_auth import COOKIE_NAME

        async def route(scope, receive, send):
            if scope.get("server") != (str(self.path), None):
                return await app(scope, receive, send)
            headers = Headers(scope=scope)
            uid = headers.get("x-trim-userid", "")
            path = scope["path"]
            # The socket is local even when the desktop uses TLS. Browser POSTs
            # and WebSockets must identify the same origin as the gateway Host.
            origins = headers.getlist("origin")
            hosts = headers.getlist("host")
            authority = hosts[0].lower() if len(hosts) == 1 else ""
            origin = origins[0].lower() if len(origins) == 1 else ""
            if self.dsm:
                proto = headers.get("x-forwarded-proto", "")
                valid = (proto in ("http", "https") and
                         (not origins or origin == proto + "://" + authority))
                cookie = "tvd_dsm"
                # A local socket connection cannot prove who supplied the
                # forwarding headers. Use one conservative desktop rate limit.
                client = "dsm-gateway"
            else:
                valid = (uid.isascii() and uid.isdecimal() and len(uid) <= 20
                         and headers.getlist("x-trim-userid") == [uid]
                         and headers.getlist("x-trim-isadmin") == ["true"])
                cookie = "tvd_fn_" + uid
                client = "fn-" + uid
                proto = "https" if origin.startswith("https://") else "http"
            # Some fnOS gateways replace Host on the private socket. Only
            # restore explicitly configured authorities, never forwarded input.
            if authority and origin in self.desktop_origins:
                pinned = self.desktop_origins[origin]
                sites = headers.getlist("sec-fetch-site")
                if ((authority in self.desktop_origins.values() and authority != pinned)
                        or (sites and sites != ["same-origin"])):
                    authority = ""
                else:
                    authority = pinned
            elif origin and self.desktop_origins:
                authority = ""
            needs_origin = (scope["type"] == "websocket"
                            or scope.get("method") not in ("GET", "HEAD"))
            if (not authority or ((origins or needs_origin)
                                  and origin not in ("http://" + authority, "https://" + authority))
                    or not valid
                    or not (path == self.prefix or path.startswith(self.prefix + "/"))
                    or ".." in path.split("/") or chr(92) in path):
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                return await PlainTextResponse("Forbidden", 403)(scope, receive, send)
            # Isolate TVD cookies from the desktop, direct port and other admins.
            session = cookie_parser(headers.get("cookie", "")).get(cookie, "")
            path = path[len(self.prefix):] or "/"
            scope = dict(scope, path=path, raw_path=path.encode(), client=(client, 0),
                         tvd_prefix=self.prefix.encode(), headers=list(scope["headers"]))
            if proto == "https":
                scope["scheme"] = "wss" if scope["type"] == "websocket" else "https"
            clean = MutableHeaders(scope=scope)
            clean["host"] = authority
            for key in ("cookie", "authorization", "x-trim-username", "x-trim-userid",
                        "x-trim-isadmin", "x-forwarded-for", "x-forwarded-host",
                        "x-real-ip", "x-forwarded-proto", "forwarded"):
                if key in clean:
                    del clean[key]
            if session and session.isascii() and all(c.isalnum() or c in "._-" for c in session):
                clean["cookie"] = COOKIE_NAME + "=" + session

            async def respond(message):
                if message["type"] == "http.response.start":
                    out = MutableHeaders(scope=message)
                    target = out.get("location", "")
                    if target.startswith("/"):
                        out["location"] = self.prefix + target
                    if "set-cookie" in out:
                        value = out["set-cookie"]
                        if not value.startswith(COOKIE_NAME + "="):
                            raise RuntimeError("Unexpected gateway cookie")
                        value = value.replace(COOKIE_NAME + "=", cookie + "=", 1)
                        out["set-cookie"] = value.replace("Path=/", "Path=" + self.prefix + "/")
                await send(message)
            return await app(scope, receive, respond)
        return route


class FnGateway(DesktopGateway):
    pass


class DsmGateway(DesktopGateway):
    dsm = True


def _serve(directory, path):
    import server_app
    from server_config import load_runtime_config

    # Override bind address and data location. An unauthenticated loopback
    # configuration must never be used for NAS access, including via a proxy.
    data = directory / "data"
    config = load_runtime_config(
        ["--data-dir", str(data), "--host", "0.0.0.0", "--port", str(PORT)])
    if not config.auth_required or config.desktop_mode or config.data_dir != data.resolve():
        raise RuntimeError("Invalid NAS runtime configuration")
    if os.environ.get("SYNOPKG_PKGDEST"):
        from dataclasses import replace
        from dsm_folder import configured
        extra = configured(directory)
        if extra and extra not in config.allowed_roots:
            config = replace(config, allowed_roots=(*config.allowed_roots, extra))
    stop = False

    def finish(*_args):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    with (directory / ".service.lock").open("a") as lock, socket.socket(
            socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            if not stat.S_ISSOCK(path.lstat().st_mode):
                raise RuntimeError("Unexpected service socket file")
            path.unlink()
        except FileNotFoundError:
            pass
        listener.bind(str(path))
        listener.listen(4)
        listener.settimeout(0.5)
        try:
            stamp = json.loads((ROOT / "version.json").read_bytes())
            fnos = stamp["target"] == "fpk"
            gateway = None
            if fnos:
                gateway = FnGateway(Path(os.environ["TRIM_APPDEST"]) / "app.sock",
                                    _desktop_origins())
            elif stamp["target"] == "spk" and (ROOT / "dsm/tvd.conf").is_file():
                parent = directory.parent
                if parent.stat().st_mode & 0o022:
                    raise RuntimeError("Unsafe package socket directory")
                gateway = DsmGateway(parent / "tvd.sock")
            with gateway if gateway else contextlib.nullcontext():
                handle = server_app.start_in_thread(
                    config, fnos_desktop=fnos, gateway=gateway,
                    dsm_desktop=stamp["target"] == "spk")
                try:
                    while not stop:
                        try:
                            client, _ = listener.accept()
                        except TimeoutError:
                            continue
                        with client:
                            client.settimeout(2)
                            try:
                                request = client.recv(16)
                                if request == b"stop":
                                    stop = True
                                    client.sendall(b"stopping")
                                elif request == b"status":
                                    client.sendall(b"ready" if _healthy() else b"unhealthy")
                            except OSError:
                                continue
                finally:
                    handle.shutdown()
        finally:
            path.unlink(missing_ok=True)
    return 0


def _stopped(directory):
    with (directory / ".service.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


def manage(operation, state):
    directory = Path(state)
    if not directory.is_absolute() or directory == Path("/"):
        raise SystemExit("A private package directory is required.")
    directory.mkdir(mode=0o700, exist_ok=True)
    details = directory.stat()
    if details.st_uid != os.geteuid() or details.st_mode & 0o022:
        raise SystemExit("Invalid package data permissions.")
    path = directory / ".control.sock"
    if operation == "serve":
        try:
            return _serve(directory, path)
        except PermissionError:
            return 77
        except ImportError:
            return 70
        except OSError as exc:
            import errno
            return 75 if exc.errno == errno.EADDRINUSE else 74
        except (ValueError, RuntimeError):
            return 78
    if operation == "stop":
        if _stopped(directory):
            return 0
        if _control(path, b"stop") != b"stopping":
            return 1
        for _ in range(100):
            if _stopped(directory):
                return 0
            time.sleep(0.2)
        return 1
    if operation not in ("status", "start"):
        return 1
    current = _status(path)
    if current == b"ready":
        return 0
    if operation == "status":
        # DSM status 1 means a dead process with a stale PID file.
        # This supervisor has no PID file. A busy or mismatched worker
        # cannot be identified as either stopped or ready.
        if current == b"absent":
            return 3
        return 4 if os.environ.get("SYNOPKG_PKGDEST") else 1
    if current == b"unexpected":
        print("TVD is already running with an unexpected identity. "
              "Stop the previous package before upgrading.", file=sys.stderr)
    if current != b"absent":
        return 1

    child = subprocess.Popen(
        [sys.executable, "-I", "-B", str(ROOT / "launch.py"), "nas", "serve", state],
        cwd=directory, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    timeout = DSM_START_TIMEOUT if os.environ.get("SYNOPKG_PKGDEST") else START_TIMEOUT
    started = time.monotonic()
    deadline = started + timeout
    warned = False
    while time.monotonic() < deadline:
        code = child.poll()
        if code is not None:
            # Only fixed categories go to the DSM log, never exception text,
            # environment variables, file paths or account data.
            reason = {70: "import", 74: "I/O", 75: "address in use",
                      77: "permission", 78: "configuration or runtime"}.get(code, "worker")
            print(f"TVD startup failed ({reason}, exit {code}, port {PORT}).",
                  file=sys.stderr)
            return 1
        if _status(path) == b"ready":
            return 0
        if not warned and time.monotonic() - started >= 60:
            print(f"TVD still starting after 60s (limit {timeout}s).", file=sys.stderr)
            warned = True
        time.sleep(0.2)
    print("TVD did not become ready within the startup deadline.", file=sys.stderr)
    child.terminate()
    try:
        child.wait(timeout=20)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
    return 1
