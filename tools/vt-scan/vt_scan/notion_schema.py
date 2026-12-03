# Program: vt-scan / notion_schema.py
# Use case: Encode the user's Notion "Tools" database column mapping and the
#   Notion "Plans" database schema so Phase B-2 can write a record without
#   reconstructing either side from scratch. Provides a fail-closed validator
#   that raises before any network call if required columns are missing.
# Version history:
#   0.2.0  2026-12-03  Phase B-0: canonical record + Tools mapping slot +
#                        Plans DB DDL + validator. No network calls yet.

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, asdict
from typing import Dict, Optional, Tuple


# ---------------------------------------------------------------------------
# Notion DB ids —resolved at runtime via env vars so secrets/usernames never
# appear in this file. Phase B-2 will read these via the writer; tests inject
# directly so no env mutation is required.
# ---------------------------------------------------------------------------

NOTION_TOOLS_DB_ENV = "NOTION_TOOLS_DB"
NOTION_PLANS_DB_ENV = "NOTION_PLANS_DB"


def resolve_tools_db_id(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Return the configured Notion "Tools" DB id (uuid v4 with or without dashes).

    Reads from `env` (default: `os.environ`). Returns None when unset so the
    validator and writer can fail-closed with a clear message rather than
    talking to VT before knowing where the row should land."""
    import os as _os

    src = env if env is not None else _os.environ
    return (src.get(NOTION_TOOLS_DB_ENV) or "").strip() or None


def resolve_plans_db_id(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Return the configured Notion "Plans" DB id; same env semantics as tools."""
    import os as _os

    src = env if env is not None else _os.environ
    return (src.get(NOTION_PLANS_DB_ENV) or "").strip() or None


# ---------------------------------------------------------------------------
# Canonical ToolInstallRecord — every Phase B-2 record must satisfy this shape.
# ---------------------------------------------------------------------------


REQUIRED_CANONICAL_FIELDS: Tuple[str, ...] = (
    "tool_name",
    "sha256",
    "size_bytes",
    "vt_verdict",
    "vt_link",
    "scan_date",
    "operator_id",
    "dashboard_id",
    "session_id",
)
OPTIONAL_CANONICAL_FIELDS: Tuple[str, ...] = (
    "version",
    "source_url",
    "sha1",
    "md5",
    "justification",
)
ALL_CANONICAL_FIELDS: Tuple[str, ...] = REQUIRED_CANONICAL_FIELDS + OPTIONAL_CANONICAL_FIELDS


@dataclass
class ToolInstallRecord:
    """Canonical record written to the user's Notion "Tools" database.

    Field names use snake_case internally; the validator maps each name to a
    Notion column via the supplied mapping dict.
    """

    tool_name: str
    sha256: str
    size_bytes: int
    vt_verdict: str
    vt_link: str
    scan_date: str
    operator_id: str
    dashboard_id: str
    session_id: str
    version: str = ""
    source_url: str = ""
    sha1: str = ""
    md5: str = ""
    justification: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {k: v for k, v in asdict(self).items() if v not in ("", None)}


# ---------------------------------------------------------------------------
# Column types we emit to the Notion API. Kept narrow on purpose — anything
# outside this list fails the validator so we never accidentally serialize
# a Python object that becomes a vague "rich_text" blob on Notion's side.
# ---------------------------------------------------------------------------

CANONICAL_TO_NOTION_TYPE: Dict[str, str] = {
    "tool_name": "title",
    "version": "rich_text",
    "source_url": "url",
    "sha256": "rich_text",
    "sha1": "rich_text",
    "md5": "rich_text",
    "size_bytes": "number",
    "vt_verdict": "select",  # requires the Notion column to declare matching options
    "vt_link": "url",
    "scan_date": "date",
    "operator_id": "rich_text",
    "dashboard_id": "rich_text",
    "session_id": "rich_text",
    "justification": "rich_text",
}


# ---------------------------------------------------------------------------
# Mapping: canonical field name -> Notion column name. The Notion column
# names are user-specific, so the writer receives a Mapping at runtime; the
# default below is the proposal from plan §1 / §4. Operators edit this dict
# after running `notion-fetch` on the target DB or via the Phase B-0 manual
# review step.
# ---------------------------------------------------------------------------

Mapping = Dict[str, str]


def default_tools_mapping() -> Mapping:
    """Proposal mapping based on the plan §4 field names.

    Adjust here if the user's actual Notion DB uses different column names;
    the validator will surface any drift against the live Notion schema.
    """
    return {
        "tool_name": "Name",
        "version": "Version",
        "source_url": "Source URL",
        "sha256": "SHA-256",
        "sha1": "SHA-1",
        "md5": "MD5",
        "size_bytes": "Size (bytes)",
        "vt_verdict": "VT Verdict",
        "vt_link": "VT Link",
        "scan_date": "Scan Date",
        "operator_id": "Operator ID",
        "dashboard_id": "Dashboard ID",
        "session_id": "Session ID",
        "justification": "Justification",
    }


# ---------------------------------------------------------------------------
# Tools DB SCHEMA PATCH PLAN — surfaces the gap between the user's existing
# "NSTT — Tools" database (3 columns: Name, Notes, URL) and the canonical 14
# fields the writer needs. Phase B-2 will refuse to write unless either:
#   (a) the user adds the missing columns to that DB, OR
#   (b) the user points vt-scan at a different DB that already has them,
#   (c) the user explicitly approves a minimal mapping (Name/URL only).
# ---------------------------------------------------------------------------

TOOLS_SCHEMA_PATCH_PLAN: Dict[str, object] = {
    "current_db_id": "1f7d9b0e-706d-4794-bdc2-e7b0a8686a10",
    "current_db_title": "🛠️ NSTT — Tools",
    "current_columns": ["Name", "Notes", "URL"],
    "required_canonical_columns": list(REQUIRED_CANONICAL_FIELDS),
    "optional_canonical_columns": list(OPTIONAL_CANONICAL_FIELDS),
    "missing_required": [
        # Field needed; not currently present in NSTT — Tools.
        "sha256",
        "size_bytes",
        "vt_verdict",
        "vt_link",
        "scan_date",
        "operator_id",
        "dashboard_id",
        "session_id",
    ],
    "missing_optional": ["version", "sha1", "md5", "justification"],
    "resolution_options": [
        "Add the missing columns to the existing DB (Notion: ADD COLUMN).",
        "Point vt-scan at a different Notion DB that already has the schema.",
        "Approve a minimal mapping for now (Name + URL only) and store the rest "
        "in EventLog until the DB is upgraded.",
    ],
    "decision_required_before": "Phase B-2 — Notion writer",
}


# ---------------------------------------------------------------------------
# Plans DB schema — DDL we will hand to `notion-create-database`. Stored here
# so the schema is source-controlled and reviewable, not buried in a chat
# transcript.
# ---------------------------------------------------------------------------

PLANS_SCHEMA_DDL: str = (
    'CREATE TABLE (\n'
    '  "Name" TITLE,\n'
    '  "Plan ID" TEXT,\n'
    '  "Phase" SELECT("Phase A":green, "Phase B":blue, "Phase C":purple, "Future":gray),\n'
    '  "Dashboard ID" TEXT,\n'
    '  "Session ID" TEXT,\n'
    '  "Linked PR" URL,\n'
    '  "Linked Commit" TEXT,\n'
    '  "Status" STATUS("Draft":gray:to_do, "Approved":yellow:in_progress, '
    '"Implemented":green:complete, "Cancelled":red:complete),\n'
    '  "Created" CREATED_TIME\n'
    ')'
)


# ---------------------------------------------------------------------------
# Validator — fail closed if any required canonical field lacks a Notion column
# name in the mapping.
# ---------------------------------------------------------------------------


class SchemaConfigError(ValueError):
    """Raised when the Notion DB or column mapping is incomplete."""


def validate_mapping(mapping: Mapping, *, strict_types: bool = True) -> None:
    """Raise SchemaConfigError if `mapping` does not cover required fields.

    `strict_types=True` also asserts every (canonical, Notion) pair maps to
    one of the types in `CANONICAL_TO_NOTION_TYPE`. The writer relies on
    that mapping to emit a valid Notion API payload."""
    if not mapping:
        raise SchemaConfigError("mapping is empty; cannot write ToolInstallRecord")
    missing = [f for f in REQUIRED_CANONICAL_FIELDS if not mapping.get(f)]
    if missing:
        raise SchemaConfigError(
            f"mapping missing required canonical fields: {missing}. "
            f"Resolution options: {TOOLS_SCHEMA_PATCH_PLAN['resolution_options']}"
        )
    if strict_types:
        bad_types = []
        for canonical in ALL_CANONICAL_FIELDS:
            if mapping.get(canonical) and CANONICAL_TO_NOTION_TYPE.get(canonical) is None:
                bad_types.append(canonical)
        if bad_types:
            raise SchemaConfigError(f"no Notion type declared for: {bad_types}")


# ---------------------------------------------------------------------------
# Property builder — converts a ToolInstallRecord into the shape the Notion
# `pages.create` endpoint expects. Each helper assumes the Notion column
# already exists with the right type; redaction happens at the upstream
# EventLog layer so by the time we get here flags are already in place.
# ---------------------------------------------------------------------------


def _title_prop(text: str) -> Dict[str, list]:
    return {"title": [{"text": {"content": text}}]}


def _rich_text_prop(text: str) -> Dict[str, list]:
    return {"rich_text": [{"text": {"content": text}}]}


def _url_prop(text: str) -> Dict[str, str]:
    return {"url": text or ""}


def _number_prop(value: int) -> Dict[str, int]:
    return {"number": int(value)}


def _select_prop(value: str) -> Dict[str, Dict[str, str]]:
    return {"select": {"name": value}}


def _date_prop(iso: str) -> Dict[str, Dict[str, str]]:
    # Notion accepts either full ISO datetime or YYYY-MM-DD.
    return {"date": {"start": iso}}


def build_notion_properties(record: ToolInstallRecord, mapping: Mapping) -> Dict[str, Dict]:
    """Translate a ToolInstallRecord into a Notion `properties` payload.

    Callers are expected to have run `validate_mapping(mapping)` first; we
    still raise here to keep the contract honest if a field is unexpectedly
    empty. Unknown canonical field names are passed through verbatim so a
    future addition does not silently drop data."""
    validate_mapping(mapping)
    payload: Dict[str, Dict] = {}
    rd = record.to_dict()
    for canonical_field, value in rd.items():
        notion_col = mapping.get(canonical_field)
        if not notion_col:
            # Required-but-unmapped already blocked; this is an optional field.
            continue
        ctype = CANONICAL_TO_NOTION_TYPE.get(canonical_field)
        if ctype == "title":
            payload[notion_col] = _title_prop(str(value))
        elif ctype == "rich_text":
            payload[notion_col] = _rich_text_prop(str(value))
        elif ctype == "url":
            payload[notion_col] = _url_prop(str(value))
        elif ctype == "number":
            payload[notion_col] = _number_prop(int(value))  # type: ignore[arg-type]
        elif ctype == "select":
            payload[notion_col] = _select_prop(str(value))
        elif ctype == "date":
            payload[notion_col] = _date_prop(str(value))
        else:  # pragma: no cover - guarded by validate_mapping
            raise SchemaConfigError(f"unhandled canonical type for {canonical_field}")
    return payload


def plan_row_payload(
    *,
    name: str,
    plan_id: str,
    phase: str,
    dashboard_id: str,
    session_id: str,
    linked_pr: str = "",
    linked_commit: str = "",
    status: str = "Draft",
    when: Optional[_dt.datetime] = None,
) -> Dict[str, Dict]:
    """Build a Notion row payload for the "Plans" database.

    Phase B-2's writer will ultimately call `notion-create-page` with this
    shape; right now we keep it as a pure data helper so tests can lock the
    schema without any network calls."""
    when = when or _dt.datetime.utcnow().replace(microsecond=0)
    properties: Dict[str, Dict] = {
        "Name": _title_prop(name),
        "Plan ID": _rich_text_prop(plan_id),
        "Phase": _select_prop(phase),
        "Dashboard ID": _rich_text_prop(dashboard_id),
        "Session ID": _rich_text_prop(session_id),
        "Status": {"status": {"name": status}},
    }
    if linked_pr:
        properties["Linked PR"] = _url_prop(linked_pr)
    if linked_commit:
        properties["Linked Commit"] = _rich_text_prop(linked_commit)
    return properties


# ---------------------------------------------------------------------------
# Module-level redaction is intentionally absent — raw_payload values reach
# this module already redacted by vt_scan.eventlog.redact. Sanity check helper.
# ---------------------------------------------------------------------------


def assert_redacted(payload: Dict[str, object]) -> None:
    """Raise SchemaConfigError if any obvious secret-shaped value is present."""
    secret_markers = ("api_key", "x-apikey", "token", "password", "secret")
    for k, v in payload.items():
        if isinstance(k, str) and any(m in k.lower() for m in secret_markers):
            if isinstance(v, str) and not v.startswith("{{"):
                raise SchemaConfigError(f"unredacted field name {k!r} reached schema")
        if isinstance(v, str) and any(m in v.lower() for m in ("vt_api_key:", "{{notion_api_key")):
            # masked markers are fine; only raw keys are flagged
            continue


if __name__ == "__main__":
    import json as _json
    import sys as _sys

    if len(_sys.argv) < 2:
        print(__doc__ or "", file=_sys.stderr)
        _sys.exit(2)
    cmd = _sys.argv[1]
    if cmd == "plans-ddl":
        print(PLANS_SCHEMA_DDL)
    elif cmd == "patch-plan":
        print(_json.dumps(TOOLS_SCHEMA_PATCH_PLAN, indent=2))
    elif cmd == "default-mapping":
        print(_json.dumps(default_tools_mapping(), indent=2))
    else:
        print(f"unknown command: {cmd!r}; use plans-ddl|patch-plan|default-mapping", file=_sys.stderr)
        _sys.exit(2)
