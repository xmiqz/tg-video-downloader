"""Cancellation-safe offloading for blocking file and media I/O."""
from __future__ import annotations

import asyncio
import os
from typing import Callable


async def _drain(task: asyncio.Task) -> None:
    """Wait until a worker has stopped, even if its owner is cancelled again."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break


async def run_blocking(
        func: Callable, *args, cancel_cleanup=None,
        return_on_cancel_if=None, **kwargs):
    """Run blocking work in a worker and drain it before propagating cancellation.

    asyncio.to_thread cancellation does not stop its underlying thread. When a
    cancelled operation creates a resource (for example, an open file),
    cancel_cleanup closes or removes the returned resource before cancellation
    reaches the caller.
    """
    worker = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError as cancellation:
        await _drain(worker)
        try:
            result = worker.result()
        except BaseException:
            result = None
        if return_on_cancel_if is not None:
            try:
                if return_on_cancel_if(result):
                    return result
            except Exception:
                pass
        if cancel_cleanup is not None and result is not None:
            cleanup = asyncio.create_task(
                asyncio.to_thread(cancel_cleanup, result))
            await _drain(cleanup)
            try:
                cleanup.result()
            except BaseException:
                pass
        raise cancellation


def write_all(stream, data) -> int:
    """Write the complete buffer or raise; callers run this in a worker."""
    view = memoryview(data)
    total = 0
    while view:
        written = stream.write(view)
        if not isinstance(written, int) or written <= 0:
            raise OSError("file write made no progress")
        total += written
        view = view[written:]
    return total


def flush_and_fsync(stream) -> None:
    stream.flush()
    os.fsync(stream.fileno())


def remove_file(path) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
