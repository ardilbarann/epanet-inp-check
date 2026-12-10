"""Regression tests covering all adversarial audit findings (C2, C3, M5, M6, M7, m1, m2)."""

from __future__ import annotations

import pytest

from epanet_inp_check import UndecodableInputError, check_bytes, check_text, parse_inp
from epanet_inp_check.epanet_limits import TOKEN_BYTES, engine_input_violations
from epanet_inp_check.inp.writer import _num
from tests.conftest import build_minimal_inp

# --- C2: unknown/malformed headers, pre-section garbage, binary NUL, exempt reset ---


def test_c2_unknown_and_malformed_section_headers_and_pre_section_garbage() -> None:
    # Unknown section header -> E_UNKNOWN_SECTION (error)
    rep_unk = check_text(build_minimal_inp(extra_sections="[FOOBAR]\n some_row 1 2"))
    unk = [f for f in rep_unk.findings if f.code == "E_UNKNOWN_SECTION"]
    assert len(unk) == 1
    assert unk[0].severity == "error"
    assert unk[0].line_no is not None

    # Malformed `[JUNCTIONS` without closing `]` -> E_PARSE_ERROR
    rep_mal = check_text("[JUNCTIONS\nJ1 0 10\n[END]\n")
    assert any(f.code == "E_PARSE_ERROR" and f.line_no == 1 for f in rep_mal.findings)

    # Empty `[]` header -> E_PARSE_ERROR
    rep_empty_hdr = check_text("[]\nJ1 0 10\n[END]\n")
    assert any(f.code == "E_PARSE_ERROR" and f.line_no == 1 for f in rep_empty_hdr.findings)

    # Pre-section non-comment garbage -> E_PARSE_ERROR
    rep_pre = check_text("garbage line before title\n" + build_minimal_inp())
    assert any(f.code == "E_PARSE_ERROR" and f.line_no == 1 for f in rep_pre.findings)

    # Binary NUL bytes -> E_BINARY_NUL_BYTE (never exit 0!)
    rep_bin = check_bytes(b"\x00\x01\x02\x03not an inp")
    assert rep_bin.has_failures("error")
    assert any(f.code == "E_BINARY_NUL_BYTE" and f.line_no == 1 for f in rep_bin.findings)

    # Empty or comment-only file -> E_NO_SECTIONS
    rep_empty = check_text("; just a comment\n")
    assert any(f.code == "E_NO_SECTIONS" for f in rep_empty.findings)
    assert rep_empty.has_failures("error")


def test_c2_epanet_limits_resets_exempt_on_unknown_section_after_title() -> None:
    raw = (
        "[TITLE]\n"
        + "T" * 200
        + "\n[UNKNOWN_SEC]\n"
        + "X" * 200
        + "\n[END]\n"
    ).encode("ascii")
    violations = engine_input_violations(raw)
    # Line 2 in [TITLE] is exempt; line 4 in [UNKNOWN_SEC] must NOT inherit exempt=True!
    assert any(v.rule == TOKEN_BYTES and v.line_no == 4 for v in violations)
    assert not any(v.line_no == 2 for v in violations)


# --- C3: cross-type duplicate node IDs and link IDs ---


def test_c3_cross_type_duplicate_nodes_and_links_rejected_while_node_vs_link_allowed() -> None:
    # Junction N1 + Reservoir N1 -> E_DUPLICATE_ID; Pipe L1 + Valve L1 -> E_DUPLICATE_ID
    inp_dup = build_minimal_inp(
        junctions=" N1\t10\t5\n J2\t10\t5",
        reservoirs=" R1\t100\n N1\t80",
        pipes=" L1\tR1\tN1\t100\t12\t100\t0\tOPEN",
        valves=" L1\tN1\tJ2\t12\tPRV\t30\t0",
        coordinates=" R1\t0\t0\n N1\t50\t0\n J2\t100\t0",
    )
    res = parse_inp(inp_dup)
    dup_issues = [i for i in res.issues if i.code == "E_DUPLICATE_ID"]
    assert len(dup_issues) == 2
    assert all(i.details.get("cross_type") is True for i in dup_issues)
    # node_ids and link_ids stay unique (no cross-type collision in canonical model).
    assert len(res.network.node_ids()) == len(set(res.network.node_ids()))
    assert len(res.network.link_ids()) == len(set(res.network.link_ids()))

    # Separate node vs link namespaces: Junction "1" + Pipe "1" is 100% valid EPANET!
    inp_ok = build_minimal_inp(
        junctions=" 1\t10\t5",
        reservoirs=" R1\t100",
        pipes=" 1\tR1\t1\t100\t12\t100\t0\tOPEN",
        coordinates=" R1\t0\t0\n 1\t50\t0",
    )
    rep_ok = check_text(inp_ok)
    assert not any(f.code == "E_DUPLICATE_ID" for f in rep_ok.findings)
    assert not rep_ok.has_failures("error")


