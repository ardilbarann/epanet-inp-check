"""Tests for core topology, hydraulic, unit, dialect, and input-limit validation rules."""

from __future__ import annotations

import pytest

from epanet_inp_check import check_bytes, check_text
from epanet_inp_check.inp.parser import parse_inp
from epanet_inp_check.model.network import CoordinateSystem
from epanet_inp_check.validation.engine import validate_network
from tests.conftest import build_minimal_inp


def test_clean_model_has_no_findings(clean_lps_inp: str) -> None:
    report = check_text(clean_lps_inp)
    assert report.flow_units == "LPS"
    assert report.flow_units_source == "declared"
    assert report.findings == []
    assert report.summary() == {"errors": 0, "warnings": 0, "infos": 0}
    assert not report.has_failures("info")


def test_topology_and_reference_errors() -> None:
    inp = build_minimal_inp(
        junctions=" J1\t10\t5\tNO_PAT\n J2\t10\t5\n J3\t10\t5",
        pipes=(
            " P1\tR1\tJ1\t100\t12\t100\t0\tOPEN\n"
            " P_BAD\tJ1\tMISSING_N\t100\t12\t100\t0\tOPEN\n"
            " P_LOOP\tJ1\tJ1\t100\t12\t100\t0\tOPEN\n"
            " P_ISL\tJ2\tJ3\t100\t12\t100\t0\tOPEN"
        ),
        pumps=" PU1\tR1\tJ1\tHEAD\tNO_CURVE\n PU2\tR1\tJ1",
        coordinates=" J1\t0\t0\n R1\t10\t0\n J2\t20\t0\n J3\t20\t0",
    )
    report = check_text(inp)
    codes = {f.code for f in report.findings}
    assert "E_PATTERN_MISSING" in codes
    assert "E_LINK_NODE_MISSING" in codes
    assert "E_LINK_SELF_LOOP" in codes
    assert "E_NODE_UNREACHABLE" in codes
    assert "E_CURVE_MISSING" in codes
    assert "E_PUMP_NO_PROPERTIES" in codes
    assert "W_DUPLICATE_COORDINATES" in codes


