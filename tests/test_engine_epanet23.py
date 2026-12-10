"""Live EPANET 2.3.x differential tests using ``owa-epanet`` (``epanet.toolkit``).

Cleanly skipped when ``owa-epanet`` is not installed (for example on platforms
without prebuilt ``owa-epanet`` wheels) and executed live in Ubuntu CI via the
``epanet-23-differential`` workflow job.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import pytest

tk = pytest.importorskip("epanet.toolkit")

from epanet_inp_check import FlowUnits, check_text  # noqa: E402
from tests.conftest import build_minimal_inp  # noqa: E402

pytestmark = pytest.mark.engine23


def _fn(name: str) -> Any:
    """Resolve an ``epanet.toolkit`` function with or without ``EN_`` prefix."""
    func = getattr(tk, name, None) or getattr(tk, f"EN_{name}", None)
    if func is None:
        raise AttributeError(f"epanet.toolkit exposes neither {name!r} nor {'EN_' + name!r}")
    return func


def _unwrap_value(res: Any) -> Any:
    """Unwrap SWIG return values whether bare or ``(err_code, value)`` tuples."""
    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], int):
        err, val = res
        if err != 0:
            raise RuntimeError(f"EPANET toolkit error {err}")
        return val
    return res


def _get_version() -> int:
    return int(_unwrap_value(_fn("getversion")()))


def _run_epanet_23(raw_bytes: bytes, tmp_path: Path, *, solve: bool = False) -> dict[str, Any]:
    """Open (and optionally solve) ``raw_bytes`` inside ``tmp_path`` using EPANET 2.3."""
    inp_path = tmp_path / "model.inp"
    rpt_path = tmp_path / "model.rpt"
    out_path = tmp_path / "model.out"
    inp_path.write_bytes(raw_bytes)

    ph = _unwrap_value(_fn("createproject")())
    result: dict[str, Any] = {"rc": 0}
    try:
        try:
            open_ret = _fn("open")(ph, str(inp_path), str(rpt_path), str(out_path))
            if isinstance(open_ret, int) and open_ret != 0:
                result["rc"] = open_ret
                return result
        except Exception as exc:
            err_code = getattr(exc, "code", None)
            result["rc"] = int(err_code) if isinstance(err_code, int) and err_code != 0 else -1
            result["error"] = str(exc)
            return result

        fu_code = int(_unwrap_value(_fn("getflowunits")(ph)))
        result["flow_units_code"] = fu_code
        result["flow_units"] = FlowUnits.from_epanet_code(fu_code).value

        opts: dict[str, float] = {}
        for name, fallback_code in (
            ("EMITEXPON", 3),
            ("DEMANDMULT", 4),
            ("SP_GRAVITY", 12),
        ):
            opt_code = int(getattr(tk, name, fallback_code))
            try:
                opts[name] = float(_unwrap_value(_fn("getoption")(ph, opt_code)))
            except Exception:
                continue
        result["options"] = opts

        if solve:
            try:
                solve_ret = _fn("solveH")(ph)
                result["solve_rc"] = int(solve_ret) if isinstance(solve_ret, int) else 0
            except Exception as exc:
                result["solve_rc"] = -1
                result["solve_error"] = str(exc)
        return result
    finally:
        with contextlib.suppress(Exception):
            _fn("close")(ph)
        with contextlib.suppress(Exception):
            _fn("deleteproject")(ph)
        if result.get("rc", 0) != 0 and rpt_path.exists():
            result["rpt"] = rpt_path.read_text(encoding="latin-1", errors="replace").strip()


def test_epanet_23_version_at_least_20300() -> None:
    version = _get_version()
    print(f"Measured owa-epanet EN_getversion = {version}")
    assert version >= 20300


@pytest.mark.parametrize(
    ("label", "inp", "expected_22_code"),
    [
        (
            "[LEAKAGE]",
            build_minimal_inp(units="LPS", extra_sections="[LEAKAGE]\n P1\t0.1\t1.0"),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "PCV valve without curve",
            build_minimal_inp(
                units="LPS",
                junctions=" J1\t10\t5\n J2\t10\t5",
                pipes=" P1\tR1\tJ1\t500\t150\t110\t0\tOPEN",
                valves=" V1\tJ1\tJ2\t150\tPCV\t50\t0",
                coordinates=" R1\t0\t0\n J1\t50\t0\n J2\t100\t0",
            ),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "PCV valve with 8th-column curve",
            build_minimal_inp(
                units="LPS",
                junctions=" J1\t10\t5\n J2\t10\t5",
                pipes=" P1\tR1\tJ1\t500\t150\t110\t0\tOPEN",
                valves=" V1\tJ1\tJ2\t150\tPCV\t50\t0\tC1",
                extra_sections="[CURVES]\n C1\t0\t0\n C1\t100\t100",
                coordinates=" R1\t0\t0\n J1\t50\t0\n J2\t100\t0",
            ),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "DISABLED in [CONTROLS]",
            build_minimal_inp(
                units="LPS",
                extra_sections="[CONTROLS]\n LINK P1 CLOSED AT TIME 1 DISABLED",
            ),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "DISABLED in [RULES]",
            build_minimal_inp(
                units="LPS",
                extra_sections=(
                    "[RULES]\n"
                    " RULE R1\n"
                    " IF SYSTEM CLOCKTIME >= 2 AM\n"
                    " THEN PIPE P1 STATUS IS CLOSED\n"
                    " DISABLED"
                ),
            ),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "BACKFLOW ALLOWED NO",
            build_minimal_inp(units="LPS", extra_options=" Backflow Allowed NO"),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "PRESSURE BAR",
            build_minimal_inp(units="LPS", extra_options=" Pressure BAR"),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "PRESSURE FEET",
            build_minimal_inp(units="GPM", extra_options=" Pressure FEET"),
            "E_COMPAT_23_FEATURE",
        ),
        (
            "[TAGS]",
            build_minimal_inp(units="LPS", extra_sections="[TAGS]\n NODE J1 ZoneA"),
            "W_COMPAT_23_FEATURE",
        ),
    ],
)
def test_epanet_23_accepts_23_features(
    label: str, inp: str, expected_22_code: str, tmp_path: Path
) -> None:
    res = _run_epanet_23(inp.encode("ascii"), tmp_path)
    assert res["rc"] == 0, f"EPANET 2.3 failed to open {label}: {res}"

    rep_23 = check_text(inp, target="2.3")
    assert not rep_23.has_failures("error"), f"target=2.3 flagged {label}: {rep_23.findings}"

    rep_22 = check_text(inp, target="2.2")
    assert any(f.code == expected_22_code for f in rep_22.findings), (
        f"target=2.2 missed {expected_22_code} for {label}: {rep_22.findings}"
    )


@pytest.mark.parametrize("roughness", ["0", "-5"])
def test_epanet_23_rejects_nonpositive_pipe_roughness(roughness: str, tmp_path: Path) -> None:
    inp = build_minimal_inp(
        units="LPS",
        pipes=f" P1\tR1\tJ1\t500\t150\t{roughness}\t0\tOPEN",
    )
    res = _run_epanet_23(inp.encode("ascii"), tmp_path)
    print(f"EPANET 2.3 roughness={roughness} -> rc={res['rc']} err={res.get('error')}")
    assert res["rc"] != 0, f"expected EPANET 2.3 to reject roughness={roughness}"

    rep_23 = check_text(inp, target="2.3")
    assert any(f.code == "E_COMPAT_23_NONPOSITIVE_ROUGHNESS" for f in rep_23.findings)


def test_epanet_23_units_si_alias_resolves_to_lps(tmp_path: Path) -> None:
    inp_si = build_minimal_inp(units="SI")
    res_si = _run_epanet_23(inp_si.encode("ascii"), tmp_path)
    print(f"EPANET 2.3 UNITS SI -> rc={res_si['rc']} flow_units={res_si.get('flow_units')}")
    assert res_si["rc"] == 0
    assert res_si["flow_units"] == "LPS"

    rep = check_text(inp_si, target="2.3")
    assert rep.flow_units == "LPS"
    assert any(f.code == "W_UNITS_SI_ALIAS" for f in rep.findings)


@pytest.mark.parametrize(
    ("option_line", "opt_key"),
    [
        ("Demand_Multiplier 1.51", "DEMANDMULT"),
        ("Demand 1.51", "DEMANDMULT"),
        ("Specific 0.8", "SP_GRAVITY"),
        ("Emitter 0.7", "EMITEXPON"),
    ],
)
def test_epanet_23_two_token_and_dialect_options_match_checker(
    option_line: str, opt_key: str, tmp_path: Path
) -> None:
    base_dir = tmp_path / "base"
    case_dir = tmp_path / "case"
    base_dir.mkdir()
    case_dir.mkdir()

    base_inp = build_minimal_inp(units="GPM", extra_sections="[EMITTERS]\n J1\t1.0")
    case_inp = build_minimal_inp(
        units="GPM",
        extra_options=f" {option_line}",
        extra_sections="[EMITTERS]\n J1\t1.0",
    )

    eng_base = _run_epanet_23(base_inp.encode("ascii"), base_dir)
    eng_case = _run_epanet_23(case_inp.encode("ascii"), case_dir)
    print(
        f"EPANET 2.3 {option_line!r} -> rc={eng_case['rc']} "
        f"{opt_key}: base={eng_base['options'].get(opt_key)} "
        f"case={eng_case.get('options', {}).get(opt_key)}"
    )
    assert eng_base["rc"] == 0
    assert eng_case["rc"] == 0
    assert eng_case["options"][opt_key] == pytest.approx(eng_base["options"][opt_key])

    rep = check_text(case_inp, target="2.3")
    assert any(f.code == "W_INP_LINE_NOT_APPLIED" for f in rep.findings)
