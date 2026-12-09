"""Semantic EPANET INP diff engine.

Compares two parsed canonical ``Network`` objects ignoring row ordering,
whitespace, comments, and floating-point noise within ``float_tol``. Produces
field-level element changes plus engineering summary deltas (node count, link
count, total base demand, total pipe length, and flow units).
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from epanet_inp_check.epanet_dialect import FlowUnitsSource
from epanet_inp_check.inp.encoding import decode_inp
from epanet_inp_check.inp.parser import parse_inp
from epanet_inp_check.model.network import DemandCategory, Network


class FieldChange(BaseModel):
    field: str
    old: Any
    new: Any


class ElementChange(BaseModel):
    category: str
    element_id: str
    change_type: Literal["added", "removed", "modified"]
    fields: list[FieldChange] = Field(default_factory=list)


class SemanticDiff(BaseModel):
    old_label: str = "<old>"
    new_label: str = "<new>"
    float_tol: float = 1e-9
    ignore_zero_demands: bool = False
    changes: list[ElementChange] = Field(default_factory=list)
    node_count_old: int = 0
    node_count_new: int = 0
    node_count_delta: int = 0
    link_count_old: int = 0
    link_count_new: int = 0
    link_count_delta: int = 0
    total_base_demand_old: float = 0.0
    total_base_demand_new: float = 0.0
    total_base_demand_delta: float = 0.0
    total_pipe_length_old: float = 0.0
    total_pipe_length_new: float = 0.0
    total_pipe_length_delta: float = 0.0
    flow_units_old: str | None = None
    flow_units_new: str | None = None
    is_equivalent: bool = True

    def summary(self) -> dict[str, int]:
        added = sum(1 for c in self.changes if c.change_type == "added")
        removed = sum(1 for c in self.changes if c.change_type == "removed")
        modified = sum(1 for c in self.changes if c.change_type == "modified")
        return {"added": added, "removed": removed, "modified": modified}


def _values_equal(a: Any, b: Any, tol: float) -> bool:
    if type(a) is bool or type(b) is bool:
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= tol
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            return False
        return all(_values_equal(x, y, tol) for x, y in zip(a, b, strict=True))
    return bool(a == b)


def _normalize_demand_value(val: float | None, *, ignore_zero: bool, tol: float) -> float | None:
    if not ignore_zero:
        return val
    if val is None or abs(val) <= tol:
        return None
    return val


def _compare_models(
    category: str,
    old_map: dict[str, BaseModel],
    new_map: dict[str, BaseModel],
    *,
    tol: float,
    ignore_zero_demands: bool = False,
) -> list[ElementChange]:
    changes: list[ElementChange] = []
    old_ids = set(old_map)
    new_ids = set(new_map)

    for ident in sorted(new_ids - old_ids):
        changes.append(ElementChange(category=category, element_id=ident, change_type="added"))
    for ident in sorted(old_ids - new_ids):
        changes.append(ElementChange(category=category, element_id=ident, change_type="removed"))
    for ident in sorted(old_ids & new_ids):
        old_data = old_map[ident].model_dump()
        new_data = new_map[ident].model_dump()
        field_changes: list[FieldChange] = []
        for key in sorted(set(old_data) | set(new_data)):
            if key == "id":
                continue
            ov = old_data.get(key)
            nv = new_data.get(key)
            if category == "junction" and key == "base_demand" and ignore_zero_demands:
                ov_cmp = _normalize_demand_value(ov, ignore_zero=True, tol=tol)
                nv_cmp = _normalize_demand_value(nv, ignore_zero=True, tol=tol)
                if _values_equal(ov_cmp, nv_cmp, tol):
                    continue
            elif _values_equal(ov, nv, tol):
                continue
            field_changes.append(FieldChange(field=key, old=ov, new=nv))
        if field_changes:
            changes.append(
                ElementChange(
                    category=category,
                    element_id=ident,
                    change_type="modified",
                    fields=field_changes,
                )
            )
    return changes


def _normalize_lines(lines: list[str], *, uppercase_first: bool = False) -> list[str]:
    out: list[str] = []
    for raw in lines:
        data = raw.split(";", 1)[0].strip()
        if not data:
            continue
        parts = data.split()
        if uppercase_first and parts:
            parts[0] = parts[0].upper()
        out.append(" ".join(parts))
    return out


def _compare_option_like(
    category: str,
    old_lines: list[str],
    new_lines: list[str],
) -> list[ElementChange]:
    """Compare [OPTIONS] or [TIMES] lines ignoring comments, spacing, and declaration order."""
    old_norm = sorted(_normalize_lines(old_lines, uppercase_first=True))
    new_norm = sorted(_normalize_lines(new_lines, uppercase_first=True))
    if old_norm == new_norm:
        return []
    old_set = set(old_norm)
    new_set = set(new_norm)
    fields: list[FieldChange] = []
    removed = sorted(old_set - new_set)
    added = sorted(new_set - old_set)
    if removed or added:
        fields.append(FieldChange(field="lines", old=old_norm, new=new_norm))
    else:
        fields.append(FieldChange(field="lines", old=old_norm, new=new_norm))
    return [
        ElementChange(
            category=category,
            element_id=category.upper(),
            change_type="modified",
            fields=fields,
        )
    ]


def _compare_demands(
    old_demands: list[DemandCategory],
    new_demands: list[DemandCategory],
    *,
    tol: float,
    ignore_zero_demands: bool,
) -> list[ElementChange]:
    def group(rows: list[DemandCategory]) -> dict[str, list[tuple[float, str | None]]]:
        grouped: dict[str, list[tuple[float, str | None]]] = defaultdict(list)
        for row in rows:
            if ignore_zero_demands and abs(row.base_demand) <= tol:
                continue
            grouped[row.junction_id].append((row.base_demand, row.pattern))
        for jid in grouped:
            grouped[jid].sort(key=lambda item: (item[1] or "", item[0]))
        return grouped

    old_g = group(old_demands)
    new_g = group(new_demands)
    changes: list[ElementChange] = []
    for jid in sorted(set(new_g) - set(old_g)):
        changes.append(ElementChange(category="demand", element_id=jid, change_type="added"))
    for jid in sorted(set(old_g) - set(new_g)):
        changes.append(ElementChange(category="demand", element_id=jid, change_type="removed"))
    for jid in sorted(set(old_g) & set(new_g)):
        ov = old_g[jid]
        nv = new_g[jid]
        if len(ov) != len(nv) or not all(
            _values_equal(a[0], b[0], tol) and a[1] == b[1]
            for a, b in zip(ov, nv, strict=True)
        ):
            changes.append(
                ElementChange(
                    category="demand",
                    element_id=jid,
                    change_type="modified",
                    fields=[FieldChange(field="categories", old=ov, new=nv)],
                )
            )
    return changes


def _compare_unparsed(
    old_sections: dict[str, list[str]], new_sections: dict[str, list[str]]
) -> list[ElementChange]:
    changes: list[ElementChange] = []
    old_clean = {
        name: norm for name, lines in old_sections.items() if (norm := _normalize_lines(lines))
    }
    new_clean = {
        name: norm for name, lines in new_sections.items() if (norm := _normalize_lines(lines))
    }
    for name in sorted(set(new_clean) - set(old_clean)):
        changes.append(
            ElementChange(category="unparsed_section", element_id=name, change_type="added")
        )
    for name in sorted(set(old_clean) - set(new_clean)):
        changes.append(
            ElementChange(category="unparsed_section", element_id=name, change_type="removed")
        )
    for name in sorted(set(old_clean) & set(new_clean)):
        if old_clean[name] != new_clean[name]:
            changes.append(
                ElementChange(
                    category="unparsed_section",
                    element_id=name,
                    change_type="modified",
                    fields=[FieldChange(field="lines", old=old_clean[name], new=new_clean[name])],
                )
            )
    return changes


def _total_base_demand(net: Network) -> float:
    total = 0.0
    for eff in net.effective_demands().values():
        if eff.basis is not None:
            total += eff.basis
    return total


def _total_pipe_length(net: Network) -> float:
    return sum(p.length for p in net.pipes.values())


def _flow_units_label(net: Network) -> str | None:
    if net.options.flow_units_source is FlowUnitsSource.UNRECOGNISED:
        return None
    return net.options.flow_units.value


def diff_networks(
    old_net: Network,
    new_net: Network,
    *,
    old_label: str = "<old>",
    new_label: str = "<new>",
    float_tol: float = 1e-9,
    ignore_zero_demands: bool = False,
) -> SemanticDiff:
    """Compute a semantic diff between two canonical ``Network`` objects."""
    changes: list[ElementChange] = []

    for category, attr in (
        ("junction", "junctions"),
        ("reservoir", "reservoirs"),
        ("tank", "tanks"),
        ("pipe", "pipes"),
        ("pump", "pumps"),
        ("valve", "valves"),
        ("pattern", "patterns"),
        ("curve", "curves"),
    ):
        changes.extend(
            _compare_models(
                category,
                getattr(old_net, attr),
                getattr(new_net, attr),
                tol=float_tol,
                ignore_zero_demands=ignore_zero_demands,
            )
        )

    changes.extend(
        _compare_demands(
            old_net.demands,
            new_net.demands,
            tol=float_tol,
            ignore_zero_demands=ignore_zero_demands,
        )
    )

    # [STATUS]
    old_status = {k: " ".join(v.upper().split()) for k, v in old_net.initial_status.items()}
    new_status = {k: " ".join(v.upper().split()) for k, v in new_net.initial_status.items()}
    for lid in sorted(set(new_status) - set(old_status)):
        changes.append(ElementChange(category="status", element_id=lid, change_type="added"))
    for lid in sorted(set(old_status) - set(new_status)):
        changes.append(ElementChange(category="status", element_id=lid, change_type="removed"))
    for lid in sorted(set(old_status) & set(new_status)):
        if old_status[lid] != new_status[lid]:
            changes.append(
                ElementChange(
                    category="status",
                    element_id=lid,
                    change_type="modified",
                    fields=[FieldChange(field="status", old=old_status[lid], new=new_status[lid])],
                )
            )

    # [OPTIONS], [TIMES], and unparsed sections
    changes.extend(_compare_option_like("options", old_net.options.raw_lines, new_net.options.raw_lines))
    changes.extend(_compare_option_like("times", old_net.times.raw_lines, new_net.times.raw_lines))
    changes.extend(_compare_unparsed(old_net.unparsed_sections, new_net.unparsed_sections))

    node_old = len(old_net.node_ids())
    node_new = len(new_net.node_ids())
    link_old = len(old_net.link_ids())
    link_new = len(new_net.link_ids())
    dem_old = _total_base_demand(old_net)
    dem_new = _total_base_demand(new_net)
    len_old = _total_pipe_length(old_net)
    len_new = _total_pipe_length(new_net)

    return SemanticDiff(
        old_label=old_label,
        new_label=new_label,
        float_tol=float_tol,
        ignore_zero_demands=ignore_zero_demands,
        changes=changes,
        node_count_old=node_old,
        node_count_new=node_new,
        node_count_delta=node_new - node_old,
        link_count_old=link_old,
        link_count_new=link_new,
        link_count_delta=link_new - link_old,
        total_base_demand_old=dem_old,
        total_base_demand_new=dem_new,
        total_base_demand_delta=dem_new - dem_old,
        total_pipe_length_old=len_old,
        total_pipe_length_new=len_new,
        total_pipe_length_delta=len_new - len_old,
        flow_units_old=_flow_units_label(old_net),
        flow_units_new=_flow_units_label(new_net),
        is_equivalent=len(changes) == 0,
    )


def diff_texts(
    old_text: str,
    new_text: str,
    *,
    old_label: str = "<old>",
    new_label: str = "<new>",
    float_tol: float = 1e-9,
    ignore_zero_demands: bool = False,
) -> SemanticDiff:
    """Parse two INP texts and compute their semantic diff."""
    old_net = parse_inp(old_text).network
    new_net = parse_inp(new_text).network
    return diff_networks(
        old_net,
        new_net,
        old_label=old_label,
        new_label=new_label,
        float_tol=float_tol,
        ignore_zero_demands=ignore_zero_demands,
    )


def diff_files(
    old_path: str | Path,
    new_path: str | Path,
    *,
    float_tol: float = 1e-9,
    ignore_zero_demands: bool = False,
    declared_encoding: str | None = None,
) -> SemanticDiff:
    """Read, decode, parse, and semantically diff two INP files."""
    p_old = Path(old_path)
    p_new = Path(new_path)
    old_text = decode_inp(p_old.read_bytes(), declared_encoding=declared_encoding).text
    new_text = decode_inp(p_new.read_bytes(), declared_encoding=declared_encoding).text
    return diff_texts(
        old_text,
        new_text,
        old_label=str(p_old),
        new_label=str(p_new),
        float_tol=float_tol,
        ignore_zero_demands=ignore_zero_demands,
    )
