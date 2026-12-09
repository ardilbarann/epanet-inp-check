"""Live EPANET 2.2.0 differential tests verifying checker claims against libepanet2.

Requires the optional ``[engine]`` extra (``wntr``). Every test runs inside an
isolated temporary directory and invokes EPANET 2.2.0 directly via ``ctypes``.
"""

from __future__ import annotations

import ctypes
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

wntr = pytest.importorskip("wntr")
wntr_toolkit = pytest.importorskip("wntr.epanet.toolkit")

from epanet_inp_check import (  # noqa: E402
    FlowUnits,
    check_bytes,
    check_file,
    check_text,
    parse_inp,
)
from epanet_inp_check.epanet_tokens import TOKEN_REGISTRY  # noqa: E402
from epanet_inp_check.units import PressureOption, engine_pressure_unit  # noqa: E402
from tests.conftest import build_minimal_inp  # noqa: E402

pytestmark = pytest.mark.engine

_EN_LIB = wntr_toolkit.ENepanet(version=2.2).ENlib


def _run_epanet_22(raw_bytes: bytes, *, solve: bool = False) -> dict[str, Any]:
    """Open (and optionally solve) ``raw_bytes`` with the real EPANET 2.2.0 C library."""
    ph = ctypes.c_void_p()
    _EN_LIB.EN_createproject(ctypes.byref(ph))
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            inp_path = os.path.join(tmpdir, "model.inp")
            rpt_path = os.path.join(tmpdir, "model.rpt")
            out_path = os.path.join(tmpdir, "model.out")
            with open(inp_path, "wb") as fh:
                fh.write(raw_bytes)
            rc = int(
                _EN_LIB.EN_open(
                    ph,
                    inp_path.encode("utf-8"),
                    rpt_path.encode("utf-8"),
                    out_path.encode("utf-8"),
                )
            )
            result: dict[str, Any] = {"rc": rc}
            if rc == 0:
                fu = ctypes.c_int()
                _EN_LIB.EN_getflowunits(ph, ctypes.byref(fu))
                result["flow_units_code"] = fu.value
                result["flow_units"] = FlowUnits.from_epanet_code(fu.value).value

                opts: dict[int, float] = {}
                for opt_code in range(15):
                    val = ctypes.c_double()
                    if _EN_LIB.EN_getoption(ph, opt_code, ctypes.byref(val)) == 0:
                        opts[opt_code] = val.value
                result["options"] = opts

                times: dict[int, int] = {}
                for t_code in range(8):
                    t_val = ctypes.c_long()
                    if _EN_LIB.EN_gettimeparam(ph, t_code, ctypes.byref(t_val)) == 0:
                        times[t_code] = t_val.value
                result["times"] = times

                dm = ctypes.c_int()
                pmin = ctypes.c_double()
                preq = ctypes.c_double()
                pexp = ctypes.c_double()
                _EN_LIB.EN_getdemandmodel(
                    ph,
                    ctypes.byref(dm),
                    ctypes.byref(pmin),
                    ctypes.byref(preq),
                    ctypes.byref(pexp),
                )
                result["demand_model"] = (dm.value, pmin.value, preq.value, pexp.value)

                if solve:
                    src = int(_EN_LIB.EN_solveH(ph))
                    result["solve_rc"] = src
                    p = ctypes.c_double()
                    dem = ctypes.c_double()
                    _EN_LIB.EN_getnodevalue(ph, 1, 11, ctypes.byref(p))  # EN_PRESSURE
                    _EN_LIB.EN_getnodevalue(ph, 1, 9, ctypes.byref(dem))  # EN_DEMAND
                    result["node1_pressure"] = p.value
                    result["node1_demand"] = dem.value
            _EN_LIB.EN_close(ph)
            return result
    finally:
        _EN_LIB.EN_deleteproject(ph)


def test_engine_version_is_epanet_220() -> None:
    ver = ctypes.c_int()
    _EN_LIB.EN_getversion(ctypes.byref(ver))
    assert ver.value == 20200


