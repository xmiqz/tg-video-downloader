"""Server-side proof of one loaded-preview selection, never client metadata.

Only the already authorized, server-owned per-job records/event snapshot are
accepted. No Telegram/file/network activity. Result is the exact records to
hand to the existing download coordinator, not a new authorization source.
"""
from __future__ import annotations
from collections import Counter
from datetime import date, datetime
from hashlib import sha256
from hmac import compare_digest
import math
import re

from tvd_search_filters import _document_duration

_SOURCE = ("频道", "评论")
_MAX_ID = 2**53-1
_MAX_ROWS = 100_000
_KEY = re.compile(r"(频道|评论)\|([1-9][0-9]{0,15})\Z")
_FIELDS = {"version","job_id","loaded","selected","merge_exact","merge_suspected",
           "separated","manual","groups"}
_ERROR = "Preview selection changed. Search again or review the selected videos."


class InvalidDedupSelection(ValueError):
    """Stable user-facing error; never echo source IDs or client contents."""

def reject():
    raise InvalidDedupSelection(_ERROR)

def _positive_int(value):
    return type(value) is int and 0 < value <= _MAX_ID

def _key(src, mid):
    if type(src) is not str or src not in _SOURCE or not _positive_int(mid):
        reject()
    return f"{src}|{mid}"

def _parse_key(value):
    if type(value) is not str:
        reject()
    m = _KEY.fullmatch(value)
    if not m:
        reject()
    source, mid = m[1], int(m[2])
    if not _positive_int(mid):
        reject()
    return source,mid

def _ordered_keys(value, *, allow_empty=True):
    if type(value) is not list or len(value)>_MAX_ROWS or (not allow_empty and not value):
        reject()
    for key in value:
        _parse_key(key)
    if len(set(value))!=len(value):
        reject()
    return tuple(value)

def _wire_key(item):
    if type(item) is not dict:
        reject()
    return _key(item.get("src"),item.get("mid"))

def _wire_send_key(item):
    if type(item) is not dict or set(item) not in ({"src","mid"},{"src","mid","rename"}):
        reject()
    value=item["mid"]
    if type(value) is str:
        if not re.fullmatch(r"[1-9][0-9]{0,15}",value):
            reject()
        value=int(value)
    if "rename" in item and (type(item["rename"]) is not str or len(item["rename"])>1024):
        reject()
    return _key(item["src"],value)

def _duration_number(value):
    return type(value) in (int,float) and 0<value<=_MAX_ID and math.isfinite(value)

def _actual_metadata(record, event_item):
    """Only group with exact reliable raw, matching the server-emitted row.

    The server emitted in_task flag is the frozen existing scan classification;
    the existing scan-token/current task filter still runs prior to creation.
    """
    if event_item.get("in_task") is True or (event_item.get("in_task",False) is not False):
        return None
    msg=record["msg"]
    doc=record.get("doc") or getattr(msg,"document",None)
    size=getattr(doc,"size",None)
    duration_attrs=[a for a in (getattr(doc,"attributes",None) or ())
                    if type(a).__name__=="DocumentAttributeVideo"]
    raw_duration=getattr(duration_attrs[0],"duration",None) if len(duration_attrs)==1 else None
    if (not _positive_int(size) or not _positive_int(record.get("size"))
            or record["size"]!=size or not _positive_int(event_item.get("size"))
            or event_item["size"]!=size or not _duration_number(raw_duration)):
        return None
    duration=_document_duration(doc)
    if (not _duration_number(duration) or not _duration_number(event_item.get("duration"))
            or duration!=event_item["duration"]):
        return None
    day_obj=getattr(msg,"date",None)
    if type(day_obj) not in (date,datetime):
        return None
    day=day_obj.date().isoformat() if type(day_obj) is datetime else day_obj.isoformat()
    if type(event_item.get("date")) is not str or event_item["date"]!=day:
        return None
    return (size,duration),day

def _group_index(order, metadata, exact, suspected, separated, manual):
    """Port the pure v2 lane algorithm. Return groups in original source order."""
    index={key:i for i,key in enumerate(order)}
    reserved=set()
    groups=[]
    for request in manual:
        if len(request)<2 or any(k not in index or metadata[k] is None or k in reserved for k in request):
            reject()
        if len({metadata[k][0] for k in request})!=1:
            reject()
        reserved.update(request)
        groups.append(tuple(sorted(request,key=index.__getitem__)))
    pools={}
    for key in order:
        if key in reserved:
            continue
        item=metadata[key]
        if item is None or key in separated:
            groups.append((key,))
            continue
        base,day=item
        pools.setdefault(base,{}).setdefault(day,[]).append(key)
    for days in pools.values():
        day_lanes=[[members] if exact else [[member] for member in members] for members in days.values()]
        if not suspected or len(day_lanes)<2:
            groups.extend(tuple(members) for day in day_lanes for members in day)
            continue
        lanes=[]
        for day in day_lanes:
            for i,members in enumerate(day):
                if i==len(lanes):
                    lanes.append([])
                lanes[i].extend(members)
        groups.extend(tuple(sorted(members,key=index.__getitem__)) for members in lanes)
    return groups