# --- M5: EPANET Error 200/203/204/206 checks & E_UNKNOWN_PIPE_STATUS ---


def test_m5_pipe_status_tank_overflow_gpv_curve_demands_and_status_checks() -> None:
    inp = build_minimal_inp(
        junctions=" J1\t10\t5\n J2\t10\t5",
        tanks=" T1\t50\t5\t1\t10\t12\t0\t*\tTRUE",
        pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tBADSTAT\n P2\tJ1\tT1\t100\t12\t100\t0\tOPEN",
        valves=" V1\tJ1\tJ2\t12\tGPV\tNO_GPV_CURVE\t0",
        extra_sections=(
            "[DEMANDS]\n J_MISSING\t5\n\n"
            "[STATUS]\n P_MISSING\tCLOSED\n P1\tGARBAGE\n P2\tCV"
        ),
        coordinates=" R1\t0\t0\n J1\t50\t0\n J2\t100\t0\n T1\t150\t0",
    )
    rep = check_text(inp)
    by_code = {f.code: f for f in rep.findings}

    assert "E_UNKNOWN_PIPE_STATUS" in by_code
    assert by_code["E_UNKNOWN_PIPE_STATUS"].severity == "error"
    assert "E_PARSE_ERROR" in by_code  # invalid tank overflow flag 'TRUE'
    assert "E_CURVE_MISSING" in by_code  # GPV missing headloss curve
    assert by_code["E_CURVE_MISSING"].element_id == "V1"
    assert "E_DEMAND_NODE_MISSING" in by_code
    assert by_code["E_DEMAND_NODE_MISSING"].section == "DEMANDS"
    assert by_code["E_DEMAND_NODE_MISSING"].line_no is not None
    assert "E_STATUS_LINK_MISSING" in by_code
    assert by_code["E_STATUS_LINK_MISSING"].section == "STATUS"
    assert by_code["E_STATUS_LINK_MISSING"].line_no is not None

    bad_status_findings = [f for f in rep.findings if f.code == "E_STATUS_VALUE_INVALID"]
    assert len(bad_status_findings) == 2  # GARBAGE and CV
    assert all(f.section == "STATUS" and f.line_no is not None for f in bad_status_findings)


def test_m5_status_range_and_numeric_settings_are_valid() -> None:
    inp = build_minimal_inp(
        junctions=" J1\t10\t5\n J2\t10\t5",
        pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tOPEN\n P2\tJ1\tJ2\t100\t12\t100\t0\tOPEN",
        extra_sections="[STATUS]\n P1\tP9\tCLOSED\n P2\t1.5",
        coordinates=" R1\t0\t0\n J1\t50\t0\n J2\t100\t0",
    )
    rep = check_text(inp)
    assert not any(
        f.code in ("E_STATUS_LINK_MISSING", "E_STATUS_VALUE_INVALID") for f in rep.findings
    )


# --- M6: compat.py precision (RULE DISABLED, Emitter Back 0.5, quoted bypass, expanded comma) ---


def test_m6_compat_false_positive_guards_and_quoted_bypass_prevention() -> None:
    # RULE DISABLED (rule name) and Emitter Back 0.5 (2.2 emitter exponent) must NOT false-positive!
    inp_ok_22 = build_minimal_inp(
        extra_options=" Emitter Back 0.5",
        extra_sections=(
            "[RULES]\n"
            " RULE DISABLED\n"
            " IF SYSTEM CLOCKTIME >= 1 AM\n"
            " THEN PIPE P1 STATUS IS CLOSED"
        ),
    )
    rep_ok = check_text(inp_ok_22, target="2.2")
    assert not any(f.code == "E_COMPAT_23_FEATURE" for f in rep_ok.findings), rep_ok.findings

    # Quoted tokens `"PCV"`, `"DISABLED"`, `"1,5"` must NOT bypass compat checks!
    inp_quoted = build_minimal_inp(
        valves=' V1\tR1\tJ1\t12\t"PCV"\t50\t0',
        extra_sections='[CONTROLS]\n LINK P1 CLOSED AT TIME 1 "DISABLED"',
    )
    rep_q = check_text(inp_quoted, target="2.2")
    feats = {f.details.get("feature") for f in rep_q.findings if f.code == "E_COMPAT_23_FEATURE"}
    assert "pcv_valve" in feats
    assert "disabled_control" in feats

    # Invalid BACKFLOW ALLOWED value under target 2.3 must error!
    inp_bad_bf = build_minimal_inp(extra_options=" Backflow Allowed MAYBE")
    rep_bf = check_text(inp_bad_bf, target="2.3")
    assert any(f.code == "E_PARSE_ERROR" and f.section == "OPTIONS" for f in rep_bf.findings)


