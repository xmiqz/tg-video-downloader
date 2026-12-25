"""Offline streaming, reference enrichment and legacy search contracts."""

import asyncio
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, call

import pytest

import tg_video_dl as core
import tvd_search as search


CHANNEL = NS(id=101)
DISCUSS = NS(id=202)
CH, COMMENT = core.SRC_CHANNEL, core.SRC_COMMENT
MIB = 1024 ** 2
DAY = datetime(2026, 1, 2, tzinfo=timezone.utc)


class PeerChannel(NS):
    pass


class PeerChat(NS):
    pass


class DocumentAttributeVideo(NS):
    pass


def msg(mid, text="", *, size=MIB, date=None, video=True, duration=60, **fields):
    attrs = [DocumentAttributeVideo(duration=duration)] if video and duration is not None else []
    doc = NS(size=size, mime_type="video/mp4" if video else "image/jpeg", attributes=attrs)
    return NS(id=mid, date=date or DAY + timedelta(seconds=mid), message=text,
              document=doc, **fields)


def reply(mid=None, peer=None, quote=None):
    return NS(reply_to_msg_id=mid, reply_to_peer_id=peer, quote_text=quote)


class FakeClient:
    """Separate unordered search pages, newest-first histories and ID lookups."""

    def __init__(self, history=(), *, comments=(), server=None, remote=None, linked=True):
        self.history = {CHANNEL.id: history, DISCUSS.id: comments}
        self.server = server or {}
        self.remote = remote or {}
        self.linked = linked
        self.iterations = []
        self.visited = []
        self.pulls = []
        self.channels = []
        self.resolved = []

    async def __call__(self, request):
        self.channels.append(request.channel)
        return NS(full_chat=NS(linked_chat_id=DISCUSS.id if self.linked else None))

    async def get_entity(self, eid):
        self.resolved.append(eid)
        return DISCUSS

    async def iter_messages(self, entity, **kwargs):
        self.iterations.append((entity.id, kwargs))
        if "search" in kwargs:
            rows = self.server.get((entity.id, kwargs["search"]), ())
        else:
            rows = self.history[entity.id]
        for row in rows:
            self.visited.append(row.id)
            yield row

    async def get_messages(self, entity, *, ids):
        self.pulls.append((entity.id, list(ids)))
        return [self.remote.get((entity.id, mid)) for mid in ids]


@pytest.fixture(autouse=True)
def small_windows(monkeypatch):
    monkeypatch.setattr(core, "MAX_LOCAL_SCAN", 10)
    monkeypatch.setattr(core, "HARD_SCAN_CAP", 30)
    monkeypatch.setattr(core, "ENRICH_BATCH_SIZE", 2)
    monkeypatch.setattr(core, "ALBUM_ID_WINDOW", 2)
    monkeypatch.setattr(core, "STREAM_FLUSH_ITEMS", 2)
    monkeypatch.setattr(core, "STREAM_FLUSH_SECS", float("inf"))


async def collect(source):
    return [event async for event in source]


def ids(records):
    return [r["msg"].id for r in records]


def refs(records):
    return [(r["msg"].id, r["match_in"], r["ref_text"]) for r in records]


def run_stream(client, **params):
    events = asyncio.run(collect(core.search_videos_stream(client, CHANNEL, params)))
    progress = [e for e in events if e["kind"] == "progress"]
    done = events[-1]
    assert done["kind"] == "done"
    assert all(e["kind"] in ("progress", "items") for e in events[:-1])
    assert all({"total", "percent", "percentage"}.isdisjoint(e) for e in events)
    assert progress[-1]["phase"] == "filter"
    for field in ("scanned", "matched", "capped", "truncated"):
        values = [e[field] for e in progress]
        assert values == sorted(values)
    dates = [e["earliest"] for e in progress if e["earliest"]]
    assert dates == sorted(dates, reverse=True)
    meta = done["meta"]
    assert progress[-1]["scanned"] == meta["candidates"]
    assert progress[-1]["matched"] >= len(done["records"])
    for flag in ("truncated", "capped"):
        assert progress[-1][flag] == meta[flag]
    frames = [e["items"] for e in events if e["kind"] == "items"]
    assert all(frames)
    emitted = [(r["src"], r["msg"].id) for frame in frames for r in frame]
    final = [(r["src"], r["msg"].id) for r in done["records"]]
    assert len(emitted) == len(set(emitted))
    assert sorted(emitted) == sorted(final)
    return events, progress, done["records"], meta


