"""Canonical Network -> EPANET INP writer.

Guarantees semantic preservation across parsed sections while re-emitting
unparsed sections and trailing lines verbatim. Refuses to write text that
EPANET would interpret differently from standard parsers (``UnwritableText``).
"""

from __future__ import annotations

import math
from typing import Literal

from epanet_inp_check.epanet_text import UnwritableText, unwritable_text
from epanet_inp_check.model.network import Network
from epanet_inp_check.units import (
    END_SECTION,
    PUMP_HEAD_CURVE,
    PUMP_POWER,
    PUMP_SPEED,
    PUMP_SPEED_PATTERN,
    TANK_OVERFLOW_YES,
    TOKEN_REGISTRY,
)

WRITER_VERSION = "1"

_SECTION_ORDER = [
    "TITLE",
    "JUNCTIONS",
    "RESERVOIRS",
    "TANKS",
    "PIPES",
    "PUMPS",
    "VALVES",
    "TAGS",
    "DEMANDS",
    "STATUS",
    "PATTERNS",
    "CURVES",
    "CONTROLS",
    "RULES",
    "ENERGY",
    "EMITTERS",
    "QUALITY",
    "SOURCES",
    "REACTIONS",
    "MIXING",
    "TIMES",
    "REPORT",
    "OPTIONS",
    "COORDINATES",
    "VERTICES",
    "LABELS",
    "BACKDROP",
    "ROUGHNESS",
]
_REGISTERED_SECTIONS = set(TOKEN_REGISTRY["section_header"].keywords())
if set(_SECTION_ORDER) | {END_SECTION} != _REGISTERED_SECTIONS:  # pragma: no cover
    raise RuntimeError(
        "writer section order and token registry disagree about EPANET sections: "
        f"{sorted(_REGISTERED_SECTIONS ^ (set(_SECTION_ORDER) | {END_SECTION}))}"
    )


def _num(x: float) -> str:
    """Format a float cleanly without precision loss (1.0 -> '1')."""
    if math.isfinite(x) and abs(x) < 1e15 and x.is_integer():
        return str(int(x))
    return repr(x)


def _row(*cells: str) -> str:
    return " " + "\t".join(str(c) for c in cells)


