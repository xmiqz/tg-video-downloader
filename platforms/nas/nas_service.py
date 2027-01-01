"""Package-user supervisor shared by fnOS and DSM 7.

A private control socket belongs to the live worker, avoiding PID-file races
during restart and upgrade. Power loss may leave the socket inode behind.
"""
from __future__ import annotations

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
            handle = server_app.start_in_thread(config, fnos_desktop=stamp["target"] == "fpk")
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
        return _serve(directory, path)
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
        return 3 if current == b"absent" else 1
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
        if child.poll() is not None:
            print("TVD exited during startup. Check the data directory and port 8787.",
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
