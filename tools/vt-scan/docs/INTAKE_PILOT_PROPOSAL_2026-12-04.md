# Universal Document Intake — local malware scan pilot proposal

**Author:** Warp agent session `vt-scan-phase-b`
**Date:** 2026-12-04 (revised 2026-12-04 for W114 closeout)
**Status:** PROPOSAL — no code written yet; awaiting Mannie's approval before
implementing any of the hook, the scanner module, or the quota path.

> **Hook status (corrected 2026-12-04).** The HTML-only hook cited in
> the original version of this doc is **VERIFIED** for the HTML flow
> in `universal-ingestion-suite/backend/app/services/ingestion.py`
> (the convergence point in `_ingest_documents` at line 142, before
> the first SSOT write). It is **UNVERIFIED** for the broader srv1
> raw-file intake path — specifically, deployed PDFs and attachment
> ingestion that may arrive outside that HTML pipeline. The trace
> work for that broader path is pending; treat this proposal as
> covering the HTML route only until Mannie confirms the raw-file
> flow needs the same gate.
>
> **Independence rule.** Local malware scanning is the system of
> record. VirusTotal reputation (when opted in) is an independent,
> optional layer that **never overrides a completed local scan**:
> - local `clean` + VT `unknown`/`error`/`missing report` ⇒ accept (file proceeds)
> - local `clean` + VT `dirty` ⇒ **local wins** (do not quarantine on VT alone)
> - local `dirty` or `unknown` ⇒ quarantine unconditionally
> - local `unknown` (scanner uninspectable) ⇒ hold for human review,
>   regardless of VT result
>
> **Test record (corrected 2026-12-04).** 65 pytest cases passed in
> **26.02 s** on Windows at pre-merge head `711b24d`. Tools/vt-scan
> tree verified identical at merge commit `4ae3c5d`.

## Goal

Insert a local malware scan in the Universal Document Intake pipeline so
that **no client document, hash, or sample is ever submitted to the
VirusTotal public dataset**. Files scan locally on `srv1`; clean files
proceed through OCR/indexing/sync as today; anything flagged (or unable
to scan) is quarantined and an EventLog row records the verdict.

## Hook evidence (file + function + line)

The intake pipeline is `universal-ingestion-suite/backend/app/services/ingestion.py`
(read-only inspection, no edits made). Concretely:

| Public method | Line | What it does |
|---|---|---|
| `IngestionEngine.ingest_url(url)` | line **46** | Fetches URL bytes, funnels into `_ingest_documents`. |
| `IngestionEngine.ingest_html_files(file_paths)` | line **50** | Loads each file's HTML, funnels into `_ingest_documents`. |
| `IngestionEngine.ingest_notion_export(path)` | line **58** | Walks the export's `*.html` files, funnels into `_ingest_documents`. |
| `IngestionEngine._ingest_documents(source_type, docs)` | line **70** | All three routes converge here. |
| → `for doc in docs:` iteration | line **110** | Per-doc loop. |
| → `for attempt in range(...):` | line **116** | Retry loop for the per-doc ingest. |
| → `self.adapter.upsert_source_document(...)` | line **142** | First SSOT (single source of truth) write — must NOT be reached on a dirty scan. |

**Proposed hook point:** immediately before line 142
(`source_document = self.adapter.upsert_source_document(...)`), inside
the per-attempt block. Reasons:

1. After the `parse_html(canonical_html)` step at line 138 — this means
   the file's SHA-256 is calculable from the canonical HTML bytes that
   the parser would otherwise feed into the index.
2. Before any of the three SSOT writes (`upsert_source_document`,
   `upsert_html_snapshot` line 157, `upsert_normalized_document` line
   172) — so a clean verdict is mandatory before any row appears.
3. Before the `markdown_to_normalized_text` OCR-style conversion at
   line 166–168 — markdown text is downstream of HTML, and we want the
   gate to fire on the raw artifact, not on its transformed copy.

A small helper, `evaluate_intake_gate(doc, source_type) -> GateDecision`,
runs at this point and returns either `clean` (continue), `dirty`
(quarantine + skip rest of attempt), or `unknown` (quarantine + skip +
manual-review marker).

## Scanner availability

Primary scanner per host:

| Host OS | Primary scanner | Invocation | Exit-code mapping |
|---|---|---|---|
| Windows | Windows Defender (built-in) | `%ProgramFiles%\\Windows Defender\\MpCmdRun.exe -Scan -File <path>` | exit 0 = clean; exit 2 = threat detected; other non-zero = scanner error |
| Linux | ClamAV daemon (`clamd`) via `pyclamd` | `pyclamd.ClamdSocketNetwork().scan_file(path)` | `OK` = clean; `FOUND` = dirty; everything else = error |

If neither is reachable, the gate returns `unknown` and emits an
`intake_scanner_unavailable` EventLog row before skipping the doc —
**the gate must never silently mark a file clean because no scanner ran**.

## Quarantine behavior

When the gate returns `dirty` or `unknown`:

1. Compute the SHA-256 of the canonical HTML bytes (already in scope as
   `html_hash` from `canonicalize_html`).
2. Write an `document_intake_detection` EventLog row (see fields below).
3. **Skip the rest of the per-attempt block**: `upsert_source_document`,
   `upsert_html_snapshot`, the markdown conversion, and
   `upsert_normalized_document` are all bypassed for this `doc`.
4. Move the original blob (the URL payload cache, file path, or zip-
   internal HTML) into a content-addressed quarantine directory:
   `C:\\ProgramData\\agent-os\\malware-quarantine\\<source_type>\\<sha256[:2]>\\<sha256>.bin`
   on Windows (path to be confirmed with the user).