@pytest.mark.parametrize(
    ("unit_token", "expected_rc", "expected_units"),
    [
        ("SI", 0, "LPS"),
        ("SIX", 0, "LPS"),
        ("LPS", 0, "LPS"),
        ("LPSX", 0, "LPS"),
        ("S", 200, None),
        ("GPM", 0, "GPM"),
    ],
)
def test_units_si_and_prefix_match_real_engine(
    unit_token: str, expected_rc: int, expected_units: str | None
) -> None:
    inp = build_minimal_inp(units=unit_token)
    eng = _run_epanet_22(inp.encode("ascii"))
    assert eng["rc"] == expected_rc

    rep = check_text(inp)
    if expected_rc == 0:
        assert eng["flow_units"] == expected_units
        assert rep.flow_units == expected_units
        if unit_token.startswith("SI"):
            assert any(f.code == "W_UNITS_SI_ALIAS" for f in rep.findings)
    else:
        assert rep.flow_units is None
        assert rep.has_failures("error")


@pytest.mark.parametrize(
    ("raw_opt", "expected_rc", "expected_units", "expect_discrepancy"),
    [
        (b"Units\rLPS", 0, "LPS", True),
        (b"Units\r LPS", 0, "LPS", True),
        (b"Units\r\nLPS", 0, "GPM", False),
        (b"; comment\rUnits LPS", 0, "GPM", True),
        (b"Units\x0bLPS", 0, "GPM", True),
        (b"Units\x0cLPS", 0, "GPM", True),
        (b"; comment\x0bUnits LPS", 0, "GPM", True),
    ],
)
def test_line_break_discrepancy_matches_real_engine(
    raw_opt: bytes,
    expected_rc: int,
    expected_units: str,
    expect_discrepancy: bool,
) -> None:
    base = build_minimal_inp(units="GPM").encode("ascii")
    raw = base.replace(b" Units\tGPM", raw_opt)

    eng = _run_epanet_22(raw)
    assert eng["rc"] == expected_rc
    assert eng["flow_units"] == expected_units

    rep = check_bytes(raw)
    has_warn = any(f.code == "W_LINE_BREAK_DISCREPANCY" for f in rep.findings)
    assert has_warn is expect_discrepancy
    assert parse_inp(raw.decode("utf-8")).network.options.flow_units.value == expected_units


@pytest.mark.parametrize("section", ["COORDINATES", "VERTICES"])
def test_quoted_section_header_shifts_engine_section_and_is_flagged(section: str) -> None:
    if section == "COORDINATES":
        inp = build_minimal_inp(
            units="GPM",
            coordinates=' J1\t0\t0\n R1\t10\t0\n "[OPTIONS]"\n Units LPS',
        )
    else:
        inp = build_minimal_inp(units="GPM").replace(
            "[END]",
            '[VERTICES]\n P1\t5\t0\n "[OPTIONS]"\n Units LPS\n[END]',
        )
    eng = _run_epanet_22(inp.encode("ascii"))
    assert eng["rc"] == 0
    assert eng["flow_units"] == "LPS"

    rep = check_text(inp)
    q = [f for f in rep.findings if f.code == "E_QUOTED_SECTION_HEADER"]
    assert len(q) == 1
    assert q[0].line_no is not None


