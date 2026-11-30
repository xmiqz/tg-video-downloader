"""Asynchronous shard and small-file transfer; independent of engine globals."""
import asyncio
import glob
import os
from dataclasses import dataclass
from typing import Callable

import taskport
from tvd_download_errors import DeterministicDownloadError
from tvd_retry import ShardResetExhausted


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


async def parallel_download(client, item, target, ctl, state=None, *,
                            policy: TransferPolicy, hooks: TransferHooks):
    """断点续传：完成的分片写带代次与身份的 .partN.done 标记；重试时只下
    当前 manifest 中尚未完成的分片（未完成分片从头覆盖重下）。
    ctl：ItemCtl（skip/pause/cancel），在每个断点检查。
    state：{'monitor': Monitor}，进度/速度全部上报到统一面板。
    进度按 manifest generation 和各分片当前有效字节数计算，不跨重置累加。
    """
    target = hooks.validate_target(target, item, state)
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
    manifest = hooks.prepare_resume(work, ranges, identity, size)

    # 只有与当前 manifest 完全匹配的分片标记才计入续传进度。
    completed_parts = set()
    part_sizes = [length for _, length in ranges]
    # Manifest generation identifies durable markers; this unique token
    # identifies only this in-memory progress run.
    progress_generation = object()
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
        i = int(token)
        off, ln = ranges[i]
        expected = hooks.marker_payload(manifest, i, off, ln)
        if hooks.read_resume_json(mark) == expected:
            completed_parts.add(i)
        else:
            hooks.remove_resume_file(mark)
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
                # 独立文件句柄，直写到本分片的字节区间
                with open(work, "r+b") as f:
                    f.seek(off)
                    got = 0
                    while True:
                        tripped = hooks.control(ctl, state)
                        if tripped:
                            raise tripped
                        try:
                            chunk = await hooks.shard_wait_for(
                                it.__anext__(), timeout=policy.stall_seconds
                            )
                        except StopAsyncIteration:
                            if got < ln:
                                raise IOError(f"分片 {idx} 不完整")
                            complete = True
                            break
                        except asyncio.TimeoutError:
                            # T24 超时分流：先探测连通性；FloodWait 路径
                            # 不在此（T22 原链，互不交叉）
                            if not hooks.is_connected(client):
                                # 断网：进入有界轮询等待（事件去重，
                                # 不消耗重置次数）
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
                            # 连通正常：分片停滞重置（取消/丢弃旧迭代器）
                            stall_resets += 1
                            if stall_resets > policy.shard_reset_max:
                                hooks.shard_log(
                                    f"id={msg.id} part={idx} giveup=1 "
                                    f"reset={policy.shard_reset_max} reason=stall")
                                raise ShardResetExhausted(msg.id, idx)
                            wait = hooks.stall_delay(stall_resets)
                            # 退避前后各查一次控制/中止：暂停、跳过、
                            # 取消与任务级 abort 都不得被等待吞掉。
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
                            f.write(chunk[:take])
                            got += take
                            # 新字节只更新当前迭代器进度，不补充本分片的
                            # 累计停滞重置预算；重建迭代器仍从分片起点重下。
                            if mon:
                                await mon.set_part_progress(
                                    key, progress_generation, idx, got)
                        if got >= ln:
                            complete = True
                            break
                    if complete:
                        # A completion marker must never outrun the shard data.
                        f.flush()
                        os.fsync(f.fileno())
                if net_down:
                    continue            # 外层 while 头：断网轮询等待
                if complete:
                    break               # 分片取满，收尾
                # 停滞重置分支：got < ln 且非断网 → 外层循环重新取迭代器
        if got < ln:
            raise IOError(f"分片 {idx} 不完整")
        # 只有分片数据 flush+fsync 成功后才持久化带代次的完成记录。
        hooks.write_resume_json(
            mark, hooks.marker_payload(manifest, idx, off, ln))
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
    if os.path.getsize(work) != size:
        raise IOError("最终文件大小不符")
    # Post-process the private staging file before the no-replace publish.
    # Never rewrite the final target after it becomes visible to other actors.
    try:
        await hooks.faststart(work)
    except Exception:
        pass
    if not hooks.publish(work, target):
        raise DeterministicDownloadError(
            "下载期间目标文件被其他操作创建，未覆盖原文件")
    for i in range(len(ranges)):
        hooks.remove_resume_file(f"{work}.part{i}.done")
    hooks.remove_resume_file(work + ".meta")


async def simple_download(client, item, target, ctl, state=None, *,
                            policy: TransferPolicy, hooks: TransferHooks):
    """Small/unknown-size download to a unique temp file, then no-clobber publish."""
    target = hooks.validate_target(target, item, state)
    msg = item["msg"]
    key = (item.get("src", policy.default_source), msg.id)
    mon = state["monitor"] if state else None
    loop = asyncio.get_running_loop()
    prev = [0]

    if mon:
        await mon.start(key)
    # Allocate only after the monitor's first await, so cancellation there
    # cannot strand an empty staging file outside the cleanup scope.
    temp_target = hooks.new_temp(target)

    def prog(cur, total):
        delta = cur - prev[0]
        prev[0] = cur
        if mon and delta > 0:
            asyncio.run_coroutine_threadsafe(mon.add(key, delta), loop)

    async def pump():
        # Validate the final name immediately before handing the unique temp
        # path to Telethon. Never let the client open the user's final target.
        hooks.validate_target(target, item, state)
        if taskport.is_reparse_point(temp_target):
            raise DeterministicDownloadError(
                "下载临时文件被替换为符号链接，已拒绝写入")
        task = asyncio.create_task(
            client.download_media(msg, file=temp_target,
                                  progress_callback=prog)
        )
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
            # The download coroutine is a child task. A caller cancellation
            # while pump() is sleeping does not cancel it automatically.
            # Cancel and drain it before simple_download's finally removes
            # the staging path, including when the child has async cleanup.
            if not task.done():
                task.cancel()
            cleanup = asyncio.gather(task, return_exceptions=True)
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    # Repeated cancellation must not detach the writer.
                    continue
            cleanup.result()
            raise

    try:
        await pump()
        if taskport.is_reparse_point(temp_target) or not os.path.isfile(temp_target):
            raise IOError("下载临时文件缺失或类型异常")
        expected_size = int(item.get("size") or 0)
        if expected_size and os.path.getsize(temp_target) != expected_size:
            raise IOError("最终文件大小不符")
        # Post-process the private staging file before the no-replace publish.
        try:
            await hooks.faststart(temp_target)
        except Exception:
            pass
        hooks.validate_target(target, item, state)
        if not hooks.publish(temp_target, target):
            raise DeterministicDownloadError(
                "下载期间目标文件被其他操作创建，未覆盖原文件")
    finally:
        try:
            os.remove(temp_target)
        except FileNotFoundError:
            pass
        except OSError:
            pass
