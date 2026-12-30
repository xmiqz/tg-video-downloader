"""Create an offline catalog beside portable binaries from one TVD build.

Run as python -m tools.portable_catalog DIRECTORY --version VERSION --build FULL_SHA.
Supply the printed catalog digest to clients through a trusted separate channel.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tvd_update import UpdateError, _digest, _plain, _version


def _check_stamp(binary, version, build):
    archive = CArchiveReader(str(binary))
    names = [n for n in archive.toc if n.replace("\\", "/") == "assets/version.json"]
    if len(names) != 1:
        raise ValueError("missing_version_stamp")
    stamp = json.loads(archive.extract(names[0]))
    if (not isinstance(stamp, dict) or stamp.get("version") != version
            or stamp.get("build") != build[:7]):
        raise ValueError("inconsistent_version_stamp")
    has_gui = any(n.replace("\\", "/") == "web/index.html" for n in archive.toc)
    if binary.suffix == ".exe":
        with binary.open("rb") as f:
            if f.read(2) != b"MZ":
                raise ValueError("not_windows_executable")
            f.seek(60)
            f.seek(int.from_bytes(f.read(4), "little"))
            if f.read(4) != b"PE\0\0":
                raise ValueError("invalid_windows_header")
            machine = int.from_bytes(f.read(2), "little")
            if machine != (0xAA64 if binary.name.endswith("_ARM64.exe") else 0x8664):
                raise ValueError("wrong_windows_architecture")
        if ("_TUI" in binary.name) == has_gui:
            raise ValueError("wrong_application_kind")
        return
    # build_cli emits an architecture-specific, 64-bit console executable.
    # The embedded version stamp alone cannot distinguish these four targets.
    if has_gui:
        raise ValueError("wrong_application_kind")
    with binary.open("rb") as f:
        header = f.read(64)
    arm64 = binary.name.endswith("_arm64")
    if "_linux_" in binary.name:
        if (len(header) != 64 or header[:7] != b"\x7fELF\x02\x01\x01"
                or int.from_bytes(header[16:18], "little") not in (2, 3)):
            raise ValueError("invalid_linux_executable")
        if int.from_bytes(header[18:20], "little") != (183 if arm64 else 62):
            raise ValueError("wrong_linux_architecture")
    elif "_mac_" in binary.name:
        if (len(header) < 32 or header[:4] != b"\xcf\xfa\xed\xfe"
                or int.from_bytes(header[12:16], "little") != 2):
            raise ValueError("invalid_macos_executable")
        if int.from_bytes(header[4:8], "little") != (0x0100000C if arm64 else 0x01000007):
            raise ValueError("wrong_macos_architecture")
    else:
        raise ValueError("unsupported_portable_asset")


def create(directory, version, build):
    directory = _plain(Path(directory).absolute(), directory=True)
    _version(version)
    if not re.fullmatch("[0-9a-f]{40}", build):
        raise ValueError("full_build_sha_required")
    rows = []
    for extension in (".exe", "_ARM64.exe", "_TUI.exe", "_TUI_ARM64.exe",
                      "_linux_x64", "_linux_arm64", "_mac_x64", "_mac_arm64"):
        matches = [directory / (prefix + extension) for prefix in ("TG视频下载器", "TGVideoDownloader")
                   if (directory / (prefix + extension)).exists()]
        if len(matches) > 1:
            raise ValueError("ambiguous_asset_names")
        if not matches:
            continue
        binary = _plain(matches[0])
        _check_stamp(binary, version, build)
        rows.append(dict(file=binary.name, version=version, build=build,
                         size=binary.stat().st_size, sha256=_digest(binary)))
    if not rows:
        raise ValueError("no_portable_assets")
    catalog = {"schema": 1, "releases": rows}
    raw = (json.dumps(catalog, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if json.loads(raw) != catalog:
        raise ValueError("invalid_catalog")
    with (directory / "catalog.json").open("xb") as stream:
        stream.write(raw)
    return {"sha256": hashlib.sha256(raw).hexdigest(), "assets": len(rows)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory")
    p.add_argument("--version", required=True)
    p.add_argument("--build", required=True)
    args = p.parse_args()
    try:
        result = create(args.directory, args.version, args.build)
    except (OSError, ValueError, UpdateError) as exc:
        p.error(str(exc))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
