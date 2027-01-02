"""DSM package wizard: one additional, explicitly selected download root."""
import os
from pathlib import Path
import re
import tempfile


def checked(raw):
    path = Path(raw)
    if (not re.fullmatch(r"/volume[1-9][0-9]*/[^/]+(?:/[^/]+)*", raw)
            or any(ord(c) < 32 or c in ":\\" for c in raw)
            or any(p.startswith((".", "@", "#")) or p.strip() != p for p in raw.split("/")[2:])
            or path.parts[2] in ("homes", "home", "web", "web_packages")
            or path.resolve(strict=True) != path or not path.is_dir()
            or not os.access(path, os.R_OK | os.W_OK | os.X_OK)):
        raise ValueError("invalid download folder")
    return path


def configured(directory):
    saved = directory / "dsm-download-root"
    try:
        if saved.is_symlink() or not saved.is_file():
            return None
        return checked(saved.read_text(encoding="utf8"))
    except (OSError, ValueError, RuntimeError):
        # Never expose a fallback parent if an administrator revokes access.
        return None


def register(directory, raw):
    if not raw:
        return
    if os.geteuid() == 0:
        raise ValueError("package identity required")
    path = checked(raw)
    directory.mkdir(mode=0o700, exist_ok=True)
    if (directory.is_symlink() or directory.stat().st_uid != os.geteuid()
            or directory.stat().st_mode & 0o022
            or directory.resolve().is_relative_to(path) or path.is_relative_to(directory.resolve())):
        raise ValueError("unsafe state directory")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
        tmp.write(str(path).encode("utf8"))
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp.name, directory / "dsm-download-root")
    finally:
        Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        register(Path(os.environ["SYNOPKG_PKGVAR"]) / "tvd",
                 os.environ.get("wizard_tvd_download_root", ""))
    except (KeyError, OSError, ValueError, RuntimeError):
        raise SystemExit("TVD: 请检查下载目录和套件用户的读写权限。Check folder and package permissions.")
