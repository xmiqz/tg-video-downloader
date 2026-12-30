"""Report the fixed backend and core coverage criteria for TVD 3.0."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKEND_PATTERNS = (
    "server_*.py", "tvd_*.py", "taskport.py", "tg_video_dl.py",
    "telegram_login.py", "docker-entrypoint.py", "wallpaper.py",
)
CORE = (
    "server_auth.py", "tvd_download.py", "tvd_files.py", "tvd_integrity.py",
    "tvd_io.py", "tvd_persistence.py", "tvd_reconcile.py", "tvd_resume.py",
    "tvd_retry.py", "tvd_scheduler.py", "tvd_storage.py", "tvd_transfer.py",
)


@dataclass(frozen=True)
class Result:
    covered: int
    total: int
    target: int

    @property
    def meets_target(self) -> bool:
        return self.covered * 100 >= self.total * self.target

    def display(self) -> str:
        return (
            f"{self.covered / self.total:.2%} ({self.covered}/{self.total})"
            f" | {self.target}% | {'Pass' if self.meets_target else 'Below target'}"
        )


def measure(files: dict, names, hit_key: str, total_key: str, target: int) -> Result:
    covered = total = 0
    for name in names:
        try:
            summary = files[name]["summary"]
            hit, count = summary[hit_key], summary[total_key]
        except (KeyError, TypeError) as exc:
            raise ValueError(f"coverage counters missing for {name}") from exc
        if type(hit) is not int or type(count) is not int or not (0 <= hit <= count):
            raise ValueError(f"invalid coverage counters for {name}")
        covered += hit
        total += count
    if total == 0:
        raise ValueError("coverage scope has no executable items")
    return Result(covered, total, target)


def results(report: dict, root: Path = ROOT) -> tuple[Result, Result]:
    if report.get("meta", {}).get("branch_coverage") is not True:
        raise ValueError("coverage must be collected with branch instrumentation")
    files = {path.replace("\\", "/"): data for path, data in report["files"].items()}
    backend = sorted({
        file.relative_to(root).as_posix() for pattern in BACKEND_PATTERNS
        for file in (root / "src").glob(pattern)
        if file.is_file()
    })
    core = ["src/" + name for name in CORE]
    if not set(core).issubset(backend):
        raise ValueError("configured core scope is not present in the checkout")
    return (
        measure(files, backend, "covered_lines", "num_statements", 80),
        measure(files, core, "covered_branches", "num_branches", 90),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--enforce", action="store_true", help="fail below either quality target")
    mode.add_argument("--enforce-core", action="store_true", help="fail below the core release target")
    args = parser.parse_args()
    try:
        backend, core = results(json.loads(args.report.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError, KeyError) as exc:
        parser.exit(2, f"coverage reporting failed: {exc}\n")
    print("### TVD 3.0 coverage\n")
    print("| Scope | Measured | Release target | Status |")
    print("|---|---:|---:|---|")
    print(f"| Backend statements | {backend.display()} |")
    print(f"| Core branches | {core.display()} |")
    if args.enforce_core:
        print("\nCore release target is enforced; overall backend coverage is reported separately.")
        if not core.meets_target:
            raise SystemExit(1)
    elif args.enforce:
        if not (backend.meets_target and core.meets_target):
            raise SystemExit(1)
    else:
        print("\nCoverage report only. A green run does not waive the release targets.")



if __name__ == "__main__":
    main()
