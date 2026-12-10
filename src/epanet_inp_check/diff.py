"""Semantic EPANET INP diff engine.

Compares two parsed canonical ``Network`` objects ignoring row ordering,
whitespace, comments, and floating-point noise within ``float_tol``. Produces
field-level element changes plus unit-aware engineering summary deltas.
"""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from epanet_inp_check.epanet_dialect import FlowUnitsSource
from epanet_inp_check.epanet_tokens import (
    DEMAND_SUB_MODEL,
    LINK_STATUS_CLOSED,
    LINK_STATUS_OPEN,
    OPTION_DEMAND,
    OPTION_FLOW_UNITS,
    OPTION_HEADLOSS,
    OPTION_PRESSURE,
    OPTION_SPECIFIC_GRAVITY,
    TOKEN_REGISTRY,
    VALVE_TYPE_GPV,
    canonical,
    epanet_option_tokens,
    keyword_of,
)
from epanet_inp_check.inp.encoding import decode_inp
from epanet_inp_check.inp.parser import parse_inp
from epanet_inp_check.model.network import (
    Network,
    _epanet_split,
    _time_key,
    parse_time_value,
)
from epanet_inp_check.units import unit_for

_OPTION_EMITTER = keyword_of("option_keyword", "EMITTER")
_OPTION_UNBALANCED = keyword_of("option_keyword", "UNBALANCED")
_OPTION_QUALITY = keyword_of("option_keyword", "QUALITY")
_OPTION_MINIMUM = keyword_of("option_keyword", "MINIMUM")
_OPTION_REQUIRED = keyword_of("option_keyword", "REQUIRED")
_SINGLE_NUMERIC_OPTIONS = frozenset(
    kw
    for name in (
        "VISCOSITY",
        "DIFFUSIVITY",
        "TRIALS",
        "ACCURACY",
        "TOLERANCE",
        "HEADERROR",
        "FLOWCHANGE",
        "CHECKFREQ",
        "MAXCHECK",
        "DAMPLIMIT",
        "SEGMENTS",
        "HTOL",
        "QTOL",
        "RQTOL",
        "PRECISION",
    )
    if (kw := keyword_of("option_keyword", name)) is not None
)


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
    total_base_demand_delta: float | None = 0.0
    total_pipe_length_old: float = 0.0
    total_pipe_length_new: float = 0.0
    total_pipe_length_delta: float | None = 0.0
    flow_units_old: str | None = None
    flow_units_new: str | None = None
    length_units_old: str | None = None
    length_units_new: str | None = None
    demand_units_comparable: bool = True
    length_units_comparable: bool = True
    parse_errors_old: int = 0
    parse_errors_new: int = 0
    is_equivalent: bool = True

    def summary(self) -> dict[str, int]:
        added = sum(1 for c in self.changes if c.change_type == "added")
        removed = sum(1 for c in self.changes if c.change_type == "removed")
        modified = sum(1 for c in self.changes if c.change_type == "modified")
        return {"added": added, "removed": removed, "modified": modified}


def _try_float(token: str) -> float | None:
    try:
        val = float(token)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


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
            elif (
                category == "valve"
                and key == "setting"
                and str(old_data.get("valve_type", "")).upper() != VALVE_TYPE_GPV
                and str(new_data.get("valve_type", "")).upper() != VALVE_TYPE_GPV
                and isinstance(ov, str)
                and isinstance(nv, str)
            ):
                of = _try_float(ov)
                nf = _try_float(nv)
                if of is not None and nf is not None:
                    if _values_equal(of, nf, tol):
                        continue
                elif ov == nv:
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


def _normalize_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    for raw in lines:
        data = raw.split(";", 1)[0].strip()
        if not data:
            continue
        out.append(" ".join(data.split()))
    return out


