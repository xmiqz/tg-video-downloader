"""Entrypoint for the packaged Unix desktop shells and NAS service."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path
import runpy
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"


def prepare():
    os.umask(0o077)
    if os.geteuid() == 0:
        raise SystemExit("TVD must run as the desktop or package user.")
    stamp = json.loads((ROOT / "version.json").read_bytes())
    os.environ.update(TGDL_VERSION=stamp["version"], TGDL_BUILD=stamp["commit"][:7],
                      OTEL_SDK_DISABLED="true")
    os.environ.pop("TG_T45_TEST_HOOK", None)
    sys.path[:0] = [str(APP), str(ROOT)]


def desktop_data():
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/TVD"
    path = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (path if path.is_absolute() else Path.home() / ".local/share") / "tvd"


@contextlib.contextmanager
def desktop_server(on_saving=None):
    import server_app
    from media_copies import NativeCopies

    data = desktop_data()
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (data / ".desktop.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("TVD is already open.") from None
        handle = server_app.start(data)
        copies = NativeCopies()
        try:
            # The desktop bearer protects loopback. Advertise the browser UI
            # so the shell never offers Windows WebView2/SMB-only commands.
            handle.api.runtime_mode = "headless"
            # These WebKit shells deliberately disallow popup windows.
            handle.api.inline_media = True
            handle.api._native_media_copies = copies
            yield handle.base_url + "/#t=" + handle.token
        finally:
            try:
                copies.close(on_saving)
            finally:
                handle.shutdown()


def local_navigation(url, base):
    try:
        parts = urlsplit(url)
        root = urlsplit(base)
        return (parts.scheme == "http" and parts.netloc == root.netloc
                and parts.hostname == "127.0.0.1" and parts.port is not None
                and parts.username is None and parts.password is None)
    except ValueError:
        return False


def main():
    prepare()
    mode, *args = sys.argv[1:]
    if mode == "agent":
        data = desktop_data()
        data.mkdir(parents=True, exist_ok=True, mode=0o700)
        env_path = os.environ.get("TGDL_DATA_DIR")
        os.environ["TGDL_DATA_DIR"] = env_path or str(data)
        sys.argv = [str(APP / "tg_video_dl.py"), "--agent", *args]
        runpy.run_path(sys.argv[0], run_name="__main__")
    elif mode == "gtk-service":
        # Send the one-process URL over the GTK parent's private pipe only.
        # EOF on stdin also retires the service if the window process crashes.
        with os.fdopen(int(args[0]), "w", encoding="ascii") as reply:
            def saving():
                print("saving", file=reply, flush=True)

            with desktop_server(saving) as address:
                print(address, file=reply, flush=True)
                sys.stdin.buffer.read(1)
    elif mode == "macos":
        import macos
        with desktop_server() as address:
            macos.run(address, local_navigation)
    elif mode == "nas":
        import nas_service
        return nas_service.manage(*args)
    else:
        raise SystemExit("Unknown launch mode.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
