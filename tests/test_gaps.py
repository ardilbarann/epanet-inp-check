"""Unit tests for all closed parser/checker gaps."""

from __future__ import annotations

import pytest

from epanet_inp_check import FlowUnits, check_bytes, check_text, parse_inp
from tests.conftest import build_minimal_inp


def test_gap1_element_lines_map_and_finding_locations() -> None:
    inp = (
        "[TITLE]\n"
        "Line Map Test\n"
        "[JUNCTIONS]\n"
        "J1 10 5\n"
        "J_ISO 10 0\n"
        "[RESERVOIRS]\n"
        "R1 50\n"
        "[PIPES]\n"
        "P1 R1 J1 100 -5 100 0 OPEN\n"
        "[PATTERNS]\n"
        "PAT1 1.0\n"
        "[CURVES]\n"
        "C1 0 10\n"
        "[OPTIONS]\n"
        "Units LPS\n"
        "[COORDINATES]\n"
        "J1 0 0\n"
        "R1 10 0\n"
        "[END]\n"
    )
    parsed = parse_inp(inp)
    assert parsed.element_lines[("node", "J1")] == (4, "JUNCTIONS")
    assert parsed.element_lines[("node", "J_ISO")] == (5, "JUNCTIONS")
    assert parsed.element_lines[("node", "R1")] == (7, "RESERVOIRS")
    assert parsed.element_lines[("link", "P1")] == (9, "PIPES")
    assert parsed.element_lines[("pattern", "PAT1")] == (11, "PATTERNS")
    assert parsed.element_lines[("curve", "C1")] == (13, "CURVES")

    report = check_text(inp)
    iso = next(f for f in report.findings if f.code == "E_NODE_ISOLATED")
    assert iso.line_no == 5
    assert iso.section == "JUNCTIONS"
    assert iso.details["line_no"] == 5
    assert iso.details["section"] == "JUNCTIONS"

    diam = next(f for f in report.findings if f.code == "E_PIPE_DIAMETER_NONPOSITIVE")
    assert diam.line_no == 9
    assert diam.section == "PIPES"
    assert diam.details["line_no"] == 9
    assert diam.details["section"] == "PIPES"


def test_gap2_embedded_cr_vt_ff_line_break_discrepancy() -> None:
    # Units\rLPS: EPANET splits on LF only and treats \r as a separator -> LPS.
    inp_cr = build_minimal_inp(units="GPM").replace(" Units\tGPM", " Units\rLPS")
    report_cr = check_text(inp_cr)
    assert report_cr.flow_units == "LPS"
    assert report_cr.flow_units_source == "declared"
    lb_findings = [f for f in report_cr.findings if f.code == "W_LINE_BREAK_DISCREPANCY"]
    assert len(lb_findings) == 1
    assert lb_findings[0].line_no is not None
    assert lb_findings[0].section == "OPTIONS"

    # ; comment\rUnits LPS: stays inside comment -> stays GPM (matching EPANET).
    inp_comment_cr = build_minimal_inp(units="GPM").replace(
        " Units\tGPM", "; comment\rUnits LPS"
    )
    report_ccr = check_text(inp_comment_cr)
    assert report_ccr.flow_units == "GPM"
    assert any(f.code == "W_LINE_BREAK_DISCREPANCY" for f in report_ccr.findings)

    # Units\x0bLPS and Units\x0cLPS: VT/FF flagged AND NOT treated as EPANET separators.
    for ch in ("\x0b", "\x0c"):
        inp_ws = build_minimal_inp(units="GPM").replace(" Units\tGPM", f" Units{ch}LPS")
        rep = check_text(inp_ws)
        assert any(f.code == "W_LINE_BREAK_DISCREPANCY" for f in rep.findings)
        assert parse_inp(inp_ws).network.options.flow_units == FlowUnits.GPM

    # Normal Windows CRLF produces zero line-break discrepancies.
    inp_crlf = build_minimal_inp(units="LPS").replace("\n", "\r\n")
    rep_crlf = check_bytes(inp_crlf.encode("utf-8"))
    assert rep_crlf.flow_units == "LPS"
    assert not any(f.code == "W_LINE_BREAK_DISCREPANCY" for f in rep_crlf.findings)