def test_roughness_bands_across_all_three_headloss_formulas() -> None:
    # H-W outside 20..160
    rep_hw = check_text(build_minimal_inp(headloss="H-W", pipes=" P1\tR1\tJ1\t100\t12\t5\t0\tOPEN"))
    assert any(f.code == "W_ROUGHNESS_RANGE" for f in rep_hw.findings)

    # D-W with H-W C=100 (outside 0.0001..50)
    rep_dw_bad = check_text(
        build_minimal_inp(headloss="D-W", pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tOPEN")
    )
    assert any(f.code == "W_ROUGHNESS_RANGE" for f in rep_dw_bad.findings)

    # D-W within 0.0001..50 -> clean
    rep_dw_ok = check_text(
        build_minimal_inp(headloss="D-W", pipes=" P1\tR1\tJ1\t100\t12\t0.1\t0\tOPEN")
    )
    assert not any(f.code == "W_ROUGHNESS_RANGE" for f in rep_dw_ok.findings)

    # C-M with H-W C=100 (outside 0.005..0.1)
    rep_cm_bad = check_text(
        build_minimal_inp(headloss="C-M", pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tOPEN")
    )
    assert any(f.code == "W_ROUGHNESS_RANGE" for f in rep_cm_bad.findings)

    # C-M within 0.005..0.1 -> clean
    rep_cm_ok = check_text(
        build_minimal_inp(headloss="C-M", pipes=" P1\tR1\tJ1\t100\t12\t0.013\t0\tOPEN")
    )
    assert not any(f.code == "W_ROUGHNESS_RANGE" for f in rep_cm_ok.findings)


def test_pressure_option_semantics_findings() -> None:
    # US + PRESSURE KPA -> ignored and misleading (warning)
    rep = check_text(build_minimal_inp(units="GPM", extra_options=" Pressure\tKPA"))
    w = next(f for f in rep.findings if f.code == "W_PRESSURE_OPTION_IGNORED")
    assert w.line_no is not None
    assert w.details["engine_unit"] == "psi"

    # US + PRESSURE PSI -> ignored but agrees (info)
    rep_ok = check_text(build_minimal_inp(units="GPM", extra_options=" Pressure\tPSI"))
    assert any(f.code == "I_PRESSURE_OPTION_NOT_EFFECTIVE" for f in rep_ok.findings)

    # SI + PRESSURE KPA -> effective (no warning)
    rep_si = check_text(build_minimal_inp(units="LPS", extra_options=" Pressure\tKPA"))
    assert not any(
        f.code in ("W_PRESSURE_OPTION_IGNORED", "I_PRESSURE_OPTION_NOT_EFFECTIVE")
        for f in rep_si.findings
    )

    # SI + PRESSURE PSI -> coerced to metres (warning)
    rep_coerce = check_text(build_minimal_inp(units="LPS", extra_options=" Pressure\tPSI"))
    assert any(f.code == "W_PRESSURE_OPTION_IGNORED" for f in rep_coerce.findings)

    # Invalid pressure token M -> error
    rep_inv = check_text(build_minimal_inp(units="LPS", extra_options=" Pressure\tM"))
    assert any(f.code == "E_PRESSURE_OPTION_INVALID" for f in rep_inv.findings)


def test_id_byte_limits_and_line_limits() -> None:
    # 16 Turkish 'ş' chars = 32 bytes UTF-8 > 31 byte node limit.
    long_tr_id = "ş" * 16
    inp = build_minimal_inp(
        junctions=f" {long_tr_id}\t10\t5",
        pipes=f" P1\tR1\t{long_tr_id}\t100\t12\t100\t0\tOPEN",
        coordinates=f" {long_tr_id}\t0\t0\n R1\t10\t0",
    )
    rep = check_bytes(inp.encode("utf-8"))
    id_findings = [f for f in rep.findings if f.code == "E_ID_TOO_LONG"]
    assert len(id_findings) == 1
    assert id_findings[0].line_no is not None
    assert id_findings[0].details["bytes"] == 32

    # 31-byte pattern ID exceeds 30-byte portable pattern/curve limit.
    pat31 = "P" * 31
    inp_pat = build_minimal_inp(extra_sections=f"[PATTERNS]\n {pat31}\t1.0")
    rep_pat = check_text(inp_pat)
    assert any(
        f.code == "E_ID_TOO_LONG" and f.element_id == pat31 and f.details["limit"] == 30
        for f in rep_pat.findings
    )

    # Line exceeding 1023 bytes triggers E_LINE_TOO_LONG.
    long_comment = "; " + "x" * 1050
    inp_long = build_minimal_inp(extra_options=long_comment)
    rep_long = check_text(inp_long)
    assert any(f.code == "E_LINE_TOO_LONG" for f in rep_long.findings)


def test_epanet3_dialect_findings() -> None:
    inp = build_minimal_inp(
        extra_options=" FLOW_UNITS LPS\n DEMAND_MULTIPLIER 1.5\n HYDRAULIC_SOLVER GGA"
    )
    rep = check_text(inp)
    codes = {f.code for f in rep.findings}
    assert "E_INP_LINE_REFUSED" in codes
    assert "W_INP_LINE_NOT_APPLIED" in codes
    assert "E_INP_DIALECT" in codes
    assert rep.flow_units is None
    assert rep.flow_units_source == "unrecognised"


def test_demands_double_definition_negative_and_multiply() -> None:
    inp = build_minimal_inp(
        junctions=" J1\t10\t100\n J2\t10\t-5",
        pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tOPEN\n P2\tJ1\tJ2\t100\t12\t100\t0\tOPEN",
        extra_sections="[DEMANDS]\n J1\t50\n MULTIPLY\t1.5",
        coordinates=" J1\t0\t0\n J2\t5\t0\n R1\t10\t0",
    )
    rep = check_text(inp)
    codes = {f.code for f in rep.findings}
    assert "W_DEMAND_DOUBLE_DEFINITION" in codes
    assert "I_NEGATIVE_DEMAND" in codes
    assert "W_DEMANDS_MULTIPLY_KEYWORD" in codes


def test_dimensioned_pipe_length_geometry_and_elevation_outliers() -> None:
    junctions = "\n".join(
        [
            " J1\t100\t1",
            " J2\t101\t1",
            " J3\t102\t1",
            " J4\t99\t1",
            " J5\t1000\t1",  # outlier
        ]
    )
    pipes = "\n".join(
        [
            " P1\tR1\tJ1\t100\t150\t110\t0\tOPEN",
            " P2\tJ1\tJ2\t1000\t150\t110\t0\tOPEN",  # 10x straight-line distance
            " P3\tJ2\tJ3\t100\t150\t110\t0\tOPEN",
            " P4\tJ3\tJ4\t100\t150\t110\t0\tOPEN",
            " P5\tJ4\tJ5\t100\t150\t110\t0\tOPEN",
        ]
    )
    coords = "\n".join(
        [
            " R1\t0\t0",
            " J1\t100\t0",
            " J2\t200\t0",
            " J3\t300\t0",
            " J4\t400\t0",
            " J5\t500\t0",
        ]
    )
    net = parse_inp(
        build_minimal_inp(units="LPS", junctions=junctions, pipes=pipes, coordinates=coords)
    ).network
    net.crs = CoordinateSystem(
        epsg=32635,
        name="WGS 84 / UTM zone 35N",
        linear_unit="m",
        source_epsg=32635,
        source_name="WGS 84 / UTM zone 35N",
        transformed=False,
    )
    assert net.coordinates_are_dimensioned
    val = validate_network(net, geometry_is_dimensioned=True)
    codes = {f.code for f in val.findings}
    assert "W_ELEVATION_OUTLIER" in codes
    assert "W_PIPE_LENGTH_GEOMETRY_MISMATCH" in codes


@pytest.mark.parametrize(
    ("tank_row", "expected_code"),
    [
        (" T1\t50\t5\t10\t8\t12\t0", "E_TANK_LEVELS_INVERTED"),
        (" T1\t50\t12\t1\t10\t12\t0", "E_TANK_INIT_OUT_OF_RANGE"),
    ],
)
def test_tank_level_errors(tank_row: str, expected_code: str) -> None:
    inp = build_minimal_inp(
        tanks=tank_row,
        pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tOPEN\n P2\tJ1\tT1\t100\t12\t100\t0\tOPEN",
        coordinates=" J1\t0\t0\n R1\t10\t0\n T1\t20\t0",
    )
    rep = check_text(inp)
    assert any(f.code == expected_code and f.line_no is not None for f in rep.findings)
