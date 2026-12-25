"""Telegram channel/comment search and streaming result assembly."""
import asyncio
import bisect
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

from tvd_search_filters import _document_duration, _duration_in_range


@dataclass(frozen=True)
class SearchPolicy:
    max_local_scan: int
    hard_scan_cap: int
    enrich_batch_size: int
    enrich_max_batches: int
    album_id_window: int
    ref_text_max_chars: int
    stream_flush_items: int
    stream_flush_secs: float
    src_channel: str
    src_comment: str


@dataclass(frozen=True)
class SearchHooks:
    pick_filename: Callable
    advanced_match: Callable
    parse_date: Callable
    date_in_range: Callable
    parse_keywords: Callable
    is_video_message: Callable
    make_record: Callable
    peer_key: Callable
    clip_ref_text: Callable
    pull_ids_retry: Callable
    search_ref_matches: Callable
    get_discuss_entity: Callable
    search_videos_stream: Callable
    search_videos: Callable


async def get_discuss_entity(client, entity):
    """取频道关联的讨论组（评论区），无则 None"""
    try:
        from telethon.tl.functions.channels import GetFullChannelRequest
        full = await client(GetFullChannelRequest(channel=entity))
        lid = getattr(full.full_chat, "linked_chat_id", None)
        if not lid:
            return None
        return await client.get_entity(lid)
    except Exception:
        return None


def make_record(msg, src, *, pick_filename):
    """消息 → 统一视频记录。match_in 默认 self：引用/相册/转发来源
    命中的记录由 search_videos 补抓流程覆写（gui permalink 直抓等
    旧调用点拿到默认值即可，消费方一律 .get）。"""
    doc = msg.document
    return {
        "msg": msg, "doc": doc, "size": doc.size or 0,
        "name": pick_filename(doc, msg.id),
        "text": msg.message or "", "matched": True, "src": src,
        "match_in": "self",
    }


def _peer_key(peer):
    """reply_to_peer_id 等 peer 对象 → ('PeerChannel', id) 形式的可比较键。

    Telethon 1.45 里频道/超级群组是 PeerChannel、小群组是 PeerChat；
    一律 getattr 防护（story 回复头等取不到就返回 None），不假设类型。
    """
    if peer is None:
        return None
    name = type(peer).__name__
    for attr in ("channel_id", "chat_id", "user_id"):
        v = getattr(peer, attr, None)
        if isinstance(v, int):
            return (name, v)
    return None


def _clip_ref_text(text, *, max_chars):
    """外部命中文本 → 展示片段：空白压成单空格，超 max_chars
    字符截断后追加省略号（省略号在长度上限之外）。"""
    s = re.sub(r"\s+", " ", text or "").strip()
    if len(s) > max_chars:
        return s[:max_chars] + "…"
    return s


async def _pull_ids_retry(client, ent, chunk, *, flood_error):
    """T47：批量补抓一批消息 id（重试/退避照抄 pull_records.pull_batch）。

    FloodWaitError 按秒等待；其它异常 2/4/6s 退避；4 次仍失败视为该批
    未取到（返回 None 继续后续批次），不把异常抛出 search_videos。
    """
    for attempt in range(4):
        try:
            return await client.get_messages(ent, ids=chunk)
        except flood_error as e:
            await asyncio.sleep(e.seconds + 1)
        except Exception:
            if attempt == 3:
                return None
            await asyncio.sleep(2 * (attempt + 1))
    return None


