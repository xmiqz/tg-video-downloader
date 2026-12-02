"""Exercise disk rename safety and queue cancellation on real local files."""
import asyncio
import os
from collections import deque
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import tvd_files as files
from tvd_scheduler import schedule


def rename(folder, old, new, limit=40):
    return files.rename_on_disk(folder, old, new, split_name_stem=os.path.splitext,
                                max_len=limit, max_total=50)


def test_rename_collision_truncation_and_noop(tmp_path):
    (tmp_path / 'old.mp4').write_bytes(b'original')
    (tmp_path / 'long.mp4').write_bytes(b'other')
    final, error = rename(tmp_path, 'old.mp4', 'longer.mp4', limit=4)
    assert (final, error) == ('long (2).mp4', '')
    assert (tmp_path / final).read_bytes() == b'original'
    assert (tmp_path / 'long.mp4').read_bytes() == b'other'
    assert rename(tmp_path, final, final) == (final, '')


def test_pending_rename_inherits_extension_and_reuses_existing_decision(tmp_path):
    task = {'folder': str(tmp_path)}
    item = {'name': 'old.mp4'}
    apply = partial(files.apply_item_rename, safe_name=lambda s, _: s,
                    split_name_stem=os.path.splitext, done_statuses={'done'},
                    rename_on_disk=rename)
    assert apply(task, item, '  ')['ok'] is False
    assert not files.apply_pending_rename(task, item, apply_item_rename=apply)
    assert apply(task, item, 'movie') == dict(ok=True, renamed=False, name='old.mp4', error='')
    assert item['rename'] == 'movie.mp4'
    (tmp_path / 'old.mp4').write_bytes(b'video')
    assert files.apply_pending_rename(task, item, apply_item_rename=apply)
    assert item['orig_name'] == 'old.mp4'
    assert not files.apply_pending_rename(task, item, apply_item_rename=apply)
    assert apply(task, item, 'movie.mp4')['renamed'] is False
    assert (tmp_path / 'movie.mp4').read_bytes() == b'video'


def test_restore_names_recovers_missing_record_but_keeps_failed_item(tmp_path):
    missing = dict(msg=1, name='gone.mp4', orig_name='original.mp4')
    blocked = dict(msg=2, name='present.mp4', orig_name='second.mp4')
    (tmp_path / 'present.mp4').write_bytes(b'video')
    task = {'folder': str(tmp_path)}
    result = files.restore_item_names(task, [('a', n) for n in range(1, 4)],
        find_item=lambda _, key: {1: missing, 2: blocked}.get(key[1]),
        rename_on_disk=Mock(return_value=(None, 'read only')))
    assert result == dict(ok=True, restored=1, skipped=1, errors=['#2 read only'])
    assert missing == dict(msg=1, name='original.mp4')
    assert blocked['orig_name'] == 'second.mp4'
    assert (tmp_path / 'present.mp4').read_bytes() == b'video'


def test_abort_drains_feeder_and_workers_even_before_work_can_start():
    async def run():
        started = [asyncio.Event(), asyncio.Event()]
        drained = []
        async def wait_forever(index):
            try:
                started[index].set()
                await asyncio.Event().wait()
            finally:
                drained.append(index)
        feeder, worker = [asyncio.create_task(wait_forever(i)) for i in range(2)]
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started)), 2)
        sess = SimpleNamespace(abort=asyncio.Event(), tasks={0: worker})
        sess.abort.set()
        await asyncio.wait_for(schedule(sess, asyncio.Semaphore(0), None,
            feeder_task=feeder, feeder_done=lambda: False, record_key=None), 2)
        assert sorted(drained) == [0, 1]
        assert feeder.cancelled() and worker.cancelled()
    asyncio.run(run())


def test_scheduler_checks_breaker_again_and_returns_unused_permit_on_abort():
    async def run():
        sess = SimpleNamespace(abort=asyncio.Event(), tasks={}, breaker_until=0,
                               breaker_hold=True, resume_q=deque(), queue=deque([1]))
        checked = []
        async def breaker():
            checked.append(True)
            sess.breaker_hold = False
            return False
        sess.await_breaker = breaker
        class Slot:
            returned = 0
            async def acquire(self):
                sess.abort.set()
                return True
            def release(self):
                self.returned += 1
        slot = Slot()
        await asyncio.wait_for(schedule(sess, slot, None, feeder_task=None,
            feeder_done=lambda: False, record_key=None), 2)
        assert checked == [True] and slot.returned == 1
        assert list(sess.queue) == [1]
    asyncio.run(run())
