"""Tests for SARIF 2.1.0, text, JSON, and Markdown formatters."""

from __future__ import annotations

import json

from epanet_inp_check import (
    check_text,
    format_report,
    format_sarif,
    to_sarif,
)
from tests.conftest import build_minimal_inp


def test_sarif_210_structure_and_locations() -> None:
    inp = build_minimal_inp(
        units="SI",
        pipes=" P1\tR1\tJ1\t100\t-5\t100\t0\tOPEN",
    )
    report = check_text(inp, filename="models/sample.inp")
    doc = to_sarif(report, lang="en")

    assert doc["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"
    assert doc["version"] == "2.1.0"
    assert len(doc["runs"]) == 1
    run = doc["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == "epanet-inp-check"
    rule_ids = {r["id"] for r in driver["rules"]}
    assert "E_PIPE_DIAMETER_NONPOSITIVE" in rule_ids
    assert "W_UNITS_SI_ALIAS" in rule_ids

    results = run["results"]
    assert len(results) == len(report.findings)
    for res in results:
        assert res["ruleId"] in rule_ids
        assert res["level"] in ("error", "warning", "note")
        assert res["message"]["text"]
        phys = res["locations"][0]["physicalLocation"]
        assert phys["artifactLocation"]["uri"] == "models/sample.inp"
        assert isinstance(phys["region"]["startLine"], int)
        assert phys["region"]["startLine"] >= 1

    # Valid JSON string roundtrip
    raw_json = format_sarif(report, lang="tr")
    parsed = json.loads(raw_json)
    assert parsed["version"] == "2.1.0"


def test_text_json_markdown_formatters_en_and_tr() -> None:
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

    js = json.loads(format_report(report, fmt="json", lang="en"))
    assert js["filename"] == "demo.inp"
    assert js["flow_units"] == "LPS"
    assert js["summary"]["errors"] >= 1