async def _search_ref_matches(client, pending, entity, discuss, pools,
                               terms, mode, excludes, raw, cancel=None,
                               *, max_batches, policy, hooks):
    """T47：为"自身文本未命中"的候选补全外部文本并二次匹配。

    外部文本三桶（self 桶已在 search_videos 主循环判定）：
      reply  被引用消息文本。entity 选择：{channel, discuss} 的
              peer_id→entity 映射按 reply_to_peer_id 定位（评论区评论
              回复频道帖的情形落到 channel entity）；无法判别时用候选
              自身 scope 的 entity 兜底。reply_to.quote_text 零请求兜底。
      album  同 grouped_id 相册组消息文本。本地池零成本先取；不足时按
              候选 id 近邻窗口（policy.album_id_window）批量补抓，取回后按
              grouped_id 相等严格配对，近邻但不同组的绝不关联。
      fwd    弱权重补充：fwd_from.from_name / fwd_from.post_author /
              m.post_author 非空去重，零额外请求。

    匹配规则：对文本集中每一条文本分别调用一次未改动的
    advanced_match，任一命中即候选命中；排除词在同一条文本内否决；
    命中桶优先级 reply > album > fwd；album 桶取同组消息 id 最小者的
    命中文本。只补抓一跳：取回消息不再递归解析。

    批量与缓存：先把全部待补候选的目标 id 汇总（跨候选去重、剔除
    池内已有、剔除候选自身 id），按 entity 分组、id 升序，每
    policy.enrich_batch_size 个一批 get_messages；max_batches 批次预算
    （缺省 policy.enrich_max_batches；search_videos_stream 按扫描窗口联动放大）
    耗尽即停（truncated），取回消息全部入池供同批其它候选复用。

    T48 起改为异步生成器（消费方：search_videos_stream）：
      - 每批补抓入池后 yield {"kind":"batch","truncated":..,"batches":..,
        "fetched":..}，供流式消费方对当前池做增量三桶匹配并下发；
      - 末尾 yield {"kind":"records","records":..,"stats":..}，
        records/stats 与 T47 同步返回版逐值同口径（统计不受生成器化影响）；
      - cancel（任何带同步 is_set() 的对象）：每批发请求前轮询，置位后
        不再发新请求、跳过阶段 3 纯 CPU 匹配并直接收尾（stats 含
        "cancelled":True，仅供流式消费方丢弃结果用）。

    引数：
      pending  [(msg, src)]：已过体积/日期过滤、terms 非空且自身文本
                未命中的候选；
      pools    {entity_id: {mid: msg}}：本地池消息（本函数向其追加
                补抓取回的消息作为缓存）；
      cancel   可选取消令牌；None 表示不可取消（T47 薄包装路径恒 None）。
    """
    ent_of = {policy.src_channel: entity, policy.src_comment: discuss or entity}

    def _fallback_ent(src):
        return ent_of.get(src) or entity

    # peer_id → entity 映射：频道与讨论组两个 entity（同 id 双登记
    # PeerChannel/PeerChat，覆盖讨论组被建模成任一形态的夹具）
    entity_map = {}
    for _ent in (entity, discuss):
        _eid = getattr(_ent, "id", None) if _ent is not None else None
        if _eid is None:
            continue
        entity_map[("PeerChannel", _eid)] = _ent
        entity_map[("PeerChat", _eid)] = _ent

    # 相册组索引：ent_id → grouped_id → [msg]（取回的消息同样登记）
    gidx = {}

    def _gidx_add(eid, m):
        g = getattr(m, "grouped_id", None)
        if not isinstance(g, int):
            return
        gidx.setdefault(eid, {}).setdefault(g, []).append(m)

    for _eid, _pool in pools.items():
        for _m in _pool.values():
            _gidx_add(_eid, _m)

    def _reply_target(m, src):
        """返回 (目标 entity, 目标 entity id, 目标消息 id)；无则 (None,)*3"""
        reply_to = getattr(m, "reply_to", None)
        rid = getattr(reply_to, "reply_to_msg_id", None)
        if not rid:
            return None, None, None
        pk = hooks.peer_key(getattr(reply_to, "reply_to_peer_id", None))
        ent_t = entity_map.get(pk) if pk else None
        if ent_t is None:
            ent_t = _fallback_ent(src)
        return ent_t, getattr(ent_t, "id", None), rid

    # ---- 阶段 1：汇总待补抓 id（跨候选去重、剔除池内已有/候选自身）----
    needed = set()   # 需要取文本的外部消息 key（ent_id, mid）——缓存命中口径
    plan = {}        # ent_id → set(需补抓的 mid)
    plan_ent = {}    # ent_id → entity 对象
    for m, src in pending:
        eid = getattr(_fallback_ent(src), "id", None)
        pool = pools.setdefault(eid, {})
        _ent_t, _teid, _rid = _reply_target(m, src)
        if _rid is not None:
            needed.add((_teid, _rid))
            if _rid not in pools.setdefault(_teid, {}):
                plan.setdefault(_teid, set()).add(_rid)
                plan_ent.setdefault(_teid, _ent_t)
        if getattr(m, "grouped_id", None) is not None:
            for _sib in gidx.get(eid, {}).get(m.grouped_id, ()):
                if _sib.id != m.id:
                    needed.add((eid, _sib.id))
            base = max(1, m.id - policy.album_id_window)
            for wid in range(base, m.id + policy.album_id_window + 1):
                if wid == m.id or wid in pool:
                    continue
                plan.setdefault(eid, set()).add(wid)
                plan_ent.setdefault(eid, _fallback_ent(src))

    # ---- 阶段 2：按 entity 分组、id 升序、policy.enrich_batch_size 一批补抓 ----
    # 补抓顺序固定：先频道后讨论组（entity/discuss 传入序），行为确定。
    order = []
    for _ent in (entity, discuss):
        _eid = getattr(_ent, "id", None) if _ent is not None else None
        if _eid in plan and _eid not in order:
            order.append(_eid)
    order += [e for e in plan if e not in order]

    batches = 0
    fetched = 0
    truncated = False
    cancelled = False
    for eid in order:
        ids = sorted(plan[eid])
        ent_t = plan_ent[eid]
        pool = pools.setdefault(eid, {})
        for i in range(0, len(ids), policy.enrich_batch_size):
            if batches >= max_batches:
                truncated = True
                break
            # T48 取消检查点：每批发请求前轮询（协作式，不用 task.cancel()）
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            chunk = ids[i:i + policy.enrich_batch_size]
            msgs = await hooks.pull_ids_retry(client, ent_t, chunk)
            batches += 1
            fetched += len(chunk)
            for mm in msgs or []:
                if mm is None:
                    continue
                mid = getattr(mm, "id", None)
                if mid is None:
                    continue
                pool[mid] = mm
                _gidx_add(eid, mm)
            # T48：本批已全部入池，交给流式消费方做增量三桶匹配/下发
            yield {"kind": "batch", "truncated": truncated,
                   "batches": batches, "fetched": fetched}
        if truncated or cancelled:
            # 截断/取消发生在"下一批发请求前"（无新批）：补发一帧状态
            # 事件让流式消费方能及时感知 truncated 粘滞位并停发新请求
            yield {"kind": "batch", "truncated": truncated,
                   "batches": batches, "fetched": fetched}
            break

    # ---- 阶段 3：文本集逐条调用 advanced_match（桶优先级 reply>album>fwd）----
    records = []
    if not cancelled:
        for m, src in pending:
            eid = getattr(_fallback_ent(src), "id", None)
            bucket = None
            ref_text = None

            # reply 桶：被引用消息文本在前，quote_text 零请求兜底在后
            _ent_t, _teid, _rid = _reply_target(m, src)
            reply_texts = []
            if _rid is not None:
                tm = pools.get(_teid, {}).get(_rid)
                if tm is not None:
                    reply_texts.append(getattr(tm, "message", "") or "")
            qt = getattr(getattr(m, "reply_to", None), "quote_text", None)
            if qt:
                reply_texts.append(qt)
            for t in reply_texts:
                if hooks.advanced_match(t, terms, mode, excludes, raw):
                    bucket, ref_text = "reply", t
                    break

            # album 桶：同组消息 id 升序，取 id 最小者的命中文本
            if bucket is None and getattr(m, "grouped_id", None) is not None:
                sibs = sorted(
                    (x for x in gidx.get(eid, {}).get(m.grouped_id, ())
                     if x.id != m.id),
                    key=lambda x: x.id)
                for x in sibs:
                    t = getattr(x, "message", "") or ""
                    if hooks.advanced_match(t, terms, mode, excludes, raw):
                        bucket, ref_text = "album", t
                        break

            # fwd 桶：转发来源/发帖署名（零额外请求，三值非空去重）
            if bucket is None:
                ff = getattr(m, "fwd_from", None)
                seen_fwd = set()
                for t in (getattr(ff, "from_name", None),
                          getattr(ff, "post_author", None),
                          getattr(m, "post_author", None)):
                    if isinstance(t, str) and t.strip() and t not in seen_fwd:
                        seen_fwd.add(t)
                        if hooks.advanced_match(t, terms, mode, excludes, raw):
                            bucket, ref_text = "fwd", t
                            break

            if bucket is None:
                continue
            rec = hooks.make_record(m, src)
            rec["match_in"] = bucket
            rec["ref_text"] = hooks.clip_ref_text(ref_text)
            records.append(rec)

    planned_keys = {(eid, i) for eid, s in plan.items() for i in s}
    stats = {
        "enrich_batches": batches,
        "enrich_fetched": fetched,
        "enrich_cache_hits": len(needed - planned_keys),
        "truncated": truncated,
        # T48 新增：取消标记（T47 同步消费路径不读该键，行为不变）
        "cancelled": cancelled,
    }
    yield {"kind": "records", "records": records, "stats": stats}


