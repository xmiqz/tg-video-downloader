import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from telethon.tl.types import DocumentAttributeVideo

import gui
import tg_video_dl as core


class History:
    async def iter_messages(self, entity, **kwargs):
        for mid, day, hour, seconds in [
            (5, 2, 0, 60), (4, 1, 23, 500), (3, 1, 20, None),
            (2, 1, 19, 120), (1, 1, 18, 60),
        ]:
            attrs = [] if seconds is None else [DocumentAttributeVideo(seconds, 640, 480)]
            doc = SimpleNamespace(size=1000, mime_type="video/mp4", attributes=attrs)
            yield SimpleNamespace(id=mid, document=doc, message="fixture",
                                  date=datetime(2026, 1, day, hour, tzinfo=timezone.utc))


@pytest.mark.parametrize("filters,expected", [
    ({"date_to": "2026-01-01"}, [4, 3, 2, 1]),
    ({"min_duration": "60", "max_duration": "120"}, [5, 2, 1]),
    ({"min_duration": "60", "max_duration": "120", "date_to": "2026-01-01", "limit": 1}, [2]),
    ({"min_duration": 501}, []),
    ({"max_duration": 60}, [5, 1]),
    ({}, [5, 4, 3, 2, 1]),
])
def test_filter_before_streaming_and_limit(filters, expected):
    async def collect():
        emitted = []
        final = None
        async for event in core.search_videos_stream(History(), SimpleNamespace(id=42), filters):
            if event["kind"] == "items":
                emitted += [gui.Api._search_item_of(row) for row in event["items"]]
            if event["kind"] == "done":
                final = [row["msg"].id for row in event["records"]]
        assert final == expected
        assert [row["mid"] for row in emitted] == expected
        for row in emitted:
            assert row.get("duration") == {5: 60, 4: 500, 3: None, 2: 120, 1: 60}[row["mid"]]
    asyncio.run(collect())


@pytest.mark.parametrize("low,high", [("NaN", 5), (-1, 0), (120, 60), (1.2, 2), (0, "inf"), (True, 5), ("1e999", 0)])
def test_invalid_duration_fails_before_search(low, high):
    api = object.__new__(gui.Api)
    assert api._preview_precheck({"channel": "@samplevideo", "min_duration": low, "max_duration": high})
