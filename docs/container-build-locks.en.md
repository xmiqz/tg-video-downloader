# Container build dependency locks

These lockfiles are for development and CI container builds. They do not affect desktop packaging or local Python installation.

- Both stages of `Dockerfile` use the same official Python 3.12 Slim multi-architecture index digest. When updating it, verify that it includes `linux/amd64` and `linux/arm64`; do not pin a platform-specific child digest by mistake.
- `requirements-server.txt` declares direct dependencies and supported versions. The container installs only the pinned runtime dependencies in `requirements-server-lock.txt`, with SHA-256 verification. The lockfile records distribution hashes; builds accept wheels for the target architecture. Only `pyaes` may be built from source.
- `requirements-server-build-lock.txt` pins universal wheels for pip and for the setuptools used to build `pyaes`. Build isolation is disabled to avoid fetching unlocked build dependencies. The build removes setuptools afterward and runs `pip check`.

When direct dependencies change or a security update is planned, resolve from PyPI for both architectures using **uv 0.13.9 and Python 3.12**, then compare the results:

```bash
tmp=$(mktemp -d)
for arch in x86_64 aarch64; do
  cp requirements-server-lock.txt "$tmp/$arch.txt"
  uv pip compile requirements-server.txt --python-version 3.12 \
    --python-platform "$arch-manylinux_2_28" --default-index https://pypi.org/simple \
    --generate-hashes --no-header -o "$tmp/$arch.txt"
done
diff -u "$tmp/x86_64.txt" "$tmp/aarch64.txt"
```

Existing locked versions are preferred when they meet the constraints. To update a particular package, pass the same `--upgrade-package PACKAGE` argument to both runs. If the results match, replace the dependency entries in the runtime lock and retain the introductory comments. If they differ, use appropriate environment markers or maintain separate locks; do not just pick one result. For build-tool updates, verify the universal-wheel SHA-256 against the corresponding PyPI release. Ensure the PR workflow rebuilds and starts both architectures before merging.

Pinning these inputs reduces version drift and rejects mismatched files. It does not guarantee byte-for-byte reproducible images.