def test_server_pool_deduplicates_terms_and_sweeps_beyond_local_cap(monkeypatch):
    monkeypatch.setattr(core, "MAX_LOCAL_SCAN", 2)
    old, other = msg(3, "red blue"), msg(5, "red blue")
    client = FakeClient([msg(9, "red blue local"), msg(8, video=False), msg(7)], server={
        (CHANNEL.id, "red"): [old, msg(9, "red blue stale"), other],
        (CHANNEL.id, "blue"): [other, old],
    })
    events, progress, records, meta = run_stream(client, query="Red,Blue")
    assert client.iterations == [(101, {"search": "red"}), (101, {"search": "blue"}), (101, {})]
    assert client.visited == [3, 9, 5, 5, 3, 9, 8]
    assert all(e["phase"] == "server_search" and e["scanned"] == e["matched"] == 0
               and e["earliest"] == "" for e in events[:6])
    assert [(e["scanned"], e["matched"], e["capped"]) for e in progress
            if e["phase"] == "local_scan"] == [
        (1, 1, False), (2, 1, False), (2, 1, True), (3, 2, True), (4, 3, True)]
    assert [ids(e["items"]) for e in events if e["kind"] == "items"] == [[9, 5], [3]]
    assert ids(records) == [9, 5, 3]
    assert records[0]["text"] == "red blue local"
    assert meta == {
        "n_small": 0, "n_large": 0, "n_video": 3, "capped": True, "scan_cap": 2,
        "candidates": 4, "mode": "all", "has_comments": False, "ref_matched": 0,
        "truncated": False, "enrich_batches": 0, "enrich_fetched": 0, "enrich_cache_hits": 0,
    }


def test_inclusive_filters_precede_enrichment_and_stop_on_first_older_date(monkeypatch):
    monkeypatch.setattr(core, "MAX_LOCAL_SCAN", 2)
    monkeypatch.setattr(core, "HARD_SCAN_CAP", 9)
    tomorrow = DAY + timedelta(days=1)
    client = FakeClient([
        msg(10, date=tomorrow, reply_to=reply(90)),
        msg(9, "hit", date=tomorrow - timedelta(microseconds=1), size=2 * MIB, duration=120),
        msg(8, size=MIB - 1, reply_to=reply(80)),
        msg(7, size=2 * MIB + 1, reply_to=reply(70)),
        msg(6, duration=None, reply_to=reply(60)),
        msg(5, duration=121, reply_to=reply(50)),
        msg(4, duration=59, reply_to=reply(40)),
        msg(3, "hit", date=DAY, size=MIB, duration=60),
        msg(2, date=DAY - timedelta(microseconds=1), reply_to=reply(20)),
        msg(1, date=DAY - timedelta(days=1)),
    ])
    _, progress, records, meta = run_stream(
        client, query="hit", min_mb=1, max_mb=2, date_from="2026-01-02", date_to="2026-01-02",
        min_duration=60, max_duration=120)
    assert ids(records) == [9, 3]
    assert client.pulls == [] and client.visited == list(range(10, 1, -1))
    assert meta["n_small"] == meta["n_large"] == 1
    assert meta["n_video"] == meta["candidates"] == meta["scan_cap"] == 9
    assert not meta["capped"]
    assert progress[-1]["earliest"] == "2026-01-01"


