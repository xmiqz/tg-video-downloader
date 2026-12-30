# Dependency security gate (Issue #64)

Release scope: all seven locked Python environments in `requirements/`, any
new `requirements/*-lock.txt` and any additional root-level `requirements*-lock.txt`. Platform markers are intentionally not evaluated:
versions in Windows, macOS and Linux locks all get checked. Each unique pinned
package version is queried against GitHub's reviewed global advisory endpoint
(official API documentation: https://docs.github.com/en/rest/security-advisories/global-advisories).
The check neither installs nor updates dependencies; it makes only public
advisory queries. A read-only CI token is scoped to the GitHub endpoint and not
written to output. This is a Python dependency gate, not an audit of OS packages,
unreviewed advisories, malware, third-party binaries, or full container SBOMs.

High, critical, and unknown severity are blocking. Review lower-severity findings in the private acceptance environment.
Public jobs keep the full report in runner-local temporary storage. The separate CI artifact contains only the gate version, source commit, verified status and report digest. It is excluded from release downloads. Scanner/parse/network/lock errors fail closed
rather than producing a green result. Pull-request CI checks the exact
checkout, and public build/container release preflight rechecks the exact
resolved source commit before allowing its dependent build or publication jobs.
Rebuilds must use a source that supports this lock layout, signed verification and the minimal dependency receipt. Older tags without these checks remain blocked. Never move a tag to make a rebuild pass.

The exception file is empty by default. Do not add a blanket ignore. A request
for a time-limited exception names the exact package, version and GHSA, a
documented reason and issue reference, and an ISO expiry date. Repository owner
approval and review of compensating mitigations is required before editing the
file and merging. Example shape (placeholder only; do not copy as an actual
exception):

    {"package":"example","version":"1.2.3","ghsa":"GHSA-abcd-efgh-ijkl","expires":"2027-01-01","reason":"reviewed mitigation","issue":"#64"}

Expired or malformed exceptions fail. The report contains lock SHA-256 hashes,
count of package-version pairs, reviewed findings, and blockers, not local
secrets or runtime identifiers. A green result does not assert absence of
undiscovered vulnerabilities. Keep the separate reproducible build, coverage,
static analysis and package verification gates.
