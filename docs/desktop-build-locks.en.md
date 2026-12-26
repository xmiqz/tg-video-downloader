# Desktop build and CI dependency locks

For 3.1, formal Windows GUI/TUI builds use CPython 3.14.11 and require OpenSSL 3.5.10 or later; Linux/macOS CLI builds and repository CI tests use CPython 3.12. The existing universal Windows lock still uses CPython 3.12 as its resolution baseline; actual Windows builds verify the pinned dependencies during installation. Separate lockfiles keep test tools and GUI dependencies out of environments that do not need them:

- Windows GUI and TUI (x64 and ARM64): `requirements-desktop-windows.txt` reuses the server dependencies and adds PyInstaller.
- Linux and macOS CLI (x64 and ARM64 on each): `requirements-desktop-cli.txt`.
- Repository tests (Ubuntu and Windows x64): `requirements-dev.txt` generates `requirements-ci-lock.txt`.

Regenerate the appropriate lockfile with uv 0.13.9. This example reproduces the existing Windows lock's Python 3.12 resolution baseline, not the Python version used for packaging; substitute the corresponding input and output names for the other locks:

```bash
uv pip compile requirements-desktop-windows.txt --python-version 3.12 \
  --universal --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -o requirements-desktop-windows-lock.txt
```

Retain the explanatory header. Resolution keeps existing locked versions if they satisfy the constraints. Add `--upgrade-package PACKAGE` only when intentionally updating a dependency. Check the Windows and macOS environment markers, run PR builds for all six targets, and verify Windows QR sign-in. Do not bypass the lock with an installation that ignores hashes. The build-tool lock pins universal wheels for pip and setuptools. Setuptools is a dependency of the PyInstaller packaging tool and builds `pyaes`, the only dependency allowed to build from a source distribution.

The lockfiles come from the source commit being built. The workflow stops if an older commit has no lockfile; it does not fall back to an unlocked install. Locking Python dependencies does not pin the entire runner, signing tools, or output timestamps and does not guarantee byte-identical builds.
