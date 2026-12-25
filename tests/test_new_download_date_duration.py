"""Independent regression tests for new-download date/duration filtering."""
from types import SimpleNamespace

import tvd_search_filters as filters


def test_date_range_is_inclusive_and_keeps_unknown_dates():
    lower = filters._parse_date("2026-01-01")
    upper = filters._parse_date("2026-01-31")
    assert filters._date_in_range(filters._parse_date("2026-01-01"), lower, upper)
    assert filters._date_in_range(filters._parse_date("2026-01-31"), lower, upper)
    assert not filters._date_in_range(
        filters._parse_date("2025-12-31"), lower, upper)
    assert not filters._date_in_range(
        filters._parse_date("2026-02-01"), lower, upper)
    assert filters._date_in_range(None, lower, upper)


def test_video_duration_uses_video_attribute_and_rejects_invalid_values():
    video_type = type(
        "DocumentAttributeVideo", (), {
            "__init__": lambda self, duration: setattr(self, "duration", duration),
        })
    filename_type = type(
        "DocumentAttributeFilename", (), {
            "__init__": lambda self, file_name: setattr(self, "file_name", file_name),
        })
    document = SimpleNamespace(attributes=[
        filename_type(file_name="sample.mp4"),
        video_type(duration=95),
    ])
    assert filters._document_duration(document) == 95
    assert filters._document_duration(SimpleNamespace(attributes=[])) is None
    assert filters._document_duration(None) is None
    assert filters._document_duration(
        SimpleNamespace(attributes=[video_type(duration=-1)])) is None
    assert filters._document_duration(
        SimpleNamespace(attributes=[video_type(duration="bad")])) is None
    assert filters._document_duration(
        SimpleNamespace(attributes=[video_type(duration=float("nan"))])) is None
    assert filters._document_duration(
        SimpleNamespace(attributes=[video_type(duration=float("inf"))])) is None
    assert filters._document_duration(
        SimpleNamespace(attributes=[video_type(duration=1.5)])) == 1.5
    assert filters._document_duration(SimpleNamespace(attributes=[video_type(duration=None)])) is None
    assert not filters._duration_in_range(1.5, 0, 1)


def test_duration_range_is_inclusive_and_supports_one_sided_bounds():
    assert filters._duration_in_range(60, 60, 120)
    assert filters._duration_in_range(120, 60, 120)
    assert not filters._duration_in_range(59, 60, 120)
    assert not filters._duration_in_range(121, 60, 120)
    assert not filters._duration_in_range(59, 60, None)
    assert filters._duration_in_range(59, None, 60)
    assert filters._duration_in_range(None, 0, 0)
    assert not filters._duration_in_range(None, 60, 0)


def test_duration_range_rejects_reversed_negative_or_invalid_bounds():
    assert not filters._duration_in_range(60, 120, 60)
    assert not filters._duration_in_range(60, -1, 120)
    assert not filters._duration_in_range(60, "bad", 120)
    assert not filters._duration_in_range(60, float("nan"), 120)
    assert not filters._duration_in_range(60, 0, float("inf"))
    assert not filters._duration_in_range(60, float("-inf"), 120)
    assert not filters._duration_in_range(float("nan"), 0, 120)
    assert not filters._duration_in_range(float("inf"), 0, 120)