@pytest.mark.parametrize(
    ("section_name", "injected"),
    [
        ("COORDINATES", ' "[OPTIONS]"\n Units LPS'),
        ("VERTICES", ' "[OPTIONS]"\n Units LPS'),
        ("OPTIONS", ' "[END]"'),
        ("TITLE", ' "[OPTIONS]"'),
    ],
)
def test_gap3_quoted_section_header_detected_anywhere(section_name: str, injected: str) -> None:
    if section_name == "COORDINATES":
        inp = build_minimal_inp(coordinates=f" J1\t0\t0\n R1\t10\t0\n{injected}")
    elif section_name == "VERTICES":
        inp = build_minimal_inp(extra_sections=f"[VERTICES]\n P1\t5\t0\n{injected}")
    elif section_name == "OPTIONS":
        inp = build_minimal_inp(extra_options=injected)
    else:
        inp = "[TITLE]\n" + injected + "\n" + build_minimal_inp().split("\n", 2)[2]

    report = check_text(inp)
    q_findings = [f for f in report.findings if f.code == "E_QUOTED_SECTION_HEADER"]
    assert len(q_findings) == 1
    assert q_findings[0].severity == "error"
    assert q_findings[0].line_no is not None


def test_gap4_units_si_recognized_as_lps_with_warning() -> None:
    inp = build_minimal_inp(units="SI")
    report = check_text(inp)
    assert report.flow_units == "LPS"
    assert report.flow_units_source == "declared"
    si_findings = [f for f in report.findings if f.code == "W_UNITS_SI_ALIAS"]
    assert len(si_findings) == 1
    assert si_findings[0].severity == "warning"
    assert si_findings[0].section == "OPTIONS"
    assert si_findings[0].line_no is not None
    assert not report.has_failures("error")

    # Prefix match UNITS SIX also resolves to LPS.
    inp_six = build_minimal_inp(units="SIX")
    rep_six = check_text(inp_six)
    assert rep_six.flow_units == "LPS"
    assert any(f.code == "W_UNITS_SI_ALIAS" for f in rep_six.findings)

    # Last-wins: UNITS SI followed by UNITS GPM resolves to GPM.
    inp_override = build_minimal_inp(units="SI", extra_options=" Units\tGPM")
    rep_over = check_text(inp_override)
    assert rep_over.flow_units == "GPM"


@pytest.mark.parametrize(
    "option_line",
    [
        "Demand 1.51",
        "DEMANDS 1.51",
        "Demand Multiplier",
        "Specific 0.8",
        "Spec 0.8",
        "Emitter 0.7",
        "Emit 0.7",
        "Minimum 5",
        "Required 20",
        "Pressure Exponent",
        "Hydraulics Save",
    ],
)
def test_gap5_plain_22_two_token_unread_options(option_line: str) -> None:
    inp = build_minimal_inp(extra_options=f" {option_line}")
    report = check_text(inp)
    not_applied = [f for f in report.findings if f.code == "W_INP_LINE_NOT_APPLIED"]
    assert len(not_applied) == 1, f"expected W_INP_LINE_NOT_APPLIED for {option_line!r}"
    assert not_applied[0].line_no is not None
    assert not_applied[0].section == "OPTIONS"
    # Plain 2.2 lines must NOT trigger an EPANET 3 dialect warning.
    assert not any(f.code in ("E_INP_DIALECT", "W_INP_DIALECT") for f in report.findings)


@pytest.mark.parametrize("option_line", ["Unbalanced 10", "Quality Trace"])
def test_gap5_plain_22_two_token_refused_options(option_line: str) -> None:
    inp = build_minimal_inp(extra_options=f" {option_line}")
    report = check_text(inp)
    refused = [f for f in report.findings if f.code == "E_INP_LINE_REFUSED"]
    assert len(refused) == 1
    assert refused[0].line_no is not None