def scan_binding(task_id, token):
    """Private server-only binding of a validated preview scan capability."""
    if type(task_id) is not str or not task_id or type(token) is not str or not token:
        reject()
    return {"task_id":task_id,"token_digest":sha256(token.encode("utf-8")).hexdigest()}

def verify_selection(contract, *, job_id, channel, scan, keys, pool, state):
    """Return exact current server records in the submitted (display sort) order.

    Under caller-owned preview lock, pass a snapshot of the authorized job map
    and server-generated event snapshot, taken together. Never use global
    fallback for this contract. A running/cancelled partial result may be a
    prefix; a final server snapshot requires the exact full final sequence.
    """
    try:
        if (type(contract) is not dict or set(contract)!=_FIELDS or
            type(contract["version"]) is not int or contract["version"]!=1 or
            type(job_id) is not str or not job_id or len(job_id)>128 or
            type(contract["job_id"]) is not str or contract["job_id"]!=job_id or
            type(state) is not dict or type(pool) is not dict or
            type(channel) is not str or state.get("channel")!=channel):
            reject()
        if any(type(contract[k]) is not bool for k in ("merge_exact","merge_suspected")):
            reject()
        params=state.get("params")
        if type(params) is not dict or type(state.get("final")) is not bool:
            reject()
        # Bind the chosen preview to its actual scan source, not to a
        # caller-selected task. Existing token/target checks still execute.
        scan_task=params.get("scan_task_id")
        binding=state.get("dedup_scan_binding")
        if scan_task or binding is not None:
            if (type(scan) is not dict or scan.get("scan_task_id")!=scan_task
                    or type(binding) is not dict or set(binding)!={"task_id","token_digest"}):
                reject()
            current=scan_binding(scan_task,scan.get("scan_token"))
            if binding["task_id"]!=current["task_id"] or type(binding["token_digest"]) is not str or not compare_digest(binding["token_digest"],current["token_digest"]):
                reject()
        elif scan is not None:
            reject()

        order=_ordered_keys(contract["loaded"],allow_empty=False)
        selected=_ordered_keys(contract["selected"],allow_empty=False)
        separated=_ordered_keys(contract["separated"])
        loaded_set=set(order);selected_set=set(selected)
        if not selected_set<=loaded_set or not set(separated)<=loaded_set:
            reject()
        events=state.get("items")
        if (type(events) is not list or len(events)>_MAX_ROWS or len(order)>len(events) or
            (state["final"] and len(order)!=len(events))):
            reject()
        event_order=tuple(_wire_key(item) for item in events)
        if len(set(event_order))!=len(event_order) or event_order[:len(order)]!=order:
            reject()
        metadata={};record_by_key={}
        for source_key,event_item in zip(order,events):
            src,mid=_parse_key(source_key)
            record=pool.get((src,mid))
            if (type(record) is not dict or
                _key(record.get("src","频道"),getattr(record.get("msg"),"id",None))!=source_key):
                reject()
            metadata[source_key]=_actual_metadata(record,event_item)
            record_by_key[source_key]=record

        manual=contract["manual"]
        if type(manual) is not list or len(manual)>len(order):
            reject()
        requests=[];manual_seen=set()
        for request in manual:
            members=_ordered_keys(request,allow_empty=False)
            if manual_seen.intersection(members):
                reject()
            manual_seen.update(members);requests.append(members)
            if len(manual_seen)>len(order):
                reject()
        groups=_group_index(order,metadata,contract["merge_exact"],contract["merge_suspected"],
                            set(separated),requests)
        expected={}
        for members in groups:
            chosen=next((k for k in members if k in selected_set),None)
            if chosen is not None:
                expected[chosen]=members
        claimed=contract["groups"]
        if type(claimed) is not list or len(claimed)!=len(expected):
            reject()
        seen=set()
        for claim in claimed:
            if type(claim) is not dict or set(claim)!={"chosen","members"}:
                reject()
            chosen=claim["chosen"]
            _parse_key(chosen)
            members=_ordered_keys(claim["members"],allow_empty=False)
            if chosen in seen or expected.get(chosen)!=members:
                reject()
            seen.add(chosen)
        if type(keys) is not list or len(keys)!=len(expected):
            reject()
        sent=tuple(_wire_send_key(item) for item in keys)
        if len(set(sent))!=len(sent) or set(sent)!=set(expected):
            reject()
        return [record_by_key[k] for k in sent]
    except InvalidDedupSelection:
        raise
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError,IndexError):
        reject()
