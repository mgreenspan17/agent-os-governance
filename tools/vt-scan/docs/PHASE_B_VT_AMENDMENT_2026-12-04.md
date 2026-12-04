# Phase B — VirusTotal licensing amendment

**Author:** Warp agent session `vt-scan-phase-b`
**Date:** 2026-12-04 (revised 2026-12-04 for W114 closeout)
**Plan page:** https://app.notion.com/p/42cc72a49fa0811e874ff7aa37eab68f
**Refs:** plan id `aeafeb9c-4853-45a0-93b4-8903d270456d`, session `vt-scan-phase-b`,
dashboard `GOV-VTSC-002`, PR #5 (merged at `4ae3c5d`), PR #6 (this doc).

> **Independence rule (added 2026-12-04).** Local malware scanning and
> optional VirusTotal reputation lookups are **independent layers**.
> Local scanning is the system of record and runs first. A completed
> local `clean` verdict stands even if the optional VirusTotal lookup
> later returns `unknown` (missing report, network error, key missing).
> Conversely, a local `dirty` or `unknown` verdict always quarantines
> the file regardless of what VirusTotal reports. VirusTotal never
> overrides a completed local scan.
>
> **Test record (corrected 2026-12-04).** 65 pytest cases passed in
> **26.02 s** on Windows at pre-merge head `711b24d`. The
> `tools/vt-scan/` tree was verified identical at merge commit
> `4ae3c5d` (zero diff between the two).

## Reason this amendment exists

The original Phase B plan (§"Cross-cutting risks and mitigations") stated:

> "Public-API commercial-use restriction: uploads only happen on cache miss
> and only when `--upload-if-unknown` is set; we never poll-only."

That framing leans on a loophole in the VT public-vs-premium contract —
uploading "new" files is technically allowed because it is treated as a
"contribution" to the public dataset. The contract also states clearly:

> "The Public API must not be used in commercial products or services.
> The Public API must not be used in business workflows that do not
> contribute new files."

For Mannie's agent-os-governance use case — Universal Document Intake on
srv1, business-wide tool install — neither clause is clean. Uploading
client documents or installer binaries to a public community dataset would
disclose them globally, exactly the opposite of the personal rule that
"client files and their hashes stay inside our environment." This
amendment retargets the Phase B plan so the public API is off-limits for
business intake and re-anchors trust on local control.

## Decisions recorded

1. **REMOVED.** The assumption that "cache-miss uploads make business use
   of the Public API permissible" is deleted from the plan. Multi-source
   `vt_scan.cross_cutting` text that referenced it is replaced.

2. **ADDED.** Business intake (Universal Document Intake on srv1, daily
   bot scans, tool install verification) **must not** use the VirusTotal
   Public API as a primary decision input — neither for hash lookup, nor
   for upload. Even one submission risk disclosing a client document or
   installer binary to the global community dataset.

3. **ADDED.** A licensed premium API key (acquired separately from
   VirusTotal) is permitted **only** as an opt-in **second-opinion hash
   lookup** for "eligible installers" — i.e. signed binaries from a
   vendor whitelisted per install. No upload, no behaviour lookups,
   no Premium-only endpoints (download, sandbox detonation). The cost
   envelope (no 500/day cap) lets us use this for spot checks, not as a
   default.

4. **ADDED.** A missing VirusTotal report = **`unknown`** verdict.
   Neither accept nor reject automatically. An `unknown` verdict triggers
   the same quarantine as `dirty` in `vt_scan.intake_scanner` until a
   human officer reviews.

5. **ADDED (Phase B-1 retargeted).** The live `check` flow is no longer
   centred on VirusTotal. The primary malware decision belongs to a
   **local scanner** (Windows Defender via `MpCmdRun.exe -Scan -File`
   on Windows; ClamAV via `pyclamd` on Linux). VirusTotal becomes a
   **second opinion** call only when the operator passes
   `--vt-second-opinion` AND a premium key is configured.

## Scope change summary

| What | Was | Becomes |
|---|---|---|
| Live `check` default | VirusTotal public API hash lookup | Local Windows Defender / ClamAV |
| Cache-miss upload | `POST /api/v3/files` from `--upload-if-unknown` | **Removed.** No public upload. |
| Premium lookup | Unused | Opt-in second-opinion for eligible installers |
| Missing report verdict | Implicit clean | **`unknown`** — quarantined |
| Notion row trigger | Every successful live scan | After local verdict `clean` AND operator confirms |

## Implementation consequences

- `vt_scan.gates` refactors: gate paths split into `live_local` (default)
  and `live_vt_premium` (opt-in). Default gate does not consult `VT_API_KEY`.

- `vt_scan.intake_scanner` (new module) becomes the primary scanner. It
  owns the quarantine envelope. It logs the EventLog fields listed in
  `INTAKE_PILOT_PROPOSAL_2026-12-04.md`.

- `vt_scan.notion_log.writer` is only called after a clean local verdict.
  The premium second-opinion is a separate write with a
  `vt_second_opinion` tag in the page metadata, not in the same Notion row.

- `vt_scan.cli` `check --live` becomes "run local scan and refresh Notion";
  `check --vt-second-opinion` adds the premium lookup on top.

## What is unchanged

- Phase A's hash determinism, rate-limit envelope, cache TTL, EventLog
  spine, redaction rules — all stay.

- Phase B-2 (Notion `pages.create` writer) is unchanged in surface;
  only its trigger condition moves from "VT clean + writes allowed" to
  "local clean + writes allowed".

- Phase B-3 (key age + rotation) stays — a premium-key lifecycle still
  needs tracking, and the 80/95-day thresholds apply to the premium key
  too.

## Acceptance for the amended plan

- A review gating test asserts that `live_local` mode never calls
  `vt_scan.vt_client.lookup_file`.
- A review gating test asserts that `live_local` mode never falls through
  to `vt_scan.vt_client.upload_file`.
- A review gating test asserts that missing premium key + premium-mode
  request refuses with exit 5 ("secret missing").
- Manually verified on Windows: Windows Defender scanner returns
  `dirty` against a synthetic EICAR sample; the original artifact is
  moved to the quarantine directory; no VirusTotal call is issued.

## Re-evaluation criteria

Re-open this amendment if any of the following changes:
- VirusTotal publishes an updated public-vs-premium contract.
- The user acquires a Premium contract and wants eligible-installer
  second opinion to be a default rather than opt-in.
- The local scanner is found unreliable for a class of artifacts (e.g.
  packed binaries, password-protected archives) that the user wants
  third-party corroboration for.

## Open items (carried into PR #6 review)

1. **Notion plan amendment** — the canonical Phase B plan page
   (https://app.notion.com/p/42cc72a49fa0811e874ff7aa37eab68f) still
   reflects the original "cache-miss uploads" framing. The amendment
   text above is the source of truth going forward; the Notion page
   should be updated to point here. **Open.**
2. **B-1 pilot approval** — the local-scanner pilot (see
   `INTAKE_PILOT_PROPOSAL_2026-12-04.md`) is awaiting Mannie's
   approval before any code is written. **Open.**
3. **B-2 Tools destination** — the Notion "Tools" database target
   and schema (currently NSTT — Tools with 3 columns vs. the 14
   canonical fields the writer wants) is unresolved. The Phase B-2
   writer will fail closed until this is decided. **Open.**
4. **srv1 raw-file intake hook** — the HTML-hook cited in the intake
   pilot proposal is **UNVERIFIED** for the broader srv1 attachment
   and PDF flow. See the intake pilot doc for the trace plan. **Open.**
