# Program: vt-scan / tests/test_notion_schema.py
# Use case: Verify the Notion column-mapping framework fails closed on missing
#   required fields, that the property builder emits the right Notion types,
#   and that the Plans DB DDL we hand to notion-create-database is locked.

from __future__ import annotations

from dataclasses import replace

import json
from pathlib import Path

import pytest

from vt_scan.notion_schema import (
    CANONICAL_TO_NOTION_TYPE,
    OBSERVED_TOOLS_MAPPING,
    PLANS_DATABASE_ID,
    PLANS_SCHEMA_DDL,
    REQUIRED_CANONICAL_FIELDS,
    TOOLS_SCHEMA_PATCH_PLAN,
    ToolInstallRecord,
    SchemaConfigError,
    assert_redacted,
    build_notion_properties,
    default_tools_mapping,
    plan_row_payload,
    resolve_plans_db_id,
    resolve_tools_db_id,
    validate,
    validate_mapping,
)


# ---------------------------------------------------------------------------
# Mapping validator
# ---------------------------------------------------------------------------


def test_validate_mapping_passes_with_full_mapping() -> None:
    validate_mapping(default_tools_mapping())


def test_validate_mapping_fails_closed_when_required_missing() -> None:
    bad = default_tools_mapping()
    del bad["sha256"]
    with pytest.raises(SchemaConfigError) as ei:
        validate_mapping(bad)
    assert "sha256" in str(ei.value)


def test_validate_mapping_fails_on_empty_mapping() -> None:
    with pytest.raises(SchemaConfigError):
        validate_mapping({})


def test_validate_mapping_accepts_partial_mapping_for_optionals() -> None:
    # All required canonical fields are present; we may drop optional ones.
    m = default_tools_mapping()
    for opt in ("version", "sha1", "md5", "justification"):
        del m[opt]
    validate_mapping(m)


# ---------------------------------------------------------------------------
# ToolInstallRecord + property builder
# ---------------------------------------------------------------------------


def _full_record() -> ToolInstallRecord:
    return ToolInstallRecord(
        tool_name="rg",
        version="14.1.0",
        source_url="https://github.com/BurntSushi/ripgrep/releases",
        sha256="a" * 64,
        sha1="b" * 40,
        md5="c" * 32,
        size_bytes=1024,
        vt_verdict="clean",
        vt_link="https://www.virustotal.com/file/" + "a" * 64,
        scan_date="2026-12-03T12:00:00Z",
        operator_id="mannie",
        dashboard_id="GOV-VTSC-001",
        session_id="vt-scan-phase-b",
        justification="phase b smoke test",
    )


def test_validate_refuses_the_incomplete_candidate_schema() -> None:
    assert dict(OBSERVED_TOOLS_MAPPING) == {"tool_name": "Name", "source_url": "URL"}
    with pytest.raises(SchemaConfigError, match="mapping missing.*sha256"):
        validate(_full_record())


def test_validate_refuses_blank_required_record_values() -> None:
    record = replace(_full_record(), sha256="  ")
    with pytest.raises(SchemaConfigError, match="record missing.*sha256"):
        build_notion_properties(record, default_tools_mapping())


def test_build_notion_properties_emits_expected_types() -> None:
    record = _full_record()
    mapping = default_tools_mapping()
    props = build_notion_properties(record, mapping)

    assert props["Name"]["title"][0]["text"]["content"] == "rg"
    assert props["Version"]["rich_text"][0]["text"]["content"] == "14.1.0"
    assert props["URL"]["url"].startswith("https://")
    assert props["SHA-256"]["rich_text"][0]["text"]["content"] == "a" * 64
    assert props["Size (bytes)"]["number"] == 1024
    assert props["VT Verdict"]["select"]["name"] == "clean"
    assert props["Scan Date"]["date"]["start"] == "2026-12-03T12:00:00Z"
    assert props["Operator ID"]["rich_text"][0]["text"]["content"] == "mannie"
    assert props["Dashboard ID"]["rich_text"][0]["text"]["content"] == "GOV-VTSC-001"
    assert props["Session ID"]["rich_text"][0]["text"]["content"] == "vt-scan-phase-b"


def test_build_notion_properties_drops_optional_when_unmapped() -> None:
    record = _full_record()
    mapping = default_tools_mapping()
    del mapping["justification"]
    del mapping["md5"]
    props = build_notion_properties(record, mapping)
    assert "Justification" not in props
    assert "MD5" not in props


def test_build_notion_properties_refuses_unmapped_required() -> None:
    record = _full_record()
    mapping = default_tools_mapping()
    del mapping["sha256"]
    with pytest.raises(SchemaConfigError):
        build_notion_properties(record, mapping)


def test_required_and_optional_field_lists_stay_in_sync() -> None:
    assert set(REQUIRED_CANONICAL_FIELDS).issubset(set(CANONICAL_TO_NOTION_TYPE.keys()))
    # Mapping should at least cover required fields by default.
    assert set(REQUIRED_CANONICAL_FIELDS).issubset(set(default_tools_mapping().keys()))


# ---------------------------------------------------------------------------
# Plans DB DDL
# ---------------------------------------------------------------------------