def _resolve_options_map(raw_lines: list[str]) -> dict[str, Any]:
    """Resolve ``[OPTIONS]`` lines into canonical last-wins ``{option_key: value}``."""
    resolved: dict[str, Any] = {}
    for raw in raw_lines:
        tokens, _ = epanet_option_tokens(raw)
        if not tokens:
            continue
        first_up = tokens[0].upper()
        opt_kw = keyword_of("option_keyword", first_up)
        if opt_kw is None:
            resolved[first_up] = tuple(tokens[1:])
            continue
        if len(tokens) < 2:
            resolved[f"UNSET:{first_up}"] = ()
            continue

        if opt_kw == OPTION_FLOW_UNITS:
            resolved["UNITS"] = canonical("flow_units", tokens[1]) or tokens[1].upper()
        elif opt_kw == OPTION_HEADLOSS:
            resolved["HEADLOSS"] = canonical("headloss_formula", tokens[1]) or tokens[1].upper()
        elif opt_kw == OPTION_PRESSURE:
            if keyword_of("pressure_sub_option", tokens[1].upper()) is not None:
                if len(tokens) >= 3:
                    val_f = _try_float(tokens[2])
                    resolved["PRESSURE EXPONENT"] = (
                        val_f if val_f is not None else tokens[2].upper()
                    )
                else:
                    resolved["UNSET:PRESSURE EXPONENT"] = tuple(tokens[1:])
            else:
                resolved["PRESSURE"] = canonical("pressure_units", tokens[1]) or tokens[1].upper()
        elif opt_kw == OPTION_DEMAND:
            if len(tokens) >= 3:
                if keyword_of("demand_option_sub_keyword", tokens[1].upper()) == DEMAND_SUB_MODEL:
                    resolved["DEMAND MODEL"] = (
                        canonical("demand_model_value", tokens[2]) or tokens[2].upper()
                    )
                else:
                    val_f = _try_float(tokens[2])
                    resolved["DEMAND MULTIPLIER"] = (
                        val_f if val_f is not None else tokens[2].upper()
                    )
            else:
                resolved[f"UNSET:{first_up}"] = tuple(tokens[1:])
        elif opt_kw == OPTION_SPECIFIC_GRAVITY:
            if len(tokens) >= 3:
                val_f = _try_float(tokens[2])
                resolved["SPECIFIC GRAVITY"] = val_f if val_f is not None else tokens[2]
            else:
                resolved[f"UNSET:{first_up}"] = tuple(tokens[1:])
        elif first_up.startswith("BACKFLOW"):
            if len(tokens) >= 3:
                resolved["BACKFLOW ALLOWED"] = tokens[2].upper()
            else:
                resolved[f"UNSET:{first_up}"] = tuple(tokens[1:])
        elif opt_kw == _OPTION_EMITTER:
            if len(tokens) >= 3:
                val_f = _try_float(tokens[2])
                resolved["EMITTER EXPONENT"] = val_f if val_f is not None else tokens[2]
            else:
                resolved[f"UNSET:{first_up}"] = tuple(tokens[1:])
        elif opt_kw in (_OPTION_MINIMUM, _OPTION_REQUIRED):
            key_name = "MINIMUM PRESSURE" if opt_kw == _OPTION_MINIMUM else "REQUIRED PRESSURE"
            if len(tokens) >= 3:
                val_f = _try_float(tokens[2])
                resolved[key_name] = val_f if val_f is not None else tokens[2]
            else:
                resolved[f"UNSET:{first_up}"] = tuple(tokens[1:])
        elif opt_kw == _OPTION_UNBALANCED:
            mode = tokens[1].upper()
            if len(tokens) >= 3:
                extra_f = _try_float(tokens[2])
                resolved["UNBALANCED"] = (mode, extra_f if extra_f is not None else tokens[2])
            else:
                resolved["UNBALANCED"] = (mode,)
        elif opt_kw == _OPTION_QUALITY:
            resolved["QUALITY"] = tuple(
                tok.upper() if idx == 0 and tok.upper() in ("NONE", "AGE", "TRACE") else tok
                for idx, tok in enumerate(tokens[1:])
            )
        elif opt_kw in _SINGLE_NUMERIC_OPTIONS:
            key_name = canonical("option_keyword", first_up) or first_up
            val_f = _try_float(tokens[1])
            resolved[key_name] = val_f if val_f is not None else tokens[1]
        else:
            key_name = canonical("option_keyword", first_up) or first_up
            resolved[key_name] = tuple(tokens[1:])
    return resolved


