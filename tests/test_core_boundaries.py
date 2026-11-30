"""Unit tests for newly extracted modules without importing the engine."""
import asyncio
import struct
from types import SimpleNamespace

import pytest

import tvd_integrity as integrity
import tvd_retry as retry
import tvd_transfer as transfer
from tvd_download_errors import DeterministicDownloadError
import tvd_media as media
import tvd_resume as resume
import tvd_search_filters as filters


def test_pure_search_filters():
    includes, excludes = filters.parse_keywords("4K，预告片,-广告")
    assert includes == ["4k", "预告片"]
    assert excludes == ["广告"]
    assert filters.kw_match("4K 预告片", includes, excludes)
    assert not filters.kw_match("4K 广告", includes, excludes)
    assert filters.advanced_match("4K Trailer", ["4k", "trailer"], "all", [])
    assert not filters.advanced_match("4K Trailer", ["4k", "movie"], "all", [])
    assert not filters.advanced_match("abc", ["["], "regex", [], "[")
    assert filters._date_in_range(filters._parse_date("2026-01-02"),
                                  filters._parse_date("2026-01-01"),
                                  filters._parse_date("2026-01-03"))


def test_media_faststart_independent(tmp_path):
    def box(kind, data):
        return struct.pack(">I4s", len(data) + 8, kind) + data

    path = tmp_path / "sample.mp4"
    ftyp = box(b"ftyp", b"isom")
    mdat = box(b"mdat", b"video")
    moov = box(b"moov", b"")
    path.write_bytes(ftyp + mdat + moov)
    assert media.faststart_mp4(str(path))
    assert path.read_bytes() == ftyp + moov + mdat
    assert not media.faststart_mp4(str(path))
    assert path.read_bytes() == ftyp + moov + mdat


def test_resume_generation_and_marker_without_engine(tmp_path):
    work = str(tmp_path / "video.dl")
    identity = resume._resume_identity({"id": "t1", "channel": "example"},
                                       123, None, "video.mp4",
                                       default_source="频道")
    ranges = [(0, 4), (4, 4)]
    first = resume.prepare_resume_state(work, ranges, identity, 8, part_size=4)
    marker = work + ".part0.done"
    payload = resume._resume_marker_payload(first, 0, 0, 4)
    resume._write_resume_json(marker, payload)
    assert resume._read_resume_json(marker) == payload
    same = resume.prepare_resume_state(work, ranges, identity, 8, part_size=4)
    assert same == first

    changed = dict(identity, message_id=456)
    new = resume.prepare_resume_state(work, ranges, changed, 8, part_size=4)
    assert new["generation"] != first["generation"]
    assert new["identity"] == changed
    assert resume._read_resume_json(marker) is None
    assert resume._resume_marker_payload(new, 0, 0, 4) != payload


def test_integrity_independent_no_clobber_and_hash(tmp_path):
    final = tmp_path / "video.mp4"
    source = tmp_path / "staging.part"
    final.write_bytes(b"abcd")
    source.write_bytes(b"wxyz")
    assert not integrity._publish_no_replace(source, final)
    assert final.read_bytes() == b"abcd"
    assert source.read_bytes() == b"wxyz"
    item = {"name": final.name, "size": 4,
            "msg": SimpleNamespace(id=7, document=SimpleNamespace(id=9))}
    def identity_for(item, state, target):
        return integrity.download_identity(item, state, target,
                                           default_source="频道")
    identity = identity_for(item, None, final)
    digest = integrity._sha256_file(final)
    assert integrity.write_download_metadata(
        final, identity, digest, publish=integrity._publish_no_replace,
        metadata_paths=integrity._download_meta_paths,
        read_metadata=integrity._read_download_metadata,
        version=integrity.DOWNLOAD_META_VERSION)
    def matches():
        return asyncio.run(integrity.existing_download_matches(
            final, item, None, identity_for=identity_for,
            hash_file=integrity._sha256_file,
            metadata_paths=integrity._download_meta_paths,
            read_metadata=integrity._read_download_metadata))
    assert matches()
    final.write_bytes(b"wxyz")  # same length, different content
    assert not matches()


def test_retry_policy_independent():
    def valid(value):
        return retry.valid_retries(value, minimum=0, maximum=8)
    assert retry.resolve_retries({"params": {"retries": 0}},
                                 {"retries": 5}, valid=valid, default=3) == 0
    assert retry.resolve_retries({"params": {"retries": True}},
                                 {"retries": 5}, valid=valid, default=3) == 5
    assert retry._exec_cap(0) == 1
    assert retry._exec_cap(1) == 2
    assert retry.shard_stall_delay(99, jitter=0, backoff=(1, 3, 6)) == 6
    def classify(exc):
        return retry.classify_download_error(
            exc, control_types=(), control_names=set(),
            deterministic_names=set())
    assert classify(asyncio.CancelledError()) == "control"
    assert classify(DeterministicDownloadError()) == "deterministic"
    assert classify(TimeoutError()) == "transient"


def test_transfer_engine_independent(tmp_path):
    policy = transfer.TransferPolicy(4, 2, 1, 3, 0.01, 10, "频道")

    async def no_postprocess(path):
        return False

    hooks = transfer.TransferHooks(
        validate_target=integrity._validate_download_target,
        resume_identity=lambda task, mid, src, name: resume._resume_identity(
            task, mid, src, name, default_source=policy.default_source),
        prepare_resume=lambda work, ranges, identity, size:
            resume.prepare_resume_state(work, ranges, identity, size,
                                        part_size=policy.part_size),
        remove_resume_file=resume._remove_resume_file,
        marker_payload=resume._resume_marker_payload,
        read_resume_json=resume._read_resume_json,
        write_resume_json=resume._write_resume_json,
        control=lambda ctl, state: ctl.tripped(),
        net_sleep=asyncio.sleep, is_connected=lambda client: True,
        net_log=lambda line: None, shard_wait_for=asyncio.wait_for,
        shard_log=lambda line: None, stall_delay=lambda reset: 0,
        shard_sleep=asyncio.sleep, faststart=no_postprocess,
        publish=integrity._publish_no_replace,
        new_temp=integrity._new_simple_download_temp)

    data = b"abcdefgh"

    class Client:
        async def iter_download(self, media, *, offset, **kwargs):
            yield data[offset:]

        async def download_media(self, msg, *, file, progress_callback):
            with open(file, "wb") as stream:
                stream.write(data)
            progress_callback(len(data), len(data))

    async def run():
        ctl = SimpleNamespace(tripped=lambda: None)
        msg = SimpleNamespace(id=1, media=object())
        for method, name in ((transfer.parallel_download, "parallel.bin"),
                             (transfer.simple_download, "simple.bin")):
            path = tmp_path / name
            item = {"msg": msg, "size": len(data), "name": name}
            await method(Client(), item, str(path), ctl,
                         policy=policy, hooks=hooks)
            assert path.read_bytes() == data
            assert not (tmp_path / (name + ".dl")).exists()
            # An unrelated destination created before publication survives.
            path.write_bytes(b"existing")
            with pytest.raises(DeterministicDownloadError):
                await method(Client(), item, str(path), ctl,
                             policy=policy, hooks=hooks)
            assert path.read_bytes() == b"existing"

    asyncio.run(run())