async def search_videos(client, entity, p, *, policy, hooks):
    """高级视频搜索（T48 起为流式内核的薄包装，签名/返回形态不变，
    TR-47.4 契约延续）。p 支持的键：

    query       原始查询串（逗号分词，词首 - 排除）
    mode        phrase/all/any/fuzzy/regex
    limit       结果上限
    min_mb/max_mb 体积区间
    min_duration/max_duration 视频时长区间（秒，含端点）
    date_from/date_to  日期区间 YYYY-MM-DD（含端点）
    scope       channel/comments/both
    sort        date/size
    deep_scan   可选（1/true）：无起始日期也放开到 policy.hard_scan_cap 深度扫描
    返回 (records, meta)。
    """
    final, meta = [], None
    async for ev in hooks.search_videos_stream(client, entity, p, cancel=None):
        if ev["kind"] == "done":
            final, meta = ev["records"], ev["meta"]
    return final, meta


async def search_videos_stream(client, entity, p, cancel=None, *, policy, hooks):
    """T48 大频道流式搜索内核（唯一搜索循环；薄包装/TUI/GUI 作业均消费它）。

    yield 三种事件（契约钉死）：
      {"kind": "progress", "phase": server_search|local_scan|enrich|filter,
       "scanned": int,        # 已过判定的候选消息条数（非视频/被滤也计），单调非降
       "matched": int,        # 截至此刻已确认命中（self+ref），单调非降
       "earliest": "YYYY-MM-DD" 或 "",   # 已判定消息中最早 m.date
       "truncated": bool,     # 补抓预算触顶后粘滞 True
       "capped": bool}        # 本地扫描触 scan_cap 为 True（dfrom 早停仍 False）
      {"kind": "items", "items": [record, ...]}   # 增量批（record 即 make_record 字典）
      {"kind": "done", "records": [...], "meta": {…13 键…}}

    任何事件都不携带百分比/total 字段（服务端 search= 总数未知，禁止假进度）。

    cancel：任何带同步 is_set() -> bool 的对象均可（threading.Event /
    asyncio.Event / 适配器），None 表示不可取消。取消只发生在协作检查点
    （server_search/local_scan 每条消息前、dfrom/cap 判定后；enrich 每批
    发请求前与返回后；filter 进入前），置位后在途单个请求可结束、之后不再
    发新请求，生成器直接 return（StopAsyncIteration），不抛异常、不发 done。

    items 与 limit 的不变量（防"行闪现后消失"）：
      - 脊线 newest→oldest 扫描；server_search 只入池不出 items；
        池内脊线未访问到的 id（server= 命中且早于停止位置）由 sweep 按
        同一判定补扫，候选集与 T47 完全相等；
      - sort=date 时即时下发需满足窗口条件：已确认命中中优先于本条的
        数量 + unknown pending 中优先于本条的数量 < limit（单实体脊线上
        与"emitted + newer_pending < limit"等价：此时无 hold 且全部
        已下发记录都更新；跨实体/带 ref 时该保守计数仍严格充分）。
        sort=size 一律 hold，filter 阶段一次下发；
      - 脊线上攒满 policy.stream_flush_items 条出一批；enrich 每批后增量出清；
        filter 阶段先出清残留、再把 final 中尚未下发的记录作为单个
        items 尾批补发，随后 yield done（Σitems 去重 == len(done.records)）。
    """
    # ---- 参数解析（与 T47 search_videos 逐行同口径）----
    query = p.get("query", "")
    mode = p.get("mode", "all")
    limit = max(1, int(p.get("limit", 30)))
    min_mb = float(p.get("min_mb") or 0)
    max_mb = float(p.get("max_mb") or 0)
    min_duration = p.get("min_duration")
    max_duration = p.get("max_duration")
    dfrom = hooks.parse_date(p.get("date_from"))
    dto = hooks.parse_date(p.get("date_to"))
    if dto is not None:
        dto = dto.replace(hour=23, minute=59, second=59, microsecond=999999)
    scope = p.get("scope", "channel")
    sort = p.get("sort", "date")
    min_id = max(0, int(p.get("min_id") or 0))
    # 深度扫描（可选开关，缺省关）：无起始日期也放开到 policy.hard_scan_cap，
    # 让外部文本（引用/相册/转发）候选覆盖突破 policy.max_local_scan 翻页窗口。
    deep_scan = str(p.get("deep_scan", "")).strip().lower() in (
        "1", "true", "yes", "y", "on")

    terms, excludes = hooks.parse_keywords(query)
    raw = query.split(",")[0] if mode == "phrase" else query
    use_server = bool(terms) and mode in ("phrase", "all", "any")
    server_terms = [raw.strip()] if mode == "phrase" else terms

    # 指定起始日期时，日期本身就是天然的扫描停止点：允许突破
    # policy.max_local_scan 继续向旧消息翻页，直到扫到早于 dfrom 的消息；
    # 否则频道历史超过上限时，日期符合的早期视频会被漏扫。
    # deep_scan 显式开关同理放开（扫描停止点仍为 policy.hard_scan_cap 安全阀）。
    scan_cap = (policy.hard_scan_cap
                if (dfrom is not None or deep_scan) else policy.max_local_scan)
    # 补抓批次预算随扫描窗口乘法联动（×窗口倍数 = scan_cap //
    # policy.max_local_scan）：默认 5000 窗口 ×1 即既有 policy.enrich_max_batches，
    # 行为不变（含 monkeypatch 精确生效面）；deep_scan/起始日期把窗口
    # 放大到 policy.hard_scan_cap 时 ×20，pending 候选同量增加，预算不联动
    # 则外部文本补抓被截断、深度扫描白改。
    enrich_max_batches = policy.enrich_max_batches * max(1, scan_cap // policy.max_local_scan)

    def _cancelled():
        return cancel is not None and cancel.is_set()

    # ---- 流式状态（与 T47 合池/补抓语义同构）----
    pools = {}            # {ent_id: {mid: msg}}：本地池 + 服务端池 + 补抓缓存
    discuss = None
    capped = False
    truncated = False
    scanned = n_small = n_large = n_video = 0
    earliest_dt = None
    judge_seq = 0
    seq_by_key = {}       # (src, mid) -> 判定序号（排序稳定 tie-break 用）
    records_self = []     # self 命中（判定序；T47 records 前段同构）
    pending = []           # [(msg, src)]：已过体积/日期、terms 非空且自身未命中（判定序）
    emitted_keys = set()   # 已下发 (src, mid)（防"下发后被挤出 limit"）
    outbox = []            # items 待冲刷缓冲（帧内 ≤ policy.stream_flush_items）
    flush_ts = [time.time()]  # 上次出帧时刻（2.3 时间维出帧）
    ref_confirmed = {}     # (src, mid) -> record：零请求/增量预确认（R 权威兜底）
    conf_keys = []         # 已确认命中排序键（有序；窗口计数 bisect 用）
    uk_keys = []           # unknown pending 排序键（有序）

    # Channel and discussion histories are scanned sequentially, not in a
    # globally ordered merge. Do not publish an early top-N before both scans.
    source_scan_complete = scope != "both"

    def _state_key(m, seq):
        # date 降序优先键：ts 大者优先；同 ts 按判定序（与 T47 稳定排序 tie-break 一致）
        ts = m.date.timestamp() if getattr(m, "date", None) is not None else 0.0
        return (-ts, seq)

    def _progress(phase):
        return {
            "kind": "progress", "phase": phase,
            "scanned": scanned,
            "matched": len(records_self) + len(ref_confirmed),
            "earliest": (f"{earliest_dt:%Y-%m-%d}"
                         if earliest_dt is not None else ""),
            "truncated": truncated,
            "capped": capped,
        }

    def _flush(force=False):
        """取走待发帧：默认攒满 policy.stream_flush_items 出一批，或距上批
        ≥policy.stream_flush_secs 且有余量即出（2.3 时间维：命中零散时也持续
        出帧，修整程空转）；force 时出清剩余并按 policy.stream_flush_items
        切帧（尾帧可不满）。每帧 ≤policy.stream_flush_items 不变。"""
        frames = []
        if force:
            while outbox:
                frames.append(outbox[:policy.stream_flush_items])
                del outbox[:policy.stream_flush_items]
        elif outbox and (len(outbox) >= policy.stream_flush_items
                         or time.time() - flush_ts[0] >= policy.stream_flush_secs):
            frames.append(outbox[:policy.stream_flush_items])
            del outbox[:policy.stream_flush_items]
        if frames:
            flush_ts[0] = time.time()
        return frames

    def _confirm_hit(rec):
        """登记一条确认命中（self/ref 同用）并按窗口规则即时下发或 hold。
        hold 记录不丢：filter 阶段按 final 补发。"""
        key = (rec.get("src", policy.src_channel), rec["msg"].id)
        if sort == "date" and source_scan_complete:
            seq = seq_by_key.get(key, 0)
            k = _state_key(rec["msg"], seq)
            if scope == "both":
                # Conservative at a cross-source timestamp tie: final stable
                # ordering can prefer a self match over an earlier-seen ref.
                ceiling = (k[0], float("inf"))
                nk = bisect.bisect_right(conf_keys, ceiling)
                ukn = bisect.bisect_right(uk_keys, ceiling)
            else:
                nk = bisect.bisect_left(conf_keys, k)
                ukn = bisect.bisect_left(uk_keys, k)
            if nk + ukn < limit:
                emitted_keys.add(key)
                outbox.append(rec)
        # sort=size 或窗口不满足 → hold（不进 outbox）
        bisect.insort(conf_keys, _state_key(rec["msg"], seq_by_key.get(key, 0)))

    def _confirm_ref(rec):
        """预确认一条 ref 命中（零请求/增量阶段）：摘除 unknown 计数并
        走窗口；R（_search_ref_matches 阶段 3）对其最终兜底。"""
        key = (rec.get("src", policy.src_channel), rec["msg"].id)
        if key in ref_confirmed:
            return
        ref_confirmed[key] = rec
        k = _state_key(rec["msg"], seq_by_key.get(key, 0))
        i = bisect.bisect_left(uk_keys, k)
        if i < len(uk_keys) and uk_keys[i] == k:
            del uk_keys[i]
        _confirm_hit(rec)

    def _judge(m, src):
        """单条判定（与 T47 判定循环逐行同口径）：
        video → min_mb → max_mb → 日期区间 → self advanced_match。"""
        nonlocal scanned, n_small, n_large, n_video, earliest_dt, judge_seq
        scanned += 1
        judge_seq += 1
        seq_by_key[(src, m.id)] = judge_seq
        if (getattr(m, "date", None) is not None
                and (earliest_dt is None or m.date < earliest_dt)):
            earliest_dt = m.date
        if not hooks.is_video_message(m):
            return "filtered"
        n_video += 1
        size = m.document.size or 0
        if min_mb and size / 1048576 < min_mb:
            n_small += 1
            return "filtered"
        if max_mb and size / 1048576 > max_mb:
            n_large += 1
            return "filtered"
        if not hooks.date_in_range(m.date, dfrom, dto):
            return "filtered"
        if (min_duration or max_duration) and not _duration_in_range(
                _document_duration(m.document), min_duration, max_duration):
            return "filtered"
        if hooks.advanced_match(m.message or "", terms, mode, excludes, raw):
            return "hit"
        if terms:
            # 体积/日期过滤在前：被滤掉的候选不进补抓（无 terms 时零补抓）
            return "pending"
        return "filtered"

    def _after_judge(st, m, src):
        """判定结果落地：hit → 确认/入 records_self；pending → 登记 unknown。"""
        if st == "hit":
            rec = hooks.make_record(m, src)
            _confirm_hit(rec)
            records_self.append(rec)
        elif st == "pending":
            pending.append((m, src))
            bisect.insort(uk_keys, _state_key(m, seq_by_key[(src, m.id)]))

    async def _spine(ent, src):
        """单实体 newest→oldest 脊线（server 入池不出 items + 本地整扫）+
        池内未判定 id 的 sweep 补扫；被取消时立即裸 return（调用方检查
        cancel 令牌）。"""
        nonlocal capped
        eid = getattr(ent, "id", None)
        pool = pools.setdefault(eid, {})
        iter_kw = ({"min_id": min_id}
                   if (min_id > 0 and src == policy.src_channel) else {})
        if use_server:
            # server_search 阶段：服务端 search= 只入池（其顺序不保证
            # id 降序，判定统一由本地脊线/sweep 承接，候选集与 T47 相等）
            yield _progress("server_search")   # 阶段首帧（即使零命中也可见）
            for q in server_terms:
                agen = client.iter_messages(ent, search=q, **iter_kw)
                async for m in agen:
                    if _cancelled():
                        return
                    pool[m.id] = m
                    yield _progress("server_search")
        judged_ids = set()
        local_n = 0        # 本地翻页条目计数（scan_cap 配额只计本地翻页，
                           # 服务端入池不挤占本地扫描配额）
        agen = client.iter_messages(ent, **iter_kw)
        async for m in agen:
            if _cancelled():
                return
            # T47 local_scan 同序：入池 → 判定 → dfrom → cap
            pool[m.id] = m
            judged_ids.add(m.id)
            local_n += 1
            _after_judge(_judge(m, src), m, src)
            yield _progress("local_scan")
            for frame in _flush():
                yield {"kind": "items", "items": frame}
            if dfrom is not None and m.date is not None and m.date < dfrom:
                break   # 已覆盖全部目标时间段，不算触顶
            if local_n >= scan_cap:
                capped = True
                # 触顶帧：让 capped=True 的首个 progress 帧落在
                # local_scan 阶段（其后各帧粘滞携带）
                yield _progress("local_scan")
                break
        # 取消检查点：dfrom/cap 判定后（取下一条消息前）
        if _cancelled():
            return
        # sweep：池内脊线未访问到的 id（server= 命中且早于停止位置）按
        # 同一判定补扫一遍（id 降序，new→old），保证候选集与 T47 相等
        for mid in sorted(set(pool) - judged_ids, reverse=True):
            if _cancelled():
                return
            _after_judge(_judge(pool[mid], src), pool[mid], src)
            yield _progress("local_scan")
            for frame in _flush():
                yield {"kind": "items", "items": frame}

    def _incremental_ref_match():
        """用当前池对未确认 pending 跑一次三桶匹配（与 _search_ref_matches
        阶段 3 同口径同优先级：reply（池内目标 + quote_text）> album > fwd）。
        新确认且窗口安全的 ref 记录立即进 outbox；R 对最终结果权威兜底。"""
        if not pending:
            return
        # 相册组索引：从当前池重建（enrich 批次入池后池在增长）
        gidx = {}
        for _eid, _pool in pools.items():
            for _m in _pool.values():
                g = getattr(_m, "grouped_id", None)
                if isinstance(g, int):
                    gidx.setdefault(_eid, {}).setdefault(g, []).append(_m)
        ent_of = {policy.src_channel: entity, policy.src_comment: discuss or entity}
        entity_map = {}
        for _ent in (entity, discuss):
            _eid = getattr(_ent, "id", None) if _ent is not None else None
            if _eid is None:
                continue
            entity_map[("PeerChannel", _eid)] = _ent
            entity_map[("PeerChat", _eid)] = _ent

        def _fb(src):
            return ent_of.get(src) or entity

        for m, src in pending:
            if (src, m.id) in ref_confirmed:
                continue
            eid = getattr(_fb(src), "id", None)
            bucket = None
            ref_text = None
            # reply 桶：池内被引用消息文本在前，quote_text 零请求兜底在后
            reply_to = getattr(m, "reply_to", None)
            rid = getattr(reply_to, "reply_to_msg_id", None)
            reply_texts = []
            if rid is not None:
                pk = hooks.peer_key(getattr(reply_to, "reply_to_peer_id", None))
                ent_t = entity_map.get(pk) if pk else None
                if ent_t is None:
                    ent_t = _fb(src)
                tm = pools.get(getattr(ent_t, "id", None), {}).get(rid)
                if tm is not None:
                    reply_texts.append(getattr(tm, "message", "") or "")
            qt = getattr(reply_to, "quote_text", None)
            if qt:
                reply_texts.append(qt)
            for t in reply_texts:
                if hooks.advanced_match(t, terms, mode, excludes, raw):
                    bucket, ref_text = "reply", t
                    break
            # album 桶：同组消息 id 升序，取 id 最小者的命中文本
            if bucket is None and getattr(m, "grouped_id", None) is not None:
                sibs = sorted(
                    (x for x in gidx.get(eid, {}).get(m.grouped_id, ())
                     if x.id != m.id),
                    key=lambda x: x.id)
                for x in sibs:
                    t = getattr(x, "message", "") or ""
                    if hooks.advanced_match(t, terms, mode, excludes, raw):
                        bucket, ref_text = "album", t
                        break
            # fwd 桶：转发来源/发帖署名（零额外请求，三值非空去重）
            if bucket is None:
                ff = getattr(m, "fwd_from", None)
                seen_fwd = set()
                for t in (getattr(ff, "from_name", None),
                          getattr(ff, "post_author", None),
                          getattr(m, "post_author", None)):
                    if isinstance(t, str) and t.strip() and t not in seen_fwd:
                        seen_fwd.add(t)
                        if hooks.advanced_match(t, terms, mode, excludes, raw):
                            bucket, ref_text = "fwd", t
                            break
            if bucket is None:
                continue
            rec = hooks.make_record(m, src)
            rec["match_in"] = bucket
            rec["ref_text"] = hooks.clip_ref_text(ref_text)
            _confirm_ref(rec)

    # ---- 候选拉取（与 T47 gather 同构：server 池 + 本地脊线合池去重）----
    if scope in ("channel", "both"):
        async for ev in _spine(entity, policy.src_channel):
            yield ev
        if _cancelled():
            return
    if scope in ("comments", "both"):
        if _cancelled():
            return
        discuss = await hooks.get_discuss_entity(client, entity)
        if discuss is not None:
            async for ev in _spine(discuss, policy.src_comment):
                yield ev
            if _cancelled():
                return

    # ---- enrich 阶段（无 pending 也发一帧，phase 序完整）----
    source_scan_complete = True
    yield _progress("enrich")
    extra_records = []
    st = {"enrich_batches": 0, "enrich_fetched": 0,
          "enrich_cache_hits": 0, "truncated": False, "cancelled": False}
    if pending:
        # 开工前零请求预解析：当前池即可确认的命中（quote_text/fwd 等）
        _incremental_ref_match()
        for frame in _flush(force=True):
            yield {"kind": "items", "items": frame}
        if _cancelled():
            return
        agen = hooks.search_ref_matches(
            client, pending, entity, discuss, pools,
            terms, mode, excludes, raw, cancel=cancel,
            max_batches=enrich_max_batches)
        try:
            async for ev in agen:
                if ev["kind"] == "batch":
                    if ev.get("truncated"):
                        truncated = True
                    # 每批返回后：增量三桶匹配 + 下发安全窗口内的 ref 命中
                    _incremental_ref_match()
                    yield _progress("enrich")
                    for frame in _flush(force=True):
                        yield {"kind": "items", "items": frame}
                    if _cancelled():
                        return
                elif ev["kind"] == "records":
                    extra_records = ev["records"]
                    st = ev["stats"]
        finally:
            # 显式收尾：不留未关闭的异步生成器（asyncio 终结器任务）
            await agen.aclose()
    truncated = truncated or st.get("truncated", False)

    # ---- filter 阶段：排序/取前 limit/meta（与 T47 逐行同口径）----
    if _cancelled():
        return
    yield _progress("filter")
    records = records_self + extra_records
    if sort == "size":
        records.sort(key=lambda r: r["size"], reverse=True)
    else:
        records.sort(
            key=lambda r: (r["msg"].date.timestamp() if r["msg"].date else 0),
            reverse=True,
        )
    final = records[:limit]
    meta = {"n_small": n_small, "n_large": n_large,
            "n_video": n_video, "capped": capped,
            "scan_cap": scan_cap,
            "candidates": scanned, "mode": mode,
            "has_comments": scope in ("comments", "both"),
            # ---- T47 新增（任何路径都带齐，零值也给）----
            "ref_matched": sum(
                1 for r in final
                if r.get("match_in") in ("reply", "album", "fwd")),
            "truncated": truncated,
            "enrich_batches": st.get("enrich_batches", 0),
            "enrich_fetched": st.get("enrich_fetched", 0),
            "enrich_cache_hits": st.get("enrich_cache_hits", 0)}
    # 出清残留缓冲，再补发 final 中尚未下发的记录（单个 items 尾批），随后 done
    for frame in _flush(force=True):
        yield {"kind": "items", "items": frame}
    tail = [r for r in final
            if (r.get("src", policy.src_channel), r["msg"].id) not in emitted_keys]
    if tail:
        if scope == "both":
            # A deferred dual-source tail may be large; preserve frame limits.
            for offset in range(0, len(tail), policy.stream_flush_items):
                yield {"kind": "items", "items": tail[offset:offset + policy.stream_flush_items]}
        else:
            yield {"kind": "items", "items": tail}
    yield {"kind": "done", "records": final, "meta": meta}


async def scan_videos(client, entity, limit, min_mb, includes, excludes, *, policy, hooks):
    """兼容旧调用（CLI）：等效于 mode=all、仅频道、按日期排序。"""
    q = ",".join(list(includes) + ["-" + w for w in excludes])
    records, meta = await hooks.search_videos(client, entity, {
        "query": q, "mode": "all", "limit": limit,
        "min_mb": min_mb, "scope": "channel", "sort": "date",
    })
    return records, meta["n_small"]
