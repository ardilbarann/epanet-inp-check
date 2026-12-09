"""Canonical water distribution network model.

Solver-independent representation produced by the INP parser, consumed by the
INP writer, validation engine, compatibility checker, and semantic diff engine.

Fidelity rules:
- Element IDs are preserved verbatim (case-sensitive strings).
- Numeric values are stored in the model's native unit system (see
  ``epanet_inp_check.units``); no silent conversion occurs inside this model.
- Sections not modelled semantically are preserved verbatim in
  ``unparsed_sections`` and re-emitted on export.
- ``OPTIONS`` and ``TIMES`` keep their raw lines authoritative; typed fields
  and helper functions project read-only views from them.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from epanet_inp_check.epanet_tokens import (
    DEMAND_MODEL_DDA,
    DEMAND_SUB_MODEL,
    EPANET_SEPARATORS,
    HEADLOSS_HAZEN_WILLIAMS,
    LINK_STATUS_CLOSED,
    LINK_STATUS_OPEN,
    OPTION_DEMAND,
    OPTION_FLOW_UNITS,
    OPTION_HEADLOSS,
    OPTION_SPECIFIC_GRAVITY,
    TIME_DURATION,
    TIME_HYDRAULIC,
    TIME_REPORT,
    TIME_SETTINGS_WITH_DESCRIPTIVE_WORD,
    TIME_SETTINGS_WITH_SUB_KEYWORD,
    TIME_SUB_TIMESTEP,
    TOKEN_REGISTRY,
    any_quoted_token_abuts_text,
    canonical,
    epanet_option_tokens,
    resolve_last,
)
from epanet_inp_check.units import (
    FlowUnits,
    PressureOption,
    PressureSemantics,
    UnitSystem,
    keyword_of,
    pressure_semantics,
    resolve,
    resolve_pressure_option,
)

if TYPE_CHECKING:
    from epanet_inp_check.epanet_dialect import FlowUnitsSource

#: Reject NaN and infinite float values on every canonical model class.
FINITE_ONLY = ConfigDict(allow_inf_nan=False)

_EPANET_SPLIT_RE = re.compile(r"[ \t\r]+")


def _epanet_split(line: str) -> list[str]:
    """Split a line on EPANET's in-line separators (space, tab, CR) only."""
    stripped = line.strip(" \t\r")
    if not stripped:
        return []
    return _EPANET_SPLIT_RE.split(stripped)


class Junction(BaseModel):
    model_config = FINITE_ONLY

    id: str
    elevation: float
    base_demand: float | None = None
    demand_pattern: str | None = None


class Reservoir(BaseModel):
    model_config = FINITE_ONLY

    id: str
    head: float
    head_pattern: str | None = None


class Tank(BaseModel):
    model_config = FINITE_ONLY

    id: str
    elevation: float
    init_level: float
    min_level: float
    max_level: float
    diameter: float
    min_volume: float = 0.0
    volume_curve: str | None = None
    overflow: bool = False


class Pipe(BaseModel):
    model_config = FINITE_ONLY

    id: str
    start_node: str
    end_node: str
    length: float
    diameter: float
    roughness: float
    minor_loss: float = 0.0
    initial_status: str = LINK_STATUS_OPEN


class Pump(BaseModel):
    model_config = FINITE_ONLY

    id: str
    start_node: str
    end_node: str
    head_curve: str | None = None
    power: float | None = None
    speed: float | None = None
    speed_pattern: str | None = None


class Valve(BaseModel):
    model_config = FINITE_ONLY

    id: str
    start_node: str
    end_node: str
    diameter: float
    valve_type: str  # canonical valve_type spelling (or "PCV" for EPANET 2.3)
    setting: str  # numeric for most types, curve ID for GPV — kept as raw token
    minor_loss: float = 0.0
    valve_curve: str | None = None  # optional 8th column in EPANET 2.3 (e.g. PCV curve)


