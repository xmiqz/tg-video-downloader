"""Isolated subprocess fixtures for test_process_crash_recovery."""
import asyncio
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tg_video_dl as core
import tvd_storage as storage


def checkpoint(root):
    (root / "checkpoint").touch()
    threading.Event().wait()


def save_task(root, phase):
    task = {"id": "sample", "title": "after", "items": []}
    dest = root / "sample.json"
    replace = os.replace

    def at_replace(source, target):
        if Path(target) != dest:
            return replace(source, target)
        if phase == "task-before":
            checkpoint(root)
        replace(source, target)
        if phase == "task-after":
            checkpoint(root)

    os.replace = at_replace
    try:
        assert storage.write_task(
            task, True, root=root, path_for=lambda _t: dest,
            log=print, rotate=storage._bak_rotate)
    finally:
        os.replace = replace


def load_tasks(root):
    def load(path, task_id):
        return storage.load_task_path(
            path, task_id, read_payload=lambda p, ident:
                storage._read_task_payload(p, ident, schema_version=1),
            recover=lambda *_args: None, log=print)

    print(json.dumps(storage.load_tasks(root=root, load_path=load), ensure_ascii=True))


def download(root, phase):
    core.configure_data_dir(root / "app-data")
    core.PART = 4
    core.CONCURRENT = 1
    data = b"ABCDEFGH"
    offsets = []

    class Client:
        async def _chunks(self, start):
            # A second shard can acquire the semaphore before the first
            # marker is committed. Do not let it progress in the crash run.
            if phase != "resume" and start != 0:
                await asyncio.Event().wait()
            yield data[start:start + core.PART]

        def iter_download(self, _media, *, offset, request_size, file_size):
            offsets.append(offset)
            return self._chunks(offset)

    write_json = core._write_resume_json

    def at_marker(path, payload):
        first_marker = str(path).endswith(".part0.done")
        if first_marker and phase == "shard-before":
            checkpoint(root)
        write_json(path, payload)
        if first_marker and phase == "shard-after":
            checkpoint(root)

    core._write_resume_json = at_marker
    item = {"name": "clip.mp4", "size": len(data), "src": core.SRC_CHANNEL,
            "msg": SimpleNamespace(
                id=1, media=SimpleNamespace(document=SimpleNamespace(id=22)))}
    state = {"monitor": None, "session": SimpleNamespace(
        task={"id": "sample", "channel": "sample", "folder": str(root)})}
    asyncio.run(core.parallel_download(
        Client(), item, str(root / item["name"]), SimpleNamespace(tripped=lambda: None), state))
    print(json.dumps(offsets))


if __name__ == "__main__":
    phase, raw_root = sys.argv[1:]
    root = Path(raw_root).resolve()
    if phase.startswith("task-"):
        save_task(root, phase)
    elif phase == "load":
        load_tasks(root)
    elif phase in {"shard-before", "shard-after", "resume"}:
        download(root, phase)
    else:
        raise ValueError("unknown test phase")
