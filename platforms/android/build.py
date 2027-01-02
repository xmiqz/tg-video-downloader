"""Build TVD's phone, tablet and Android TV client with Android SDK 35.

Only an explicit --debug-sign creates a throwaway, non-release test key.
No account, server address or developer signing credential is a build input.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
TARGET = "platforms/android"
VERSION = "3.2.0-dev"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def command(*args, environment=None):
    subprocess.run([str(a) for a in args], check=True, env=environment)


def stage(head, root):
    files = git("archive", "--format=tar", head, "--", TARGET, "build/tvg.ico")
    with tarfile.open(fileobj=io.BytesIO(files)) as archive:
        for item in archive:
            if not item.isfile() or not item.name.startswith(TARGET + "/"):
                continue
            relative = item.name[len(TARGET) + 1:]
            if relative in ("AndroidManifest.xml", "MainActivity.java", "ServerOrigin.java", "DocumentSave.java") or (
                    relative.startswith("res/") and relative.endswith(".xml")):
                dest = root / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.extractfile(item).read())
        icon = Image.open(io.BytesIO(archive.extractfile("build/tvg.ico").read())).convert("RGBA")

    # The launcher's TV label is the same product name in every language.
    drawable = root / "res/drawable-xhdpi"
    drawable.mkdir(exist_ok=True)
    icon.resize((96, 96), Image.Resampling.LANCZOS).save(drawable / "icon.png")
    banner = Image.new("RGBA", (320, 180), "#11274c")
    banner.alpha_composite(icon.resize((98, 98), Image.Resampling.LANCZOS), (37, 41))
    ImageDraw.Draw(banner).text((153, 90), "TVD", anchor="lm", fill="white",
                                font=ImageFont.load_default(size=58))
    banner.save(drawable / "banner.png")


def build(args, head, sequence, temp, version=VERSION):
    tools, platform, jdk = args.tools, args.platform, args.jdk
    suffix = ".exe" if os.name == "nt" else ""
    java = jdk / "bin" / ("java" + suffix)
    aapt = tools / ("aapt2" + suffix)
    android = platform / "android.jar"
    stage(head, temp)
    compiled = temp / "resources.zip"
    base = temp / "base.apk"
    classes = temp / "classes"
    classes.mkdir()
    command(aapt, "compile", "--dir", temp / "res", "-o", compiled)
    command(aapt, "link", "-I", android, "--manifest", temp / "AndroidManifest.xml",
            "--min-sdk-version", "26", "--target-sdk-version", "35",
            "--version-code", sequence, "--version-name", f"{version}+{head[:7]}",
            "--java", temp / "gen", "-o", base, compiled)
    boot = os.pathsep.join([str(tools / "core-lambda-stubs.jar"), str(android)])
    command(jdk / "bin" / ("javac" + suffix), "-encoding", "UTF-8", "-g:none",
            "-source", "8", "-target", "8", "-bootclasspath", boot,
            "-d", classes, *sorted(temp.glob("*.java")), *sorted((temp / "gen").rglob("*.java")))
    command(java, "-cp", tools / "lib/d8.jar", "com.android.tools.r8.D8", "--lib", android,
            "--min-api", "26", "--output", temp, *sorted(classes.rglob("*.class")))
    with zipfile.ZipFile(base, "a") as bundle:
        bundle.write(temp / "classes.dex", "classes.dex")
        bundle.writestr("assets/version.json", json.dumps({
            "commit": head, "build": head[:7], "version": "v" + version,
            "target": "android", "sequence": sequence}))
    aligned = temp / "aligned.apk"
    command(tools / ("zipalign" + suffix), "-f", "-P", "16", "4", base, aligned)
    if not args.debug_sign:
        return aligned
    key = temp / "ephemeral.p12"
    env = {**os.environ, "TVD_TEMP_PASS": secrets.token_hex(24)}
    command(jdk / "bin" / ("keytool" + suffix), "-genkeypair", "-keystore", key,
            "-storepass:env", "TVD_TEMP_PASS", "-keyalg", "RSA", "-keysize", "3072",
            "-alias", "debug", "-validity", "90", "-dname", "CN=TVD Local Debug",
            "-storetype", "PKCS12", environment=env)
    signer = tools / "lib/apksigner.jar"
    debug = temp / "debug.apk"
    command(java, "-jar", signer, "sign", "--ks", key, "--ks-pass", "env:TVD_TEMP_PASS",
            "--out", debug, aligned, environment=env)
    command(java, "-jar", signer, "verify", "--verbose", debug)
    return debug


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True, help="SDK build-tools/35.0.0 directory")
    parser.add_argument("--platform", type=Path, required=True, help="SDK platforms/android-35 directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--debug-sign", action="store_true")
    parser.add_argument("--release-tag", help="Existing 3.2 tag at HEAD, unsigned output only")
    args = parser.parse_args()
    if args.debug_sign and args.release_tag is not None:
        parser.error("Tagged APKs cannot use a temporary debug signature")
    head = git("rev-parse", "HEAD").decode().strip()
    sequence = int(git("rev-list", "--count", head))
    if git("status", "--porcelain", "--", TARGET).strip() or (
            git("rev-parse", "HEAD").decode().strip() != head):
        parser.error("Commit Android inputs before building")
    version = VERSION
    if args.release_tag is not None:
        sys.path.insert(0, str(ROOT / "platforms"))
        from release_version import checked_version
        version = checked_version(git, head, args.release_tag)
    with tempfile.TemporaryDirectory() as tmp:
        result = build(args, head, sequence, Path(tmp), version)
        data = result.read_bytes()
    kind = "debug" if args.debug_sign else "unsigned"
    args.out.mkdir(parents=True, exist_ok=True)
    apk = args.out / f"TVD-{version}-{head[:7]}-android-{kind}.apk"
    apk.write_bytes(data)
    info = dict(name=apk.name, target="android", version="v" + version,
                commit=head, build=head[:7], sequence=sequence, signing=kind,
                sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    apk.with_suffix(".apk.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(info))


if __name__ == "__main__":
    main()