class DemandCategory(BaseModel):
    model_config = FINITE_ONLY

    junction_id: str
    base_demand: float
    pattern: str | None = None
    category: str | None = None


DemandSource = Literal["column", "categories"]


class EffectiveDemand(NamedTuple):
    """Static base demand resolved for one junction.

    ``basis`` is a base value in the model's demand unit (before pattern
    multipliers or global demand multipliers). ``None`` under ``"column"``
    means the junction row omitted the demand column. ``source="categories"``
    means ``[DEMANDS]`` rows govern (replacing the junction column);
    ``source="column"`` means the ``[JUNCTIONS]`` line governs alone.
    """

    basis: float | None
    source: DemandSource


class Pattern(BaseModel):
    model_config = FINITE_ONLY

    id: str
    multipliers: list[float] = Field(default_factory=list)


class Curve(BaseModel):
    model_config = FINITE_ONLY

    id: str
    points: list[tuple[float, float]] = Field(default_factory=list)


_TIME_HMS = re.compile(r"^(\d+):(\d{1,2})(?::(\d{1,2}))?$")

_TIME_UNIT_SECONDS = dict(
    zip(TOKEN_REGISTRY["time_unit"].keywords(), (1.0, 60.0, 3600.0, 86400.0), strict=True)
)


def parse_time_value(value: str) -> float | None:
    """Parse an EPANET time value (``'24'``, ``'24:00'``, ``'1:30:15'``, ``'2 DAYS'``)
    into seconds. Returns ``None`` for clock times or unparseable strings.
    """
    from epanet_inp_check.epanet_text import check_time_value, time_value_seconds

    if check_time_value(value) is None:
        return float(time_value_seconds(value))
    return time_value_product(value)


def time_value_product(value: str) -> float | None:
    """Parse a time value as float multiplication of its numeric value and unit."""
    v = value.strip().upper()
    m = _TIME_HMS.match(v)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        return h * 3600.0 + mi * 60.0 + s
    parts = v.split()
    try:
        num = float(parts[0])
    except (ValueError, IndexError):
        return None
    if len(parts) == 1:
        return num * 3600.0
    if resolve("clock_meridiem", parts[1]) is not None:
        return None
    unit = keyword_of("time_unit", parts[1])
    return None if unit is None else num * _TIME_UNIT_SECONDS[unit]


def _time_key(text: str) -> tuple[str, str | None, int] | None:
    """Resolve a ``[TIMES]`` line or key into ``(setting, sub_keyword, key_token_count)``."""
    parts = text.strip().upper().split()
    if not parts:
        return None
    setting = keyword_of("time_setting", parts[0])
    if setting is None:
        return None
    if setting not in TIME_SETTINGS_WITH_DESCRIPTIVE_WORD:
        return (setting, None, 1)
    if len(parts) < 2:
        return None if setting in TIME_SETTINGS_WITH_SUB_KEYWORD else (setting, None, 1)
    sub = keyword_of("time_sub_keyword", parts[1])
    if setting in TIME_SETTINGS_WITH_SUB_KEYWORD:
        return None if sub is None else (setting, sub, 2)
    return (setting, None, 1 if parts[1][:1].isdigit() else 2)


class TimesBlock(BaseModel):
    """``[TIMES]`` section. Raw lines are authoritative for round-trip fidelity."""

    raw_lines: list[str] = Field(default_factory=list)

    def get_raw(self, key: str) -> str | None:
        """Return the value of the last ``[TIMES]`` line matching ``key``."""
        wanted = _time_key(key)
        if wanted is None:
            return None
        found: str | None = None
        for line in self.raw_lines:
            resolved = _time_key(line)
            if resolved is None or resolved[:2] != wanted[:2]:
                continue
            found = " ".join(line.split()[resolved[2] :])
        return found

    def duration_seconds(self) -> float:
        raw = self.get_raw(TIME_DURATION)
        if raw is None:
            return 0.0
        return parse_time_value(raw) or 0.0

    def hydraulic_timestep_seconds(self) -> float | None:
        raw = self.get_raw(TIME_HYDRAULIC)
        return parse_time_value(raw) if raw else None

    def report_timestep_seconds(self) -> float | None:
        raw = self.get_raw(f"{TIME_REPORT} {TIME_SUB_TIMESTEP}")
        return parse_time_value(raw) if raw else None


