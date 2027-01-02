"""Seal only the final desktop binaries for private, non-publishing QA."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import zipfile

TARGETS = {
    "windows-x64": (".exe", "_TUI.exe"),
    "windows-arm64": ("_ARM64.exe", "_TUI_ARM64.exe"),
    "linux-x64": ("_linux_x64",),
    "linux-arm64": ("_linux_arm64",),
    "macos-x64": ("_mac_x64", "_mac_x64.command"),
    "macos-arm64": ("_mac_arm64", "_mac_arm64.command"),
}


def lock():
    lines = Path("requirements/ci-lock.txt").read_text("utf-8").splitlines()
    keep = False
    found = set()
    for line in lines:
        if not line.startswith(" "):
            keep = line.partition("==")[0] in {"cryptography", "cffi", "pycparser", "typing-extensions"}
            if keep:
                found.add(line.partition("==")[0])
        if keep:
            print(line)
    if len(found) != 4:
        raise ValueError("Incomplete sealing dependency lock")


def seal(target, sha, dist, output):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs7

    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("Invalid source SHA")
    cert = x509.load_pem_x509_certificate(os.environ["RECIPIENT"].encode("ascii"))
    names = {"TGVideoDownloader" + suffix for suffix in TARGETS[target]}
    if {p.name for p in dist.iterdir()} != names:
        raise ValueError("Unexpected desktop file set")
    hashes = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name in sorted(names):
            path = dist / name
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise ValueError("Invalid desktop binary")
            data = path.read_bytes()
            hashes[name] = hashlib.sha256(data).hexdigest()
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100755 << 16
            archive.writestr(entry, data)
        archive.writestr("manifest.json", json.dumps(dict(commit=sha, target=target, sha256=hashes)))
    envelope = pkcs7.PKCS7EnvelopeBuilder().set_data(buf.getvalue()).add_recipient(cert)
    sealed = envelope.encrypt(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary])
    output.mkdir(exist_ok=False)
    (output / (target + ".p7m")).write_bytes(sealed)


if __name__ == "__main__":
    if sys.argv[1:] == ["lock"]:
        lock()
    else:
        seal(sys.argv[1], sys.argv[2], Path("dist"), Path("sealed"))