@pytest.mark.parametrize(
    ("two_token_line", "three_token_line"),
    [
        ("Demand 1.51", "Demand Multiplier 1.51"),
        ("DEMANDS 1.51", "Demand Multiplier 1.51"),
        ("Demand Multiplier", "Demand Multiplier 1.51"),
        ("Specific 0.8", "Specific Gravity 0.8"),
        ("Spec 0.8", "Specific Gravity 0.8"),
        ("Emitter 0.7", "Emitter Exponent 0.7"),
        ("Emit 0.7", "Emitter Exponent 0.7"),
        ("Minimum 5", "Minimum Pressure 5"),
        ("Mini 5", "Minimum Pressure 5"),
        ("Required 20", "Required Pressure 20"),
        ("Req 20", "Required Pressure 20"),
        ("Pressure Exponent", "Pressure Exponent 0.6"),
        ("Hydraulics Save", "Hydraulics Save {tmpdir}/out.hyd"),
    ],
)
def test_plain_22_two_token_options_are_silent_noops_in_real_engine(
    two_token_line: str, three_token_line: str, tmp_path: os.PathLike[str]
) -> None:
    pda_prefix = " Demand Model PDA\n Minimum Pressure 0\n Required Pressure 10"
    resolved_three = three_token_line.format(tmpdir=os.fspath(tmp_path))
    base_inp = build_minimal_inp(
        units="GPM",
        extra_options=pda_prefix,
        extra_sections="[EMITTERS]\n J1\t1.0",
    )
    two_inp = build_minimal_inp(
        units="GPM",
        extra_options=f"{pda_prefix}\n {two_token_line}",
        extra_sections="[EMITTERS]\n J1\t1.0",
    )
    three_inp = build_minimal_inp(
        units="GPM",
        extra_options=f"{pda_prefix}\n {resolved_three}",
        extra_sections="[EMITTERS]\n J1\t1.0",
    )

    eng_base = _run_epanet_22(base_inp.encode("ascii"))
    eng_two = _run_epanet_22(two_inp.encode("ascii"))
    eng_three = _run_epanet_22(three_inp.encode("ascii"))

    assert eng_two["rc"] == 0
    assert eng_two["options"] == eng_base["options"]
    assert eng_two["demand_model"] == eng_base["demand_model"]

    assert eng_three["rc"] == 0
    if not three_token_line.startswith("Hydraulics"):
        assert (
            eng_three["options"] != eng_base["options"]
            or eng_three["demand_model"] != eng_base["demand_model"]
        )

    rep_two = check_text(two_inp)
    assert any(f.code == "W_INP_LINE_NOT_APPLIED" for f in rep_two.findings)
    rep_three = check_text(three_inp)
    assert not any(f.code == "W_INP_LINE_NOT_APPLIED" for f in rep_three.findings)


@pytest.mark.parametrize(
    ("line", "expected_rc"),
    [
        ("Unbalanced 10", 200),
        ("Unbalanced Stop", 0),
        ("Unbalanced Continue", 0),
        ("Unbalanced Continue 10", 0),
        ("Quality Trace", 200),
        ("Quality Trace J1", 0),
    ],
)
def test_unbalanced_and_quality_trace_match_real_engine(line: str, expected_rc: int) -> None:
    inp = build_minimal_inp(extra_options=f" {line}")
    eng = _run_epanet_22(inp.encode("ascii"))
    assert eng["rc"] == expected_rc

    rep = check_text(inp)
    if expected_rc == 200:
        assert any(f.code == "E_INP_LINE_REFUSED" for f in rep.findings)
    else:
        assert not any(f.code == "E_INP_LINE_REFUSED" for f in rep.findings)


def test_pressure_option_semantics_matches_engine() -> None:
    inp_m = build_minimal_inp(units="LPS", extra_options=" Pressure METERS")
    inp_psi = build_minimal_inp(units="LPS", extra_options=" Pressure PSI")
    inp_kpa = build_minimal_inp(units="LPS", extra_options=" Pressure KPA")

    r_m = _run_epanet_22(inp_m.encode("ascii"), solve=True)
    r_psi = _run_epanet_22(inp_psi.encode("ascii"), solve=True)
    r_kpa = _run_epanet_22(inp_kpa.encode("ascii"), solve=True)

    assert r_psi["node1_pressure"] == pytest.approx(r_m["node1_pressure"], rel=1e-6)
    assert r_kpa["node1_pressure"] / r_m["node1_pressure"] == pytest.approx(9.801847, rel=1e-4)
    assert engine_pressure_unit(FlowUnits.LPS, PressureOption.PSI) == "m"
    assert engine_pressure_unit(FlowUnits.LPS, PressureOption.KPA) == "kPa"
    assert engine_pressure_unit(FlowUnits.GPM, PressureOption.KPA) == "psi"


