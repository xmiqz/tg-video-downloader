"""The cross-job receipt is bound to exact bytes, a source commit and a version."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tools.container_release import receipt, release_tags


SOURCE = "a" * 40
IDENTITIES = {name: "sha256:" + ch * 64
              for name, ch in zip(("index", "amd64", "arm64"), "123")}
ROOT = Path(__file__).resolve().parent.parent


def test_stable_tag_promotes_both_aliases_but_prerelease_does_not():
    assert release_tags("v3.0.0") == ("v3.0.0", "stable", "latest")
    assert release_tags("v3.0.0-rc.1") == ("v3.0.0-rc.1",)


@pytest.mark.parametrize("bad", ["main", "latest", "v3.0.0+build", "v3.0.0-", "v3.0.0-rc..1",
                                 "v3.0.0\n", "v3.0.0-" + "x" * 128])
def test_rejects_invalid_or_mutable_version_names(bad):
    with pytest.raises(ValueError):
        release_tags(bad)


def test_receipt_binds_archive_and_full_source(tmp_path):
    path = tmp_path / "candidate.tar"
    path.write_bytes(b"one archive")
    sealed = receipt(path, IDENTITIES, SOURCE, "v3.0.0")
    assert sealed == {
        **IDENTITIES,
        "archive": "sha256:" + hashlib.sha256(b"one archive").hexdigest(),
        "source": SOURCE,
        "version": "v3.0.0",
    }
    path.write_bytes(b"different archive")
    assert receipt(path, IDENTITIES, SOURCE, "v3.0.0") != sealed
    with pytest.raises(ValueError, match="full Git commit"):
        receipt(path, IDENTITIES, SOURCE[:7], "v3.0.0")
    with pytest.raises(ValueError, match="duplicate OCI"):
        receipt(path, {**IDENTITIES, "amd64": IDENTITIES["index"]}, SOURCE, "v3.0.0")


@pytest.mark.parametrize("mismatch", ["receipt", "archive", "version", "source"])
def test_promotion_rejects_changed_handoff_before_any_registry_command(tmp_path, mismatch):
    if sys.platform != "linux" or not all(shutil.which(tool) for tool in ("bash", "jq", "sha256sum")):
        pytest.skip("Linux promotion command dependencies not installed")
    archive = tmp_path / "candidate.tar"
    archive.write_bytes(b"tested bytes")
    version = "v3.0.0"
    source = SOURCE
    sealed = receipt(archive, IDENTITIES, source, version)
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(sealed, sort_keys=True) + "\n", encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if mismatch == "receipt":
        path.write_text("{}", encoding="utf-8")
    elif mismatch == "archive":
        archive.write_bytes(b"untested bytes")
    elif mismatch == "version":
        version = "v3.0.1"
    elif mismatch == "source":
        source = "b" * 40
    result = subprocess.run(
        ["bash", "tools/promote_container.sh", "/must-not-run-regctl", str(tmp_path),
         digest, source, version, "publish"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "must-not-run-regctl" not in result.stderr
    assert {"receipt": "FAILED", "archive": "differ", "version": "differ", "source": "differ"}[
        mismatch] in result.stdout
