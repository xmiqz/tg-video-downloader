"""Terminal-only presentation helpers for the download application."""
import asyncio
import os
import sys


async def translate_keys(sess, keys):
    while True:
        if keys.abort.is_set():
            keys.abort.clear()
            # T57 根因 B（TUI 同修）：中止同步置 wake，唤起被
            # wake.wait() 挂住的调度器进入循环顶取消全套
            sess.abort.set()
            if sess.wake is not None:
                sess.wake.set()
        if keys.skip.is_set():
            keys.skip.clear()
            if sess.ctls:
                next(iter(sess.ctls.values())).skip.set()
        if keys.pause.is_set():
            keys.pause.clear()
            if sess.ctls:
                next(iter(sess.ctls.values())).pause.set()
        if keys.remove.is_set():
            keys.remove.clear()
            if sess.ctls:
                next(iter(sess.ctls.values())).cancel.set()
        if keys.resume.is_set():
            keys.resume.clear()
            if sess.paused:
                sess._begin_resume(next(iter(sess.paused)))
        await asyncio.sleep(0.15)


def show_summary(sess, task, folder, counters, status, vt, *, task_counts, paint, red):
    # 收尾：清掉面板，打印纯文本汇总
    if vt:
        sys.stdout.write("\033[H\033[J")
        sys.stdout.flush()
    else:
        os.system("cls" if os.name == "nt" else "clear")

    c = task_counts(task)
    print("=" * 50)
    print(
        f"本次：新下载 {counters['ok']} | 手动跳过 {counters['skipped']} "
        f"| 已存在 {counters['exists']} | 失败 {counters['fail']}"
    )
    bits = []
    if c["failed"]:
        bits.append(f"失败 {c['failed']}")
    if sess.abort.is_set():
        bits.append("已中止（未完成视频可随时继续）")
    if status == "error":
        # 错误文案醒目（red；管道下 USE_COLOR=False 时退化为纯文本）
        bits.append(paint(f"发生错误：{sess.fatal_error}", red))
    tail = "，" + "，".join(bits) if bits else ""
    print(f"任务总进度：{c['finished']}/{c['total']} 完成{tail}")
    print(f"保存位置：{folder}")
    print("=" * 50)