@pytest.mark.parametrize(
    ("label", "inp"),
    [
        ("[LEAKAGE]", build_minimal_inp(extra_sections="[LEAKAGE]\n P1\t0.1\t1.0")),
        ("PCV", build_minimal_inp(valves=" V1\tR1\tJ1\t12\tPCV\t50\t0")),
        (
            "DISABLED",
            build_minimal_inp(extra_sections="[CONTROLS]\n LINK P1 CLOSED AT TIME 1 DISABLED"),
        ),
        ("EMITTER BACKFLOW YES", build_minimal_inp(extra_options=" Emitter Backflow YES")),
        ("PRESSURE BAR", build_minimal_inp(extra_options=" Pressure BAR")),
        ("PRESSURE FEET", build_minimal_inp(extra_options=" Pressure FEET")),
    ],
)
def test_epanet_23_features_rejected_by_real_22_engine(label: str, inp: str) -> None:
    eng = _run_epanet_22(inp.encode("ascii"))
    assert eng["rc"] == 200, f"expected EPANET 2.2 to reject {label}"

    rep = check_text(inp, target="2.2")
    assert any(f.code == "E_COMPAT_23_FEATURE" for f in rep.findings)


def test_section_header_spelling_matches_engine() -> None:
    for bad in ("OPTION", "OPTIONSX", "FOOBAR", "JUNCTION"):
        inp = build_minimal_inp(extra_sections=f"[{bad}]\n")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200
        assert any(f.code == "E_UNKNOWN_SECTION" for f in check_text(inp).findings)

    # Trailing text after `]` is accepted by EPANET 2.2
    inp_trailing = build_minimal_inp(units="LPS").replace("[OPTIONS]", "[OPTIONS] trailing")
    eng = _run_epanet_22(inp_trailing.encode("ascii"))
    assert eng["rc"] == 0 and eng["flow_units"] == "LPS"
    assert check_text(inp_trailing).flow_units == "LPS"


