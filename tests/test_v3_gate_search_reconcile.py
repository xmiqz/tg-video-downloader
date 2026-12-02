"""Reconcile task state and real resume artifacts without network access."""
from functools import partial
import json
from pathlib import Path

import pytest

import tvd_reconcile as reconcile
import tvd_resume as resume

PART = 8
reconcile_files = partial(
    reconcile.reconcile_artifacts, part_size=PART, default_source="channel",
    resume_identity=partial(resume._resume_identity, default_source="channel"),
    read_resume_json=resume._read_resume_json, manifest_matches=resume._resume_manifest_matches,
    marker_payload=resume._resume_marker_payload,
)


def video(mid, name, state="pending", size=13):
    return {"msg": mid, "name": name, "status": state, "size": size}


def dump(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def link(dest, target):
    try:
        dest.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links cannot be created on this host")


def setup_valid_work(folder, item):
    name, size = item["name"], item["size"]
    work = folder / (name + ".dl")
    work.write_bytes(b"w" * size)
    task = {"id": "sample", "channel": "offline"}
    identity = resume._resume_identity(task, item["msg"], "channel", name, default_source="channel")
    meta = resume._resume_manifest_payload(identity, size, PART, 2, "f" * 32)
    dump(folder / (work.name + ".meta"), meta)
    return task, work, meta


def test_matching_manifest_preserves_only_canonical_generation_markers(tmp_path):
    item = video(1, "video[1].mp4")
    task, work, manifest = setup_valid_work(tmp_path, item)
    marker = lambda token: tmp_path / (work.name + f".part{token}.done")
    good = resume._resume_marker_payload(manifest, 0, 0, 8)
    foreign = {**resume._resume_marker_payload(manifest, 1, 8, 5), "generation": "a" * 32}
    dump(marker("0"), good)
    dump(marker("1"), foreign)
    for bad in ("foo", "01", "2"):
        dump(marker(bad), good)
    outside = tmp_path / "external.txt"
    outside.write_bytes(b"survives")
    link(marker("9"), outside)
    def unrelated():
        return tmp_path / "video1.mp4.dl.part0.done"
    dump(unrelated(), foreign)

    assert reconcile_files(tmp_path, item, task=task, finished_ok=False) == (0, 5, 1, 0)
    assert outside.read_bytes() == b"survives" and unrelated().exists()
    assert marker("0").exists()
    assert not any(marker(t).exists() for t in ("1", "foo", "01", "2", "9"))
    assert reconcile_files(tmp_path, item, task=task, finished_ok=False) == (0, 0, 1, 0)


@pytest.mark.parametrize("artifact", ["work", "manifest"])
def test_linked_work_or_manifest_is_unlinked_without_reading_target(tmp_path, artifact):
    item = video(1, "video.mp4")
    task, work, manifest = setup_valid_work(tmp_path, item)
    meta = tmp_path / (work.name + ".meta")
    chosen = work if artifact == "work" else meta
    protected = tmp_path / "protected"
    chosen.rename(protected)
    intact = protected.read_bytes()
    link(chosen, protected)
    marker = tmp_path / (work.name + ".part0.done")
    dump(marker, resume._resume_marker_payload(manifest, 0, 0, 8))
    assert reconcile_files(tmp_path, item, task=task, finished_ok=False) == (1, 0, 0, 2 if artifact == "work" else 1)
    assert not chosen.exists() and not marker.exists() and protected.read_bytes() == intact


def test_finished_or_zero_size_reports_residual_artifacts_without_guessing(tmp_path):
    item = video(1, "video.mp4", size=0)
    for suffix in (".dl", ".dl.meta", ".dl.part0.done"):
        (tmp_path / (item["name"] + suffix)).write_text("stale")
    assert reconcile_files(tmp_path, item, finished_ok=False) == (0, 0, 0, 0)
    assert reconcile_files(tmp_path, item, finished_ok=True) == (1, 0, 0, 2)
    assert not list(tmp_path.iterdir())


def test_state_reconciliation_handles_size_mismatch_skip_and_stale_work(tmp_path, capsys):
    sentinel = tmp_path / "sentinel"
    sentinel.write_bytes(b"dont read")
    rows = [
        video(1, "unsafe-link.mp4", "done"),
        video(2, "kept-skipped.mp4", "skipped"),
        video(3, "wrong-size.mp4", "failed"),
        video(4, "zero-size-is-unknown.mp4", "pending", 0),
        video(5, "finishing.mp4", "done"),
        video(6, "untouched.mp4", "pending"),
        video(7, "../sentinel", "skipped"),
    ]
    link(tmp_path / rows[0]["name"], sentinel)
    for i, content in ((1,b"short"), (2,b"short"), (3,b"real"), (4,b"x" * 13)):
        (tmp_path / rows[i]["name"]).write_bytes(content)
    (tmp_path / "finishing.mp4.dl").write_bytes(b"stale")
    (tmp_path / "finishing.mp4.dl.meta").write_bytes(b"stale")
    (tmp_path / "finishing.mp4.dl.part0.done").write_bytes(b"stale")
    t = {"id": "sample", "folder": str(tmp_path), "items": rows}
    run = partial(reconcile.reconcile_task, t, part_size=PART,
                  done_statuses={"done","exists"}, active_statuses={"downloading"},
                  promotable_statuses={"pending","failed","downloading"}, reconcile_artifacts=reconcile_files)
    assert run() == {"changed": 4, "reset": 2, "promote": 1, "markers": 0, "stale_work": 3}
    assert [x["status"] for x in rows] == ["pending", "skipped", "pending", "exists", "done", "pending", "skipped"]
    assert sentinel.read_bytes() == b"dont read"
    assert run() == {"changed": 0, "reset": 0, "promote": 0, "markers": 0, "stale_work": 0}
    captured = capsys.readouterr().out
    assert "reset_unsafe_target" in captured and "reset_size" in captured and "promote_exists" in captured
    assert not any(x["name"] in captured for x in rows)


def test_failed_stat_and_artifact_inspection_do_not_leave_completed_claim(tmp_path, monkeypatch, capsys):
    item = video(1, "blocked.mp4", "done")
    target = tmp_path / item["name"]
    target.write_bytes(b"real")
    regular_stat = Path.stat
    calls = []

    def alternating_stat(path, *args, **kwargs):
        if path == target:
            calls.append(path)
            if len(calls) in (2, 4):
                raise PermissionError("cannot stat size")
        return regular_stat(path, *args, **kwargs)

    def unavailable(*args, **kwargs):
        raise OSError("storage temporarily unavailable")

    monkeypatch.setattr(reconcile.taskport, "resolve_item_path", lambda folder, name: folder / name)
    monkeypatch.setattr(Path, "stat", alternating_stat)
    task = {"folder": str(tmp_path), "items": [item]}
    assert reconcile.reconcile_task(
        task, part_size=PART, done_statuses={"done"}, active_statuses={"downloading"},
        promotable_statuses={"pending"}, reconcile_artifacts=unavailable,
    ) == {"changed": 1, "reset": 1, "promote": 0, "markers": 0, "stale_work": 0}
    assert item["status"] == "pending"
    assert "detail=-1/13" in capsys.readouterr().out


def test_purge_and_trim_report_atomically_and_keep_unremovable_marker(tmp_path, capsys):
    item = video(1, "video.mp4")
    t, work, meta = setup_valid_work(tmp_path, item)
    item2 = video(2, "orphan.mp4")
    orphan_meta = tmp_path / "orphan.mp4.dl.meta"
    orphan_meta.write_bytes(b"orphan")
    orphan_marker = tmp_path / "orphan.mp4.dl.part0.done"
    orphan_marker.write_bytes(b"orphan")
    old = tmp_path / (work.name + ".part1.done")
    old.write_bytes(b"legacy")
    unremovable = tmp_path / (work.name + ".partxyz.done")
    unremovable.mkdir()
    contents = unremovable / "keep"
    contents.write_bytes(b"must survive")
    good = tmp_path / (work.name + ".part0.done")
    dump(good, resume._resume_marker_payload(meta, 0, 0, 8))
    t.update(folder=str(tmp_path), items=[item, item2])
    counters = reconcile.reconcile_task(
        t, part_size=PART, done_statuses={"done"}, active_statuses={"downloading"},
        promotable_statuses={"pending"}, reconcile_artifacts=reconcile_files,
    )
    assert counters == {"changed": 2, "reset": 0, "promote": 0, "markers": 3, "stale_work": 0}
    assert not orphan_meta.exists() and not orphan_marker.exists() and not old.exists()
    assert good.exists() and contents.read_bytes() == b"must survive"
    out = capsys.readouterr().out
    assert "kind=markers_purge" in out and "kind=markers_trim" in out
