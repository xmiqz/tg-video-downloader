"""Queue arbitration and worker lifecycle, independent of presentation and storage."""
import asyncio
import time


async def drain_transfers(sess, feeder_task):
    """Keep the session reserved until all writers and the reader have exited."""
    pending = list(sess.tasks.values())
    if feeder_task is not None:
        pending.append(feeder_task)
    if not pending:
        return
    for child in pending:
        if not child.done() and not child.cancelling():
            child.cancel()
    joined = asyncio.gather(*pending, return_exceptions=True)
    # Another cancel must not interrupt a writer's asynchronous cleanup.
    cancelled = False
    while not joined.done():
        try:
            await asyncio.shield(joined)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError


async def schedule(sess, sem, worker, *, feeder_task, feeder_done, record_key):
    while True:
        if sess.abort.is_set():
            await drain_transfers(sess, feeder_task)
            return
        if sess.breaker_until > time.monotonic() or sess.breaker_hold:
            if not await sess.await_breaker():
                continue
        if sess.resume_q or sess.queue:
            # T57 根因 B：sem.acquire 改为与任务级 abort 竞争等待。
            # 槽位被在途条目占满时 abort 能立即抢占（原 await
            # sem.acquire() 只能等某 worker 结束释放槽位，取消要等
            # 空闲时最长整文件下完）；acquire 与 abort 同拍竞态到达
            # 时归还冗余 permit，信号量平衡不破坏。
            acq = asyncio.ensure_future(sem.acquire())
            abt = asyncio.ensure_future(sess.abort.wait())
            try:
                await asyncio.wait({acq, abt},
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                if not acq.done():
                    acq.cancel()
                abt.cancel()
            if sess.abort.is_set():
                if acq.done():
                    # 竞态：槽位与 abort 同时到达，释放未用槽位
                    sem.release()
                continue
            rec = (sess.resume_q.popleft() if sess.resume_q
                   else sess.queue.popleft())
            sess.tasks[record_key(rec)] = asyncio.create_task(
                worker(rec)
            )
        else:
            sess.tasks = {
                k: t for k, t in sess.tasks.items() if not t.done()
            }
            # 队列暂时空了：工作任务全落定且消息也全部读取完才结束；
            # 否则等 feeder 取下一批或有其他唤醒。
            # 还有「已暂停」条目时不得收场：会话一旦结束就会落终态墓碑、
            # 3 秒后从「下载中」列表消失（用户实测「暂停一会就不在列表」），
            # 且 Resume 需要 live 会话才走得通。留会话挂起等 wake。
            if not sess.tasks and feeder_done() and not sess.paused:
                return
            sess.wake.clear()
            await sess.wake.wait()
