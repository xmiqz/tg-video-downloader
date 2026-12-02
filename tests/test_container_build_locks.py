"""Guard the inputs consumed by the Linux container build."""
from pathlib import Path
import re

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parent.parent


def _pinned_versions(file_name: str) -> dict[str, str]:
    raw = (ROOT / file_name).read_text(encoding="utf-8")
    without_comments = "\n".join(line for line in raw.splitlines()
                                 if not line.lstrip().startswith("#"))
    entries = without_comments.replace("\\\n", " ").splitlines()
    result = {}
    for entry in entries:
        if not entry.strip():
            continue
        parts = entry.split()
        spec = Requirement(parts[0])
        assert spec.marker is None and not spec.extras and spec.url is None
        assert re.fullmatch(r"==[^*]+", str(spec.specifier))
        assert len(parts) >= 2
        assert all(re.fullmatch(r"--hash=sha256:[a-f0-9]{64}", h) for h in parts[1:])
        name = canonicalize_name(spec.name)
        assert name not in result
        result[name] = str(spec.specifier)[2:]
    return result


def test_container_lock_satisfies_declared_direct_requirements():
    locked = _pinned_versions("requirements-server-lock.txt")
    for line in (ROOT / "requirements-server.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        req = Requirement(line)
        assert req.specifier.contains(locked[canonicalize_name(req.name)])
    assert set(_pinned_versions("requirements-server-build-lock.txt")) == {"pip", "setuptools"}
    assert locked.keys().isdisjoint({"pip", "setuptools"})


def test_both_container_stages_share_the_locked_base_and_install_only_locked_deps():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    stages = re.findall(r"^FROM (\S+) AS (\w+)$", text, re.M)
    assert [stage for _, stage in stages] == ["builder", "runtime"]
    assert stages[0][0] == stages[1][0]
    assert re.fullmatch(r"python:3\.12-slim@sha256:[a-f0-9]{64}", stages[0][0])
    assert text.count("pip install --require-hashes") == 2
    assert "pip install --upgrade" not in text
    assert "-r requirements-server-build-lock.txt" in text
    assert "-r requirements-server-lock.txt" in text
    assert "--no-build-isolation" in text and "--no-binary=pyaes" in text
    assert "pip check" in text


def test_both_container_pr_workflows_follow_lock_changes():
    for name in ("container.yml", "container-promotion-check.yml"):
        workflow = ROOT / ".github" / "workflows" / name
        # The standalone rehearsal may be replaced by the same workflow.
        if name == "container.yml" or workflow.exists():
            assert '"requirements-server*.txt"' in workflow.read_text(encoding="utf-8")
