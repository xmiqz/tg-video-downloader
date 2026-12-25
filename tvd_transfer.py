"""Asynchronous shard and small-file transfer; independent of engine globals."""
import asyncio
import glob
import hashlib
import os
from dataclasses import dataclass
from typing import Callable

import taskport
from tvd_download_errors import DeterministicDownloadError
from tvd_retry import ShardResetExhausted
from tvd_io import flush_and_fsync, remove_file, run_blocking, write_all


@dataclass(frozen=True)
class TransferPolicy:
    part_size: int
    concurrency: int
    stall_seconds: float
    shard_reset_max: int
    net_poll_seconds: float
    simple_timeout_seconds: float
    default_source: str


@dataclass(frozen=True)
class TransferHooks:
    """Explicit I/O and runtime seams, supplied by the application."""
    validate_target: Callable
    resume_identity: Callable
    prepare_resume: Callable
    remove_resume_file: Callable
    marker_payload: Callable
    read_resume_json: Callable
    write_resume_json: Callable
    control: Callable
    net_sleep: Callable
    is_connected: Callable
    net_log: Callable
    shard_wait_for: Callable
    shard_log: Callable
    stall_delay: Callable
    shard_sleep: Callable
    faststart: Callable
    publish: Callable
    new_temp: Callable


def _part_digest(work, offset, length):
    if taskport.is_reparse_point(work):
        raise DeterministicDownloadError("Unsafe temporary download file")
    with open(work, "rb") as stream:
        stream.seek(offset)
        data = stream.read(length)
    if len(data) != length:
        raise IOError("Incomplete temporary download block")
    return hashlib.sha256(data).hexdigest()


def _load_completed_parts(work, ranges, manifest, hooks, verify_parts=False):
    """Inspect and clean resume markers as one off-loop filesystem operation."""
    completed = set()
    marker_prefix = work + ".part"
    for mark in glob.glob(glob.escape(work) + ".part*.done"):
        if taskport.is_reparse_point(mark):
            raise DeterministicDownloadError(
                "分片标记不能是符号链接或重解析点")
        token = mark[len(marker_prefix):-len(".done")]
        if (not token.isdigit() or str(int(token)) != token
                or int(token) >= len(ranges)):
            hooks.remove_resume_file(mark)
            continue
        index = int(token)
        offset, length = ranges[index]
        expected = hooks.marker_payload(manifest, index, offset, length)
        actual = hooks.read_resume_json(mark)
        if verify_parts and isinstance(actual, dict):
            expected["sha256"] = _part_digest(work, offset, length)
        if actual == expected:
            completed.add(index)
        else:
            hooks.remove_resume_file(mark)
    return completed


def _remove_resume_artifacts(work, part_count, hooks):
    for index in range(part_count):
        hooks.remove_resume_file(f"{work}.part{index}.done")
    hooks.remove_resume_file(work + ".meta")


