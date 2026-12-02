"""Ensure CI and all desktop builds consume their corresponding hash locks."""
from pathlib import Path
import re

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
import pytest


ROOT = Path(__file__).resolve().parents[1]


def _lock(file_name, target):
    path = ROOT / file_name
    content = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                        if not line.lstrip().startswith("#"))
    selected = {}
    for entry in content.replace("\\\n", " ").splitlines():
        if not entry.strip():
            continue
        spec, *hashes = re.split(r"\s+(?=--hash=)", entry.strip())
        req = Requirement(spec)
        assert re.fullmatch(r"==[^*,]+", str(req.specifier))
        assert hashes and all(re.fullmatch(r"--hash=sha256:[a-f0-9]{64}", h) for h in hashes)
        if req.marker is None or req.marker.evaluate(target):
            name = canonicalize_name(req.name)
            assert name not in selected
            selected[name] = str(req.specifier)[2:]
    return selected


def _direct(name):
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        if line.startswith("-r "):
            yield from _direct(line[3:])
        elif line.strip() and not line.startswith("#"):
            yield Requirement(line)


@pytest.mark.parametrize(("mode", "platform", "machine"), [
    ("windows", "win32", "AMD64"), ("windows", "win32", "ARM64"),
    ("cli", "linux", "x86_64"), ("cli", "linux", "aarch64"),
    ("cli", "darwin", "x86_64"), ("cli", "darwin", "arm64"),
    ("ci", "linux", "x86_64"), ("ci", "win32", "AMD64"),
])
def test_targets_have_matching_direct_deps_and_platform_markers(mode, platform, machine):
    env = {**default_environment(), "python_version": "3.12", "sys_platform": platform,
           "platform_machine": machine}
    source = "requirements-dev.txt" if mode == "ci" else f"requirements-desktop-{mode}.txt"
    lock = "requirements-ci-lock.txt" if mode == "ci" else f"requirements-desktop-{mode}-lock.txt"
    versions = _lock(lock, env)
    for req in _direct(source):
        assert req.specifier.contains(versions[canonicalize_name(req.name)])
    assert ("macholib" in versions) == (platform == "darwin")
    assert ("pefile" in versions) == (platform == "win32")
    assert ("pywin32-ctypes" in versions) == (platform == "win32")
    assert ("colorama" in versions) == (mode == "ci" and platform == "win32")
    assert ("segno" in versions) == (mode != "cli")
    assert "certifi" in versions
    tools = _lock("requirements-build-tools-lock.txt", env)
    assert set(tools) == {"pip", "setuptools"} and versions["setuptools"] == tools["setuptools"]


def test_workflow_checks_hashes_and_exercises_packaging_on_release_branch():
    yaml = pytest.importorskip("yaml")
    folder = ROOT / ".github/workflows"
    build = yaml.safe_load((folder / "build.yml").read_text(encoding="utf-8"))
    ci = yaml.safe_load((folder / "ci.yml").read_text(encoding="utf-8"))
    pr = build.get("on", build.get(True))["pull_request"]
    assert "release/3.0" in pr["branches"]
    assert "requirements-desktop-*.txt" in pr["paths"]
    for job, scopes in ((build["jobs"]["build"], ["desktop-cli", "desktop-windows"]),
                        (ci["jobs"]["tests"], ["ci"])):
        assert any(step.get("with", {}).get("python-version") == "3.12" for step in job["steps"])
        script = "\n".join(step.get("run", "") for step in job["steps"])
        for scope in scopes:
            install = next(line for line in script.splitlines()
                           if "pip install" in line and f"requirements-{scope}-lock.txt" in line)
            for flag in ("--require-hashes", "--no-build-isolation",
                         "--only-binary=:all:", "--no-binary=pyaes"):
                assert flag in install
        assert "pip check" in script
