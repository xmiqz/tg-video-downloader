import json
import subprocess
import sys

import pytest

from tools.container_index import IMAGE_TYPE, INDEX_TYPE, inspect_index


def fake_digest(n):
    return "sha256:" + format(n, "064x")


def spec():
    descriptors = []
    for i, arch in enumerate(("amd64", "arm64"), start=1):
        descriptors.append(dict(mediaType=IMAGE_TYPE, digest=fake_digest(i), size=10,
                                platform={"os": "linux", "architecture": arch}))
        descriptors.append(dict(mediaType=IMAGE_TYPE, digest=fake_digest(i + 2), size=10,
                                platform={"os": "unknown", "architecture": "unknown"},
                                annotations={"vnd.docker.reference.type": "attestation-manifest",
                                             "vnd.docker.reference.digest": fake_digest(i)}))
    return {"mediaType": INDEX_TYPE, "schemaVersion": 2, "manifests": descriptors}


def raw(data):
    return json.dumps(data).encode()


def test_reports_runnable_manifest_digests_and_rejects_changed_raw_bytes():
    body = raw(spec())
    info = inspect_index(body)
    assert info == {"index": info["index"], "amd64": fake_digest(1), "arm64": fake_digest(2)}
    assert inspect_index(body, info["index"]) == info
    with pytest.raises(ValueError, match="index bytes"):
        inspect_index(body + b"\n", info["index"])


@pytest.mark.parametrize(
    "mutate, error",
    [
        (lambda i: i.remove(i[2]), "runnable|exactly"),
        (lambda i: i.remove(i[1]), "attestation"),
        (lambda i: i[1]["annotations"].update({"vnd.docker.reference.digest": fake_digest(20)}), "attestation"),
        (lambda i: i[2]["platform"].update({"architecture": "amd64"}), "duplicate platform"),
        (lambda i: i[0].update(digest=i[2]["digest"]), "duplicate descriptor"),
        (lambda i: i[1]["platform"].update({"os": "linux"}), "unexpected platform"),
        (lambda i: i[0].update(size=True), "manifest size"),
        (lambda i: i[0].update(digest="../arbitrary"), "manifest digest"),
    ],
)
def test_malformed_and_substituted_manifests_are_refused(mutate, error):
    index = spec()
    mutate(index["manifests"])
    with pytest.raises(ValueError, match=error):
        inspect_index(raw(index))


def test_cli_does_not_emit_result_on_wrong_digest(tmp_path):
    path = tmp_path / "index.json"
    path.write_bytes(raw(spec()))
    proc = subprocess.run(
        [sys.executable, "-m", "tools.container_index", str(path), "--expect", fake_digest(1)],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 1 and not proc.stdout
    assert "index bytes do not match" in proc.stderr
