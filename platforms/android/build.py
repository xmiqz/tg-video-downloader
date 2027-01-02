"""Build TVD's phone, tablet and Android TV client with Android SDK 35.

Only an explicit --debug-sign creates a throwaway, non-release test key.
Tagged builds may use an external keystore. Only apksigner reads its password.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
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


def sign_release(args, apk, head, sequence, version):
    """Sign only the APK just built, verifying identity before exposing any bytes."""
    suffix = ".exe" if os.name == "nt" else ""
    signer = [args.jdk / "bin" / ("java" + suffix), "-jar", args.tools / "lib/apksigner.jar"]
    signed = apk.parent / "signed.apk"
    command(*signer, "sign", "--ks", args.keystore.resolve(strict=True),
            "--ks-key-alias", args.key_alias, "--ks-pass", "stdin",
            "--v4-signing-enabled", "false", "--out", signed, apk)
    report = subprocess.check_output([*signer, "verify", "--verbose", "--print-certs", signed],
                                     encoding="utf-8")
    digests = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-f]{64})$",
                         report, re.MULTILINE)
    if digests != [args.cert_sha256] or any(
            f"Verified using {v} scheme (APK Signature Scheme {v}): true" not in report
            for v in ("v2", "v3")):
        raise ValueError("APK signing certificate or signature scheme mismatch")
    command(args.tools / ("zipalign" + suffix), "-c", "-P", "16", "4", signed)
    manifest = subprocess.check_output([args.tools / ("aapt2" + suffix), "dump", "badging", signed],
                                       encoding="utf-8")
    identity = f"package: name='org.tvd.client' versionCode='{sequence}' versionName='{version}+{head[:7]}'"
    if not manifest.startswith(identity + " ") or "application-debuggable" in manifest:
        raise ValueError("APK package, version or debug flag mismatch")
    with zipfile.ZipFile(signed) as archive:
        if json.loads(archive.read("assets/version.json")) != dict(
                commit=head, build=head[:7], version="v" + version, target="android", sequence=sequence):
            raise ValueError("APK source stamp mismatch")
    return signed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True, help="SDK build-tools/35.0.0 directory")
    parser.add_argument("--platform", type=Path, required=True, help="SDK platforms/android-35 directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--debug-sign", action="store_true")
    parser.add_argument("--release-tag", help="Existing 3.2 tag at HEAD")
    parser.add_argument("--keystore", type=Path, help="External release keystore, password via apksigner")
    parser.add_argument("--key-alias")
    parser.add_argument("--cert-sha256", type=str.lower, help="Expected signing certificate SHA-256 (hex)")
    args = parser.parse_args()
    if args.debug_sign and args.release_tag is not None:
        parser.error("Tagged APKs cannot use a temporary debug signature")
    signing = (args.keystore, args.key_alias, args.cert_sha256)
    if any(value is not None for value in signing):
        if not args.release_tag or not all(signing) or not re.fullmatch("[0-9a-f]{64}", args.cert_sha256):
            parser.error("Release signing requires a tag, keystore, key alias and certificate SHA-256")
        if args.keystore.resolve().is_relative_to(ROOT) or not args.keystore.is_file():
            parser.error("Select a keystore file outside the repository")
        if args.out.resolve().is_relative_to(ROOT):
            parser.error("Keep signed artifacts outside the repository")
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
    kind = "signed" if args.keystore else "debug" if args.debug_sign else "unsigned"
    apk = args.out / f"TVD-{version}-{head[:7]}-android-{kind}.apk"
    if args.keystore and (apk.exists() or apk.with_suffix(".apk.json").exists()):
        parser.error("Release output already exists. Use a new destination.")
    with tempfile.TemporaryDirectory() as tmp:
        result = build(args, head, sequence, Path(tmp), version)
        if args.keystore:
            result = sign_release(args, result, head, sequence, version)
            checked_version(git, head, args.release_tag)
        data = result.read_bytes()
    args.out.mkdir(parents=True, exist_ok=True)
    with apk.open("xb" if args.keystore else "wb") as stream:
        stream.write(data)
    info = dict(name=apk.name, target="android", version="v" + version,
                commit=head, build=head[:7], sequence=sequence, signing=kind,
                sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    if args.keystore:
        info["certificate_sha256"] = args.cert_sha256
    with apk.with_suffix(".apk.json").open("x" if args.keystore else "w", encoding="utf-8") as stream:
        stream.write(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info))


if __name__ == "__main__":
    main()
