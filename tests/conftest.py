import asyncio
import pathlib
import sys

import pytest

import tg_video_dl as core

if sys.platform == "win32":
    # The managed test sandbox blocks proactor socketpair creation.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture(autouse=True)
def restore_core_data_dir():
    original = pathlib.Path(core.DATA_DIR)
    yield
    core.configure_data_dir(original)


@pytest.fixture(scope="session")
def smb_desktop():
    """Use one withdrawn Tcl interpreter for all native SMB widget tests."""
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" not in str(exc):
            raise
        pytest.skip("Tk requires a display")
    root.withdraw()
    yield root
    root.destroy()