5. Replace the original path with a tombstone file containing the SHA-256
   and the verdict — log readers see the file still exists but cannot
   re-open the original contents.

Subsequent runs that re-encounter the same SHA-256 in the cache skip the
scanner entirely and re-use the cached verdict (proposed migration:
the existing `vt_scan.cache` schema lives at `~/.vt-scan/cache.sqlite`
and could be extended with a `intake` source type).

## Pipeline guard (downstream sync)

The `Notion export path not found` and `failed: ingestion_<doc>_failed`
patterns in the existing logging infrastructure stay unchanged. What is
new:

- A `process_me=False` flag on the in-progress `IngestionRun.warnings`
  for the affected `doc`. This is **already supported** — `run.warnings`
  is a JSON column and Phase B can extend it with an
  `intake_quarantine` key per `doc_source`.
- The pipeline never sees a `source_document` row for a quarantined
  file, so downstream consumers (Notion sync, embedder, dedup,
  reconciliation) cannot accidentally index a malicious payload.

## EventLog fields

The proposed `EventLog.append(...)` shape for `event_type:
"document_intake_detection"` is:

| Field | Type | Notes |
|---|---|---|
| `raw_payload.scan.sha256` | 64-hex string | Stable identity, also used for quarantine path |
| `raw_payload.scan.verdict` | `clean` \| `dirty` \| `unknown` | As documented above |
| `raw_payload.scan.scanner` | `windows_defender` \| `clamav` \| `none` | `none` only with verdict `unknown` and a separate follow-up row |
| `raw_payload.scan.scanner_version` | string | For Defender: signature version via `MpCmdRun.exe -GetSignatures`; for ClamAV: `clamd --version` snapshot |
| `raw_payload.scan.scan_time_seconds` | float | Wall-clock seconds for the scan call |
| `raw_payload.scan.path` | absolute path | Original source path within srv1 (or cache path for URL ingest) |
| `raw_payload.scan.operator_id` | string | Default `srv1:services:document-intake`, configurable |

The fields above ride the existing `eventlog.append()` redaction
contract — no API-key-shaped values leak into the EventLog file. The
`run_id` and `trace_id` come from the existing `_ingest_documents`
context.

## Pilot validation plan

A small EICAR-style harness (run only on synthetic samples):

1. Place a synthetic clean file (random ASCII text) at
   `/tmp/pilot/clean.txt` and a synthetic dirty file (EICAR string in a
   `.txt` wrapper) at `/tmp/pilot/dirty.txt`.
2. Invoke `IngestionEngine.ingest_html_files(["/tmp/pilot/clean.txt",
   "/tmp/pilot/dirty.txt"])` against the pilot code.
3. Confirm:
   - `clean.txt` reaches `upsert_source_document` (gate returned
     `clean`); one `intake_scan_completed` row with verdict `clean`.
   - `dirty.txt` does **not** reach `upsert_source_document`; one
     `document_intake_detection` row with verdict `dirty`; the file is
     moved into the quarantine directory under its SHA-256 prefix;
     `run.warnings["intake_quarantine"]` lists `dirty.txt`.
4. Run with the synthetic clean/dirty files again, but with the scanner
   binary renamed / daemon stopped; expect `unknown` verdicts for both
   and a follow-up `intake_scanner_unavailable` row.

Pilot pre-flight prerequisites:

- `git:` a worktree on a fresh branch off `origin/phase2/populate-governance-content`.
- `python 3.9`: confirmed already (3.9.7 in user's environment).
- `Windows Defender`: present on every Windows host by default.
- `pyclamd` (Linux fallback): optional for the pilot; not required on
  Windows.

## What the pilot does NOT do

- Does **not** mutate the live Notion Tools database during the pilot;
  quarantine rows only land in the local EventLog + filesystem.
- Does **not** mutate the existing `vt_scan.cache` schema until the
  quarantine directory is proven safe.
- Does **not** add public-API calls; this proposal removes those calls
  from the default code path (see `PHASE_B_VT_AMENDMENT_2026-12-04.md`).

## Decisions needed before B-1 / pilot code

1. **Quarantine directory path on srv1**: confirm
   `C:\\\\ProgramData\\\\agent-os\\\\malware-quarantine\\\\` or specify
   another (e.g. a dedicated volume for legal-hold compliance).
2. **Tombstone behavior**: keep tombstone (read-by-hash) or remove
   entirely? Tombstone preferred — easier to audit later.
3. **Default verdict when scanner is unavailable**: `unknown` (skip +
   manual review) is what's proposed here. Confirm.
4. **Eligible-installer whitelisting**: separate feature, not in this
   pilot. Confirm scope.
5. **srv1 raw-file intake hook** (PDF / attachments): confirm whether
   the deployed PDF/attachment pipeline routes through the same
   `IngestionEngine._ingest_documents` funnel, or whether a separate
   process handles those artifacts. If separate, the pilot scope becomes
   HTML-only until that path is traced.

## Open items (carried into PR #6 review)

1. **HTML hook** — verified at `ingestion.py:142` for HTML flow. **Open.**
2. **PDF/attachment hook on srv1** — UNVERIFIED. Trace pending. **Open.**
3. **Local scanner independent of VirusTotal** — independence rule
   written into the doc. **Implemented in design.**
4. **Quarantine path, tombstone, scanner-unavailable verdict, eligible-
   installer scope** — four Mannie decisions above. **Open.**
5. **Notion plan amendment on the canonical Phase B plan page** — the
   Notion page still reflects the prior framing; this doc is the
   source of truth going forward. **Open.**