class OptionsBlock(BaseModel):
    """``[OPTIONS]`` section. Raw lines are authoritative; typed fields are derived views."""

    raw_lines: list[str] = Field(default_factory=list)
    flow_units: FlowUnits = FlowUnits.GPM
    headloss_formula: str = HEADLOSS_HAZEN_WILLIAMS
    declared_pressure_option: PressureOption | None = None
    invalid_pressure_token: str | None = None

    @property
    def pressure_semantics(self) -> PressureSemantics:
        """Declared pressure option + flow units resolved into EPANET 2.2 output units."""
        return pressure_semantics(self.flow_units, self.declared_pressure_option)

    @property
    def unit_system(self) -> UnitSystem:
        return self.flow_units.system

    @property
    def flow_units_source(self) -> FlowUnitsSource:
        """Provenance of ``flow_units`` (declared, engine default, or unrecognised)."""
        from epanet_inp_check.epanet_dialect import flow_units_source

        return flow_units_source(self.raw_lines)


def refresh_options_typed_fields(options: OptionsBlock) -> None:
    """Re-derive typed ``OptionsBlock`` fields from ``options.raw_lines``.

    Duplicate declarations follow EPANET's last-wins policy; absent declarations
    fall back to EPANET's defaults (``GPM``, ``H-W``).
    """
    flow_tokens: list[str] = []
    headloss_tokens: list[str] = []
    for line in options.raw_lines:
        up = [tok.upper() for tok in _epanet_split(line)]
        if len(up) < 2:
            continue
        option = keyword_of("option_keyword", up[0])
        if option == OPTION_FLOW_UNITS:
            flow_tokens.append(up[1])
        elif option == OPTION_HEADLOSS:
            headloss_tokens.append(up[1])
    flow = resolve_last("flow_units", flow_tokens)
    options.flow_units = FlowUnits(flow.export_spelling) if flow else FlowUnits.GPM
    headloss = resolve_last("headloss_formula", headloss_tokens)
    options.headloss_formula = headloss.export_spelling if headloss else HEADLOSS_HAZEN_WILLIAMS
    (
        options.declared_pressure_option,
        options.invalid_pressure_token,
    ) = resolve_pressure_option(options.raw_lines)


DEFAULT_SPECIFIC_GRAVITY = 1.0


class UnreadableSpecificGravity(ValueError):
    """``[OPTIONS] SPECIFIC GRAVITY`` holds a value that cannot be read as a finite float."""

    def __init__(self, token: str):
        super().__init__(f"unreadable [OPTIONS] SPECIFIC GRAVITY value {token!r}")
        self.token = token


class UnbalancedQuotedToken(UnreadableSpecificGravity):
    """An unterminated quote on a short ``SPECIFIC GRAVITY`` line."""

    def __init__(self, line: str):
        super().__init__(line)