def test_report_keyword_matches_engine() -> None:
    for ok in ("Pagesize 0", "Summ NO", "Status FULL"):
        inp = build_minimal_inp(extra_sections=f"[REPORT]\n {ok}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0
        assert not any(f.code == "E_INP_LINE_REFUSED" for f in check_text(inp).findings)
    for bad in ("Trials YES", "Wibble NO", "Status"):
        inp = build_minimal_inp(extra_sections=f"[REPORT]\n {bad}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200
        assert any(f.code == "E_INP_LINE_REFUSED" for f in check_text(inp).findings)


def test_option_keyword_shortest_accepted_prefix() -> None:
    for ok in ("Unit LPS", "Headl D-W", "Trial 40", "Accu 0.001"):
        inp = build_minimal_inp(extra_options=f" {ok}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0
    for bad in ("Uni LPS", "Head D-W", "Tria 40", "Acc 0.001", "Flow_Units LPS"):
        inp = build_minimal_inp(extra_options=f" {bad}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200
        assert any(f.code == "E_INP_LINE_REFUSED" for f in check_text(inp).findings)


def test_pump_keyword_selects_engine_property() -> None:
    for ok in ("POWER 10", "POWERX 10", "SPEED 1.2 POWER 10"):
        inp = build_minimal_inp(pumps=f" PU1\tR1\tJ1\t{ok}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0
    for bad in ("POW 10", "XYZ 10"):
        inp = build_minimal_inp(pumps=f" PU1\tR1\tJ1\t{bad}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200
        assert check_text(inp).has_failures("error")


def test_demands_multiply_keyword_matches_engine() -> None:
    base = build_minimal_inp(units="GPM", junctions=" J1\t0\t100")
    mult = build_minimal_inp(
        units="GPM", junctions=" J1\t0\t100", extra_sections="[DEMANDS]\n MULTIPLY\t2.5"
    )
    r_base = _run_epanet_22(base.encode("ascii"), solve=True)
    r_mult = _run_epanet_22(mult.encode("ascii"), solve=True)
    assert r_mult["node1_demand"] == pytest.approx(r_base["node1_demand"] * 2.5, rel=1e-5)
    assert any(f.code == "W_DEMANDS_MULTIPLY_KEYWORD" for f in check_text(mult).findings)


def test_demand_model_and_multiplier_match_engine() -> None:
    pda = build_minimal_inp(extra_options=" Demand Model PDA\n Demand Multiplier 1.5")
    eng = _run_epanet_22(pda.encode("ascii"))
    assert eng["rc"] == 0
    assert eng["demand_model"][0] == 1  # EN_PDA
    assert eng["options"][4] == pytest.approx(1.5)  # EN_DEMANDMULT

    # EPANET 3 DEMAND_MULTIPLIER 1.51 is accepted silently without changing demand mult!
    e3 = build_minimal_inp(extra_options=" DEMAND_MULTIPLIER 1.51")
    eng_e3 = _run_epanet_22(e3.encode("ascii"))
    assert eng_e3["rc"] == 0
    assert eng_e3["options"][4] == pytest.approx(1.0)
    assert any(f.code == "W_INP_LINE_NOT_APPLIED" for f in check_text(e3).findings)


def test_time_setting_and_units_match_engine() -> None:
    inp = build_minimal_inp(times=" Dura 6 Hou\n Pattern Time 2:00\n Report Star 1:00")
    eng = _run_epanet_22(inp.encode("ascii"))
    assert eng["rc"] == 0
    assert eng["times"][0] == 21600  # EN_DURATION = 6 hours

    for bad in ("Duration 6 HR", "Pattern 2:00", "Total_Duration 6:00"):
        inp_bad = build_minimal_inp(times=f" {bad}")
        assert _run_epanet_22(inp_bad.encode("ascii"))["rc"] == 200


def test_tank_overflow_token_matches_engine() -> None:
    for ok in ("YES", "YESX", "NO", "NOX"):
        inp = build_minimal_inp(
            tanks=f" T1\t50\t5\t1\t10\t12\t0\t*\t{ok}",
            pipes=" P1\tR1\tJ1\t1000\t12\t100\t0\tOPEN\n P2\tJ1\tT1\t1000\t12\t100\t0\tOPEN",
        )
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0
        assert not check_text(inp).has_failures("error")
    for bad in ("TRUE", "Y", "N"):
        inp = build_minimal_inp(
            tanks=f" T1\t50\t5\t1\t10\t12\t0\t*\t{bad}",
            pipes=" P1\tR1\tJ1\t1000\t12\t100\t0\tOPEN\n P2\tJ1\tT1\t1000\t12\t100\t0\tOPEN",
        )
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200
        assert check_text(inp).has_failures("error")


def test_clock_meridiem_token_matches_engine() -> None:
    for ok in ("6 AM", "6 PM", "6 AMX"):
        inp = build_minimal_inp(times=f" Start Clocktime {ok}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0
    for bad in ("6 A", "6 P"):
        inp = build_minimal_inp(times=f" Start Clocktime {bad}")
        assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200


def test_nonpositive_roughness_and_audit_edge_cases_match_engine() -> None:
    # EPANET 2.2 accepts non-positive roughness at EN_open (rc=0)
    inp_zero_r = build_minimal_inp(pipes=" P1\tR1\tJ1\t1000\t12\t0\t0\tOPEN")
    assert _run_epanet_22(inp_zero_r.encode("ascii"))["rc"] == 0
    assert any(f.code == "W_ROUGHNESS_RANGE" for f in check_text(inp_zero_r, target="2.2").findings)
    assert any(
        f.code == "E_COMPAT_23_NONPOSITIVE_ROUGHNESS"
        for f in check_text(inp_zero_r, target="2.3").findings
    )

    # RULE DISABLED and Emitter Back 0.5 load with rc=0 in EPANET 2.2
    inp_ok = build_minimal_inp(
        extra_options=" Emitter Back 0.5",
        extra_sections="[RULES]\n RULE DISABLED\n IF SYSTEM CLOCKTIME >= 1 AM\n THEN PIPE P1 STATUS IS CLOSED",
    )
    assert _run_epanet_22(inp_ok.encode("ascii"))["rc"] == 0
    assert not check_text(inp_ok, target="2.2").has_failures("error")

    # Cross-type duplicate node ID rejected by EPANET 2.2 (rc=200)
    inp_dup = build_minimal_inp(reservoirs=" R1\t100\n J1\t80")
    assert _run_epanet_22(inp_dup.encode("ascii"))["rc"] == 200
    assert any(f.code == "E_DUPLICATE_ID" for f in check_text(inp_dup).findings)


def test_registry_headloss_and_valve_and_status_tokens_match_engine() -> None:
    for tok in TOKEN_REGISTRY["headloss_formula"].tokens:
        for spelling in tok.accepted:
            eng = _run_epanet_22(build_minimal_inp(headloss=spelling).encode("ascii"))
            assert eng["rc"] == 0, f"expected {spelling} accepted"
        for spelling in tok.rejected:
            eng = _run_epanet_22(build_minimal_inp(headloss=spelling).encode("ascii"))
            assert eng["rc"] == 200, f"expected {spelling} rejected"

    for tok in TOKEN_REGISTRY["link_status"].tokens:
        for spelling in tok.accepted:
            inp = build_minimal_inp(pipes=f" P1\tR1\tJ1\t1000\t12\t100\t0\t{spelling}")
            assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0
        for spelling in tok.rejected:
            inp = build_minimal_inp(pipes=f" P1\tR1\tJ1\t1000\t12\t100\t0\t{spelling}")
            assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200

    for tok in TOKEN_REGISTRY["valve_type"].tokens:
        setting = "C1" if tok.keyword == "GPV" else "20"
        extra = "[CURVES]\n C1\t0\t1\n C1\t100\t10" if tok.keyword == "GPV" else ""
        for spelling in tok.accepted:
            inp = build_minimal_inp(
                junctions=" J1\t10\t50\n J2\t10\t50",
                pipes=" P1\tR1\tJ1\t1000\t12\t100\t0\tOPEN",
                valves=f" V1\tJ1\tJ2\t12\t{spelling}\t{setting}\t0",
                extra_sections=extra,
                coordinates=" R1\t0\t0\n J1\t50\t0\n J2\t100\t0",
            )
            assert _run_epanet_22(inp.encode("ascii"))["rc"] == 0, f"expected {spelling} accepted"
        for spelling in tok.rejected:
            inp = build_minimal_inp(
                junctions=" J1\t10\t50\n J2\t10\t50",
                pipes=" P1\tR1\tJ1\t1000\t12\t100\t0\tOPEN",
                valves=f" V1\tJ1\tJ2\t12\t{spelling}\t{setting}\t0",
                extra_sections=extra,
                coordinates=" R1\t0\t0\n J1\t50\t0\n J2\t100\t0",
            )
            assert _run_epanet_22(inp.encode("ascii"))["rc"] == 200, f"expected {spelling} rejected"


def test_stress_sweep_over_all_wntr_bundled_inp_files() -> None:
    wntr_root = Path(wntr.__file__).resolve().parent
    inp_files = sorted(wntr_root.rglob("*.inp"))
    assert len(inp_files) >= 1, "expected bundled WNTR test .inp files"
    for path in inp_files:
        rep_22 = check_file(path, target="2.2")
        rep_23 = check_file(path, target="2.3")
        assert rep_22.filename == str(path)
        assert rep_23.filename == str(path)
        for f in (*rep_22.findings, *rep_23.findings):
            assert f.message_en.strip()
            assert f.message_tr.strip()
