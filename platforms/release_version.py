"""Bind unsigned native build inputs to a checked-out TVD release tag."""
from __future__ import annotations

import re
import subprocess


def checked_version(git, commit: str, tag: str) -> str:
    if not re.fullmatch(r"v3\.2\.0(?:-rc\.[1-9][0-9]*)?", tag):
        raise ValueError("Expected v3.2.0 or v3.2.0-rc.N")
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("Native version codes require full Git history")
    if git("status", "--porcelain").strip():
        raise ValueError("Use a clean checkout for a tagged build")
    ref = f"refs/tags/{tag}^{{commit}}"
    try:
        tagged = git("rev-parse", "--verify", "--quiet", ref).decode().strip()
    except subprocess.CalledProcessError as exc:
        raise ValueError("Fetch the release tag before building") from exc
    if tagged != commit or git("rev-parse", "HEAD").decode().strip() != commit:
        raise ValueError("Release tag must resolve to the checked-out commit")
    return tag[1:]
