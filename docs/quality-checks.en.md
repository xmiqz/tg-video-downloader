# TVD quality checks

- **Ruff** catches clear syntax errors and undefined names. It does not reformat code.
- **mypy** checks six core modules: data models, integrity checks, download errors, I/O, storage, and retries. Missing third-party type information and modules outside this scope do not count as verified.

Private Windows and Linux checkouts of the exact commit run Python 3.12, Node 22, dependency checks and coverage. Both require 80% backend statement coverage and 90% core branch coverage as defined by `tools/coverage_gate.py`. Platform-specific skips must be accounted for on the other system.

Public CI checks the [signed result](repository-sync.md), compiles the code and repeats static and dependency checks. Use the following command to update the Linux x64 quality lock.

```bash
uv pip compile requirements-quality.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -c requirements-ci-lock.txt -o requirements-quality-lock.txt
```
