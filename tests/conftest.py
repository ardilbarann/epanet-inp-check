"""Shared synthetic INP fixtures for epanet-inp-check tests."""

from __future__ import annotations

import pytest


def build_minimal_inp(
    *,
    units: str = "GPM",
    headloss: str = "H-W",
    extra_options: str = "",
    extra_sections: str = "",
    junctions: str = " J1\t10\t100",
    reservoirs: str = " R1\t100",
    tanks: str = "",
    pipes: str = " P1\tR1\tJ1\t1000\t12\t100\t0\tOPEN",
    pumps: str = "",
    valves: str = "",
    times: str = " Duration\t0",
    coordinates: str = " J1\t100\t0\n R1\t0\t0",
) -> str:
    """Build a clean, self-contained synthetic EPANET INP document."""
    opt_lines = [f" Units\t{units}", f" Headloss\t{headloss}"]
    if extra_options:
        opt_lines.append(extra_options)
    sections = [
        "[TITLE]",
        "Synthetic Test Network",
        "",
        "[JUNCTIONS]",
        junctions,
        "",
        "[RESERVOIRS]",
        reservoirs,
    ]
    if tanks:
        sections.extend(["", "[TANKS]", tanks])
    sections.extend(["", "[PIPES]", pipes])
    if pumps:
        sections.extend(["", "[PUMPS]", pumps])
    if valves:
        sections.extend(["", "[VALVES]", valves])
    if extra_sections:
        sections.extend(["", extra_sections.strip()])
    sections.extend(
        [
            "",
            "[TIMES]",
            times,
            "",
            "[OPTIONS]",
            *opt_lines,
            "",
            "[COORDINATES]",
            coordinates,
            "",
            "[END]",
            "",
        ]
    )
    return "\n".join(sections)


@pytest.fixture
def clean_gpm_inp() -> str:
    return build_minimal_inp(units="GPM")


@pytest.fixture
def clean_lps_inp() -> str:
    return build_minimal_inp(
        units="LPS",
        junctions=" J1\t10\t5",
        reservoirs=" R1\t60",
        pipes=" P1\tR1\tJ1\t500\t150\t110\t0\tOPEN",
    )
