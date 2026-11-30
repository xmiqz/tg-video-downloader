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
        "size": 8,
    }


@pytest.mark.parametrize(
    "failure_factory",
    [
        lambda: RuntimeError("injected shard failure"),
        lambda: core.PauseFile(),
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