def _resolve_times_map(raw_lines: list[str]) -> dict[str, Any]:
    """Resolve ``[TIMES]`` lines under EPANET's last-wins rule with numeric seconds."""
    resolved: dict[str, Any] = {}
    for raw in raw_lines:
        data = raw.split(";", 1)[0].strip()
        if not data:
            continue
        key_info = _time_key(data)
        if key_info is None:
            parts = data.split()
            resolved[parts[0].upper()] = " ".join(parts[1:])
            continue
        setting, sub, count = key_info
        key_name = f"{setting}:{sub}" if sub else setting
        val_str = " ".join(data.split()[count:])
        seconds = parse_time_value(val_str)
        if seconds is not None and math.isfinite(seconds):
            resolved[key_name] = seconds
        else:
            resolved[key_name] = " ".join(val_str.upper().split())
    return resolved


def _compare_keyed_section(
    category: str,
    element_id: str,
    old_map: dict[str, Any],
    new_map: dict[str, Any],
    *,
    tol: float,
) -> list[ElementChange]:
    fields: list[FieldChange] = []
    for key in sorted(set(old_map) | set(new_map)):
        ov = old_map.get(key)
        nv = new_map.get(key)
        if key in old_map and key in new_map and _values_equal(ov, nv, tol):
            continue
        fields.append(FieldChange(field=key, old=ov, new=nv))
    if not fields:
        return []
    return [
        ElementChange(
            category=category,
            element_id=element_id,
            change_type="modified",
            fields=fields,
        )
    ]


def _compare_demands(
    old_net: Network,
    new_net: Network,
    *,
    tol: float,
    ignore_zero_demands: bool,
) -> list[ElementChange]:
    mult_kw = TOKEN_REGISTRY["demands_keyword"]

    def group(net: Network) -> tuple[dict[str, list[tuple[float, str | None]]], float | None]:
        raw_grouped: dict[str, list[tuple[float, str | None]]] = defaultdict(list)
        last_mult: float | None = None
        for row in net.demands:
            if mult_kw.resolve(row.junction_id) is not None:
                # Never skip global MULT* multiplier lines (even MULTIPLY 0!).
                last_mult = row.base_demand
                continue
            raw_grouped[row.junction_id].append((row.base_demand, row.pattern))

        grouped: dict[str, list[tuple[float, str | None]]] = {}
        for jid, rows in raw_grouped.items():
            if ignore_zero_demands:
                junc = net.junctions.get(jid)
                col_nonzero = (
                    junc is not None
                    and junc.base_demand is not None
                    and abs(junc.base_demand) > tol
                )
                nonzero_rows = [r for r in rows if abs(r[0]) > tol]
                if nonzero_rows:
                    kept = nonzero_rows
                elif col_nonzero:
                    # `[DEMANDS] J1 0` overrides non-zero `[JUNCTIONS]` column demand to 0!
                    kept = [(0.0, None)]
                else:
                    continue
            else:
                kept = rows
            kept.sort(key=lambda item: (item[1] or "", item[0]))
            grouped[jid] = kept
        return grouped, last_mult

    old_g, old_mult = group(old_net)
    new_g, new_mult = group(new_net)
    changes: list[ElementChange] = []

    if old_mult is not None or new_mult is not None:
        if old_mult is None:
            changes.append(
                ElementChange(
                    category="demand",
                    element_id="MULTIPLY",
                    change_type="added",
                    fields=[FieldChange(field="multiplier", old=None, new=new_mult)],
                )
            )
        elif new_mult is None:
            changes.append(
                ElementChange(
                    category="demand",
                    element_id="MULTIPLY",
                    change_type="removed",
                    fields=[FieldChange(field="multiplier", old=old_mult, new=None)],
                )
            )
        elif not _values_equal(old_mult, new_mult, tol):
            changes.append(
                ElementChange(
                    category="demand",
                    element_id="MULTIPLY",
                    change_type="modified",
                    fields=[FieldChange(field="multiplier", old=old_mult, new=new_mult)],
                )
            )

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


