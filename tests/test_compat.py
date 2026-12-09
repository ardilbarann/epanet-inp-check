"""Tests for the EPANET 2.2 <-> 2.3 compatibility engine."""

from __future__ import annotations

from epanet_inp_check import check_text
from tests.conftest import build_minimal_inp


def test_target_22_flags_epanet_23_features() -> None:
    inp = build_minimal_inp(
        units="GPM",
        extra_options=" Emitter Backflow NO\n Pressure BAR",
        valves=" V1\tR1\tJ1\t12\tPCV\t50\t0\tC1",
        extra_sections=(
            "[CURVES]\n C1\t0\t1\n\n"
            "[LEAKAGE]\n P1\t0.1\t1.0\n\n"
            "[CONTROLS]\n LINK P1 CLOSED AT TIME 2 DISABLED\n\n"
            "[RULES]\n RULE R1\n IF SYSTEM CLOCKTIME >= 2 AM\n THEN PIPE P1 STATUS IS CLOSED\n DISABLED\n\n"
            "[TAGS]\n NODE J1 ZoneA"
        ),
    )
    rep = check_text(inp, target="2.2")
    compat_errors = [f for f in rep.findings if f.code == "E_COMPAT_23_FEATURE"]
    features = {f.details.get("feature") for f in compat_errors}
    assert "leakage_section" in features
    assert "pcv_valve" in features
    assert "disabled_control" in features
    assert "emitter_backflow" in features
    assert "pressure_unit_23" in features
    for f in compat_errors:
        assert f.line_no is not None

    compat_warnings = [f for f in rep.findings if f.code == "W_COMPAT_23_FEATURE"]
    assert any(f.details.get("feature") == "tags_persistence" for f in compat_warnings)


def test_target_22_flags_8th_column_valve_curve_and_independent_pressure() -> None:
    inp = build_minimal_inp(
        units="GPM",
        extra_options=" Pressure\tKPA",
        valves=" V1\tR1\tJ1\t12\tTCV\t10\t0\tC1",
        extra_sections="[CURVES]\n C1\t0\t1",
    )
    rep = check_text(inp, target="2.2")
    assert any(
        f.code == "E_COMPAT_23_FEATURE" and f.details.get("feature") == "valve_curve_column"
        for f in rep.findings
    )
    assert any(
        f.code == "W_COMPAT_23_FEATURE"
        and f.details.get("feature") == "independent_pressure_unit"
        for f in rep.findings
    )


def test_target_23_accepts_valid_23_features_cleanly() -> None:
    inp = build_minimal_inp(
        units="LPS",
        extra_options=" Emitter Backflow NO\n Pressure BAR",
        valves=" V1\tR1\tJ1\t150\tPCV\t50\t0\tC1",
        extra_sections=(
            "[CURVES]\n C1\t0\t1\n\n"
            "[LEAKAGE]\n P1\t0.1\t1.0\n\n"
            "[CONTROLS]\n LINK P1 CLOSED AT TIME 2 DISABLED\n\n"
            "[TAGS]\n NODE J1 ZoneA"
        ),
    )
    rep = check_text(inp, target="2.3")
    assert not rep.has_failures("error"), [f.model_dump() for f in rep.findings]


def test_target_23_flags_migration_issues() -> None:
    inp = build_minimal_inp(
        units="LPS",
        junctions=" J1\t10\t5\n J2\t10\t1,5",
        pipes=(
            " P1\tR1\tJ1\t100\t150\t0\t0\tOPEN\n"
            " P_LOOP\tJ1\tJ1\t100\t150\t100\t0\tOPEN"
        ),
        extra_sections="[DEMANDS]\n MULTIPLY\t1.2",
        coordinates=" J1\t0\t0\n J2\t5\t0\n R1\t10\t0",
    )
    rep = check_text(inp, target="2.3")
    codes = {f.code for f in rep.findings}
    assert "W_COMPAT_23_DEPRECATED" in codes
    assert "E_COMPAT_23_NONPOSITIVE_ROUGHNESS" in codes
    assert "E_COMPAT_23_COMMA_DECIMAL" in codes
    assert "E_SELF_LOOP" in codes

    # Comma decimal finding must carry exact line number and not be shadowed by generic parse error.
    comma = next(f for f in rep.findings if f.code == "E_COMPAT_23_COMMA_DECIMAL")
    assert comma.line_no is not None
    assert not any(
        f.code == "E_PARSE_ERROR" and f.line_no == comma.line_no for f in rep.findings
    )
