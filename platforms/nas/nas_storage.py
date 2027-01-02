"""Discover package-managed download directories without sharing private state."""
from dataclasses import replace
import json
import os
from pathlib import Path

import taskport


def attach(config, directory):
    data = config.data_dir
    candidates = []
    if os.environ.get("SYNOPKG_PKGDEST"):
        from dsm_folder import configured
        # Only DSM owns this link. Never resolve a link supplied by the wizard.
        link = Path("/var/packages/TVD/shares/TVD-Downloads")
        if link.is_symlink():
            try:
                target = link.resolve(strict=True)
                if target.name == link.name and target.parent.name.startswith("volume"):
                    candidates.append((target, True))
            except (OSError, RuntimeError):
                pass
        extra = configured(directory)
        if extra:
            candidates.append((extra, False))
    elif os.environ.get("TRIM_APPDEST"):
        for name in ("TRIM_DATA_SHARE_PATHS", "TRIM_DATA_ACCESSIBLE_PATHS"):
            for raw in os.environ.get(name, "").split(":"):
                if not raw:
                    continue
                folder = Path(raw)
                owned = name == "TRIM_DATA_SHARE_PATHS"
                if owned and folder.parts[-2:] != ("TVD", "downloads"):
                    continue
                candidates.append((folder, owned))
    roots = list(config.allowed_roots)
    taskport.begin_nas_scope(roots)
    default = None
    for folder, owned in candidates:
        if (not folder.is_absolute() or len(folder.parts) < 3
                or folder.is_relative_to(directory) or directory.is_relative_to(folder)):
            continue
        if not taskport.pin_download_root(folder):
            continue
        if owned:
            default = folder
        if folder not in roots:
            roots.append(folder)
    # An existing installation may rely on its implicit private downloads.
    if default and not data.exists():
        data.mkdir(mode=0o700)
        with (data / "tg_config.json").open("x", encoding="utf8") as f:
            json.dump({"download_root": str(default)}, f)
    return replace(config, allowed_roots=tuple(roots))