def _normalize_status_entry(raw: str) -> tuple[tuple[str, ...], str | float]:
    """Normalize a ``[STATUS]`` entry preserving link-ID case in range bounds."""
    tokens = _epanet_split(raw)
    if not tokens:
        return (), ""
    bounds = tuple(tokens[:-1])
    val_tok = tokens[-1]
    kw = canonical("link_status", val_tok)
    if kw in (LINK_STATUS_OPEN, LINK_STATUS_CLOSED):
        return bounds, kw
    val_f = _try_float(val_tok)
    if val_f is not None:
        return bounds, val_f
    return bounds, val_tok.upper()


def _compare_status(
    old_status: dict[str, str], new_status: dict[str, str], *, tol: float
) -> list[ElementChange]:
    changes: list[ElementChange] = []
    for lid in sorted(set(new_status) - set(old_status)):
        changes.append(ElementChange(category="status", element_id=lid, change_type="added"))
    for lid in sorted(set(old_status) - set(new_status)):
        changes.append(ElementChange(category="status", element_id=lid, change_type="removed"))
    for lid in sorted(set(old_status) & set(new_status)):
        old_bounds, old_val = _normalize_status_entry(old_status[lid])
        new_bounds, new_val = _normalize_status_entry(new_status[lid])
        if old_bounds == new_bounds and _values_equal(old_val, new_val, tol):
            continue
        changes.append(
            ElementChange(
                category="status",
                element_id=lid,
                change_type="modified",
                fields=[FieldChange(field="status", old=old_status[lid], new=new_status[lid])],
            )
        )
    return changes


def _compare_coordinates(
    old_coords: dict[str, tuple[float, float]],
    new_coords: dict[str, tuple[float, float]],
    *,
    tol: float,
) -> list[ElementChange]:
    changes: list[ElementChange] = []
    for nid in sorted(set(new_coords) - set(old_coords)):
        changes.append(ElementChange(category="coordinate", element_id=nid, change_type="added"))
    for nid in sorted(set(old_coords) - set(new_coords)):
        changes.append(ElementChange(category="coordinate", element_id=nid, change_type="removed"))
    for nid in sorted(set(old_coords) & set(new_coords)):
        if not _values_equal(old_coords[nid], new_coords[nid], tol):
            changes.append(
                ElementChange(
                    category="coordinate",
                    element_id=nid,
                    change_type="modified",
                    fields=[
                        FieldChange(
                            field="xy",
                            old=list(old_coords[nid]),
                            new=list(new_coords[nid]),
                        )
                    ],
                )
            )
    return changes


