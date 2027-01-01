"""Telegram task message retrieval and reference refresh, with storage callbacks."""
from tvd_models import Task, SessionSnapshot, transition_item

import asyncio
import re
from dataclasses import dataclass
from typing import Callable

from telethon.errors import FloodPremiumWaitError

from tvd_download_errors import DeterministicDownloadError


_PUBLIC_MESSAGE_LINK = re.compile(
    r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})/[0-9]+/?(?:[?#].*)?",
    re.IGNORECASE,
)


def _saved_channel_peer(channel):
    # Older tasks keep the input permalink as their channel identity. Resolve
    # the peer by username, but never rewrite the persisted identity used by
    # resumable downloads or infer a peer from private/invite links.
    value = str(channel or "").strip()
    match = _PUBLIC_MESSAGE_LINK.fullmatch(value)
    if match and match.group(1).lower() not in {"joinchat", "share"}:
        return match.group(1)
    named = re.fullmatch(r"@?([A-Za-z0-9_]{4,})/[0-9]+", value)
    return named.group(1) if named else channel


@dataclass(frozen=True)
class MessageHooks:
    get_discuss_entity: Callable
    find_item: Callable
    save_task: Callable
    doc_duration: Callable
    pull_records: Callable


async def refresh_record(client, sess, item, *, hooks, src_channel, src_comment, flood_error):
    """file_reference 过期刷新：按条目来源重取该条消息并**原地**更新
    item/rec 的 msg/doc/size（sess.records 与队列中的是同一对象引用），
    任务清单持久条目 size 同步（make_task_item 字段集不变，无 phase 键）。
    T22：消息已删除/无文档/评论组不可用按确定性错误抛
    DeterministicDownloadError（原 RuntimeError，消息文本保留）。返回新 msg。"""
    task = sess.task
    src = item.get("src") or src_channel
    if src not in (src_channel, src_comment):
        raise DeterministicDownloadError("未知消息来源，无法安全刷新引用")
    key = (src, item["msg"].id)
    raw_client = getattr(client, "_client", client)
    ent_key = (id(raw_client), src)

    async def _resolve_entity():
        chan = await client.get_entity(_saved_channel_peer(task["channel"]))
        if src == src_channel:
            return chan
        disc = await hooks.get_discuss_entity(client, chan)
        if disc is None:
            # T22：评论组不可用=永久无效（重试无意义）
            raise DeterministicDownloadError("评论组不可用，无法刷新引用")
        return disc

    ent = sess.entities.get(ent_key)
    if ent is None:
        ent = await _resolve_entity()
        sess.entities[ent_key] = ent
    try:
        m = await client.get_messages(ent, ids=item["msg"].id)
    except Exception as exc:
        if type(exc).__name__ != "ChannelInvalidError":
            raise
        sess.entities.pop(ent_key, None)
        ent = await _resolve_entity()
        sess.entities[ent_key] = ent
        m = await client.get_messages(ent, ids=item["msg"].id)
    if isinstance(m, list):
        m = m[0] if m else None
    if m is None or not getattr(m, "document", None):
        # T22：消息已删除/无文档=永久无效（重试无意义）
        raise DeterministicDownloadError(f"#{item['msg'].id} 消息已删除或无文档")
    new_size = getattr(m.document, "size", 0) or item["size"]
    item["msg"] = m
    item["doc"] = m.document
    item["size"] = new_size
    rec = sess.records.get(key)
    if rec is not None and rec is not item:
        rec["msg"] = m
        rec["doc"] = m.document
        rec["size"] = new_size
    mon = getattr(sess, "mon", None)
    if mon is not None:
        await mon.fill(item)
    ti = hooks.find_item(task, key)
    if ti is not None and new_size and ti.get("size") != new_size:
        ti["size"] = new_size
        hooks.save_task(task)
    return m


async def enrich_task_items(client, task, *, hooks, src_channel, src_comment, flood_error, commit=None):
    """从 Telegram 拉取全部条目消息，补全旧任务缺失的 text/duration。"""
    entity = await client.get_entity(_saved_channel_peer(task["channel"]))
    groups = {src_channel: [], src_comment: []}
    for ti in task["items"]:
        src = ti.get("src") or src_channel
        if src in groups:
            groups[src].append(ti)
    remote = {}

    async def pull(ent, items, src):
        ids = [ti["msg"] for ti in items]
        for i in range(0, len(ids), 100):
            msgs = await client.get_messages(ent, ids=ids[i:i + 100])
            for m in msgs:
                if m is not None:
                    remote[(src, m.id)] = m

    if groups.get(src_channel):
        await pull(entity, groups[src_channel], src_channel)
    if groups.get(src_comment):
        discuss = await hooks.get_discuss_entity(client, entity)
        if discuss is not None:
            await pull(discuss, groups[src_comment], src_comment)

    def apply(current):
        return _fill_missing(current, remote, src_channel, hooks)

    if commit is not None:
        commit(task, apply)
    elif apply(task):
        hooks.save_task(task, force=True)


def _fill_missing(task, remote, src_channel, hooks):
    changed = False
    for ti in task["items"]:
        m = remote.get((ti.get("src") or src_channel, ti["msg"]))
        if m is None:
            continue
        if not ti.get("text"):
            txt = getattr(m, "message", "") or ""
            if txt:
                ti["text"] = txt
                changed = True
        if not ti.get("duration") and getattr(m, "document", None):
            dur = hooks.doc_duration(m.document)
            if dur:
                ti["duration"] = dur
                changed = True
    return changed


async def pull_records(client, task, statuses, progress=None, mon=None, *, hooks, src_channel, src_comment, flood_error):
    """续传/重试专用的分批拉取生成器：按清单消息ID逐批从服务器取消息，
    每取完一批就 yield 该批记录（保持清单顺序），供"边读边下"使用——
    不必等全部消息取完才开始下载（大清单在网络抖动/限流时可达十几分钟）。

    - 服务器上已删除/不可访问的条目标记 failed，不出现在结果里
    - 单批失败自动重试（连接错误退避；FloodWait 按服务器要求等待）
    progress(done, total, note=None)：每批结束回调（TUI/GUI 展示进度）
    mon：T49 传入时 FloodWait 走 mon.enter_flood（阶段可见+倒计时+
    取消跟随 feeder 任务）；缺省保持旧行为（纯 sleep）。
    """
    wanted = [ti for ti in task["items"] if ti["status"] in statuses]

    async def pull_with_wait(operation, *, retry_network=False):
        # A Telegram-directed cooldown is not a network failure; keep its
        # own finite budget without consuming any of the four I/O attempts.
        transient_attempt = 0
        server_waits = 0
        while True:
            try:
                return await operation()
            except (flood_error, FloodPremiumWaitError) as exc:
                if server_waits >= 4:
                    raise
                server_waits += 1
                if progress:
                    progress(0, len(wanted),
                             f"\u670d\u52a1\u5668\u9650\u6d41\uff0c\u7b49\u5f85 {exc.seconds}s \u2026")
                if mon is not None:
                    await mon.enter_flood(exc.seconds, "fetching")
                else:
                    await asyncio.sleep(exc.seconds + 1)
            except Exception:
                transient_attempt += 1
                if not retry_network or transient_attempt >= 4:
                    raise
                await asyncio.sleep(2 * transient_attempt)

    peer = _saved_channel_peer(task["channel"])
    entity = await pull_with_wait(lambda: client.get_entity(peer))

    groups = {src_channel: [], src_comment: []}
    rejected = 0
    for ti in wanted:
        src = ti.get("src") or src_channel
        if src not in groups:
            # Keep the original source for inspection. Never guess a peer
            # for an unknown source, or abort unrelated valid items.
            if ti["status"] in ("pending", "failed", "skipped"):
                transition_item(ti, "failed", cause="fetch")
            ti["error"] = "未知消息来源，无法安全下载；请检查原任务 JSON"
            rejected += 1
            continue
        if ti.get("src") == "":
            ti["src"] = src
        groups[src].append(ti)
    if rejected:
        hooks.save_task(task, force=True)
        if progress:
            progress(rejected, len(wanted), "已拒绝未知消息来源条目")
    discuss = None
    if groups[src_comment]:
        discuss = await pull_with_wait(lambda: hooks.get_discuss_entity(client, entity))

    dirty = False

    def make(ti, m, src):
        nonlocal dirty
        actual_size = m.document.size or ti["size"]
        # 消息确认可取，立即把状态重置为 pending 并清错，否则下载全程
        # 任务库仍把它算作失败
        if ti["status"] != "pending" or ti.get("error"):
            transition_item(ti, "pending", cause="fetch")
            ti.pop("error", None)
            dirty = True
        if actual_size and actual_size != ti.get("size"):
            ti["size"] = actual_size
        return {
            "msg": m, "doc": m.document,
            "size": actual_size,
            "name": ti["name"], "text": "", "matched": True,
            "src": src,
        }

    done = rejected
    for src, ent, items in (
        (src_channel, entity, groups[src_channel]),
        (src_comment, discuss, groups[src_comment]),
    ):
        if not items or ent is None:
            continue
        for i in range(0, len(items), 100):
            grp = items[i:i + 100]
            ids = [ti["msg"] for ti in grp]
            msgs = await pull_with_wait(
                lambda: client.get_messages(ent, ids=ids), retry_network=True)
            remote = {m.id: m for m in msgs if m is not None}
            batch_recs = []
            for ti in grp:
                m = remote.get(ti["msg"])
                if m is None or not m.document:
                    transition_item(ti, "failed", cause="fetch")
                    ti["error"] = "消息已删除或无权访问"
                    dirty = True
                    if progress:
                        progress(0, len(wanted),
                                 f"#{ti['msg']} 已不存在，标记为失败")
                    continue
                batch_recs.append(make(ti, m, src))
            if dirty:
                hooks.save_task(task, force=True)
            done += len(grp)
            if progress:
                progress(done, len(wanted))
            for rec in batch_recs:
                yield rec


async def fetch_records(client, task, statuses, *, hooks, src_channel, src_comment, flood_error):
    """一次性拉取（旧入口）：等效把 pull_records 全部收集为列表。"""
    return [r async for r in hooks.pull_records(client, task, statuses)]
