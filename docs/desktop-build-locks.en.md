# Desktop build and CI dependency locks

CI and Linux and macOS CLI builds use CPython 3.12, as does the lock generation example below. Windows release builds pin CPython 3.14.11 and check the architecture and loaded OpenSSL version before packaging. Each environment has a separate lock.

- Windows GUI and TUI (x64 and ARM64): `requirements/desktop-windows.txt` reuses the server dependencies and adds PyInstaller.
- Linux and macOS CLI (x64 and ARM64 on each): `requirements/desktop-cli.txt`.
- Repository tests (Ubuntu and Windows x64): `requirements/dev.txt` generates `requirements/ci-lock.txt`.

Regenerate the appropriate lockfile with uv 0.13.9. This example is for the Windows build; substitute the corresponding input and output names for the other locks:

```bash
uv pip compile requirements/desktop-windows.txt --python-version 3.12 \
  --universal --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -o requirements/desktop-windows-lock.txt
```

Retain the explanatory header. Resolution keeps existing locked versions if they satisfy the constraints. Add `--upgrade-package PACKAGE` only when intentionally updating a dependency. Check the Windows and macOS environment markers, run PR builds for all six targets, and verify Windows QR sign-in. Do not bypass the lock with an installation that ignores hashes. The build-tool lock pins universal wheels for pip and setuptools. Setuptools is a dependency of the PyInstaller packaging tool and builds `pyaes`, the only dependency allowed to build from a source distribution.

The lockfiles come from the source commit being built. The workflow stops if an older commit has no lockfile; it does not fall back to an unlocked install. Locking Python dependencies does not pin the entire runner, signing tools, or output timestamps and does not guarantee byte-identical builds.

From the checkout root, run the following commands in an environment with the matching dependencies. Source mode keeps using the existing portable data directory at the checkout root.

- Windows GUI · `python src/gui.py`
- Terminal · `python src/tg_video_dl.py`
- Server options · `python src/server_app.py --help`
- Desktop build · `python build/desktop.py dist`
