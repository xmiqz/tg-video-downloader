"""Fail the release build if the frozen GUI loses QR support or build identity."""
import argparse
import json
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

from PyInstaller.archive.readers import CArchiveReader


_SMB_DIALOG_MODULES = frozenset({
    "wv2_app",
    "tvd_smb_native_handoff",
    "tvd_smb_native_add",
    "tvd_smb_add_panel",
    "tvd_smb_window_qa",
    "tvd_smb_prompt_permits",
    "tvd_smb_wv2_actions",
})


def check_smb_dialog_modules(modules):
    missing = _SMB_DIALOG_MODULES - modules.keys()
    if missing:
        raise SystemExit(f"GUI bundle missing SMB dialog modules: {', '.join(sorted(missing))}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    args = parser.parse_args()
    packages = [p for p in args.dist.glob("*.exe") if "_TUI" not in p.stem]
    if len(packages) != 1:
        raise SystemExit(f"Expected one Windows GUI executable, found {len(packages)}")
    archive = CArchiveReader(str(packages[0]))
    stamps = [key for key in archive.toc if key.replace("\\", "/") == "assets/version.json"]
    if len(stamps) != 1:
        raise SystemExit("Missing or ambiguous GUI build stamp")
    stamp = json.loads(archive.extract(stamps[0]))
    expected = {"version": args.version, "build": args.build[:7].lower()}
    if stamp != expected:
        raise SystemExit(f"GUI build stamp mismatch: {stamp!r} != {expected!r}")
    ca = [key for key in archive.toc if key.replace(chr(92), "/") == "certifi/cacert.pem"]
    if len(ca) != 1 or b"-----BEGIN CERTIFICATE-----" not in archive.extract(ca[0]):
        raise SystemExit("Missing or invalid bundled TLS trust store for daily wallpaper")
    pyz, = [key for key in archive.toc if key.endswith(".pyz")]
    modules = archive.open_embedded_archive(pyz).toc
    missing = {"telegram_login", "segno", "segno.encoder", "segno.writers"} - modules.keys()
    if missing:
        raise SystemExit(f"GUI bundle missing QR modules: {', '.join(sorted(missing))}")
    check_smb_dialog_modules(modules)
    # Exercise the same source function with synthetic input; never request a Telegram token.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from telegram_login import qr_svg
    svg = ET.fromstring(qr_svg("tg://login?token=tvd-build-synthetic-token"))
    if svg.tag != "{http://www.w3.org/2000/svg}svg" or not svg.get("viewBox"):
        raise SystemExit("QR renderer did not produce a usable SVG")
    print(f"Windows GUI: {stamp['version']} / {stamp['build']}; QR bundle verified")


if __name__ == "__main__":
    main()
