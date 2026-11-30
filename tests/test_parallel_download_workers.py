import asyncio
from types import SimpleNamespace

import pytest

import tg_video_dl as core


def _configure_two_shards(monkeypatch):
    monkeypatch.setattr(core, "PART", 4)
    monkeypatch.setattr(core, "CONCURRENT", 2)
    monkeypatch.setattr(core, "STALL_SECS", 60)
    monkeypatch.setattr(core, "_SHARD_WAIT_FOR", asyncio.wait_for)


def _item():
    return {
        "msg": SimpleNamespace(id=101, media=object()),
        "name": "video.bin",
        "size": 8,
    }


@pytest.mark.parametrize(
    "failure_factory",
    [
        lambda: RuntimeError("injected shard failure"),
        lambda: core.PauseFile(),
        lambda: core.SkipFile(),
        lambda: core.RemoveFile(),
        lambda: asyncio.CancelledError(),
    ],
)
def test_parallel_download_cancels_and_awaits_siblings_after_worker_failure(
    monkeypatch, tmp_path, failure_factory
):
    """A failed/control-cancelled shard must not leave another writer alive."""
    _configure_two_shards(monkeypatch)
    sibling_started = asyncio.Event()
    sibling_cancelled = asyncio.Event()
    failure = failure_factory()

    class FailingIterator:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await sibling_started.wait()
            raise failure

    class BlockingIterator:
        def __aiter__(self):
            return self

        async def __anext__(self):
            sibling_started.set()
            try:
                await asyncio.Future()
            finally:
                # Make cancellation cleanup asynchronous so the test proves
                # parallel_download waits for the sibling to finish unwinding.
                await asyncio.sleep(0)
                sibling_cancelled.set()

    class FakeClient:
        def iter_download(self, media, offset, request_size, file_size):
            return FailingIterator() if offset == 0 else BlockingIterator()

    async def run():
        with pytest.raises(type(failure)):
            await core.parallel_download(
                FakeClient(), _item(), str(tmp_path / "video.bin"),
                SimpleNamespace(tripped=lambda: None),
            )

        assert sibling_started.is_set()
        assert sibling_cancelled.is_set()
        # There must be no detached shard task or wait_for child left behind.
        assert [
            task for task in asyncio.all_tasks()
            if task is not asyncio.current_task()
        ] == []

    asyncio.run(run())



def test_parallel_download_drains_old_worker_before_retry_reuses_temp_file(
    monkeypatch, tmp_path
):
    """A retry cannot reuse .dl until a cancelled writer has fully unwound."""
    _configure_two_shards(monkeypatch)
    sibling_started = asyncio.Event()
    cleanup_started = asyncio.Event()
    allow_cleanup = asyncio.Event()
    sibling_finished = asyncio.Event()
    target = tmp_path / "video.bin"
    work = tmp_path / "video.bin.dl"

    class FailingIterator:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await sibling_started.wait()
            raise RuntimeError("injected shard failure")

    class DelayedCleanupIterator:
        def __aiter__(self):
            return self

        async def __anext__(self):
            sibling_started.set()
            try:
                await asyncio.Future()
            finally:
                # Model an asynchronous writer/iterator cleanup that still
                # touches the old .dl file before it has fully unwound.
                cleanup_started.set()
                await allow_cleanup.wait()
                with open(work, "r+b") as stream:
                    stream.seek(0)
                    stream.write(b"OLD!")
                sibling_finished.set()

    class FakeClient:
        def iter_download(self, media, offset, request_size, file_size):
            return (
                FailingIterator()
                if offset == 0 else DelayedCleanupIterator()
            )

    async def run():
        parent = asyncio.create_task(
            core.parallel_download(
                FakeClient(), _item(), str(target),
                SimpleNamespace(tripped=lambda: None),
            )
        )
        await cleanup_started.wait()

        # The download call must remain pending until the old writer exits.
        assert not parent.done()
        allow_cleanup.set()
        with pytest.raises(RuntimeError, match="injected shard failure"):
            await parent

        assert sibling_finished.is_set()
        # Simulate the next retry taking ownership of the same temporary file.
        with open(work, "r+b") as stream:
            stream.seek(0)
            stream.write(b"NEW!")
            stream.truncate(8)
        await asyncio.sleep(0)
        assert work.read_bytes() == b"NEW!\x00\x00\x00\x00"
        assert [
            task for task in asyncio.all_tasks()
            if task is not asyncio.current_task()
        ] == []

    asyncio.run(run())


def test_parallel_download_parent_cancellation_drains_all_workers(
    monkeypatch, tmp_path
):
    """Cancelling the parent download must also await every shard worker."""
    _configure_two_shards(monkeypatch)
    started = [asyncio.Event(), asyncio.Event()]
    cancelled = [asyncio.Event(), asyncio.Event()]

    class BlockingIterator:
        def __init__(self, index):
            self.index = index

        def __aiter__(self):
            return self

        async def __anext__(self):
            started[self.index].set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                cancelled[self.index].set()

    class FakeClient:
        def iter_download(self, media, offset, request_size, file_size):
            return BlockingIterator(0 if offset == 0 else 1)

    async def run():
        parent = asyncio.current_task()

        async def cancel_when_both_workers_started():
            await asyncio.gather(*(event.wait() for event in started))
            parent.cancel()

        cancel_task = asyncio.create_task(
            cancel_when_both_workers_started()
        )
        with pytest.raises(asyncio.CancelledError):
            await core.parallel_download(
                FakeClient(), _item(), str(tmp_path / "video.bin"),
                SimpleNamespace(tripped=lambda: None),
            )

        await cancel_task
        assert all(event.is_set() for event in started)
        assert all(event.is_set() for event in cancelled)
        assert [
            task for task in asyncio.all_tasks()
            if task is not asyncio.current_task()
        ] == []

    asyncio.run(run())
