"""Local, opt-in SMB window timing; no target, account or credential data."""
import logging
import os
from queue import Empty, Full, Queue
import tempfile
from threading import Thread
from time import monotonic

_EVENTS = frozenset({
    "tk_create_begin", "tk_create_end", "provider_begin", "provider_end",
    "profile_panel_begin", "profile_panel_end", "tk_geometry_begin", "tk_geometry_end",
    "win32_owner_begin", "win32_owner_end", "tk_show_begin", "tk_show_end",
    "tk_first_idle", "tk_mainloop_begin", "tk_mainloop_end",
})
_LOG = logging.getLogger("tvd.smb.window")


def _write_capture(events):
    try:
        with tempfile.NamedTemporaryFile(
            prefix="tvd-smb-window-qa-", suffix=".log", encoding="ascii",
            mode="w", delete=False,
        ) as stream:
            for _ in range(len(_EVENTS)):
                try:
                    line = events.get(timeout=30)
                except Empty:
                    return
                stream.write(line + "\n")
                stream.flush()
                if " tk_first_idle " in line or " tk_mainloop_end " in line:
                    return
    except OSError:
        # Diagnostics must not affect the actual window, even when temp fails.
        return


def start_window_trace():
    started_at = monotonic()
    enabled = os.environ.get("TGDL_QA_SMB_WINDOW_TIMING") == "1"
    events = Queue(maxsize=len(_EVENTS)) if enabled else None
    if events is not None:
        try:
            Thread(target=_write_capture, args=(events,), daemon=True).start()
        except RuntimeError:
            events = None
    seen = set()

    def trace(label):
        if label not in _EVENTS or label in seen:
            return
        seen.add(label)
        elapsed = (monotonic() - started_at) * 1000
        _LOG.debug("smb_window %s elapsed_ms=%.1f", label, elapsed)
        if events is not None:
            try:
                events.put_nowait(f"smb_window {label} elapsed_ms={elapsed:.1f}")
            except Full:
                pass
    return trace
