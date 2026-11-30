"""Unit tests for newly extracted modules without importing the engine."""
import struct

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
