"""Offline monitor and slow-download scheduling regressions."""

import asyncio
import os
from datetime import datetime
from functools import wraps
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import tg_video_dl as core


def run_async(case):
    @wraps(case)
    def run(*args, **kwargs):
        return asyncio.run(case(*args, **kwargs))

    return run


@pytest.fixture
def clock(monkeypatch):
    # Replace only the downloader's clock, leaving asyncio's clock intact.
    timer = SimpleNamespace(now=100.0)
    monkeypatch.setattr(core, "time", SimpleNamespace(
        monotonic=lambda: timer.now, time=lambda: timer.now))
    return timer


@pytest.fixture
def monitor(clock):
    return core.Monitor([
        dict(mid=i, size=1000, name=f"clip-{i}.mp4") for i in range(1, 6)
    ], parallel=2, title="offline", vt=True)


@run_async
async def test_progress_window_and_idempotent_outcomes(monitor, clock):
    a, b, c, d, e = monitor.order
    await monitor.seed(a, -1)
    await monitor.seed(a, 100)
    await monitor.start(a)
    await monitor.start(a)
    await monitor.add(a, 0)
    await monitor.add(a, 100)
    assert monitor._snapshot()["total_bytes"] == 200
    clock.now += 1
    await monitor.add(a, 200)
    snap = monitor._snapshot()
    assert snap["active"][0]["speed"] == snap["agg_speed"] == 200
    assert snap["eta"] == 23
    clock.now += core.SPEED_WIN_SEC + 1
    await monitor.add(a, 50)
    assert monitor._snapshot()["agg_speed"] == 0
    assert monitor.order[a]["speed"] == 0
    await monitor.add(a, 1000)
    assert monitor.order[a]["done"] == 1000
    await monitor.start(b)
    await monitor.finish(a, "完成")
    await monitor.finish(a, "失败")
    assert monitor.active_count == 1
    await monitor.finish(b, "失败")
    await monitor.finish(c, "已存在")
    await monitor.finish(d, "已暂停")
    await monitor.finish(e, "已跳过")
    snap = monitor._snapshot()
    assert [snap[k] for k in ("done", "fail", "paused", "skip")] == [2, 1, 1, 1]
    assert snap["total_bytes"] == 2000
    assert monitor.active_count == snap["active_count"] == 0


@run_async
async def test_range_restart_and_late_worker_notifications(monitor):
    key = next(iter(monitor.order))
    with pytest.raises(ValueError):
        await monitor.begin_parts(key, 1, [-10, 1010])
    with pytest.raises(IndexError):
        await monitor.begin_parts(key, 1, [1000], [1])
    await monitor.begin_parts(key, 1, [300, 700], [0])
    for update in (monitor.add, monitor.seed):
        with pytest.raises(RuntimeError, match="range-based"):
            await update(key, 10)
    await monitor.finish(key, "已暂停")
    await monitor.restart(key)
    assert monitor.order[key]["done"] == 300
    await monitor.restart(key, keep_done=False)
    await monitor.seed(key, 25)
    assert monitor.order[key]["done"] == 25
    await monitor.start(key)
    await monitor.remove(key)
    await monitor.remove(key)
    await monitor.finish(key, "完成")
    await monitor.restart(key)
    assert not await monitor.begin_parts(key, 2, [1000])
    assert key not in monitor.order and monitor.active_count == 0
    assert monitor._snapshot()["total_tot"] == 4000


@run_async
async def test_fetch_and_phase_heartbeat_survive_broken_observer(monitor, clock):
    await monitor.set_fetch(1, 5, "batch")
    clock.now += 2
    await monitor.set_fetch(5, 5, fetching=False)
    assert (monitor.fetched, monitor.fetch_total, monitor.fetching) == (5, 5, False)
    assert monitor.fetch_note == "batch" and monitor._last_fetch_ts == 100
    observer = Mock(side_effect=RuntimeError("renderer unavailable"))
    monitor.phase_cb = observer
    entered = monitor.phase_entered
    await monitor.tick_phase("batch", 2, 5)
    observer.assert_called_once_with("preparing", core.phase_text("preparing", "batch"), 2, 5)
    await monitor.set_phase("preparing", "retry", 0, 0)
    assert "retry" in monitor.phase_detail
    await monitor.set_phase("preparing")
    assert monitor.phase_detail == core.phase_text("preparing")
    assert (monitor.phase_entered, monitor.phase_index, monitor.phase_total) == (entered, 2, 5)
    with pytest.raises(AssertionError):
        await monitor.set_phase("unknown-phase")


@run_async
async def test_terminal_layout_prioritizes_active_and_limits_width(monitor, monkeypatch):
    size = os.terminal_size((90, 80))
    monkeypatch.setattr(core, "shutil", SimpleNamespace(get_terminal_size=lambda _: size))
    msg = SimpleNamespace(id=2, message="字幕" * 60, date=datetime(2026, 1, 2, 3, 4))
    await monitor.fill(dict(msg=msg, size=800))
    await monitor.fill(dict(msg=SimpleNamespace(id=99), size=200))
    key = (core.SRC_CHANNEL, 2)
    await monitor.start(key)
    await monitor.add(key, 400)
    await monitor.error(key, "retry later", technical="offline-detail")
    snap = monitor._snapshot()
    compact = "\n".join(monitor.render(snap))
    assert "#2" in compact and "50.0%" in compact and "#1" not in compact
    assert "字幕" not in compact
    monitor.detailed = True
    lines = monitor.render(snap)
    detail = "\n".join(lines)
    assert detail.index("#2") < detail.index("#1")
    assert all(part in detail for part in (
        "2026-01-02 03:04", "retry later", "offline-detail", "字幕", "无文字"))
    assert max(map(core.disp_width, lines)) <= size.columns
    size = os.terminal_size((48, 14))
    small = monitor.render(snap)
    assert len(small) <= size.lines
    assert "未显示" in "\n".join(small) and "#2" in "\n".join(small)