def test_exclusion_only_never_enriches_and_zero_flush_interval_releases_sparse_hits(monkeypatch):
    monkeypatch.setattr(core, "STREAM_FLUSH_SECS", 0)
    client = FakeClient([msg(3, "ad", reply_to=reply(1)), msg(2, "news")])
    events, _, records, _ = run_stream(client, query="-ad")
    assert client.iterations == [(101, {})] and client.pulls == []
    assert ids(records) == [2]
    assert events[2] == {"kind": "items", "items": records}
    assert events[3]["phase"] == "enrich"


def test_size_holds_all_until_filter_then_applies_stable_limit():
    client = FakeClient([msg(6, size=1), msg(5, size=4), msg(4, size=4), msg(3, size=7)])
    events, progress, records, _ = run_stream(client, sort="size", limit=3)
    assert ids(records) == [3, 5, 4]
    assert progress[-1]["matched"] == 4
    assert events[-3:-1] == [progress[-1], {"kind": "items", "items": records}]
    assert client.iterations == [(101, {})]


@pytest.mark.parametrize("target, winner, phase", [("hit", 9, "enrich"), ("other", 8, "filter")])
def test_pending_newer_reply_reserves_date_slot_until_resolved(target, winner, phase):
    client = FakeClient([msg(9, reply_to=reply(1)), msg(8, "hit"), msg(7, "hit")],
                        remote={(101, 1): msg(1, target)})
    events, _, records, meta = run_stream(client, query="hit", limit=1)
    assert ids(records) == [winner]
    assert meta["ref_matched"] == (1 if winner == 9 else 0)
    frame = next(i for i, e in enumerate(events) if e["kind"] == "items")
    assert events[frame - 1]["phase"] == phase
    assert events[frame]["items"] == records


@pytest.mark.parametrize("scope", ["comments", "both"])
def test_phrase_min_id_only_on_channel_and_distinct_same_id_sources(scope):
    client = FakeClient([msg(8, "Red Fox")], comments=[
        msg(8, "red fox", date=DAY + timedelta(days=1)), msg(7, "red fox ad")])
    _, _, records, meta = run_stream(client, scope=scope, query="Red Fox,-ad", mode="phrase", min_id=6)
    expected = [(202, {"search": "Red Fox"}), (202, {})]
    if scope == "both":
        expected[:0] = [(101, {"search": "Red Fox", "min_id": 6}), (101, {"min_id": 6})]
    assert client.iterations == expected
    assert client.channels == [CHANNEL] and client.resolved == [202]
    assert [(r["src"], r["msg"].id) for r in records] == (
        [(COMMENT, 8), (CH, 8)] if scope == "both" else [(COMMENT, 8)])
    assert meta["has_comments"] and meta["mode"] == "phrase"


def test_no_linked_chat_gives_empty_comments_stream():
    client = FakeClient([msg(1)], linked=False)
    _, progress, records, meta = run_stream(client, scope="comments")
    assert not client.resolved and not client.iterations and not records
    assert [e["phase"] for e in progress] == ["enrich", "filter"]
    assert meta["has_comments"] and meta["candidates"] == 0


def test_cached_reply_beats_quote_album_and_forward_and_album_uses_lowest_matching_id():
    client = FakeClient([
        msg(12, video=False, text="hit higher", grouped_id=5),
        msg(11, grouped_id=5, reply_to=reply(7, quote="hit quote"), post_author="hit fwd"),
        msg(10, grouped_id=5, post_author="hit fwd"),
        msg(9, "hit lower", video=False, grouped_id=5),
        msg(8, "hit wrong group", video=False, grouped_id=6),
        msg(7, "hit   reply", video=False),
    ], remote={(101, 13): msg(13, "hit unrelated", grouped_id=9)})
    events, _, records, meta = run_stream(client, query="hit")
    expected = [(11, "reply", "hit reply"), (10, "album", "hit lower")]
    assert refs(records) == expected
    assert [refs(e["items"]) for e in events if e["kind"] == "items"] == [expected]
    assert meta["ref_matched"] == 2 and meta["enrich_cache_hits"] == 5
    assert client.pulls == [(101, [13])]


