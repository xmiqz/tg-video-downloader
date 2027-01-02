"""Stage the eight unsigned native review assets without publishing them."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from package import ROOT, Source, git

TARGETS = ("deb", "macos", "spk", "fpk")
ARCHES = ("x86_64", "aarch64")


def collect(source, directory):
    rows = []
    expected = set()
    for target in TARGETS:
        for arch in ARCHES:
            ext = "zip" if target == "macos" else target
            name = f"TVD-{source.version}-{source.commit[:7]}-{target}-{arch}.{ext}"
            binary = directory / name
            meta = directory / (name + ".json")
            expected.update((binary, meta))
            if any(p.is_symlink() or not p.is_file() or not p.stat().st_size for p in (binary, meta)):
                raise ValueError(f"Missing or invalid {name}")
            row = source.stamp(target, arch)
            with binary.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            row.update(name=name, size=binary.stat().st_size, sha256=digest, signed=False)
            reported = json.loads(meta.read_bytes())
            if reported != row or reported["signed"] is not False:
                raise ValueError(f"Asset metadata mismatch for {name}")
            rows.append(row)
    if set(directory.iterdir()) != expected:
        raise ValueError("Unexpected file in native bundle")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-tag")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--fnpack", type=Path, required=True)
    parser.add_argument("--fnpack-sha256", required=True)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    source = Source.current(args.release_tag)
    if source.commit != args.commit or git("status", "--porcelain").strip():
        parser.error("Require the clean full source commit")
    dest = args.out.resolve()
    if dest.exists() or dest.is_relative_to(ROOT) or args.cache.resolve().is_relative_to(ROOT):
        parser.error("Use an unused destination and external cache outside the checkout")
    if hashlib.sha256(args.fnpack.read_bytes()).hexdigest() != args.fnpack_sha256:
        parser.error("Unexpected fnpack digest")
    if args.release_tag:
        subprocess.run([sys.executable, "-I", "tools/verify_qa.py", source.commit], cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "assets"
        for target in TARGETS:
            for arch in ARCHES:
                cmd = [sys.executable, str(ROOT / "platforms/package.py"), "--target", target,
                       "--arch", arch, "--cache", str(args.cache.resolve()), "--out", str(stage)]
                if target == "fpk":
                    cmd.extend(["--fnpack", str(args.fnpack.resolve())])
                if args.fetch:
                    cmd.append("--fetch")
                if args.release_tag:
                    cmd.extend(["--release-tag", args.release_tag])
                subprocess.run(cmd, cwd=ROOT, check=True)
        rows = collect(source, stage)
        if git("rev-parse", "HEAD").decode().strip() != source.commit or git("status", "--porcelain").strip():
            raise ValueError("Checkout changed while building")
        (stage / "native-manifest.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf8")
        stage.rename(dest)


if __name__ == "__main__":
    main()
