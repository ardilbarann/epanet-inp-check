"""Tests for semantic EPANET INP diffing and formatting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from epanet_inp_check import (
    diff_files,
    diff_texts,
    format_diff,
)
from tests.conftest import build_minimal_inp


def test_diff_ignores_order_whitespace_comments_and_float_noise() -> None:
    old = build_minimal_inp(
        units="LPS",
        junctions=" J1\t10.0\t5.0\n J2\t20.0\t3.0",
        pipes=" P1\tR1\tJ1\t100\t150\t110\t0\tOPEN\n P2\tJ1\tJ2\t200\t100\t110\t0\tOPEN",
        extra_sections="[CONTROLS]\n; first comment\nLINK P1 OPEN AT TIME 1",
    )
    new = build_minimal_inp(
        units="LPS",
        junctions="  J2   20.0000000001   3  ; reordered\n  J1   10   5.0000000000",
        pipes="  P2  J1  J2  200.0  100  110  0  OPEN\n  P1  R1  J1  100  150  110  0  OPEN",
        extra_sections="[CONTROLS]\n; different comment\nLINK   P1   OPEN   AT   TIME   1",
    )
    d = diff_texts(old, new, float_tol=1e-6)
    assert d.is_equivalent
    assert d.changes == []
    assert d.node_count_delta == 0
    assert d.link_count_delta == 0
    assert d.total_base_demand_delta == pytest.approx(0.0)
    assert d.total_pipe_length_delta == pytest.approx(0.0)


def test_diff_ignore_zero_demands_flag() -> None:
    old = build_minimal_inp(junctions=" J1\t10")
    new = build_minimal_inp(junctions=" J1\t10\t0.0")
    assert not diff_texts(old, new, ignore_zero_demands=False).is_equivalent
    assert diff_texts(old, new, ignore_zero_demands=True).is_equivalent


def test_diff_detects_added_removed_modified_and_metrics(tmp_path: Path) -> None:
    old_inp = build_minimal_inp(
        units="LPS",
        junctions=" J1\t10\t5\n J_OLD\t12\t2",
        pipes=" P1\tR1\tJ1\t100\t150\t110\t0\tOPEN\n P_OLD\tJ1\tJ_OLD\t50\t100\t110\t0\tOPEN",
        extra_sections="[PATTERNS]\n PAT1\t1.0\t1.2",
    )
    new_inp = build_minimal_inp(
        units="CMH",
        junctions=" J1\t10\t8\n J_NEW\t15\t4",
        pipes=" P1\tR1\tJ1\t120\t200\t110\t0\tOPEN\n P_NEW\tJ1\tJ_NEW\t80\t100\t110\t0\tOPEN",
        extra_sections="[PATTERNS]\n PAT1\t1.0\t1.5\n\n[CURVES]\n C1\t0\t20",
    )
    f_old = tmp_path / "old.inp"
    f_new = tmp_path / "new.inp"
    f_old.write_text(old_inp, encoding="utf-8")
    f_new.write_text(new_inp, encoding="utf-8")

    d = diff_files(f_old, f_new)
    assert not d.is_equivalent
    assert d.node_count_old == 3
    assert d.node_count_new == 3
    assert d.node_count_delta == 0
    assert d.link_count_delta == 0
    assert d.total_base_demand_old == pytest.approx(7.0)
    assert d.total_base_demand_new == pytest.approx(12.0)
    assert d.total_base_demand_delta == pytest.approx(5.0)
    assert d.total_pipe_length_old == pytest.approx(150.0)
    assert d.total_pipe_length_new == pytest.approx(200.0)
    assert d.total_pipe_length_delta == pytest.approx(50.0)
    assert d.flow_units_old == "LPS"
    assert d.flow_units_new == "CMH"

    by_key = {(c.category, c.element_id): c for c in d.changes}
    assert by_key[("junction", "J_NEW")].change_type == "added"
    assert by_key[("junction", "J_OLD")].change_type == "removed"
    assert by_key[("junction", "J1")].change_type == "modified"
    assert by_key[("pipe", "P1")].change_type == "modified"
    assert by_key[("pattern", "PAT1")].change_type == "modified"
    assert by_key[("curve", "C1")].change_type == "added"
    assert ("options", "OPTIONS") in by_key

    # Formatters in EN and TR
    txt_en = format_diff(d, fmt="text", lang="en")
    txt_tr = format_diff(d, fmt="text", lang="tr")
    assert "Semantic Diff" in txt_en
    assert "Anlamsal Fark" in txt_tr

    md_en = format_diff(d, fmt="markdown", lang="en")
    md_tr = format_diff(d, fmt="markdown", lang="tr")
    assert "| Metric |" in md_en
    assert "| Metrik |" in md_tr

    parsed_json = json.loads(format_diff(d, fmt="json"))
    assert parsed_json["is_equivalent"] is False
    assert parsed_json["total_pipe_length_delta"] == pytest.approx(50.0)
