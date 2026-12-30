"""Resolve a fixed, relocatable CPython and the server's locked distributions.

Only use network when the builder requests an explicit cache fill. No installer,
wheel hooks or other code from the target platform run on the build host.
"""
from __future__ import annotations

import hashlib
import io
import json
import pathlib
import re
import tarfile
import tempfile
import urllib.parse
import urllib.request
import zipfile

SITE = "python/lib/python3.12/site-packages/"
PYTHON = "python/bin/python3.12"
_AV_TAGS = {
    "linux-x86_64": "manylinux_2_28_x86_64",
    "linux-aarch64": "manylinux_2_28_aarch64",
    "macos-x86_64": "macosx_11_0_x86_64",
    "macos-aarch64": "macosx_14_0_arm64",
}


def _url(name):
    if name.startswith("cpython-"):
        version = name.split("+")[1].split("-")[0]
        return ("https://github.com/astral-sh/python-build-standalone/releases/"
                f"download/{version}/{urllib.parse.quote(name)}")
    project, version, *_ = name.removesuffix(".tar.gz").split("-")
    endpoint = f"https://pypi.org/pypi/{project}/{version}/json"
    with urllib.request.urlopen(endpoint, timeout=30) as response:
        urls = json.load(response)["urls"]
    for item in urls:
        parsed = urllib.parse.urlsplit(item["url"])
        if (item["filename"] == name and parsed.scheme == "https"
                and parsed.netloc == "files.pythonhosted.org"):
            return item["url"]
    raise ValueError(f"No matching distribution for {name}")


def _read(cache, name, digest, fetch):
    if not re.fullmatch(r"[\w.-][\w.+-]+", name) or ".." in name:
        raise ValueError("Invalid package file name")
    path = cache / name
    if not path.exists() and fetch:
        cache.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(_url(name), timeout=180) as response:
            data = response.read(128 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Download checksum mismatch for {name}")
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as file:
            file.write(data)
        pathlib.Path(file.name).replace(path)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Cache checksum mismatch for {name}")
    return io.BytesIO(data)


def _lock(platform, arch, runtime_lock, server_lock):
    groups = json.loads(runtime_lock)
    pinned = dict(groups["common"], **groups[f"{platform}-{arch}"])
    if platform == "macos":
        pinned.update(groups["macos"])
    server = {}
    for line in server_lock.replace("\\\n", " ").splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            server[(name.lower().replace("-", "_"), version.split()[0])] = set(
                re.findall(r"--hash=sha256:([0-9a-f]{64})", line))
    for name, digest in pinned.items():
        if name.startswith(("cpython-", "pyobjc_")):
            continue
        project, version, *_ = name.removesuffix(".tar.gz").split("-")
        allowed = server.pop((project, version), set())
        if project == "av":
            # The server lock lists only the two Linux PyAV hashes. Require
            # that exact pair and the same version on all four platforms.
            # _read verifies the bytes against the target-specific pin.
            prefix = f"av-{version}-cp312-abi3-"
            linux = {
                groups[key].get(prefix + tag + ".whl")
                for key, tag in _AV_TAGS.items() if key.startswith("linux-")
            }
            expected = prefix + _AV_TAGS[f"{platform}-{arch}"] + ".whl"
            if name != expected or len(linux) != 2 or linux != allowed:
                raise ValueError(f"PyAV target or version outside server lock: {name}")
        elif digest not in allowed:
            raise ValueError(f"Distribution outside server lock: {name}")
    if server:
        raise ValueError(f"Missing distributions: {sorted(server)}")
    return pinned


def _runtime_member(name):
    # Keep the runtime and its licenses. Do not ship pip, tests, headers,
    # Python development tools or virtual environment bootstrappers.
    if name == PYTHON or name.startswith(("python/licenses/", "python/LICENSE")):
        return True
    if not name.startswith("python/lib/"):
        return False
    parts = pathlib.PurePosixPath(name).parts
    # GTK/WebKit and AppKit/WebKit are the only packaged desktop frontends.
    # The native _tkinter extension sits outside the tkinter package and links
    # to Tcl/Tk libraries that are intentionally absent from these runtimes.
    if parts[-1].startswith("_tkinter.") or any(p in parts for p in (
            "site-packages", "test", "tests", "ensurepip", "idlelib",
            "tkinter", "__pycache__")):
        return False
    if name.endswith((".a", ".pyc")) or "/config-3.12" in name:
        return False
    return name.startswith(("python/lib/python3.12/", "python/lib/libpython"))


def runtime_files(platform, arch, cache, fetch, runtime_lock, server_lock):
    """Yield regular files only. The caller validates relative names and collisions."""
    pinned = _lock(platform, arch, runtime_lock, server_lock)
    for name, digest in pinned.items():
        data = _read(cache, name, digest, fetch)
        if name.endswith(".whl"):
            with zipfile.ZipFile(data) as wheel:
                for item in wheel.infolist():
                    if item.is_dir():
                        continue
                    if ".data/data/share/man/" in item.filename:
                        continue
                    if ".data/" in item.filename:
                        raise ValueError(f"Unsupported wheel layout in {name}")
                    yield SITE + item.filename, wheel.read(item), 0o644
        elif name.startswith("pyaes-"):
            # Pure-Python source distribution with no platform build step.
            with tarfile.open(fileobj=data, mode="r:gz") as source:
                for entry in source:
                    relative = entry.name.partition("/")[2]
                    if entry.isfile() and (relative.startswith("pyaes/")
                                           or relative == "LICENSE.txt"):
                        target = "pyaes/" + relative if relative == "LICENSE.txt" else relative
                        yield SITE + target, source.extractfile(entry).read(), 0o644
        elif name.startswith("cpython-"):
            with tarfile.open(fileobj=data, mode="r:gz") as distribution:
                for item in distribution:
                    if item.isfile() and _runtime_member(item.name):
                        yield (item.name, distribution.extractfile(item).read(),
                               0o755 if item.mode & 0o111 else 0o644)
        else:
            raise ValueError(f"Unsupported distribution: {name}")