def test_quote_and_unique_forward_fields_match_without_requests(monkeypatch):
    seen = []
    match = core.advanced_match

    def observe(text, *args):
        seen.append(text)
        return match(text, *args)

    monkeypatch.setattr(core, "advanced_match", observe)
    client = FakeClient([
        msg(6, reply_to=reply(2, quote="hit\n  quote"), post_author="hit ignored"),
        msg(5, fwd_from=NS(from_name="hit blocked", post_author="hit blocked"), post_author="hit byline"),
        msg(4, fwd_from=NS(from_name=" ", post_author="hit author")),
        msg(3, fwd_from=NS(from_name="hit name", post_author="hit ignored")),
        msg(2, "hit blocked target", video=False),
    ])
    events, _, records, meta = run_stream(client, query="hit,-blocked")
    expected = [(6, "reply", "hit quote"), (5, "fwd", "hit byline"),
                (4, "fwd", "hit author"), (3, "fwd", "hit name")]
    assert refs(records) == expected
    assert [refs(e["items"]) for e in events if e["kind"] == "items"] == [expected[:2], expected[2:]]
    assert seen.count("hit blocked") == seen.count("hit byline") == 2  # incremental and final
    assert "hit ignored" not in seen and " " not in seen
    assert not client.pulls and meta["enrich_batches"] == 0 and meta["enrich_cache_hits"] == 1


def test_final_reply_supersedes_early_forward_without_double_counting():
    client = FakeClient([msg(5, reply_to=reply(2), post_author="hit forward")],
                        remote={(101, 2): msg(2, "hit reply")})
    _, progress, records, meta = run_stream(client, query="hit")
    assert client.pulls == [(101, [2])]
    assert refs(records) == [(5, "reply", "hit reply")]
    assert progress[-1]["matched"] == meta["ref_matched"] == 1


def test_incremental_album_enforces_group_and_does_not_follow_second_hop():
    client = FakeClient([msg(3, grouped_id=1), msg(2, reply_to=reply(6))], remote={
        (101, 1): msg(1, "hit wrong", grouped_id=2),
        (101, 4): msg(4, "hit blocked", grouped_id=1),
        (101, 5): msg(5, "hit sibling", grouped_id=1),
        (101, 6): msg(6, reply_to=reply(7)),
        (101, 7): msg(7, "hit indirect"),
    })
    events, progress, records, meta = run_stream(client, query="hit,-blocked")
    assert client.pulls == [(101, [1, 4]), (101, [5, 6])]
    assert [e["matched"] for e in progress if e["phase"] == "enrich"] == [0, 0, 1]
    assert refs(records) == [(3, "album", "hit sibling")]
    assert events[-3] == {"kind": "items", "items": records}
    assert meta["enrich_fetched"] == 4 and meta["enrich_batches"] == 2


def test_unrelated_neighbors_and_excluded_sibling_leave_forward_as_only_match():
    client = FakeClient([msg(2, grouped_id=77, post_author="hit forward")], remote={
        (101, 1): msg(1, "hit neighbor", grouped_id=88),
        (101, 3): msg(3, "hit blocked", grouped_id=77),
    })
    events, _, records, _ = run_stream(client, query="hit,-blocked")
    assert client.pulls == [(101, [1, 3]), (101, [4])]
    assert refs(records) == [(2, "fwd", "hit forward")]
    assert [e["items"] for e in events if e["kind"] == "items"] == [records]


