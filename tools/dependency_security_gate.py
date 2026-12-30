"""Audit exact hashed Python lock inventory via GitHub's reviewed advisory API.

This is a release/CI check, not a runtime telemetry path. Use a read-only CI
token if present; no package installation or private repository content sent.
"""
from __future__ import annotations
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.parse
import urllib.request

LOCKS = {
    "requirements/build-tools-lock.txt", "requirements/ci-lock.txt",
    "requirements/desktop-cli-lock.txt", "requirements/desktop-windows-lock.txt",
    "requirements/quality-lock.txt", "requirements/server-build-lock.txt",
    "requirements/server-lock.txt",
}
PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9.+!-]+)(?:\s*;[^\\]+)?\s*\\$")
HASH = re.compile(r"^\s+--hash=sha256:[0-9a-f]{64}(\s*\\)?$")
ID = re.compile(r"^GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}$")
SEVERITIES = {"low", "medium", "high", "critical", "unknown"}
BLOCKING = {"high", "critical", "unknown"}


def inventory(root: Path):
    directory = root / "requirements"
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("required_dependency_lock_missing")
    # Also audit any additional lock left at the old top-level location.
    files = {p.name for p in root.glob("requirements*-lock.txt")}
    files.update(p.relative_to(root).as_posix() for p in directory.glob("*-lock.txt"))
    if not LOCKS <= files:
        raise ValueError("required_dependency_lock_missing")
    pairs = set()
    hashes = {}
    for name in sorted(files):
        p = root / name
        if not p.is_file() or p.is_symlink():
            raise ValueError("invalid_dependency_lock")
        raw = p.read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        state = "pin"
        count = 0
        for line in raw.decode("utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                if state == "hash":
                    raise ValueError("incomplete_dependency_pin")
                continue
            if state == "pin":
                m = PIN.fullmatch(line)
                if not m:
                    raise ValueError("unrecognized_dependency_pin")
                pairs.add((re.sub(r"[-_.]+", "-", m.group(1)).lower(), m.group(2)))
                count += 1
                state = "hash"
            else:
                m = HASH.fullmatch(line)
                if not m:
                    raise ValueError("invalid_dependency_hash")
                if not m.group(1):
                    state = "pin"
        if state != "pin" or count == 0:
            raise ValueError("incomplete_dependency_lock")
    return sorted(pairs), hashes


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("advisory_redirect_refused")


def next_cursor(link):
    links = re.findall(r'<([^>]+)>\s*;\s*rel="next"', link or "")
    if not links:
        return None
    if len(links) != 1:
        raise ValueError("advisory_pagination_invalid")
    u = urllib.parse.urlsplit(links[0])
    cursors = urllib.parse.parse_qs(u.query).get("after", [])
    if (u.scheme != "https" or u.netloc != "api.github.com" or u.path != "/advisories"
            or u.fragment or len(cursors) != 1 or not 0 < len(cursors[0]) <= 4096):
        raise ValueError("advisory_pagination_invalid")
    return cursors[0]


def request_page(package, version, cursor):
    params = {"ecosystem": "pip", "type": "reviewed",
              "affects": package + "@" + version, "per_page": 100}
    if cursor is not None:
        params["after"] = cursor
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request("https://api.github.com/advisories?" + query,
        headers={"Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2026-03-10",
                 "User-Agent": "TVD-CI-dependency-gate"})
    # Never use credentials in an URL or follow a redirect with a token.
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as response:
        raw = response.read(4_000_001)
        if response.status != 200 or len(raw) > 4_000_000:
            raise ValueError("advisory_response_invalid")
        return json.loads(raw), next_cursor(response.headers.get("Link"))


def classify(pairs, fetch=request_page):
    findings = []
    for package, version in pairs:
        seen = set()
        cursors = set()
        cursor = None
        for _ in range(20):
            data, following = fetch(package, version, cursor)
            if not isinstance(data, list) or len(data) > 100:
                raise ValueError("advisory_response_invalid")
            for row in data:
                if not isinstance(row, dict):
                    raise ValueError("advisory_response_invalid")
                ghsa, severity = row.get("ghsa_id"), row.get("severity")
                if not isinstance(ghsa, str) or not ID.fullmatch(ghsa) or severity not in SEVERITIES:
                    raise ValueError("advisory_response_invalid")
                if ghsa in seen:
                    raise ValueError("advisory_pagination_duplicate")
                seen.add(ghsa)
                if "withdrawn_at" not in row:
                    raise ValueError("advisory_response_invalid")
                if row["withdrawn_at"] is not None:
                    if not isinstance(row["withdrawn_at"], str):
                        raise ValueError("advisory_response_invalid")
                    continue
                findings.append({"package": package, "version": version, "ghsa": ghsa, "severity": severity})
            if following is None:
                break
            if not isinstance(following, str) or not following or following in cursors or len(following)>4096:
                raise ValueError("advisory_pagination_invalid")
            cursors.add(following)
            cursor = following
        else:
            raise ValueError("advisory_pagination_limit")
    return findings


def evaluate(findings, exceptions, today):
    if not isinstance(exceptions, list):
        raise ValueError("exceptions_invalid")
    scoped = {}
    for ex in exceptions:
        if not isinstance(ex, dict) or set(ex) != {"package","version","ghsa","expires","reason","issue"}:
            raise ValueError("exceptions_invalid")
        if any(not isinstance(ex[k], str) or not ex[k].strip() for k in ex):
            raise ValueError("exceptions_invalid")
        if not ID.fullmatch(ex["ghsa"]) or not re.fullmatch(r"#[1-9][0-9]*", ex["issue"]):
            raise ValueError("exceptions_invalid")
        expiry = date.fromisoformat(ex["expires"])
        if expiry < today or expiry.isoformat() != ex["expires"]:
            raise ValueError("exceptions_expired")
        key = (ex["package"], ex["version"], ex["ghsa"])
        if key in scoped:
            raise ValueError("exceptions_duplicate")
        scoped[key] = ex
    blockers = []
    for row in findings:
        key = (row["package"], row["version"], row["ghsa"])
        if row["severity"] in BLOCKING and key not in scoped:
            blockers.append(row)
    return blockers


def run(root, *, fetch=request_page, today=None):
    pairs, hashes = inventory(root)
    findings = classify(pairs, fetch)
    exceptions = json.loads((root / "docs/dependency-security-exceptions.json").read_text())
    blockers = evaluate(findings, exceptions, today or date.today())
    return {"status":"blocked" if blockers else "verified", "locks":hashes,
            "package_versions_scanned":len(pairs), "findings":findings, "blockers":blockers}


def receipt(report):
    """Only a verified source identity and a digest may leave the runner."""
    if (report.get("status") != "verified" or report.get("blockers") != []
            or not re.fullmatch(r"[0-9a-f]{40}", report.get("source_sha") or "")
            or not LOCKS.issubset(report.get("locks", {}))
            or not report.get("package_versions_scanned")):
        raise ValueError("incomplete_dependency_check")
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "gate": "dependency-security/v1",
        "source_sha": report["source_sha"],
        "status": "verified",
        "report_sha256": hashlib.sha256(canonical).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--source-sha", default=None)
    parser.add_argument("--receipt", type=Path, help="write a minimal verified status for CI")
    args = parser.parse_args()
    if args.receipt and (not args.source_sha or args.receipt.resolve() == args.report.resolve()):
        parser.error("a receipt needs a source commit and its own output path")
    try:
        if args.source_sha is not None and not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
            raise ValueError("source_sha_invalid")
        report = run(args.root)
    except Exception as exc:
        report = {"status":"scan_unavailable", "error_type":type(exc).__name__}
    report["source_sha"] = args.source_sha if args.source_sha and re.fullmatch(r"[0-9a-f]{40}", args.source_sha) else None
    args.report.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    if args.receipt:
        if report["status"] == "verified":
            args.receipt.write_text(json.dumps(receipt(report)) + "\n", encoding="utf-8")
        print("Dependency check:", report["status"])
    else:
        print(json.dumps(report, indent=2))
    return 0 if report["status"]=="verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