def _compare_vertices(
    old_verts: dict[str, list[tuple[float, float]]],
    new_verts: dict[str, list[tuple[float, float]]],
    *,
    tol: float,
) -> list[ElementChange]:
    changes: list[ElementChange] = []
    for lid in sorted(set(new_verts) - set(old_verts)):
        changes.append(ElementChange(category="vertex", element_id=lid, change_type="added"))
    for lid in sorted(set(old_verts) - set(new_verts)):
        changes.append(ElementChange(category="vertex", element_id=lid, change_type="removed"))
    for lid in sorted(set(old_verts) & set(new_verts)):
        if not _values_equal(old_verts[lid], new_verts[lid], tol):
            changes.append(
                ElementChange(
                    category="vertex",
                    element_id=lid,
                    change_type="modified",
                    fields=[
                        FieldChange(
                            field="points",
                            old=[list(p) for p in old_verts[lid]],
                            new=[list(p) for p in new_verts[lid]],
                        )
                    ],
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
    parse_errors_old: int = 0,
    parse_errors_new: int = 0,
) -> SemanticDiff:
    """Compute a semantic diff between two canonical ``Network`` objects."""
    if not math.isfinite(float_tol) or float_tol < 0:
        raise ValueError(f"float_tol must be a finite non-negative number, got {float_tol!r}")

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
            old_net,
            new_net,
            tol=float_tol,
            ignore_zero_demands=ignore_zero_demands,
        )
    )
    changes.extend(_compare_status(old_net.initial_status, new_net.initial_status, tol=float_tol))
    changes.extend(_compare_coordinates(old_net.coordinates, new_net.coordinates, tol=float_tol))
    changes.extend(_compare_vertices(old_net.vertices, new_net.vertices, tol=float_tol))

    old_title = [line.strip() for line in old_net.title if line.strip()]
    new_title = [line.strip() for line in new_net.title if line.strip()]
    if old_title != new_title:
        changes.append(
            ElementChange(
                category="title",
                element_id="TITLE",
                change_type="modified",
                fields=[FieldChange(field="lines", old=old_title, new=new_title)],
            )
        )

    changes.extend(
        _compare_keyed_section(
            "options",
            "OPTIONS",
            _resolve_options_map(old_net.options.raw_lines),
            _resolve_options_map(new_net.options.raw_lines),
            tol=float_tol,
        )
    )
    changes.extend(
        _compare_keyed_section(
            "times",
            "TIMES",
            _resolve_times_map(old_net.times.raw_lines),
            _resolve_times_map(new_net.times.raw_lines),
            tol=float_tol,
        )
    )
    changes.extend(_compare_unparsed(old_net.unparsed_sections, new_net.unparsed_sections))

    node_old = len(old_net.node_ids())
    node_new = len(new_net.node_ids())
    link_old = len(old_net.link_ids())
    link_new = len(new_net.link_ids())
    dem_old = _total_base_demand(old_net)
    dem_new = _total_base_demand(new_net)
    len_old = _total_pipe_length(old_net)
    len_new = _total_pipe_length(new_net)

    flow_old = _flow_units_label(old_net)
    flow_new = _flow_units_label(new_net)
    length_old = unit_for("length", old_net.options.flow_units) if flow_old is not None else None
    length_new = unit_for("length", new_net.options.flow_units) if flow_new is not None else None

    demand_comparable = flow_old is not None and flow_new is not None and flow_old == flow_new
    length_comparable = (
        length_old is not None and length_new is not None and length_old == length_new
    )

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
        total_base_demand_delta=(dem_new - dem_old) if demand_comparable else None,
        total_pipe_length_old=len_old,
        total_pipe_length_new=len_new,
        total_pipe_length_delta=(len_new - len_old) if length_comparable else None,
        flow_units_old=flow_old,
        flow_units_new=flow_new,
        length_units_old=length_old,
        length_units_new=length_new,
        demand_units_comparable=demand_comparable,
        length_units_comparable=length_comparable,
        parse_errors_old=parse_errors_old,
        parse_errors_new=parse_errors_new,
        is_equivalent=(len(changes) == 0 and parse_errors_old == 0 and parse_errors_new == 0),
    )


def diff_texts(
    old_text: str,
    new_text: str,
    *,
    old_label: str = "<old>",
    new_label: str = "<new>",
    float_tol: float = 1e-9,
    ignore_zero_demands: bool = False,
    target: Literal["2.2", "2.3"] = "2.2",
) -> SemanticDiff:
    """Parse two INP texts under ``target`` and compute their semantic diff."""
    old_res = parse_inp(old_text, target=target)
    new_res = parse_inp(new_text, target=target)
    parse_errors_old = sum(1 for i in old_res.issues if i.severity == "error")
    parse_errors_new = sum(1 for i in new_res.issues if i.severity == "error")
    return diff_networks(
        old_res.network,
        new_res.network,
        old_label=old_label,
        new_label=new_label,
        float_tol=float_tol,
        ignore_zero_demands=ignore_zero_demands,
        parse_errors_old=parse_errors_old,
        parse_errors_new=parse_errors_new,
    )


def diff_files(
    old_path: str | Path,
    new_path: str | Path,
    *,
    float_tol: float = 1e-9,
    ignore_zero_demands: bool = False,
    declared_encoding: str | None = None,
    target: Literal["2.2", "2.3"] = "2.2",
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
        target=target,
    )