def test_cross_entity_replies_group_by_peer_reuse_cache_and_deduplicate():
    client = FakeClient(
        [msg(20, reply_to=reply(7, PeerChat(chat_id=202))), msg(6, "hit local", video=False)],
        comments=[msg(15, reply_to=reply(8, PeerChannel(channel_id=101))),
                  msg(14, reply_to=reply(6, PeerChannel(channel_id=101))),
                  msg(13, reply_to=reply(8, PeerChannel(channel_id=101))),
                  msg(12, reply_to=reply(8, PeerChat(chat_id=999)))],
        remote={(101, 8): msg(8, "hit channel"), (202, 7): msg(7, "hit discussion"),
                (202, 8): msg(8, "hit fallback")})
    events, progress, records, meta = run_stream(client, query="hit", scope="both")
    assert client.pulls == [(101, [8]), (202, [7, 8])]
    assert [ids(e["items"]) for e in events if e["kind"] == "items"] == [[14], [15, 13], [20, 12]]
    assert [e["matched"] for e in progress if e["phase"] == "enrich"] == [0, 3, 5]
    assert refs(records) == [(20, "reply", "hit discussion"), (15, "reply", "hit channel"),
                             (14, "reply", "hit local"), (13, "reply", "hit channel"),
                             (12, "reply", "hit fallback")]
    assert meta["enrich_cache_hits"] == 1 and meta["enrich_fetched"] == 3


@pytest.mark.parametrize("deep, batches, expected", [(False, 1, [9]), (True, 2, [10, 9])])
def test_scan_window_scales_enrichment_budget_and_truncation_is_sticky(
        monkeypatch, deep, batches, expected):
    monkeypatch.setattr(core, "ENRICH_MAX_BATCHES", 1)
    client = FakeClient([msg(10, reply_to=reply(3)), msg(9, reply_to=reply(1)),
                         msg(8, reply_to=reply(2))],
                        remote={(101, 1): msg(1, "hit"), (101, 3): msg(3, "hit")})
    _, progress, records, meta = run_stream(client, query="hit", deep_scan=deep)
    assert ids(records) == expected
    assert client.pulls == [(101, [1, 2]), (101, [3])][:batches]
    assert meta["enrich_batches"] == batches and meta["enrich_fetched"] == batches + 1
    assert meta["scan_cap"] == (30 if deep else 10)
    assert meta["truncated"] is (not deep)
    assert [e["phase"] for e in progress if e["truncated"]] == ([] if deep else ["enrich", "filter"])


@pytest.mark.parametrize("cancelled", [False, True])
def test_ref_generator_caches_completed_batch_then_cancels_or_truncates(cancelled):
    cancel = Event()
    client = FakeClient(remote={(101, 1): msg(1, "hit")})
    pending = [(msg(mid, reply_to=reply(mid - 5)), CH) for mid in (8, 7, 6)]
    pools = {101: {m.id: m for m, _ in pending}}

    async def consume():
        events = []
        async for event in core._search_ref_matches(
                client, pending, CHANNEL, None, pools, ["hit"], "all", [], "hit",
                cancel=cancel, max_batches=2 if cancelled else 1):
            events.append(event)
            if len(events) == 1:
                assert pools[101][1].message == "hit" and 2 not in pools[101]
                if cancelled:
                    cancel.set()
        return events

    first, status, final = asyncio.run(consume())
    assert first == {"kind": "batch", "batches": 1, "fetched": 2, "truncated": False}
    assert status == dict(first, truncated=not cancelled)
    assert client.pulls == [(101, [1, 2])]
    assert final["kind"] == "records"
    assert refs(final["records"]) == ([] if cancelled else [(6, "reply", "hit")])
    assert final["stats"] == {
        "enrich_batches": 1, "enrich_fetched": 2, "enrich_cache_hits": 0,
        "truncated": not cancelled, "cancelled": cancelled,
    }


