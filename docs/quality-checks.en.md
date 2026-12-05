# TVD 3.0 Python quality checks

- **Ruff** catches clear syntax errors and undefined names. It does not reformat code.
- **mypy** checks six core modules: data models, integrity checks, download errors, I/O, storage, and retries. Missing third-party type information and modules outside this scope do not count as verified.
- **Coverage**: CI summaries report backend statement coverage and core branch coverage against targets of **80% and 90%**, respectively. Standard PR runs report gaps without blocking PRs that improve coverage. Enable `enforce_release_coverage` when manually running `python-quality` to fail if either target is missed. A green standard workflow does not replace this check or prove that release requirements have been met.

`tools/coverage_gate.py` defines the coverage scope. All in-scope files count, including those never executed and missing from test output. To verify locally:

```bash
python -m coverage run --branch --source=. -m pytest -q
python -m coverage json -o coverage.json
python -m tools.coverage_gate coverage.json --enforce
```

When updating quality-tool dependencies, resolve them with uv on CPython 3.12 for Linux x64 and keep them compatible with the shared CI lock:

```bash
uv pip compile requirements-quality.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -c requirements-ci-lock.txt -o requirements-quality-lock.txt
```