async def parallel_download(client, item, target, ctl, state=None, *,
                            policy: TransferPolicy, hooks: TransferHooks,
                            verify_parts=False):
    """断点续传：完成的分片写带代次与身份的 .partN.done 标记；重试时只下
    当前 manifest 中尚未完成的分片（未完成分片从头覆盖重下）。
    ctl：ItemCtl（skip/pause/cancel），在每个断点检查。
    state：{'monitor': Monitor}，进度/速度全部上报到统一面板。
    进度按 manifest generation 和各分片当前有效字节数计算，不跨重置累加。
    """
    target = await run_blocking(hooks.validate_target, target, item, state)
    msg, size = item["msg"], item["size"]
    key = (item.get("src", policy.default_source), msg.id)
    mon = state["monitor"] if state else None
    ranges = [(off, min(policy.part_size, size - off)) for off in range(0, size, policy.part_size)]
    sem = asyncio.Semaphore(policy.concurrency)

    # 下载写入 .dl 临时文件，完成后才改名为成品，避免半成品被误判。
    # 每个 .dl 有独立 generation；旧版零字节标记或与当前任务/媒体/
    # 大小/分片布局不匹配的标记一律失效，避免新预分配文件继承旧完成态。
    work = target + ".dl"
    task = getattr((state or {}).get("session"), "task", None)
    identity = hooks.resume_identity(
        task, msg.id, item.get("src", policy.default_source), target)
    manifest = await run_blocking(
        hooks.prepare_resume, work, ranges, identity, size)
    # Manifest creation/allocation and marker inspection/cleanup may block on
    # slow disks or NAS, so keep the entire filesystem phase off the loop.
    completed_parts = await run_blocking(
        _load_completed_parts, work, ranges, manifest, hooks, verify_parts)
    part_sizes = [length for _, length in ranges]
    progress_generation = object()
    if mon:
        await mon.begin_parts(
            key, progress_generation, part_sizes, completed_parts)
        await mon.start(key)

    async def grab(off, ln, idx):
        mark = f"{work}.part{idx}.done"
        if idx in completed_parts:
            return
        got = 0
        stall_resets = 0        # 单分片本次调用的累计停滞重置预算；收到字节不补充
        net_down = False        # T24 断网等待态（局部标志去重，每事件一行）
        net_rounds = 0          # T24 断网轮询轮数（recover wait= 换算）
        async with sem:
            tripped = hooks.control(ctl, state)
            if tripped:
                raise tripped
            while True:
                if net_down:
                    # 断网等待：暂停一切计时；每轮先过 ctl（暂停/取消/
                    # 跳过同样一个轮询周期内生效，无不可取消阻塞），
                    # 再按 hooks.net_sleep 轮询；恢复后丢弃旧迭代器从 off
                    # 重下——不消耗分片重置次数、不消耗 T22 重试预算。
                    tripped = hooks.control(ctl, state)
                    if tripped:
                        raise tripped
                    await hooks.net_sleep(policy.net_poll_seconds)
                    net_rounds += 1
                    if not hooks.is_connected(client):
                        continue
                    net_down = False
                    hooks.net_log(f"id={msg.id} part={idx} recover=1 "
                             f"wait={net_rounds * policy.net_poll_seconds:g}")
                    if mon:
                        await mon.set_phase("downloading", "")
                # 每次（首取/断网恢复/停滞重置）重新取迭代器：从 off 起步
                it = client.iter_download(
                    msg.media, offset=off,
                    request_size=512 * 1024, file_size=size
                ).__aiter__()
                complete = False
                if mon:
                    # Every new iterator starts from the shard's original
                    # offset, so discard progress from the previous attempt.
                    await mon.set_part_progress(
                        key, progress_generation, idx, 0)
                # Each shard owns a separate handle; writes and durability
                # barriers run in worker threads. Cancellation drains the
                # current write before the handle is closed.
                stream = await run_blocking(
                    open, work, "r+b",
                    cancel_cleanup=lambda opened: opened.close())
                try:
                    await run_blocking(stream.seek, off)
                    got = 0
                    while True:
                        tripped = hooks.control(ctl, state)
                        if tripped:
                            raise tripped
                        try:
                            chunk = await _await_shard_read(
                                it, policy.stall_seconds, hooks.shard_wait_for,
                                lambda: hooks.control(ctl, state),
                            )
                        except StopAsyncIteration:
                            if got < ln:
                                raise IOError(f"分片 {idx} 不完整")
                            complete = True
                            break
                        except asyncio.TimeoutError:
                            if not hooks.is_connected(client):
                                if not net_down:
                                    net_down = True
                                    net_rounds = 0
                                    hooks.net_log(
                                        f"id={msg.id} part={idx} down=1")
                                    if mon:
                                        await mon.set_phase(
                                            "downloading",
                                            "网络断开，等待自动恢复")
                                break
                            stall_resets += 1
                            if stall_resets > policy.shard_reset_max:
                                hooks.shard_log(
                                    f"id={msg.id} part={idx} giveup=1 "
                                    f"reset={policy.shard_reset_max} reason=stall")
                                raise ShardResetExhausted(msg.id, idx)
                            wait = hooks.stall_delay(stall_resets)
                            tripped = hooks.control(ctl, state)
                            if tripped:
                                raise tripped
                            hooks.shard_log(
                                f"id={msg.id} part={idx} "
                                f"reset={stall_resets}/{policy.shard_reset_max} "
                                f"reason=stall wait={wait:.3f}")
                            await hooks.shard_sleep(wait)
                            tripped = hooks.control(ctl, state)
                            if tripped:
                                raise tripped
                            break
                        take = min(len(chunk), ln - got)
                        if take > 0:
                            await run_blocking(write_all, stream, chunk[:take])
                            got += take
                            if mon:
                                await mon.set_part_progress(
                                    key, progress_generation, idx, got)
                        if got >= ln:
                            complete = True
                            break
                    if complete:
                        # A completion marker must never outrun durable data.
                        await run_blocking(flush_and_fsync, stream)
                finally:
                    try:
                        await _close_shard_iterator(it)
                    finally:
                        await run_blocking(stream.close)
                if net_down:
                    continue            # 外层 while 头：断网轮询等待
                if complete:
                    break               # 分片取满，收尾
                # 停滞重置分支：got < ln 且非断网 → 外层循环重新取迭代器
            if got < ln:
                raise IOError(f"分片 {idx} 不完整")
            # Commit the durable marker before the next worker takes the slot.
            marker = hooks.marker_payload(manifest, idx, off, ln)
            if verify_parts:
                marker["sha256"] = await run_blocking(_part_digest, work, off, ln)
            await run_blocking(hooks.write_resume_json, mark, marker)
            completed_parts.add(idx)

    # Keep explicit ownership of every shard task. asyncio.gather() propagates
    # the first child exception but does not cancel its siblings; without this
    # cleanup, another shard can keep writing to the temporary file while the
    # caller retries, removes, or otherwise cleans up the download.
    workers = []
    try:
        for idx, (off, ln) in enumerate(ranges):
            workers.append(asyncio.create_task(grab(off, ln, idx)))
        await asyncio.gather(*workers)
    except BaseException:
        # Control exceptions (pause/skip/remove/abort), child cancellation,
        # and parent cancellation must all stop every worker before returning.
        for worker in workers:
            if not worker.done():
                worker.cancel()

        if workers:
            cleanup = asyncio.gather(*workers, return_exceptions=True)
            cleanup_cancel = None
            while not cleanup.done():
                try:
                    # Shield the drain operation so a repeated cancellation
                    # cannot leave a worker running against the same .dl file.
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError as exc:
                    cleanup_cancel = exc
            cleanup.result()
            if mon:
                # Only durable completed markers survive a stopped attempt;
                # incomplete ranges are restarted from their original offset.
                await mon.reset_parts_to_completed(
                    key, progress_generation, completed_parts)
            if cleanup_cancel is not None:
                raise cleanup_cancel
        raise
    await run_blocking(_validate_temp_file, work, size)
    if verify_parts:
        tripped = hooks.control(ctl, state)
        if tripped:
            raise tripped
        await run_blocking(hooks.validate_target, target, item, state)
    # Post-process the private staging file before the no-replace publish.
    # Never rewrite the final target after it becomes visible to other actors.
    try:
        await hooks.faststart(work)
    except Exception:
        pass
    published = await run_blocking(
        hooks.publish, work, target,
        return_on_cancel_if=lambda result: result is True)
    if not published:
        raise DeterministicDownloadError(
            "下载期间目标文件被其他操作创建，未覆盖原文件")
    await run_blocking(
        _remove_resume_artifacts, work, len(ranges), hooks,
        return_on_cancel_if=lambda _result: published)