@pytest.mark.parametrize("scope, expected_phases, pulls", [
    ("both", ["server_search"], []),
    ("both", ["server_search", "server_search", "local_scan"], []),
    ("comments", ["server_search", "server_search", "local_scan"], []),
    ("channel", ["server_search"] * 2 + ["local_scan"] * 3 + ["enrich"], []),
    ("channel", ["server_search"] * 2 + ["local_scan"] * 3 + ["enrich"] * 2, [(101, [1, 2])]),
])
def test_cancel_stops_stream_without_done_or_next_batch(scope, expected_phases, pulls):
    cancel = Event()
    history = [msg(9, reply_to=reply(3)), msg(8, reply_to=reply(2)), msg(7, reply_to=reply(1))]
    client = FakeClient(history, comments=history,
                        server={(101, "hit"): history[:1], (202, "hit"): history[:1]})

    async def consume():
        events = []
        async for event in core.search_videos_stream(
                client, CHANNEL, {"query": "hit", "scope": scope}, cancel=cancel):
            events.append(event)
            if len(events) == len(expected_phases):
                cancel.set()
        return events

    events = asyncio.run(consume())
    assert all(e["kind"] == "progress" for e in events)
    assert [e["phase"] for e in events] == expected_phases
    assert client.pulls == pulls
    assert client.resolved == ([202] if scope == "comments" else [])


@pytest.mark.parametrize("stop_at", [1, 2])
def test_cancel_at_cap_or_during_sweep_prevents_further_judgments(monkeypatch, stop_at):
    monkeypatch.setattr(core, "MAX_LOCAL_SCAN", 1)
    cancel = Event()
    client = FakeClient([msg(5, video=False)], server={(101, "hit"): [msg(3, "hit"), msg(4, "hit")]})

    async def consume():
        events = []
        async for event in core.search_videos_stream(client, CHANNEL, {"query": "hit"}, cancel):
            events.append(event)
            if event.get("capped") and event["scanned"] == stop_at:
                cancel.set()
        return events

    events = asyncio.run(consume())
    assert events[-1]["phase"] == "local_scan" and events[-1]["capped"]
    assert events[-1]["scanned"] == stop_at and events[-1]["matched"] == stop_at - 1


def test_cancel_before_comments_skips_discussion_lookup():
    client = FakeClient()
    cancel = Event()
    cancel.set()
    stream = core.search_videos_stream(client, CHANNEL, {"scope": "comments"}, cancel)
    assert asyncio.run(collect(stream)) == []
    assert not client.channels and not client.iterations


def test_cancel_before_filter_discards_buffered_items():
    cancel = Event()
    client = FakeClient([msg(1)])

    async def consume():
        events = []
        async for event in core.search_videos_stream(client, CHANNEL, {}, cancel):
            events.append(event)
            if event.get("phase") == "enrich":
                cancel.set()
        return events

    events = asyncio.run(consume())
    assert [e.get("phase") for e in events] == ["local_scan", "enrich"]
    assert events[-1]["matched"] == 1


