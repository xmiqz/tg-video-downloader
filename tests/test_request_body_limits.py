import asyncio

import server_app


class _Request:
    def __init__(self, stream_factory, headers=None):
        self.headers = headers or {}
        self._stream_factory = stream_factory

    def stream(self):
        return self._stream_factory()


def _chunks_request(chunks, headers=None):
    async def stream():
        for chunk in chunks:
            yield chunk
    return _Request(stream, headers)


def test_json_reader_accepts_chunked_body_without_content_length():
    request = _chunks_request([
        b'{"method":"login_state",',
        b'"params":[]}',
    ])

    body = asyncio.run(server_app._read_json_object(
        request, asyncio.Semaphore(1)))

    assert body == {"method": "login_state", "params": []}


def test_chunked_body_limit_stops_before_reading_the_next_chunk():
    read = []

    async def stream():
        read.append("first")
        yield b"x" * 9
        read.append("second")
        yield b"{}"

    response = asyncio.run(server_app._read_limited_body(
        _Request(stream), 8))

    assert response.status_code == 413
    assert read == ["first"]


def test_content_length_is_checked_before_reading_and_against_actual_body():
    called = []

    async def oversized_stream():
        called.append(True)
        yield b"{}"

    too_large = asyncio.run(server_app._read_limited_body(
        _Request(oversized_stream, {"content-length": "9"}), 8))
    assert too_large.status_code == 413
    assert called == []

    mismatch = asyncio.run(server_app._read_limited_body(
        _chunks_request([b"{}x"], {"content-length": "2"}), 8))
    assert mismatch.status_code == 400

    false_small = asyncio.run(server_app._read_limited_body(
        _chunks_request([b"x" * 9], {"content-length": "1"}), 8))
    assert false_small.status_code == 413


def test_invalid_content_length_is_rejected_without_reading_body():
    called = []

    async def stream():
        called.append(True)
        yield b"{}"

    response = asyncio.run(server_app._read_limited_body(
        _Request(stream, {"content-length": "not-a-number"}), 8))

    assert response.status_code == 400
    assert called == []


def test_body_read_timeout_releases_concurrency_slot(monkeypatch):
    monkeypatch.setattr(server_app, "BODY_READ_IDLE_TIMEOUT_SECS", 0.01)
    monkeypatch.setattr(server_app, "BODY_READ_TOTAL_TIMEOUT_SECS", 0.05)

    async def stream():
        await asyncio.Event().wait()
        yield b"{}"

    async def run():
        semaphore = asyncio.Semaphore(1)
        response = await server_app._read_limited_body(
            _Request(stream), 8, semaphore)
        assert response.status_code == 408
        # A timed-out reader must release its slot for the next request.
        await asyncio.wait_for(semaphore.acquire(), timeout=0.1)
        semaphore.release()

    asyncio.run(run())


def test_body_read_total_deadline_stops_a_slowloris_stream(monkeypatch):
    monkeypatch.setattr(server_app, "BODY_READ_IDLE_TIMEOUT_SECS", 0.05)
    monkeypatch.setattr(server_app, "BODY_READ_TOTAL_TIMEOUT_SECS", 0.04)

    async def stream():
        while True:
            await asyncio.sleep(0.01)
            yield b"x"

    response = asyncio.run(server_app._read_limited_body(
        _Request(stream), 100))

    assert response.status_code == 408


def test_body_read_semaphore_caps_concurrent_stream_consumers(monkeypatch):
    monkeypatch.setattr(server_app, "BODY_READ_SLOT_TIMEOUT_SECS", 0.01)
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()

    async def first_stream():
        first_started.set()
        yield b"{}"
        await release_first.wait()

    async def second_stream():
        second_started.set()
        yield b"{}"

    async def run():
        semaphore = asyncio.Semaphore(1)
        first = asyncio.create_task(server_app._read_limited_body(
            _Request(first_stream), 8, semaphore))
        await asyncio.wait_for(first_started.wait(), timeout=1)

        second = await server_app._read_limited_body(
            _Request(second_stream), 8, semaphore)
        assert second.status_code == 503
        assert not second_started.is_set()

        release_first.set()
        assert await first == b"{}"

    asyncio.run(run())
