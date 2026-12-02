"""Public repository distribution must not include private operational records."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = (
    "docs/docker-nas.md",
    "docs/nas-backup-restore.md",
    "docs/nas-deploy-test-runbook.md",
    "docs/nas-reverse-proxy.md",
    "evidence",
)


def test_public_tree_omits_operational_records():
    for path in FORBIDDEN:
        assert not (ROOT / path).exists(), f"Keep {path} outside the public repository"


def test_public_entry_points_omit_private_manual_links():
    for path in (ROOT / "README.md", *(ROOT / "docs").glob("*.md"), *(ROOT / "release-notes").glob("*.md")):
        content = path.read_text(encoding="utf-8")
        for removed in FORBIDDEN[:-1]:
            assert Path(removed).name not in content, f"Private manual linked in {path.name}"