def specific_gravity_of(options: OptionsBlock) -> float:
    """Return the effective ``[OPTIONS] SPECIFIC GRAVITY`` value from raw lines.

    EPANET 2.2 matches the first token by prefix (``SPEC``) and reads the value
    from the third token (``Tok[2]``); two-token lines such as ``Specific 0.8``
    are accepted and ignored by the engine. Duplicate declarations are last-wins.
    """
    chosen: str | None = None
    for raw in options.raw_lines:
        parts, unterminated = epanet_option_tokens(raw)
        if len(parts) >= 3 and keyword_of("option_keyword", parts[0].upper()) == (
            OPTION_SPECIFIC_GRAVITY
        ):
            chosen = parts[2]
            continue
        if not unterminated:
            continue
        bare = raw.split(";", 1)[0].replace('"', "").split()
        if bare and keyword_of("option_keyword", bare[0].upper()) == OPTION_SPECIFIC_GRAVITY:
            raise UnbalancedQuotedToken(raw.split(";", 1)[0].strip())
    if chosen is None:
        return DEFAULT_SPECIFIC_GRAVITY
    try:
        value = float(chosen)
    except ValueError as exc:
        raise UnreadableSpecificGravity(chosen) from exc
    if not math.isfinite(value):
        raise UnreadableSpecificGravity(chosen)
    return value


class EffectiveEngineOptions(NamedTuple):
    """Read-only summary of demand model, demand multiplier, and headloss formula."""

    demand_model: str | None
    demand_model_declared: bool
    demand_multiplier: float | None
    demand_multiplier_declared: bool
    headloss_formula: str | None
    headloss_formula_declared: bool


DEFAULT_DEMAND_MODEL = DEMAND_MODEL_DDA
DEFAULT_DEMAND_MULTIPLIER = 1.0

_PLAIN_DECIMAL = re.compile(r"^\+?(\d+(\.\d*)?|\.\d+)$")


def _first_token_is_quoted(raw: str) -> bool:
    line = raw.split(";", 1)[0]
    index = 0
    while index < len(line) and line[index] in EPANET_SEPARATORS:
        index += 1
    return index < len(line) and line[index] == '"'


def effective_engine_options(options: OptionsBlock) -> EffectiveEngineOptions:
    """Resolve demand model, demand multiplier, and headloss formula using EPANET 2.2 rules.

    Hazardous quoting shapes (unterminated quotes, abutted quotes, or quoted first
    tokens) fail closed to ``None`` with ``*_declared=True`` rather than guessing.
    """
    model: str | None = DEFAULT_DEMAND_MODEL
    model_declared = False
    multiplier: float | None = DEFAULT_DEMAND_MULTIPLIER
    multiplier_declared = False
    headloss: str | None = HEADLOSS_HAZEN_WILLIAMS
    headloss_declared = False
    demand_poisoned = False
    headloss_poisoned = False
    for raw in options.raw_lines:
        parts, unterminated = epanet_option_tokens(raw)
        abutted = any_quoted_token_abuts_text(raw)
        first_quoted = _first_token_is_quoted(raw)
        hazardous = unterminated or abutted or first_quoted
        keyword = keyword_of("option_keyword", parts[0].upper()) if parts else None
        bare_keyword = None
        if hazardous:
            bare = raw.split(";", 1)[0].replace('"', "").split()
            bare_keyword = keyword_of("option_keyword", bare[0].upper()) if bare else None

        if keyword == OPTION_HEADLOSS or (hazardous and bare_keyword == OPTION_HEADLOSS):
            if hazardous:
                headloss, headloss_declared = None, True
                headloss_poisoned = True
            elif not headloss_poisoned and len(parts) >= 2:
                headloss_declared = True
                headloss = canonical("headloss_formula", parts[1].upper())
            continue

        could_be_demand = keyword == OPTION_DEMAND or (
            hazardous and bare_keyword == OPTION_DEMAND
        )
        if not could_be_demand:
            continue
        if abutted or first_quoted or (unterminated and len(parts) < 3):
            model, model_declared = None, True
            multiplier, multiplier_declared = None, True
            demand_poisoned = True
            continue
        if demand_poisoned or len(parts) < 3:
            continue
        if keyword_of("demand_option_sub_keyword", parts[1].upper()) == DEMAND_SUB_MODEL:
            model_declared = True
            model = canonical("demand_model_value", parts[2].upper())
        else:
            multiplier_declared = True
            multiplier = float(parts[2]) if _PLAIN_DECIMAL.match(parts[2]) else None
    return EffectiveEngineOptions(
        demand_model=model,
        demand_model_declared=model_declared,
        demand_multiplier=multiplier,
        demand_multiplier_declared=multiplier_declared,
        headloss_formula=headloss,
        headloss_formula_declared=headloss_declared,
    )