def test_m6_expanded_comma_decimal_coverage_in_target_23() -> None:
    inp = build_minimal_inp(
        units="LPS",
        extra_options=" Unbalanced Continue 1,5",
        extra_sections=(
            "[LEAKAGE]\n P1\t,5\t1,2\n\n"
            "[QUALITY]\n J1\t0,5\n\n"
            "[SOURCES]\n R1\tCONCEN\t1,5\n\n"
            "[REACTIONS]\n GLOBAL BULK\t-0,5\n\n"
            "[ENERGY]\n GLOBAL PRICE\t0,15\n\n"
            "[STATUS]\n P1\t1,5\n\n"
            "[DEMANDS]\n J1\t\"1,5\""
        ),
    )
    rep = check_text(inp, target="2.3")
    comma_sections = {
        f.section for f in rep.findings if f.code == "E_COMPAT_23_COMMA_DECIMAL"
    }
    assert {"OPTIONS", "LEAKAGE", "QUALITY", "SOURCES", "REACTIONS", "ENERGY", "STATUS", "DEMANDS"} <= comma_sections


# --- M7: error shadowing, deduplication, exact line numbers, BOM handling ---


def test_m7_pressure_dedup_no_shadowing_multi_row_id_dedup_and_bom() -> None:
    # Pressure M must emit E_PRESSURE_OPTION_INVALID ONCE, not also E_PARSE_ERROR!
    rep_pm = check_text(build_minimal_inp(extra_options=" Pressure M"))
    assert sum(1 for f in rep_pm.findings if f.code == "E_PRESSURE_OPTION_INVALID") == 1
    assert not any(f.code == "E_PARSE_ERROR" for f in rep_pm.findings)

    # Multi-row pattern with 35-byte ID must emit ONE E_ID_TOO_LONG, not 4!
    pat35 = "P" * 35
    inp_pat = build_minimal_inp(
        extra_sections=f"[PATTERNS]\n {pat35}\t1.0\n {pat35}\t1.1\n {pat35}\t1.2\n {pat35}\t1.3"
    )
    rep_pat = check_text(inp_pat)
    id_errs = [f for f in rep_pat.findings if f.code == "E_ID_TOO_LONG"]
    assert len(id_errs) == 1

    # BOM in check_text emits W_UTF8_BOM; mid-file \ufeff is NOT stripped!
    rep_bom = check_text("\ufeff" + build_minimal_inp(units="LPS"))
    assert any(f.code == "W_UTF8_BOM" and f.line_no == 1 for f in rep_bom.findings)

    # Exact line numbers for [DEMANDS] missing pattern & [COORDINATES] duplicate coordinates!
    inp_loc = (
        "[TITLE]\n"
        "Loc\n"
        "[JUNCTIONS]\n"
        "J1 10 0\n"
        "J2 10 0\n"
        "[RESERVOIRS]\n"
        "R1 50\n"
        "[PIPES]\n"
        "P1 R1 J1 100 150 110 0 OPEN\n"
        "P2 J1 J2 100 150 110 0 OPEN\n"
        "[DEMANDS]\n"
        "J1 5 MISSING_PAT\n"
        "MULTIPLY 1.5\n"
        "[OPTIONS]\n"
        "Units LPS\n"
        "[COORDINATES]\n"
        "R1 0 0\n"
        "J1 10 0\n"
        "J2 10 0\n"
        "[END]\n"
    )
    rep_loc = check_text(inp_loc)
    pat_f = next(f for f in rep_loc.findings if f.code == "E_PATTERN_MISSING")
    assert pat_f.line_no == 12
    assert pat_f.section == "DEMANDS"

    mult_f = next(f for f in rep_loc.findings if f.code == "W_DEMANDS_MULTIPLY_KEYWORD")
    assert mult_f.line_no == 13
    assert mult_f.section == "DEMANDS"

    dup_xy = next(f for f in rep_loc.findings if f.code == "W_DUPLICATE_COORDINATES")
    assert dup_xy.line_no == 19
    assert dup_xy.section == "COORDINATES"


# --- m1 & m2: writer._num safety & UndecodableInputError public API ---


def test_m1_and_m2_writer_num_and_undecodable_input_error() -> None:
    assert _num(1.0) == "1"
    assert _num(1.5) == "1.5"
    assert _num(1e20) == repr(1e20)
    assert _num(float("inf")) == "inf"

    with pytest.raises(UndecodableInputError):
        check_bytes(b"\x81\x8d\x8f")