class FloodWait(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


@pytest.mark.parametrize("failures, delays", [
    ([FloodWait(7), OSError()], [8, 4]),
    ([OSError()] * 3, [2, 4, 6]),
    ([OSError()] * 4, [2, 4, 6]),
    ([FloodWait(2)] * 4, [3, 3, 3, 3]),
])
def test_retry_backoff_and_four_attempt_ceiling(monkeypatch, failures, delays):
    sleep = AsyncMock()
    monkeypatch.setattr(search, "asyncio", NS(sleep=sleep))
    rows = [msg(3)]
    client = NS(get_messages=AsyncMock(side_effect=failures + [rows]))
    result = asyncio.run(search._pull_ids_retry(client, CHANNEL, [3], flood_error=FloodWait))
    assert result == (None if len(failures) == 4 else rows)
    assert client.get_messages.await_args_list == [call(CHANNEL, ids=[3])] * min(len(failures) + 1, 4)
    assert sleep.await_args_list == [call(delay) for delay in delays]


def test_discussion_discovery_failure_is_optional():
    client = AsyncMock(side_effect=OSError("unavailable"))
    assert asyncio.run(search.get_discuss_entity(client, CHANNEL)) is None
    client.assert_awaited_once()
    assert client.await_args.args[0].channel is CHANNEL
    client.get_entity.assert_not_awaited()


def test_record_defaults_missing_size_caption_and_filename():
    row = msg(7, None, size=None)
    assert core.make_record(row, COMMENT) == {
        "msg": row, "doc": row.document, "size": 0, "name": "7.mp4",
        "text": "", "matched": True, "src": COMMENT, "match_in": "self",
    }


def test_peer_keys_distinguish_peer_types_and_reject_noninteger_ids():
    assert search._peer_key(PeerChannel(channel_id=7)) == ("PeerChannel", 7)
    assert search._peer_key(PeerChat(chat_id=7)) == ("PeerChat", 7)
    assert search._peer_key(NS(user_id=7)) == ("SimpleNamespace", 7)
    assert search._peer_key(NS(channel_id="7")) is None
    assert search._peer_key(None) is None


def test_reference_snippets_collapse_whitespace_before_clipping():
    assert search._clip_ref_text(None, max_chars=3) == ""
    assert search._clip_ref_text("  A\t\n B  ", max_chars=3) == "A B"
    assert search._clip_ref_text("  A\t\n BC  ", max_chars=3) == "A B…"


def test_search_wrapper_returns_only_final_sorted_records_and_metadata():
    client = FakeClient([msg(6, "hit", size=1), msg(5, "hit", size=5), msg(4, "hit", size=9)])
    records, meta = asyncio.run(core.search_videos(
        client, CHANNEL, {"query": "^hit$", "mode": "regex", "limit": 1, "sort": "size"}))
    assert ids(records) == [4]
    assert meta["mode"] == "regex" and meta["candidates"] == 3
    assert client.iterations == [(101, {})]


@pytest.mark.parametrize("channel_id, comment_id, expected", [(1, 2, (COMMENT, 2)), (3, 1, (CH, 3))])
def test_date_stream_emits_only_final_limit_across_channel_and_comments(channel_id, comment_id, expected):
    client = FakeClient([msg(channel_id)], comments=[msg(comment_id)])
    events, progress, records, meta = run_stream(client, scope="both", sort="date", limit=1)
    assert [(r["src"], r["msg"].id) for r in records] == [expected]
    assert sum(len(e["items"]) for e in events if e["kind"] == "items") == 1
    assert [e["phase"] for e in progress if e["phase"] == "local_scan"] == ["local_scan", "local_scan"]
    assert meta["candidates"] == 2


def test_date_stream_dual_source_keeps_stable_ties_and_bounded_final_frames():
    client = FakeClient([msg(8, date=DAY), msg(6, date=DAY)], comments=[
        msg(8, date=DAY), msg(4, date=DAY),
    ])
    events, _, records, _ = run_stream(client, scope="both", sort="date", limit=3)
    assert [(r["src"], r["msg"].id) for r in records] == [(CH, 8), (CH, 6), (COMMENT, 8)]
    assert [len(e["items"]) for e in events if e["kind"] == "items"] == [2, 1]


def test_search_wrapper_applies_date_limit_across_channel_and_comments():
    client = FakeClient([msg(1)], comments=[msg(2)])
    records, meta = asyncio.run(core.search_videos(
        client, CHANNEL, {"scope": "both", "sort": "date", "limit": 1}))
    assert [(r["src"], r["msg"].id) for r in records] == [(COMMENT, 2)]
    assert meta["candidates"] == 2


def test_legacy_scan_requires_all_terms_excludes_ads_and_returns_small_count():
    client = FakeClient([msg(7, "red"), msg(6, "red blue ad"), msg(5, "red blue", size=MIB - 1),
                         msg(4, "blue red"), msg(3, "red blue", size=3 * MIB)])
    records, small = asyncio.run(core.scan_videos(client, CHANNEL, 1, 1, ["red", "blue"], ["ad"]))
    assert ids(records) == [4] and small == 1
    assert client.iterations == [(101, {"search": "red"}), (101, {"search": "blue"}), (101, {})]
    assert not client.channels