class CoordinateSystem(BaseModel):
    """Optional projected coordinate reference system metadata for dimensioned networks."""

    model_config = FINITE_ONLY

    epsg: int
    name: str
    linear_unit: str  # "m" | "ft"
    source_epsg: int
    source_name: str
    transformed: bool
    axis_order: str = "easting,northing"
    scale_distortion: float = 0.0


class Network(BaseModel):
    model_config = FINITE_ONLY

    title: list[str] = Field(default_factory=list)
    junctions: dict[str, Junction] = Field(default_factory=dict)
    reservoirs: dict[str, Reservoir] = Field(default_factory=dict)
    tanks: dict[str, Tank] = Field(default_factory=dict)
    pipes: dict[str, Pipe] = Field(default_factory=dict)
    pumps: dict[str, Pump] = Field(default_factory=dict)
    valves: dict[str, Valve] = Field(default_factory=dict)
    demands: list[DemandCategory] = Field(default_factory=list)
    patterns: dict[str, Pattern] = Field(default_factory=dict)
    curves: dict[str, Curve] = Field(default_factory=dict)
    initial_status: dict[str, str] = Field(default_factory=dict)
    coordinates: dict[str, tuple[float, float]] = Field(default_factory=dict)
    vertices: dict[str, list[tuple[float, float]]] = Field(default_factory=dict)
    crs: CoordinateSystem | None = None
    options: OptionsBlock = Field(default_factory=OptionsBlock)
    times: TimesBlock = Field(default_factory=TimesBlock)
    unparsed_sections: dict[str, list[str]] = Field(default_factory=dict)
    trailing_lines: list[str] = Field(default_factory=list)

    def node_ids(self) -> list[str]:
        return [*self.junctions, *self.reservoirs, *self.tanks]

    def link_ids(self) -> list[str]:
        return [*self.pipes, *self.pumps, *self.valves]

    def node_kind(self, node_id: str) -> str | None:
        if node_id in self.junctions:
            return "junction"
        if node_id in self.reservoirs:
            return "reservoir"
        if node_id in self.tanks:
            return "tank"
        return None

    def link_kind(self, link_id: str) -> str | None:
        if link_id in self.pipes:
            return "pipe"
        if link_id in self.pumps:
            return "pump"
        if link_id in self.valves:
            return "valve"
        return None

    def get_link(self, link_id: str) -> Pipe | Pump | Valve | None:
        return self.pipes.get(link_id) or self.pumps.get(link_id) or self.valves.get(link_id)

    def get_node(self, node_id: str) -> Junction | Reservoir | Tank | None:
        return (
            self.junctions.get(node_id) or self.reservoirs.get(node_id) or self.tanks.get(node_id)
        )

    def effective_link_status(self, link_id: str) -> str | None:
        """Return the effective binary initial status (``OPEN``/``CLOSED``/``CV``) or ``None``.

        ``[STATUS]`` overrides ``[PIPES]`` column status in EPANET. Multi-token
        range entries or numeric settings return ``None`` rather than guessing.
        """
        if self.get_link(link_id) is None:
            return None
        override = self.initial_status.get(link_id)
        if override is not None:
            tokens = override.split()
            if len(tokens) != 1:
                return None
            status = canonical("link_status", tokens[0])
            if status in (LINK_STATUS_OPEN, LINK_STATUS_CLOSED):
                return status
            return None
        pipe = self.pipes.get(link_id)
        return pipe.initial_status if pipe is not None else None

    def effective_demands(self) -> dict[str, EffectiveDemand]:
        """Resolve each junction's static base demand following EPANET's ``[DEMANDS]`` rule.

        Whenever a junction has ``[DEMANDS]`` entries, the sum of those entries
        replaces the ``[JUNCTIONS]`` demand column. Lines starting with ``MULT*``
        (EPANET's global multiplier keyword) are excluded from nodal sums.
        """
        keyword = TOKEN_REGISTRY["demands_keyword"]
        multiplier_ids = {
            d.junction_id for d in self.demands if keyword.resolve(d.junction_id) is not None
        }
        rows_by_junction: dict[str, list[float]] = {}
        for row in self.demands:
            if row.junction_id in multiplier_ids:
                continue
            rows_by_junction.setdefault(row.junction_id, []).append(row.base_demand)
        resolved: dict[str, EffectiveDemand] = {}
        for junction_id, junction in self.junctions.items():
            rows = rows_by_junction.get(junction_id)
            if rows:
                resolved[junction_id] = EffectiveDemand(sum(rows), "categories")
            else:
                resolved[junction_id] = EffectiveDemand(junction.base_demand, "column")
        return resolved

    def effective_demand(self, junction_id: str) -> EffectiveDemand | None:
        """Return the static demand basis for one junction, or ``None`` if absent."""
        return self.effective_demands().get(junction_id)

    @property
    def coordinates_are_dimensioned(self) -> bool:
        """True when coordinate distances share the model's length unit within scale tolerance."""
        from epanet_inp_check.epanet_dialect import FlowUnitsSource
        from epanet_inp_check.units import MAX_DIMENSIONED_DISTORTION, unit_for

        return (
            self.crs is not None
            and self.options.flow_units_source is not FlowUnitsSource.UNRECOGNISED
            and self.crs.linear_unit == unit_for("length", self.options.flow_units)
            and self.crs.scale_distortion <= MAX_DIMENSIONED_DISTORTION
        )

    def counts(self) -> dict[str, int]:
        return {
            "junctions": len(self.junctions),
            "reservoirs": len(self.reservoirs),
            "tanks": len(self.tanks),
            "pipes": len(self.pipes),
            "pumps": len(self.pumps),
            "valves": len(self.valves),
        }


