"""Transport identity and tag policy for a tested OCI release candidate."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

from tools.container_index import SHA256


def release_tags(version: str) -> tuple[str, ...]:
    if len(version) > 128 or not re.fullmatch(
        r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", version
    ):
        raise ValueError("version is not a supported OCI release tag")
    if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-rc\.[0-9]+", version):
        return (version, "rc")
    return (version,) if "-" in version else (version, "stable", "latest")


def receipt(archive: Path, identities: dict, source: str, version: str) -> dict:
    release_tags(version)
    if not re.fullmatch(r"[0-9a-f]{40}", source):
        raise ValueError("source must be a full Git commit SHA")
    if set(identities) != {"index", "amd64", "arm64"} or any(
        not isinstance(digest, str) or not SHA256.fullmatch(digest)
        for digest in identities.values()
    ):
        raise ValueError("expected a tested OCI index and exactly two platform digests")
    if len(set(identities.values())) != 3:
        raise ValueError("duplicate OCI digests")
    with archive.open("rb") as handle:
        archive_hash = hashlib.file_digest(handle, "sha256").hexdigest()
    return {**identities, "archive": "sha256:" + archive_hash, "source": source, "version": version}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    tags = commands.add_parser("tags")
    tags.add_argument("version")
    seal = commands.add_parser("receipt")
    seal.add_argument("archive", type=Path)
    seal.add_argument("identities", type=Path)
    seal.add_argument("source")
    seal.add_argument("version")
    args = parser.parse_args()
    try:
        if args.command == "tags":
            print(*release_tags(args.version), sep="\n")
        else:
            identities = json.loads(args.identities.read_bytes())
            print(json.dumps(receipt(args.archive, identities, args.source, args.version), sort_keys=True))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"container release rejected: {exc}\n")


if __name__ == "__main__":
    main()
