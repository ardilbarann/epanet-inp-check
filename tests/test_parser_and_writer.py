"""Tests for INP parsing, canonical round-tripping, writer guards, and network accessors."""

from __future__ import annotations

import pytest

from epanet_inp_check import FlowUnits, Network, parse_inp, write_inp
from epanet_inp_check.epanet_text import UnwritableText
from epanet_inp_check.model.network import (
    Junction,
    OptionsBlock,
    UnbalancedQuotedToken,
    UnreadableSpecificGravity,
    effective_engine_options,
    specific_gravity_of,
)
from tests.conftest import build_minimal_inp


def test_parse_write_parse_roundtrip() -> None:
    inp = build_minimal_inp(
        units="LPS",
        headloss="D-W",
        tanks=" T1\t50\t5\t1\t10\t12\t0\t*\tYES",
        pumps=" PU1\tR1\tJ1\tPOWER\t15\tSPEED\t1.1",
        valves=" V1\tJ1\tT1\t150\tPRV\t30\t0.2",
        extra_sections="[PATTERNS]\n PAT1\t1.0\t1.2\t0.8\n\n[CURVES]\n C1\t0\t50\n C1\t100\t20",
        times=" Duration\t24:00\n Hydraulic Timestep\t1:00\n Report Timestep\t1:00",
    )
    res1 = parse_inp(inp)
    assert not res1.has_errors
    out = write_inp(res1.network)
    res2 = parse_inp(out)
    assert not res2.has_errors
    assert res1.network.model_dump() == res2.network.model_dump()


def test_trailing_lines_after_end_are_not_interpreted() -> None:
    inp = build_minimal_inp(units="GPM") + "\n[OPTIONS]\n Units LPS\n"
    res = parse_inp(inp)
    assert res.network.options.flow_units == FlowUnits.GPM
    assert "[OPTIONS]" in res.network.trailing_lines


def test_nonfinite_numeric_tokens_are_parse_errors() -> None:
    inp = build_minimal_inp(junctions=" J1\tnan\t10\n J2\t1e400\t5")
    res = parse_inp(inp)
    assert res.has_errors
    assert "J1" not in res.network.junctions
    assert "J2" not in res.network.junctions


def test_unwritable_text_refuses_bad_ids_and_options() -> None:
    net = Network(
        junctions={"bad id": Junction(id="bad id", elevation=10.0)},
        options=OptionsBlock(raw_lines=['Units "LPS"']),
    )
    with pytest.raises(UnwritableText) as exc_info:
        write_inp(net)
    rules = {v.rule for v in exc_info.value.violations}
    assert "separator" in rules
    assert "quote" in rules


def test_specific_gravity_and_effective_options() -> None:
    opts = OptionsBlock(
        raw_lines=[
            "Specific 0.8",  # 2-token: ignored by EPANET 2.2
            "Specific Gravity 0.9",
            "Demand Model PDA",
            "Demand Multiplier 1.5",
            "Headloss D-W",
        ]
    )
    assert specific_gravity_of(opts) == pytest.approx(0.9)
    eff = effective_engine_options(opts)
    assert eff.demand_model == "PDA"
    assert eff.demand_multiplier == pytest.approx(1.5)
    assert eff.headloss_formula == "D-W"

    with pytest.raises(UnreadableSpecificGravity):
        specific_gravity_of(OptionsBlock(raw_lines=["Specific Gravity abc"]))

    with pytest.raises(UnbalancedQuotedToken):
        specific_gravity_of(OptionsBlock(raw_lines=['Spec "0.5 0.8']))


def test_effective_demands_and_link_status() -> None:
    inp = build_minimal_inp(
        junctions=" J1\t10\t100\n J2\t10\t50",
        pipes=" P1\tR1\tJ1\t100\t12\t100\t0\tOPEN\n P2\tJ1\tJ2\t100\t12\t100\t0\tOPEN",
        extra_sections="[DEMANDS]\n J1\t20\n J1\t15\n\n[STATUS]\n P1\tCLOSED",
    )
    net = parse_inp(inp).network
    demands = net.effective_demands()
    assert demands["J1"].basis == pytest.approx(35.0)
    assert demands["J1"].source == "categories"
    assert demands["J2"].basis == pytest.approx(50.0)
    assert demands["J2"].source == "column"
    assert net.effective_link_status("P1") == "CLOSED"
    assert net.effective_link_status("P2") == "OPEN"