def write_inp(net: Network, *, target: Literal["2.2", "2.3"] = "2.2") -> str:
    """Serialize ``net`` into canonical EPANET INP text."""
    violations = unwritable_text(net, target=target)
    if violations:
        raise UnwritableText(violations)
    out: list[str] = []
    emitted: set[str] = set()

    def begin(name: str) -> None:
        out.append(f"[{name}]")
        emitted.add(name)

    def end() -> None:
        out.append("")

    def passthrough(name: str) -> None:
        if name in net.unparsed_sections:
            begin(name)
            out.extend(net.unparsed_sections[name])
            end()

    for section in _SECTION_ORDER:
        if section == "TITLE":
            begin("TITLE")
            out.extend(net.title)
            end()
        elif section == "JUNCTIONS":
            begin("JUNCTIONS")
            out.append(";ID\tElev\tDemand\tPattern")
            for j in net.junctions.values():
                cells = [j.id, _num(j.elevation)]
                if j.base_demand is not None:
                    cells.append(_num(j.base_demand))
                    if j.demand_pattern:
                        cells.append(j.demand_pattern)
                out.append(_row(*cells))
            end()
        elif section == "RESERVOIRS":
            begin("RESERVOIRS")
            out.append(";ID\tHead\tPattern")
            for r in net.reservoirs.values():
                cells = [r.id, _num(r.head)]
                if r.head_pattern:
                    cells.append(r.head_pattern)
                out.append(_row(*cells))
            end()
        elif section == "TANKS":
            begin("TANKS")
            out.append(
                ";ID\tElevation\tInitLevel\tMinLevel\tMaxLevel\tDiameter\tMinVol\tVolCurve\tOverflow"
            )
            for t in net.tanks.values():
                cells = [
                    t.id,
                    _num(t.elevation),
                    _num(t.init_level),
                    _num(t.min_level),
                    _num(t.max_level),
                    _num(t.diameter),
                    _num(t.min_volume),
                ]
                if t.volume_curve or t.overflow:
                    cells.append(t.volume_curve or "*")
                if t.overflow:
                    cells.append(TANK_OVERFLOW_YES)
                out.append(_row(*cells))
            end()
        elif section == "PIPES":
            begin("PIPES")
            out.append(";ID\tNode1\tNode2\tLength\tDiameter\tRoughness\tMinorLoss\tStatus")
            for p in net.pipes.values():
                out.append(
                    _row(
                        p.id,
                        p.start_node,
                        p.end_node,
                        _num(p.length),
                        _num(p.diameter),
                        _num(p.roughness),
                        _num(p.minor_loss),
                        p.initial_status,
                    )
                )
            end()
        elif section == "PUMPS":
            begin("PUMPS")
            out.append(";ID\tNode1\tNode2\tParameters")
            for pu in net.pumps.values():
                cells = [pu.id, pu.start_node, pu.end_node]
                if pu.power is not None:
                    cells += [PUMP_POWER, _num(pu.power)]
                if pu.head_curve:
                    cells += [PUMP_HEAD_CURVE, pu.head_curve]
                if pu.speed is not None:
                    cells += [PUMP_SPEED, _num(pu.speed)]
                if pu.speed_pattern:
                    cells += [PUMP_SPEED_PATTERN, pu.speed_pattern]
                out.append(_row(*cells))
            end()
        elif section == "VALVES":
            begin("VALVES")
            out.append(";ID\tNode1\tNode2\tDiameter\tType\tSetting\tMinorLoss")
            for v in net.valves.values():
                cells = [
                    v.id,
                    v.start_node,
                    v.end_node,
                    _num(v.diameter),
                    v.valve_type,
                    v.setting,
                    _num(v.minor_loss),
                ]
                if v.valve_curve:
                    cells.append(v.valve_curve)
                out.append(_row(*cells))
            end()
        elif section == "DEMANDS":
            if net.demands:
                begin("DEMANDS")
                out.append(";Junction\tDemand\tPattern\tCategory")
                for d in net.demands:
                    cells = [d.junction_id, _num(d.base_demand)]
                    if d.pattern:
                        cells.append(d.pattern)
                    out.append(_row(*cells))
                end()
        elif section == "STATUS":
            if net.initial_status:
                begin("STATUS")
                out.append(";ID\tStatus/Setting")
                for link_id, status in net.initial_status.items():
                    out.append(_row(link_id, status))
                end()
        elif section == "PATTERNS":
            if net.patterns:
                begin("PATTERNS")
                out.append(";ID\tMultipliers")
                for pat in net.patterns.values():
                    for i in range(0, len(pat.multipliers), 6):
                        chunk = pat.multipliers[i : i + 6]
                        out.append(_row(pat.id, *[_num(m) for m in chunk]))
                end()
        elif section == "CURVES":
            if net.curves:
                begin("CURVES")
                out.append(";ID\tX-Value\tY-Value")
                for c in net.curves.values():
                    for x, y in c.points:
                        out.append(_row(c.id, _num(x), _num(y)))
                end()
        elif section == "TIMES":
            begin("TIMES")
            out.extend(" " + line for line in net.times.raw_lines)
            end()
        elif section == "OPTIONS":
            begin("OPTIONS")
            out.extend(" " + line for line in net.options.raw_lines)
            end()
        elif section == "COORDINATES":
            if net.coordinates:
                begin("COORDINATES")
                out.append(";Node\tX-Coord\tY-Coord")
                for node_id, (x, y) in net.coordinates.items():
                    out.append(_row(node_id, _num(x), _num(y)))
                end()
        elif section == "VERTICES":
            if net.vertices:
                begin("VERTICES")
                out.append(";Link\tX-Coord\tY-Coord")
                for link_id, pts in net.vertices.items():
                    for x, y in pts:
                        out.append(_row(link_id, _num(x), _num(y)))
                end()
        else:
            passthrough(section)

    for name in net.unparsed_sections:
        if name not in emitted:
            passthrough(name)

    out.append(f"[{END_SECTION}]")
    out.extend(net.trailing_lines)
    out.append("")
    return "\n".join(out)