@run_async
async def test_display_cancellation_restores_cursor(monitor, capsys, monkeypatch):
    keys = SimpleNamespace(toggle=asyncio.Event())
    keys.toggle.set()
    monkeypatch.setattr(core, "shutil", SimpleNamespace(
        get_terminal_size=lambda _: os.terminal_size((80, 25))))
    task = asyncio.create_task(monitor.display_loop(keys))
    await asyncio.sleep(0)
    task.cancel()
    await task
    frame = capsys.readouterr().out
    assert frame.startswith("\033[?25l") and frame.endswith("\033[?25h")
    assert "模式:详细" in frame and not keys.toggle.is_set()


@pytest.fixture
def scheduler(monitor, clock, monkeypatch):
    key, other, *_ = monitor.order
    logs = []
    monkeypatch.setattr(core, "_yield_log", logs.append)
    ctl = SimpleNamespace(pause=asyncio.Event())
    session = SimpleNamespace(mon=monitor, task_id="offline", queue=[other],
                              ctls={key: ctl}, paused=set(), _begin_resume=Mock())
    manager = core.SlowYieldManager(session, dict(win=5, bps=100, max=1, resume=3))

    def advance(seconds):
        for _ in range(seconds):
            clock.now += 1
            manager._tick()

    return SimpleNamespace(key=key, ctl=ctl, session=session, manager=manager,
                           advance=advance, logs=logs)


@run_async
async def test_yield_cooldown_queue_and_session_limit(scheduler):
    s = scheduler
    mon = s.session.mon
    await mon.start(s.key)
    s.advance(8)
    assert not s.ctl.pause.is_set()
    assert sum("event=skip_trigger" in line for line in s.logs) == 1
    s.advance(1)
    assert s.ctl.pause.is_set()
    s.session.queue.clear()
    s.advance(2)
    s.session._begin_resume.assert_not_called()
    await mon.finish(s.key, "已暂停")
    s.session.queue.append("busy")
    s.advance(1)
    s.session._begin_resume.assert_not_called()
    s.session.queue.clear()
    s.advance(2)
    s.session._begin_resume.assert_called_once_with(s.key, tail=True)
    await mon.restart(s.key)
    await mon.start(s.key)
    s.ctl.pause.clear()
    s.session.queue.append("busy")
    s.advance(15)
    assert not s.ctl.pause.is_set()
    assert s.manager.yields == {s.key: 1}
    assert sum("event=exhausted" in line for line in s.logs) == 1


@pytest.mark.parametrize("outcome", ["removed", "failed", "manual"])
@run_async
async def test_stale_wait_never_resumes_replaced_or_finished_item(scheduler, outcome):
    s = scheduler
    mon = s.session.mon
    await mon.start(s.key)
    s.advance(9)
    assert s.key in s.manager.waiting
    if outcome == "removed":
        await mon.remove(s.key)
    elif outcome == "failed":
        await mon.finish(s.key, "失败")
    else:
        s.session.ctls[s.key] = SimpleNamespace(pause=asyncio.Event())
    s.session.queue.clear()
    s.advance(4)
    assert not s.manager.waiting
    s.session._begin_resume.assert_not_called()


@run_async
async def test_speed_recovery_and_idle_queue_prevent_pause(scheduler, clock):
    s = scheduler
    mon = s.session.mon
    await mon.start(s.key)
    clock.now += 30
    s.manager._tick()
    assert s.manager.cover[s.key] == 3 and not s.manager.streak
    s.advance(4)
    await mon.add(s.key, 10)
    clock.now += 1
    await mon.add(s.key, 100)
    s.manager._tick()
    assert not s.manager.streak
    s.session.queue.clear()
    s.advance(int(core.SPEED_WIN_SEC) + 10)
    assert not s.ctl.pause.is_set()
    s.session.queue.append("busy")
    del s.session.ctls[s.key]
    s.advance(1)
    assert not s.manager.yields
    await mon.finish(s.key, "完成")
    s.advance(1)
    assert not s.manager.cover and not s.manager.streak


@run_async
async def test_scheduler_survives_bad_snapshot_and_stops_cleanly(scheduler, monkeypatch):
    s = scheduler
    ready = asyncio.Event()

    async def sleep(interval):
        if s.manager.ticks >= 2:
            ready.set()
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    monkeypatch.setattr(core, "_YIELD_SLEEP", sleep)
    snapshot = s.session.mon._snapshot
    read = Mock(side_effect=[ValueError("bad frame"), snapshot()])
    monkeypatch.setattr(s.session.mon, "_snapshot", read)
    task = s.manager.start()
    try:
        await asyncio.wait_for(ready.wait(), timeout=2)
    finally:
        s.manager.stop()
        with pytest.raises(asyncio.CancelledError):
            await task
    s.manager.stop()
    assert read.call_count == 2
    assert "loop=exit" in s.logs[-1] and "ticks=2" in s.logs[-1]