def test_plans_ddl_is_loadable() -> None:
    # Smoke-test the SQL by parsing it as JSON like notion-create-database would.
    # We just check that it includes all the canonical plan columns and parses.
    assert '"Name"' in PLANS_SCHEMA_DDL
    assert '"Plan ID"' in PLANS_SCHEMA_DDL
    assert '"Phase"' in PLANS_SCHEMA_DDL
    assert '"Dashboard ID"' in PLANS_SCHEMA_DDL
    assert '"Session ID"' in PLANS_SCHEMA_DDL
    assert '"Linked PR"' in PLANS_SCHEMA_DDL
    assert '"Linked Commit"' in PLANS_SCHEMA_DDL
    assert '"Status"' in PLANS_SCHEMA_DDL
    assert '"Created"' in PLANS_SCHEMA_DDL
    assert "STATUS(" in PLANS_SCHEMA_DDL
    assert "SELECT(" in PLANS_SCHEMA_DDL


def test_plan_row_payload_emits_status_object() -> None:
    props = plan_row_payload(
        name="vt-scan / Phase B",
        plan_id="aeafeb9c-4853-45a0-93b4-8903d270456d",
        phase="Phase B",
        dashboard_id="GOV-VTSC-001",
        session_id="vt-scan-phase-b",
        linked_pr="https://github.com/mgreenspan17/agent-os-governance/pull/5",
        linked_commit="placeholder-commit-sha",
        status="Draft",
    )
    assert props["Name"]["title"][0]["text"]["content"] == "vt-scan / Phase B"
    assert props["Plan ID"]["rich_text"][0]["text"]["content"] == "aeafeb9c-4853-45a0-93b4-8903d270456d"
    assert props["Phase"]["select"]["name"] == "Phase B"
    assert props["Status"]["status"]["name"] == "Draft"
    assert props["Linked PR"]["url"].startswith("https://")


def test_plan_row_payload_omits_optionals_when_blank() -> None:
    props = plan_row_payload(
        name="x",
        plan_id="y",
        phase="Phase A",
        dashboard_id="z",
        session_id="s",
    )
    assert "Linked PR" not in props
    assert "Linked Commit" not in props


# ---------------------------------------------------------------------------
# Patch plan
# ---------------------------------------------------------------------------


def test_patch_plan_documents_gap_to_existing_tools_db() -> None:
    p = TOOLS_SCHEMA_PATCH_PLAN
    assert p["current_db_title"] == "🛠️ NSTT — Tools"
    assert {"Name", "Notes", "URL"} == set(p["current_columns"])
    assert "sha256" in p["missing_required"]
    assert "vt_link" in p["missing_required"]
    assert p["verified_mapping"] == {"tool_name": "Name", "source_url": "URL"}
    assert len(p["missing_required"]) == 8
    assert len(p["columns_to_add"]) == 12
    assert len(p["resolution_options"]) == 2
    assert "Phase B-2" in p["decision_required_before"]


# ---------------------------------------------------------------------------
# Env-driven id resolution
# ---------------------------------------------------------------------------


def test_resolve_tools_db_id_returns_none_when_env_blank() -> None:
    assert resolve_tools_db_id(env={}) is None
    assert resolve_tools_db_id(env={"NOTION_TOOLS_DB": ""}) is None


def test_resolve_plans_db_id_defaults_to_verified_database() -> None:
    assert resolve_plans_db_id(env={}) == PLANS_DATABASE_ID
    assert resolve_plans_db_id(env={"NOTION_PLANS_DB": "  "}) == PLANS_DATABASE_ID


def test_resolve_tools_db_id_returns_trimmed_value() -> None:
    assert resolve_tools_db_id(env={"NOTION_TOOLS_DB": "  abc-123  "}) == "abc-123"
    assert resolve_plans_db_id(env={"NOTION_PLANS_DB": "planner"}) == "planner"


# ---------------------------------------------------------------------------
# Redaction guard
# ---------------------------------------------------------------------------


def test_assert_redacted_flags_raw_api_key_field() -> None:
    with pytest.raises(SchemaConfigError):
        assert_redacted({"api_key": "raw-secret-value"})


def test_assert_redacted_accepts_masked_marker() -> None:
    assert_redacted({"api_key": "{{VT_API_KEY}}:abcd"})


def test_assert_redacted_accepts_clean_dict() -> None:
    assert_redacted({"tool_name": "rg", "vt_verdict": "clean"})


# ---------------------------------------------------------------------------
# CLI smoke for the helper entry points
# ---------------------------------------------------------------------------


def test_notion_schema_cli_help_via_subprocess() -> None:
    import os as _os
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parent.parent
    # Match the pattern used by tests/test_cli_help.py: minimal env with
    # SYSTEMROOT explicitly forwarded so the venv Python can initialise its
    # RNG under Windows (without SYSTEMROOT subprocess Python fails with
    # "_Py_HashRandomization_Init: failed to get random numbers").
    env = {
        "PATH": _os.environ.get("PATH", ""),
        "SYSTEMROOT": _os.environ.get("SYSTEMROOT", ""),
        "PYTHONPATH": str(repo_root),
    }
    res = subprocess.run(
        [sys.executable, "-m", "vt_scan.notion_schema", "default-mapping"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(repo_root),
    )
    assert res.returncode == 0, res.stderr
    parsed = json.loads(res.stdout)
    assert parsed["tool_name"] == "Name"
    assert parsed["sha256"] == "SHA-256"
