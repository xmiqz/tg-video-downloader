import asyncio
from types import SimpleNamespace

import pytest

import tg_video_dl as core


def _monitor():
    item = {
        "mid": 101,
        "src": core.SRC_CHANNEL,
        "size": 8,
        "name": "video.mp4",
    }
    return core.Monitor([item], 2, "progress generation", vt=False)


def test_range_progress_replaces_bytes_and_ignores_stale_generation():
    async def run():
        mon = _monitor()
        key = (core.SRC_CHANNEL, 101)

        assert await mon.begin_parts(key, "generation-a", [4, 4], {0})
        assert mon.order[key]["done"] == 4

        assert await mon.set_part_progress(key, "generation-a", 1, 2)
        assert mon.order[key]["done"] == 6

        # A restarted shard replaces its previous attempt; it does not add
        # another copy of the same range to the aggregate.
        assert await mon.set_part_progress(key, "generation-a", 1, 0)
        assert mon.order[key]["done"] == 4

        # Values are bounded by the shard's actual length.
        assert await mon.set_part_progress(key, "generation-a", 1, 99)
        assert mon.order[key]["done"] == 8

        # A new manifest generation resets to its verified completed markers.
        assert await mon.begin_parts(key, "generation-b", [4, 4], {1})
        assert mon.order[key]["done"] == 4

        # Late updates and cleanup from the previous run cannot clobber
        # the currently active generation.
        assert not await mon.set_part_progress(key, "generation-a", 0, 4)
        assert not await mon.reset_parts_to_completed(
            key, "generation-a", {0})
        assert mon.order[key]["done"] == 4

        assert await mon.set_part_progress(key, "generation-b", 0, 3)
        assert mon.order[key]["done"] == 7
        assert await mon.reset_parts_to_completed(
            key, "generation-b", {1})
        assert mon.order[key]["done"] == 4

        assert await mon.set_part_progress(key, "generation-b", 0, 4)
        assert mon.order[key]["done"] == 8
        assert mon.order[key]["done"] <= mon.order[key]["total"]

    asyncio.run(run())


def test_range_progress_rejects_layout_that_does_not_match_total():
    async def run():
        mon = _monitor()
        key = (core.SRC_CHANNEL, 101)
        with pytest.raises(ValueError, match="do not match"):
            await mon.begin_parts(key, "generation", [4, 3], set())

    asyncio.run(run())