# --- Non-finite number detection ----------------------------------------------

Location = tuple[str | int, ...]


def _all_finite(value: object) -> bool:
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is str or type(value) is int or type(value) is bool or value is None:
        return True
    if type(value) is dict:
        return all(_all_finite(item) for item in value.values())
    if type(value) is list or type(value) is tuple:
        return all(_all_finite(item) for item in value)
    if isinstance(value, BaseModel):
        return all(_all_finite(item) for item in value.__dict__.values())
    return True


def _locate(value: object, path: Location, found: list[Location], limit: int) -> None:
    if len(found) >= limit:
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            found.append(path)
    elif isinstance(value, dict):
        for key, item in value.items():
            _locate(item, (*path, key), found, limit)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _locate(item, (*path, index), found, limit)
    elif isinstance(value, BaseModel):
        for name, item in value.__dict__.items():
            _locate(item, (*path, name), found, limit)


def non_finite_locations(value: object, limit: int = 5) -> list[Location]:
    """Return up to ``limit`` paths inside ``value`` holding NaN or infinite floats."""
    if _all_finite(value):
        return []
    found: list[Location] = []
    _locate(value, (), found, limit)
    return found


def format_location(location: Location) -> str:
    return " › ".join(str(part) for part in location)


class NonFiniteValue(ValueError):
    """Raised when a model contains a NaN or infinite floating-point value."""

    def __init__(
        self, locations: list[Location], *, part: Literal["model", "display"] = "model"
    ) -> None:
        super().__init__(f"not a finite number ({part}) at {format_location(locations[0])}")
        self.locations = locations
        self.part = part


def refuse_non_finite(value: object) -> None:
    """Raise ``NonFiniteValue`` if ``value`` holds any non-finite float."""
    locations = non_finite_locations(value)
    if locations:
        raise NonFiniteValue(locations)
