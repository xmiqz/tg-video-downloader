"""Check a compact, signed result from the maintainer's offline QA environment."""

from __future__ import annotations

import argparse
import re
import subprocess
import tempfile
import time
from pathlib import Path

NOTES = "refs/notes/tvd-qa-v1"
NAMESPACE = "tvd-qa-v1"
PRINCIPAL = "tvd-qa"
# Public verification key. Rotations require the same independent review as CI.
PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICrWW3GgWFbcoQXulD6qoZZA+IcJ10rrJwxZspEyH3Bc"
MAX_AGE = 7 * 24 * 60 * 60
HEADER = re.compile(
    rb"TVD-QA/1 PASS ([0-9a-f]{40}) ([0-9a-f]{64}) ([1-9][0-9]{9})\n"
)


def verify(note: bytes, revision: str, now: int) -> None:
    """Require a signature over the entire canonical header, including time."""
    if len(note) > 2048:
        raise ValueError("oversize result")
    match = HEADER.match(note)
    if not match or match[1].decode("ascii") != revision:
        raise ValueError("wrong commit or gate")
    if len(set(match[2])) == 1 or not 0 <= now - int(match[3]) <= MAX_AGE:
        raise ValueError("invalid inventory digest or stale result")
    signature = note[match.end():]
    if not re.fullmatch(
        rb"-----BEGIN SSH SIGNATURE-----\n(?:[a-zA-Z0-9+/=]+\n)+-----END SSH SIGNATURE-----\n",
        signature,
    ):
        raise ValueError("invalid signature envelope")

    with tempfile.TemporaryDirectory() as directory:
        allowed = Path(directory) / "allowed_signers"
        allowed.write_bytes(f'{PRINCIPAL} namespaces="{NAMESPACE}" {PUBLIC_KEY}\n'.encode("ascii"))
        proof = Path(directory) / "result.sig"
        proof.write_bytes(signature)
        subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", PRINCIPAL,
             "-n", NAMESPACE, "-s", str(proof)],
            input=match[0], check=True, timeout=15, capture_output=True,
        )


def check(revision: str) -> None:
    """Read only the signed note attached to this exact checkout."""
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("invalid commit")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], timeout=10)
    if head.strip().decode("ascii") != revision:
        raise ValueError("unexpected checkout")
    # Never accept a cached result if refreshing the dedicated notes ref fails.
    subprocess.run(
        ["git", "fetch", "--no-tags", "--no-recurse-submodules", "--quiet",
         "origin", f"{NOTES}:{NOTES}"],
        check=True, timeout=90, capture_output=True,
    )
    note = subprocess.check_output(
        ["git", "notes", f"--ref={NOTES}", "show", revision],
        stderr=subprocess.DEVNULL, timeout=10,
    )
    verify(note, revision, int(time.time()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", help="full commit to verify (default: HEAD)")
    args = parser.parse_args()
    try:
        revision = args.revision
        if revision is None:
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], timeout=10).decode("ascii").strip()
        check(revision)
    except (OSError, subprocess.SubprocessError, ValueError):
        parser.exit(1, "QA verification failed. A current signed result is required for this commit.\n")
    print("Verified independent QA for the checked-out commit.")


if __name__ == "__main__":
    main()
