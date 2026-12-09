"""Tests for SARIF 2.1.0, text, JSON, and Markdown formatters."""

from __future__ import annotations

import json

from epanet_inp_check import (
    CheckReport,
    Finding,
    __version__,
    check_text,
    format_report,
    format_sarif,
    to_sarif,
)
from epanet_inp_check.sarif import _to_sarif_uri
from tests.conftest import build_minimal_inp


def test_sarif_210_structure_uris_and_metadata() -> None:
    inp = build_minimal_inp(
        units="SI",
        pipes=" P1\tR1\tJ1\t100\t-5\t100\t0\tOPEN",
    )
    report = check_text(inp, filename="models/my network #1/kağıthane.inp")
    doc = to_sarif(report, lang="en")

    assert doc["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"
    assert doc["version"] == "2.1.0"
    assert len(doc["runs"]) == 1
    run = doc["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == "epanet-inp-check"
    assert driver["version"] == __version__
    rule_ids = {r["id"] for r in driver["rules"]}
    assert "E_PIPE_DIAMETER_NONPOSITIVE" in rule_ids
    assert "W_UNITS_SI_ALIAS" in rule_ids
    # Human-readable shortDescription must not just repeat the bare code.
    for rule in driver["rules"]:
        assert rule["shortDescription"]["text"] != rule["id"]

    results = run["results"]
    assert len(results) == len(report.findings)
    for res in results:
        assert res["ruleId"] in rule_ids
        assert res["level"] in ("error", "warning", "note")
        assert res["message"]["text"]
        phys = res["locations"][0]["physicalLocation"]
        uri = phys["artifactLocation"]["uri"]
        assert " " not in uri and "#" not in uri and "<" not in uri
        assert uri == "models/my%20network%20%231/ka%C4%9F%C4%B1thane.inp"
        assert isinstance(phys["region"]["startLine"], int)
        assert phys["region"]["startLine"] >= 1

    # Valid JSON string roundtrip
    raw_json = format_sarif(report, lang="tr")
    parsed = json.loads(raw_json)
    assert parsed["version"] == "2.1.0"


def test_sarif_uri_normalization_edge_cases() -> None:
    assert _to_sarif_uri("<memory>") == "memory.inp"
    assert _to_sarif_uri(r"C:\Water Models\net #1.inp") == "file:///C:/Water%20Models/net%20%231.inp"
    assert _to_sarif_uri("/tmp/my model?.inp") == "file:///tmp/my%20model%3F.inp"
    assert _to_sarif_uri("sub\\file 100%.inp") == "sub/file%20100%25.inp"


def test_text_json_markdown_formatters_and_gfm_table_integrity() -> None:
    inp = build_minimal_inp(units="SI", pipes=" P1\tR1\tJ1\t100\t-5\t100\t0\tOPEN")
    report = check_text(inp, filename="demo.inp")

    txt_en = format_report(report, fmt="text", lang="en")
    txt_tr = format_report(report, fmt="text", lang="tr")
    assert "demo.inp:" in txt_en
    assert "E_PIPE_DIAMETER_NONPOSITIVE" in txt_en
    assert "Summary:" in txt_en
    assert "Özet:" in txt_tr

    md_en = format_report(report, fmt="markdown", lang="en")
    md_tr = format_report(report, fmt="markdown", lang="tr")
    assert "| Line | Severity | Code |" in md_en
    assert "| Satır | Önem | Kod |" in md_tr
    # GFM table rows must be contiguous (no blank line between header, separator, and rows!).
    table_lines = [ln for ln in md_en.splitlines() if ln.startswith("|")]
    assert len(table_lines) == 2 + len(report.findings)
    assert "\n".join(table_lines) in md_en

    # Element with element_type=None and non-None element_id must NEVER render `None:<id>`.
    synthetic = CheckReport(
        filename="test.inp",
        encoding="utf-8",
        findings=[
            Finding(
                code="E_TEST",
                severity="error",
                message_en="msg with `backtick`\rand | pipe",
                message_tr="msg",
                element_type=None,
                element_id="PAT1",
                line_no=3,
                section="PATTERNS",
            )
        ],
    )
    md_syn = format_report(synthetic, fmt="markdown", lang="en")
    assert "None:PAT1" not in md_syn
    assert "| PAT1 |" in md_syn
    assert "\\`backtick\\`" in md_syn
    assert "\r" not in md_syn

    js = json.loads(format_report(report, fmt="json", lang="en"))
    assert js["filename"] == "demo.inp"
    assert js["flow_units"] == "LPS"
    assert js["summary"]["errors"] >= 1
