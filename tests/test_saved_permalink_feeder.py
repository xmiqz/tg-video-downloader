"""Resume archived jobs without sending a message permalink as a Telegram peer."""
import asyncio
from types import SimpleNamespace

import pytest

import tvd_messages as messages


@pytest.mark.parametrize("link, peer", [
    ("https://t.me/example/456", "example"),
    ("https://t.me/example/456?single", "example"),
    ("@example/456", "example"),
    ("@example", "@example"),
    ("https://t.me/c/10000/456", "https://t.me/c/10000/456"),
])
def test_saved_task_resolves_peer_and_fetches_only_its_stored_ids(link, peer):
    called = []
    doc = SimpleNamespace(size=18)

    class Client:
        async def get_entity(self, value):
            called.append(("peer", value))
            assert value == peer
            return "resolved"

        async def get_messages(self, entity, *, ids):
            called.append(("messages", entity, ids))
            assert entity == "resolved" and ids == [456]
            return [SimpleNamespace(id=456, document=doc)]

    task = {"channel": link, "items": [
        {"msg": 456, "name": "sample.mp4", "size": 18,
         "status": "pending", "src": "channel"},
    ]}
    hooks = SimpleNamespace(
        save_task=lambda *_, **__: None,
        get_discuss_entity=lambda *_: pytest.fail("Unexpected comment lookup"),
    )

    async def run():
        return [row async for row in messages.pull_records(
            Client(), task, {"pending"}, hooks=hooks, src_channel="channel",
            src_comment="comment", flood_error=TimeoutError)]

    records = asyncio.run(run())
    assert [r["msg"].id for r in records] == [456]
    assert task["channel"] == link
    assert called == [("peer", peer), ("messages", "resolved", [456])]
