"""Kill a child at a real storage boundary and reload in a fresh process."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest


WORKER = Path(__file__).with_name("_crash_recovery_worker.py")


def _worker(phase, root):
    return [sys.executable, "-u", str(WORKER), phase, str(root)]


def _kill_at_checkpoint(phase, root):
    marker = root / "checkpoint"
    deadline = time.monotonic() + 20
    process = subprocess.Popen(_worker(phase, root), cwd=root,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True)
    try:
        while not marker.exists():
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                pytest.fail(f"worker exited early: {stdout}\n{stderr}")
            if time.monotonic() >= deadline:
                pytest.fail(f"checkpoint not reached: {phase}")
            time.sleep(0.02)
        assert process.poll() is None, "fixture did not block at the checkpoint"
        process.kill()
        _, stderr = process.communicate(timeout=10)
        if os.name == "nt":
            assert process.returncode != 0, stderr
        else:
            assert process.returncode == -signal.SIGKILL, stderr
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)


def _restart(phase, root):
    run = subprocess.run(_worker(phase, root), cwd=root, capture_output=True,
                         text=True, timeout=20, check=True)
    return json.loads(run.stdout.splitlines()[-1])


@pytest.mark.parametrize(("phase", "selected"), [("task-before", "before"), ("task-after", "after")])
def test_killed_task_writer_leaves_one_complete_visible_generation(tmp_path, phase, selected):
    old = {"id": "sample", "title": "before", "items": []}
    primary = tmp_path / "sample.json"
    original = json.dumps(old, indent=2).encode("utf-8")
    primary.write_bytes(original)
    unrelated = tmp_path / "untouched.bin"
    unrelated.write_bytes(b"unrelated")
    _kill_at_checkpoint(phase, tmp_path)

    assert json.loads(primary.read_bytes())["title"] == selected
    assert _restart("load", tmp_path) == [dict(old, title=selected)]
    previous = list(tmp_path.glob("sample.json.previous-*"))
    assert len(previous) == 1 and previous[0].read_bytes() == original
    leftovers = list(tmp_path.glob(".sample.json.*.tmp"))
    assert len(leftovers) == int(phase == "task-before")
    if leftovers:
        assert json.loads(leftovers[0].read_bytes()) == dict(old, title="after")
    assert unrelated.read_bytes() == b"unrelated"


@pytest.mark.parametrize(
    ("phase", "expected_offsets"), [("shard-before", [0, 4]), ("shard-after", [4])])
def test_killed_download_only_reuses_durably_marked_shard(tmp_path, phase, expected_offsets):
    unrelated = tmp_path / "untouched.bin"
    unrelated.write_bytes(b"unrelated")
    _kill_at_checkpoint(phase, tmp_path)

    assert not (tmp_path / "clip.mp4").exists()
    assert (tmp_path / "clip.mp4.dl").read_bytes()[:4] == b"ABCD"
    assert (tmp_path / "clip.mp4.dl.meta").is_file()
    assert not (tmp_path / "clip.mp4.dl.part1.done").exists()
    assert (tmp_path / "clip.mp4.dl.part0.done").is_file() == (phase == "shard-after")
    assert _restart("resume", tmp_path) == expected_offsets
    assert (tmp_path / "clip.mp4").read_bytes() == b"ABCDEFGH"
    assert not list(tmp_path.glob("clip.mp4.dl*"))
    assert unrelated.read_bytes() == b"unrelated"