async def _await_shard_read(iterator, timeout, wait_for, control):
    """Observe controls while a Telegram read is stalled, without resetting its timeout."""
    async def read():
        return await iterator.__anext__()

    async def bounded_read():
        return await wait_for(read(), timeout=timeout)

    pending = asyncio.create_task(bounded_read())
    try:
        while not pending.done():
            tripped = control()
            if tripped:
                raise tripped
            await asyncio.wait((pending,), timeout=0.2)
        tripped = control()
        if tripped:
            raise tripped
        return pending.result()
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


async def _close_shard_iterator(iterator):
    close = getattr(iterator, "aclose", None) or getattr(iterator, "close", None)
    if close is not None:
        try:
            await close()
        except Exception:
            # Close must not turn a completed read or a user pause into a retry.
            pass


def _remove_temp_file(path):
    remove_file(path)


def _validate_temp_file(path, expected_size):
    if taskport.is_reparse_point(path) or not os.path.isfile(path):
        raise IOError("下载临时文件缺失或类型异常")
    if expected_size and os.path.getsize(path) != expected_size:
        raise IOError("最终文件大小不符")


async def simple_download(client, item, target, ctl, state=None, *,
                          policy: TransferPolicy, hooks: TransferHooks):
    """Small/unknown-size download via streamed chunks and off-loop file writes."""
    target = await run_blocking(hooks.validate_target, target, item, state)
    msg = item["msg"]
    key = (item.get("src", policy.default_source), msg.id)
    mon = state["monitor"] if state else None
    loop = asyncio.get_running_loop()
    expected_size = int(item.get("size") or 0)

    if mon:
        await mon.start(key)
    temp_target = await run_blocking(
        hooks.new_temp, target, cancel_cleanup=_remove_temp_file)

    async def stream_to_temp():
        stream = await run_blocking(
            open, temp_target, "wb",
            cancel_cleanup=lambda opened: opened.close())
        try:
            iterator = client.iter_download(
                msg.media, request_size=512 * 1024,
                file_size=expected_size or None)
            async for chunk in iterator:
                tripped = hooks.control(ctl, state)
                if tripped:
                    raise tripped
                data = bytes(chunk)
                if not data:
                    continue
                await run_blocking(write_all, stream, data)
                if mon:
                    await mon.add(key, len(data))
            await run_blocking(flush_and_fsync, stream)
        finally:
            await run_blocking(stream.close)

    async def pump():
        await run_blocking(hooks.validate_target, target, item, state)
        if await run_blocking(taskport.is_reparse_point, temp_target):
            raise DeterministicDownloadError(
                "下载临时文件被替换为符号链接，已拒绝写入")
        task = asyncio.create_task(stream_to_temp())
        deadline = loop.time() + policy.simple_timeout_seconds
        net_down = False
        net_rounds = 0
        try:
            while not task.done():
                tripped = hooks.control(ctl, state)
                if tripped:
                    raise tripped
                if not hooks.is_connected(client):
                    if not net_down:
                        net_down = True
                        net_rounds = 0
                        hooks.net_log(f"id={msg.id} part=- down=1")
                        if mon:
                            await mon.set_phase(
                                "downloading", "网络断开，等待自动恢复")
                    deadline += policy.net_poll_seconds
                    await hooks.net_sleep(policy.net_poll_seconds)
                    net_rounds += 1
                    continue
                if net_down:
                    net_down = False
                    hooks.net_log(f"id={msg.id} part=- recover=1 "
                             f"wait={net_rounds * policy.net_poll_seconds:g}")
                    if mon:
                        await mon.set_phase("downloading", "")
                if loop.time() >= deadline:
                    raise TimeoutError(
                        f"simple 下载超时（{policy.simple_timeout_seconds}s）")
                await asyncio.sleep(0.2)
            task.result()
        except BaseException:
            if not task.done():
                task.cancel()
            cleanup = asyncio.gather(task, return_exceptions=True)
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
            cleanup.result()
            raise

    published = False
    try:
        await pump()
        await run_blocking(_validate_temp_file, temp_target, expected_size)
        try:
            await hooks.faststart(temp_target)
        except Exception:
            pass
        await run_blocking(hooks.validate_target, target, item, state)
        published = await run_blocking(
            hooks.publish, temp_target, target,
            return_on_cancel_if=lambda result: result is True)
        if not published:
            raise DeterministicDownloadError(
                "下载期间目标文件被其他操作创建，未覆盖原文件")
    finally:
        await run_blocking(
            _remove_temp_file, temp_target,
            return_on_cancel_if=lambda _result: published)
