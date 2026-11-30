import asyncio
from types import SimpleNamespace

import pytest

import taskport
import tg_video_dl as core


@pytest.mark.parametrize("name", [
    "", ".", "..", "../escape.mp4", "..\\escape.mp4",
    "/tmp/escape.mp4", "C:escape.mp4", "C:\\escape.mp4",
    "folder/name.mp4", "folder\\name.mp4", "bad:name.mp4",
    "bad?name.mp4", "bad*.mp4", "trailing.", "trailing ",
    "CON", "con.mp4", "NUL.txt", "COM1.mp4", "LPT9.log",
    "bad\x00name.mp4",
])
def test_parse_bundle_rejects_unsafe_media_filenames(name):
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{
            "channel": "c", "channel_title": "t", "folder_rel": "safe",
            "items": [{"msg": 1, "name": name, "size": 10}],
        }],
    }
    with pytest.raises(ValueError):
        taskport.parse_bundle(payload)


@pytest.mark.parametrize("name", ["video.mp4", "电影 2026.mp4", "part-01.mkv"])
def test_parse_bundle_accepts_portable_media_basenames(name):
    payload = {
        "format": "tgvd-task-bundle", "version": 1,
        "tasks": [{
            "channel": "c", "channel_title": "t", "folder_rel": "safe",
            "items": [{"msg": 1, "name": name, "size": 10}],
        }],
    }
    parsed = taskport.parse_bundle(payload)
    assert parsed[0]["items"][0]["name"] == name


def test_validate_media_target_resolves_inside_folder(tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    target = taskport.validate_media_target(folder, "video.mp4")
    assert target == (folder / "video.mp4").resolve()
    assert target.parent == folder.resolve()


def test_validate_media_target_rejects_symlinked_parent(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "linked"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    with pytest.raises(ValueError, match="符号链接"):
        taskport.validate_media_target(link, "video.mp4")


def test_validate_media_target_rejects_symlinked_existing_file(tmp_path):
    real = tmp_path / "real.mp4"
    real.write_bytes(b"safe")
    link = tmp_path / "video.mp4"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    with pytest.raises(ValueError, match="符号链接"):
        taskport.validate_media_target(tmp_path, "video.mp4")


def test_download_one_revalidates_target_before_any_io(tmp_path):
    async def run():
        with pytest.raises(ValueError, match="不安全的媒体目标"):
            await core.download_one(
                object(),
                {"msg": SimpleNamespace(id=1), "size": 1},
                str(tmp_path / ".." / "escape.mp4"),
                SimpleNamespace(tripped=lambda: None),
            )

    asyncio.run(run())



def test_validate_media_target_rejects_parent_traversal(tmp_path):
    folder = tmp_path / "safe" / ".." / "outside"
    with pytest.raises(ValueError, match="父级路径跳转"):
        taskport.validate_media_target(folder, "video.mp4")



def test_validate_media_target_rejection_does_not_touch_symlink_target(tmp_path):
    real = tmp_path / "real.mp4"
    real.write_bytes(b"keep-this-content")
    link = tmp_path / "video.mp4"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    with pytest.raises(ValueError):
        taskport.validate_media_target(tmp_path, "video.mp4")
    assert real.read_bytes() == b"keep-this-content"
