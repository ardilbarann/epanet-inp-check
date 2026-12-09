"""Tests for semantic EPANET INP diffing and formatting."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from epanet_inp_check import (
    diff_files,
    diff_networks,
    diff_texts,
    format_diff,
    parse_inp,
)
from tests.conftest import build_minimal_inp


def test_diff_ignores_order_whitespace_comments_and_float_noise() -> None:
    old = build_minimal_inp(
        units="LPS",
        junctions=" J1\t10.0\t5.0\n J2\t20.0\t3.0",
        pipes=" P1\tR1\tJ1\t100\t150\t110\t0\tOPEN\n P2\tJ1\tJ2\t200\t100\t110\t0\tOPEN",
        valves=" V1\tJ1\tJ2\t100\tPRV\t30\t0",
        extra_options=" Demand Multiplier 1.0",
        times=" Duration\t24:00",
        extra_sections="[CONTROLS]\n; first comment\nLINK P1 OPEN AT TIME 1\n\n[STATUS]\n P1\t1.0",
    )
    new = build_minimal_inp(
        units="lps",
        junctions="  J2   20.0000000001   3  ; reordered\n  J1   10   5.0000000000",
        pipes="  P2  J1  J2  200.0  100  110  0  OPEN\n  P1  R1  J1  100  150  110  0  OPEN",
        valves=" V1\tJ1\tJ2\t100\tPRV\t30.0000000001\t0",
        extra_options=" Demand Multiplier 1.0000000001",
        times=" Duration\t24 HOURS",
        extra_sections="[CONTROLS]\n; different comment\nLINK   P1   OPEN   AT   TIME   1\n\n[STATUS]\n P1\t1.0000000001",
    )
    d = diff_texts(old, new, float_tol=1e-6)
    assert d.is_equivalent, d.changes
    assert d.changes == []
    assert d.node_count_delta == 0
    assert d.link_count_delta == 0
    assert d.demand_units_comparable is True
    assert d.length_units_comparable is True
    assert d.total_base_demand_delta == pytest.approx(0.0)
    assert d.total_pipe_length_delta == pytest.approx(0.0)


def test_diff_ignore_zero_demands_flag_and_epanet_override_semantics() -> None:
    old = build_minimal_inp(junctions=" J1\t10")
    new = build_minimal_inp(junctions=" J1\t10\t0.0")
    assert not diff_texts(old, new, ignore_zero_demands=False).is_equivalent
    assert diff_texts(old, new, ignore_zero_demands=True).is_equivalent

    # C-level hydraulic safety: `[DEMANDS] J1 0` overrides non-zero `[JUNCTIONS] J1 10 100` to 0!
    with_col_only = build_minimal_inp(junctions=" J1\t10\t100")
    with_zero_override = build_minimal_inp(
        junctions=" J1\t10\t100", extra_sections="[DEMANDS]\n J1\t0"
    )
    d_override = diff_texts(with_col_only, with_zero_override, ignore_zero_demands=True)
    assert not d_override.is_equivalent
    assert d_override.total_base_demand_old == pytest.approx(100.0)
    assert d_override.total_base_demand_new == pytest.approx(0.0)

    # `[DEMANDS] MULTIPLY 0` must NEVER be skipped by ignore_zero_demands!
    with_mult_zero = build_minimal_inp(
        junctions=" J1\t10\t100", extra_sections="[DEMANDS]\n MULTIPLY\t0"
    )
    d_mult = diff_texts(with_col_only, with_mult_zero, ignore_zero_demands=True)
    assert not d_mult.is_equivalent
    assert any(c.category == "demand" and c.element_id == "MULTIPLY" for c in d_mult.changes)


def test_diff_mixed_units_guard_lps_vs_cmh_and_gpm_vs_lps(tmp_path: Path) -> None:
    # LPS vs CMH: same length unit (m) -> length delta computable; different flow unit -> demand delta None!
    old_lps = build_minimal_inp(
        units="LPS",
        junctions=" J1\t10\t5\n J_OLD\t12\t2",
        pipes=" P1\tR1\tJ1\t100\t150\t110\t0\tOPEN\n P_OLD\tJ1\tJ_OLD\t50\t100\t110\t0\tOPEN",
        extra_sections="[PATTERNS]\n PAT1\t1.0\t1.2",
        coordinates=" R1\t0\t0\n J1\t100\t0\n J_OLD\t150\t0",
    )
    new_cmh = build_minimal_inp(
        units="CMH",
        junctions=" J1\t10\t8\n J_NEW\t15\t4",
        pipes=" P1\tR1\tJ1\t120\t200\t110\t0\tOPEN\n P_NEW\tJ1\tJ_NEW\t80\t100\t110\t0\tOPEN",
        extra_sections="[PATTERNS]\n PAT1\t1.0\t1.5\n\n[CURVES]\n C1\t0\t20",
        coordinates=" R1\t0\t0\n J1\t100\t0\n J_NEW\t180\t0",
    )
    f_old = tmp_path / "old.inp"
    f_new = tmp_path / "new.inp"
    f_old.write_text(old_lps, encoding="utf-8")
    f_new.write_text(new_cmh, encoding="utf-8")

    d = diff_files(f_old, f_new)
    assert not d.is_equivalent
    assert d.flow_units_old == "LPS"
    assert d.flow_units_new == "CMH"
    assert d.length_units_old == "m"
    assert d.length_units_new == "m"
    assert d.demand_units_comparable is False
    assert d.length_units_comparable is True
    assert d.total_base_demand_delta is None
    assert d.total_pipe_length_delta == pytest.approx(50.0)

    by_key = {(c.category, c.element_id): c for c in d.changes}
    assert by_key[("junction", "J_NEW")].change_type == "added"
    assert by_key[("junction", "J_OLD")].change_type == "removed"
    assert by_key[("junction", "J1")].change_type == "modified"
    assert by_key[("pipe", "P1")].change_type == "modified"
    assert by_key[("pattern", "PAT1")].change_type == "modified"
    assert by_key[("curve", "C1")].change_type == "added"
    assert ("options", "OPTIONS") in by_key

    txt_en = format_diff(d, fmt="text", lang="en")
    txt_tr = format_diff(d, fmt="text", lang="tr")
    assert "N/A (units differ)" in txt_en
    assert "Uygulanamaz (birimler farklı)" in txt_tr
    assert "7 LPS -> 12 CMH" in txt_en
    assert "150 m -> 200 m (+50 m)" in txt_en

    md_en = format_diff(d, fmt="markdown", lang="en")
    md_tr = format_diff(d, fmt="markdown", lang="tr")
    assert "N/A (units differ)" in md_en
    assert "Uygulanamaz (birimler farklı)" in md_tr

    parsed_json = json.loads(format_diff(d, fmt="json"))
    assert parsed_json["total_base_demand_delta"] is None
    assert parsed_json["demand_units_comparable"] is False
    assert parsed_json["total_pipe_length_delta"] == pytest.approx(50.0)

    # GPM (ft) vs LPS (m): NEITHER demand nor pipe length delta may be subtracted!
    d_us_si = diff_texts(build_minimal_inp(units="GPM"), build_minimal_inp(units="LPS"))
    assert d_us_si.length_units_old == "ft"
    assert d_us_si.length_units_new == "m"
    assert d_us_si.demand_units_comparable is False
    assert d_us_si.length_units_comparable is False
    assert d_us_si.total_base_demand_delta is None
    assert d_us_si.total_pipe_length_delta is None


def test_diff_options_and_times_last_wins_order_matters() -> None:
    # Units GPM then Units LPS resolves to LPS; reverse resolves to GPM!
    a = build_minimal_inp(units="GPM", extra_options=" Units\tLPS")
    b = build_minimal_inp(units="LPS", extra_options=" Units\tGPM")
    d = diff_texts(a, b)
    assert not d.is_equivalent
    opt_change = next(c for c in d.changes if c.category == "options")
    assert any(fc.field == "UNITS" and fc.old == "LPS" and fc.new == "GPM" for fc in opt_change.fields)

    # [TIMES] Duration 24:00 then Duration 6:00 vs reverse
    ta = build_minimal_inp(times=" Duration\t24:00\n Duration\t6:00")
    tb = build_minimal_inp(times=" Duration\t6:00\n Duration\t24:00")
    dt = diff_texts(ta, tb)
    assert not dt.is_equivalent
    t_change = next(c for c in dt.changes if c.category == "times")
    assert any(fc.field == "DURA" and fc.old == 21600.0 and fc.new == 86400.0 for fc in t_change.fields)


def test_diff_coordinates_vertices_title_and_status_range_case() -> None:
    base = build_minimal_inp(
        units="LPS",
        coordinates=" J1\t100\t0\n R1\t0\t0",
        extra_sections="[VERTICES]\n P1\t50\t10\n\n[STATUS]\n P1\tlinkB\tCLOSED",
    )
    moved_coord = build_minimal_inp(
        units="LPS",
        coordinates=" J1\t105\t0\n R1\t0\t0",
        extra_sections="[VERTICES]\n P1\t50\t25\n\n[STATUS]\n P1\tLINKB\tCLOSED",
    ).replace("Synthetic Test Network", "Updated Title")

    d = diff_texts(base, moved_coord)
    cats = {c.category for c in d.changes}
    assert "coordinate" in cats
    assert "vertex" in cats
    assert "title" in cats
    # Case difference in range bound `linkB` vs `LINKB` MUST be detected!
    assert "status" in cats


def test_diff_target_23_and_parse_errors_and_invalid_float_tol() -> None:
    inp_23_a = build_minimal_inp(
        units="LPS",
        valves=" V1\tR1\tJ1\t150\tPCV\t50\t0\tC1",
        extra_sections="[CURVES]\n C1\t0\t1",
    )
    inp_23_b = build_minimal_inp(
        units="LPS",
        valves=" V1\tR1\tJ1\t150\tPCV\t60\t0\tC1",
        extra_sections="[CURVES]\n C1\t0\t1",
    )
    d23 = diff_texts(inp_23_a, inp_23_b, target="2.3")
    assert d23.parse_errors_old == 0
    assert d23.parse_errors_new == 0
    assert any(c.category == "valve" and c.element_id == "V1" for c in d23.changes)

    # Parse errors prevent claiming is_equivalent=True even if remaining elements match.
    broken = build_minimal_inp(junctions=" J1\t10\t5\n J_BAD\tnot_a_num")
    d_err = diff_texts(broken, broken)
    assert d_err.parse_errors_old == 1
    assert d_err.parse_errors_new == 1
    assert d_err.is_equivalent is False

    net = parse_inp(build_minimal_inp()).network
    with pytest.raises(ValueError, match="float_tol"):
        diff_networks(net, net, float_tol=-1e-3)
    with pytest.raises(ValueError, match="float_tol"):
        diff_networks(net, net, float_tol=math.nan)
