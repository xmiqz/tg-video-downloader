"""Read an OCI index without modifying it; cryptographically bind release to smoke tests."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

INDEX_TYPE = "application/vnd.oci.image.index.v1+json"
IMAGE_TYPE = "application/vnd.oci.image.manifest.v1+json"
PLATFORMS = ("amd64", "arm64")
SHA256 = re.compile(r"sha256:[0-9a-f]{64}")


def _descriptor_digest(descriptor):
    if not isinstance(descriptor, dict) or descriptor.get("mediaType") != IMAGE_TYPE:
        raise ValueError("expected OCI image manifest descriptor")
    digest = descriptor.get("digest")
    size = descriptor.get("size")
    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise ValueError("invalid manifest digest")
    if type(size) is not int or size <= 0:
        raise ValueError("invalid manifest size")
    return digest


def inspect_index(raw: bytes, expected: str | None = None) -> dict:
    """Return the index hash and exact runnable manifest for each architecture."""
    digest = "sha256:" + sha256(raw).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("index bytes do not match expected digest")
    index = json.loads(raw)
    if not isinstance(index, dict) or index.get("schemaVersion") != 2 or index.get("mediaType") != INDEX_TYPE:
        raise ValueError("expected OCI image index")
    manifests = index.get("manifests")
    if not isinstance(manifests, list):
        raise ValueError("invalid descriptor list")
    images: dict[str, str] = {}
    attests: set[str] = set()
    seen: set[str] = set()
    for descriptor in manifests:
        entry_digest = _descriptor_digest(descriptor)
        if entry_digest in seen:
            raise ValueError("duplicate descriptor digest")
        seen.add(entry_digest)
        platform = descriptor.get("platform")
        annotations = descriptor.get("annotations", {})
        if not isinstance(platform, dict) or not isinstance(annotations, dict):
            raise ValueError("invalid descriptor metadata")
        os, arch = platform.get("os"), platform.get("architecture")
        flavor = annotations.get("vnd.docker.reference.type")
        if os == "linux" and arch in PLATFORMS and flavor is None:
            if arch in images:
                raise ValueError(f"duplicate platform linux/{arch}")
            images[arch] = entry_digest
        elif os == arch == "unknown" and flavor == "attestation-manifest":
            subject = annotations.get("vnd.docker.reference.digest")
            if not isinstance(subject, str) or not SHA256.fullmatch(subject) or subject in attests:
                raise ValueError("bad or duplicate attestation target")
            attests.add(subject)
        else:
            raise ValueError("unexpected platform or descriptor type")
    if set(images) != set(PLATFORMS):
        raise ValueError("index must contain exactly linux/amd64 and linux/arm64")
    if attests != set(images.values()):
        raise ValueError("each runnable manifest must have one attached attestation")
    return {"index": digest, **images}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--expect", help="fail unless the raw index has this digest")
    args = parser.parse_args()
    try:
        result = inspect_index(args.path.read_bytes(), args.expect)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"container index rejected: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
