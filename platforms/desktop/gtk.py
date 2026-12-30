"""Native Linux window. Use the distribution's GTK bindings, not a vendored GI."""
from __future__ import annotations

import os
from pathlib import Path
import select
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import GLib, Gtk, WebKit2

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from launch import local_navigation


def message(text):
    dialog = Gtk.MessageDialog(
        flags=Gtk.DialogFlags.MODAL, message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE, text="TVD")
    dialog.format_secondary_text(text)
    dialog.run()
    dialog.destroy()


def window_for(address, backend):
    window = Gtk.Window(title="TVD")
    window.set_default_size(1193, 820)
    window.set_icon_name("tvd")
    window.connect("destroy", lambda *_: Gtk.main_quit())
    view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
    view.get_settings().set_allow_file_access_from_file_urls(False)
    view.get_settings().set_allow_universal_access_from_file_urls(False)

    def navigation(_view, decision, kind):
        if kind == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
            decision.ignore()
            return True
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if not local_navigation(uri, address):
                decision.ignore()
                return True
        return False

    def running():
        if backend.poll() is None:
            return True
        message("The local service stopped. Close and reopen TVD.")
        window.destroy()
        return False

    view.connect("decide-policy", navigation)
    window.add(view)
    window.show_all()
    view.load_uri(address)
    GLib.timeout_add_seconds(2, running)
    Gtk.main()


def main():
    read_fd, write_fd = os.pipe()
    command = [str(ROOT / "python/bin/python3.12"), "-I", "-B",
               str(ROOT / "launch.py"), "gtk-service", str(write_fd)]
    with os.fdopen(read_fd, "r", encoding="ascii") as reply:
        try:
            backend = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, pass_fds=(write_fd,))
        finally:
            os.close(write_fd)
        started = False
        try:
            address = (reply.readline(256).strip()
                       if select.select([reply], [], [], 30)[0] else "")
            if not local_navigation(address, address) or "/#t=" not in address:
                message("TVD is already open or its local service could not start.")
                return 1
            started = True
            window_for(address, backend)
        finally:
            backend.stdin.close()
            try:
                backend.wait(timeout=20)
            except subprocess.TimeoutExpired:
                # The child signals an accepted save on this private pipe
                # before it waits for the final write and temporary cleanup.
                if (started and select.select([reply], [], [], 0)[0]
                        and reply.readline(16) == "saving\n"):
                    backend.wait()
                else:
                    backend.terminate()
                    backend.wait(timeout=10)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
