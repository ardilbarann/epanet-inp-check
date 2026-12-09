"""Explicit unit and dimension model for EPANET hydraulic networks.

Values in the canonical network model are stored in the model's native unit
system (determined by ``[OPTIONS] UNITS``); nothing is converted silently.
Where EPANET defines its own internal conversion constants (psi per foot of
head, horsepower, kPa per psi), this module uses EPANET's constants so unit
conversions match solver outputs.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from epanet_inp_check.epanet_tokens import (
    END_SECTION,
    EPANET_SEPARATORS,
    FLOW_UNIT_SI_ALIAS,
    HEADLOSS_CHEZY_MANNING,
    HEADLOSS_DARCY_WEISBACH,
    HEADLOSS_HAZEN_WILLIAMS,
    LINK_STATUS_CHECK_VALVE,
    LINK_STATUS_CLOSED,
    LINK_STATUS_OPEN,
    OPTION_FLOW_UNITS,
    OPTION_HEADLOSS,
    OPTION_PRESSURE,
    PARSED_SECTIONS,
    PUMP_HEAD_CURVE,
    PUMP_POWER,
    PUMP_SPEED,
    PUMP_SPEED_PATTERN,
    RECOGNISERS,
    TANK_OVERFLOW_NO,
    TANK_OVERFLOW_YES,
    TIME_DURATION,
    TIME_HYDRAULIC,
    TIME_REPORT,
    TIME_SETTINGS_WITH_DESCRIPTIVE_WORD,
    TIME_SETTINGS_WITH_SUB_KEYWORD,
    TIME_SUB_TIMESTEP,
    TOKEN_REGISTRY,
    VALVE_TYPE_FCV,
    VALVE_TYPE_PBV,
    VALVE_TYPE_PRV,
    VALVE_TYPE_PSV,
    VALVE_TYPE_TCV,
    DuplicatePolicy,
    MatchRule,
    RoundTrip,
    Support,
    Token,
    TokenFamily,
    canonical,
    epanet_match,
    epanet_option_tokens,
    first_quoted_token_abuts_text,
    is_known_section,
    is_parsed_section,
    keyword_of,
    resolve,
    resolve_last,
)
from epanet_inp_check.epanet_tokens import section_name as epanet_section_name

__all__ = [
    "END_SECTION",
    "FLOW_TO_M3S",
    "FLOW_UNIT_SI_ALIAS",
    "HEADLOSS_CHEZY_MANNING",
    "HEADLOSS_DARCY_WEISBACH",
    "HEADLOSS_HAZEN_WILLIAMS",
    "KPA_PER_M_WATER",
    "KPA_PER_PSI",
    "KW_PER_HP",
    "LINK_STATUS_CHECK_VALVE",
    "LINK_STATUS_CLOSED",
    "LINK_STATUS_OPEN",
    "MAX_DIMENSIONED_DISTORTION",
    "OPTION_FLOW_UNITS",
    "OPTION_HEADLOSS",
    "OPTION_PRESSURE",
    "PARSED_SECTIONS",
    "PRESSURE_OPTION_SYMBOL",
    "PSI_PER_FT",
    "PUMP_HEAD_CURVE",
    "PUMP_POWER",
    "PUMP_SPEED",
    "PUMP_SPEED_PATTERN",
    "QUANTITY_UNITS",
    "RECOGNISERS",
    "TANK_OVERFLOW_NO",
    "TANK_OVERFLOW_YES",
    "TIME_DURATION",
    "TIME_HYDRAULIC",
    "TIME_REPORT",
    "TIME_SETTINGS_WITH_DESCRIPTIVE_WORD",
    "TIME_SETTINGS_WITH_SUB_KEYWORD",
    "TIME_SUB_TIMESTEP",
    "TOKEN_REGISTRY",
    "DeclaredPressure",
    "DuplicatePolicy",
    "FlowUnits",
    "MatchRule",
    "PressureOption",
    "PressureOptionEffect",
    "PressureSemantics",
    "RoundTrip",
    "Support",
    "Token",
    "TokenFamily",
    "UnitSystem",
    "canonical",
    "convert_flow",
    "convert_length",
    "declared_pressure",
    "engine_pressure_unit",
    "epanet_match",
    "epanet_section_name",
    "is_known_section",
    "is_parsed_section",
    "keyword_of",
    "m_to_psi",
    "parse_pressure_option",
    "pressure_line_not_modelled",
    "pressure_line_rejected_token",
    "pressure_semantics",
    "psi_to_m",
    "resolve",
    "resolve_last",
    "resolve_pressure_option",
    "unit_for",
    "valve_setting_unit",
]

# --- Exact primitives ---------------------------------------------------------
FT_PER_M = 1 / 0.3048
M_PER_FT = 0.3048
MM_PER_IN = 25.4
L_PER_US_GAL = 3.785411784
L_PER_IMP_GAL = 4.54609
FT3_PER_ACRE_FT = 43560.0
M3_PER_FT3 = M_PER_FT**3

# EPANET 2.2 internal unit constants (matching EPANET 2.2 initunits).
PSI_PER_FT = 0.4333
KW_PER_HP = 0.7457
KPA_PER_PSI = 6.895
KPA_PER_M_WATER = KPA_PER_PSI * PSI_PER_FT / M_PER_FT


class UnitSystem(StrEnum):
    US = "US"
    SI = "SI"


class FlowUnits(StrEnum):
    """EPANET flow units ordered by EPANET toolkit codes 0..9."""

    CFS = "CFS"  # cubic feet / second
    GPM = "GPM"  # US gallons / minute
    MGD = "MGD"  # million US gallons / day
    IMGD = "IMGD"  # million imperial gallons / day
    AFD = "AFD"  # acre-feet / day
    LPS = "LPS"  # litres / second
    LPM = "LPM"  # litres / minute
    MLD = "MLD"  # megalitres / day
    CMH = "CMH"  # cubic metres / hour
    CMD = "CMD"  # cubic metres / day

    @property
    def epanet_code(self) -> int:
        return list(FlowUnits).index(self)

    @classmethod
    def from_epanet_code(cls, code: int) -> FlowUnits:
        return list(cls)[code]

    @property
    def system(self) -> UnitSystem:
        return UnitSystem.US if self.epanet_code <= 4 else UnitSystem.SI


#: Cubic metres per second per unit of each EPANET flow unit.
FLOW_TO_M3S: dict[FlowUnits, float] = {
    FlowUnits.CFS: M3_PER_FT3,
    FlowUnits.GPM: L_PER_US_GAL / 1000.0 / 60.0,
    FlowUnits.MGD: 1e6 * L_PER_US_GAL / 1000.0 / 86400.0,
    FlowUnits.IMGD: 1e6 * L_PER_IMP_GAL / 1000.0 / 86400.0,
    FlowUnits.AFD: FT3_PER_ACRE_FT * M3_PER_FT3 / 86400.0,
    FlowUnits.LPS: 1e-3,
    FlowUnits.LPM: 1e-3 / 60.0,
    FlowUnits.MLD: 1e3 / 86400.0,
    FlowUnits.CMH: 1.0 / 3600.0,
    FlowUnits.CMD: 1.0 / 86400.0,
}


def convert_flow(value: float, from_u: FlowUnits, to_u: FlowUnits) -> float:
    return value * FLOW_TO_M3S[from_u] / FLOW_TO_M3S[to_u]


#: Native unit symbols for each hydraulic quantity in US and SI unit systems.
QUANTITY_UNITS: dict[str, dict[UnitSystem, str]] = {
    "elevation": {UnitSystem.US: "ft", UnitSystem.SI: "m"},
    "head": {UnitSystem.US: "ft", UnitSystem.SI: "m"},
    "pressure": {UnitSystem.US: "psi", UnitSystem.SI: "m"},
    "length": {UnitSystem.US: "ft", UnitSystem.SI: "m"},
    "diameter": {UnitSystem.US: "in", UnitSystem.SI: "mm"},
    "tank_diameter": {UnitSystem.US: "ft", UnitSystem.SI: "m"},
    "level": {UnitSystem.US: "ft", UnitSystem.SI: "m"},
    "velocity": {UnitSystem.US: "ft/s", UnitSystem.SI: "m/s"},
    "headloss": {UnitSystem.US: "ft", UnitSystem.SI: "m"},
    "headloss_gradient": {UnitSystem.US: "ft/kft", UnitSystem.SI: "m/km"},
    "power": {UnitSystem.US: "hp", UnitSystem.SI: "kW"},
    "volume": {UnitSystem.US: "ft³", UnitSystem.SI: "m³"},
    "minor_loss": {UnitSystem.US: "", UnitSystem.SI: ""},
    "roughness": {UnitSystem.US: "", UnitSystem.SI: ""},
    "dw_roughness": {UnitSystem.US: "millift", UnitSystem.SI: "mm"},
    "demand": {UnitSystem.US: "", UnitSystem.SI: ""},
    "flow": {UnitSystem.US: "", UnitSystem.SI: ""},
}


# --- Nodal pressure semantics in EPANET 2.2 -----------------------------------
# Under EPANET 2.2 (measured over all 10 flow units x {absent, PSI, KPA, METERS}):
#   - US flow units -> always psi; any [OPTIONS] PRESSURE line is accepted and ignored.
#   - SI flow units -> kPa iff PRESSURE KPA; otherwise metres (PRESSURE PSI is coerced to metres).


class PressureOption(StrEnum):
    """The three ``[OPTIONS] PRESSURE`` keywords accepted by EPANET 2.2."""

    PSI = "PSI"
    KPA = "KPA"
    METERS = "METERS"


class PressureOptionEffect(StrEnum):
    """How a declared ``[OPTIONS] PRESSURE`` affects EPANET 2.2 solver output."""

    ABSENT = "absent"
    EFFECTIVE = "effective"
    IGNORED_AGREES = "ignored_agrees"
    IGNORED_CONFLICTS = "ignored_conflicts"


PRESSURE_OPTION_SYMBOL: dict[PressureOption, str] = {
    PressureOption.PSI: "psi",
    PressureOption.KPA: "kPa",
    PressureOption.METERS: "m",
}


def parse_pressure_option(token: str) -> PressureOption | None:
    """Resolve an ``[OPTIONS] PRESSURE`` value token using EPANET prefix matching."""
    entry = resolve("pressure_units", token)
    return PressureOption(entry.keyword) if entry else None


def _is_pressure_sub_option(token: str) -> bool:
    """Return True for a ``PRESSURE`` sub-option such as ``PRESSURE EXPONENT``."""
    return resolve("pressure_sub_option", token) is not None


def _is_pressure_option_line(first_token: str) -> bool:
    entry = resolve("option_keyword", first_token)
    return entry is not None and entry.keyword == OPTION_PRESSURE


def _pressure_declaration_token(line: str) -> str | None:
    """Extract the pressure unit token EPANET 2.2 reads from an ``[OPTIONS]`` line."""
    if first_quoted_token_abuts_text(line):
        return None
    parts, _unterminated = epanet_option_tokens(line)
    if len(parts) < 2 or not _is_pressure_option_line(parts[0].upper()):
        return None
    token = parts[1].upper()
    if _is_pressure_sub_option(token):
        return None
    return token


def pressure_line_rejected_token(line: str) -> str | None:
    """Return the offending unit token if EPANET 2.2 rejects this ``PRESSURE`` line."""
    token = _pressure_declaration_token(line)
    if token is None:
        return None
    return None if parse_pressure_option(token) else token


def resolve_pressure_option(
    option_lines: Iterable[str],
) -> tuple[PressureOption | None, str | None]:
    """Resolve ``[OPTIONS]`` lines into ``(effective_declared_option, first_rejected_token)``.

    EPANET 2.2 applies the **last** valid ``PRESSURE`` declaration, while any
    invalid pressure unit token anywhere in ``[OPTIONS]`` aborts the file.
    """
    declared: PressureOption | None = None
    rejected: str | None = None
    for line in option_lines:
        token = _pressure_declaration_token(line)
        if token is None:
            continue
        option = parse_pressure_option(token)
        if option is None:
            if rejected is None:
                rejected = token
        else:
            declared = option
    return declared, rejected


def pressure_line_not_modelled(line: str) -> bool:
    """Return True when a ``PRESSURE`` line uses quoting or non-ASCII edge shapes
    whose EPANET 2.2 reading is not reliably determined statically."""
    text = line.split(";", 1)[0]
    bare = text.replace('"', "").split()
    if not bare or not _is_pressure_option_line(bare[0].upper()):
        return False
    if first_quoted_token_abuts_text(line) or _keeps_last_word_quoted(text):
        return True
    tokens, _ = epanet_option_tokens(line)
    if not tokens or ('"' in text and len(tokens) < 2):
        return True
    head = tokens[:2]
    if not all(token.isascii() and token.isprintable() for token in head):
        return True
    return not _is_pressure_option_line(head[0].upper())


def _keeps_last_word_quoted(text: str) -> bool:
    stripped = text.lstrip(EPANET_SEPARATORS)
    if not stripped.startswith('"'):
        return False
    inner, closed, after = stripped[1:].partition('"')
    if not closed or any(char in EPANET_SEPARATORS for char in inner):
        return False
    if not after or after[0] not in EPANET_SEPARATORS:
        return False
    rest = after.strip(EPANET_SEPARATORS)
    return rest.startswith('"') and not any(char in EPANET_SEPARATORS for char in rest)


@dataclass(frozen=True)
class DeclaredPressure:
    """Resolved ``[OPTIONS] PRESSURE`` declaration and whether it is statically determined."""

    option: PressureOption | None
    determined: bool


def declared_pressure(option_lines: Iterable[str]) -> DeclaredPressure:
    """Resolve the ``PRESSURE`` declaration from raw ``[OPTIONS]`` lines."""
    lines = list(option_lines)
    option, rejected = resolve_pressure_option(lines)
    determined = rejected is None and not any(pressure_line_not_modelled(line) for line in lines)
    return DeclaredPressure(option=option, determined=determined)


def engine_pressure_unit(flow_units: FlowUnits, declared: PressureOption | None) -> str:
    """Return the physical unit of ``EN_PRESSURE`` returned by EPANET 2.2."""
    if declared is not None and not isinstance(declared, PressureOption):
        raise TypeError(
            f"declared pressure option must be a PressureOption, got {declared!r}. "
            f"Parse the INP token with parse_pressure_option() first."
        )
    if flow_units.system is UnitSystem.US:
        return "psi"
    return "kPa" if declared is PressureOption.KPA else "m"


@dataclass(frozen=True)
class PressureSemantics:
    """Declared option, actual EPANET 2.2 engine unit, and effect classification."""

    declared_option: PressureOption | None
    engine_unit: str
    display_unit: str
    effect: PressureOptionEffect

    @property
    def is_misleading(self) -> bool:
        """True when the declaration names a unit EPANET 2.2 does not actually use."""
        return self.effect is PressureOptionEffect.IGNORED_CONFLICTS


def pressure_semantics(flow_units: FlowUnits, declared: PressureOption | None) -> PressureSemantics:
    """Combine flow units and declared ``PRESSURE`` option into full 2.2 semantics."""
    engine_unit = engine_pressure_unit(flow_units, declared)
    if declared is None:
        effect = PressureOptionEffect.ABSENT
    elif flow_units.system is UnitSystem.SI and declared in (
        PressureOption.KPA,
        PressureOption.METERS,
    ):
        effect = PressureOptionEffect.EFFECTIVE
    elif PRESSURE_OPTION_SYMBOL[declared] == engine_unit:
        effect = PressureOptionEffect.IGNORED_AGREES
    else:
        effect = PressureOptionEffect.IGNORED_CONFLICTS
    return PressureSemantics(
        declared_option=declared,
        engine_unit=engine_unit,
        display_unit=engine_unit,
        effect=effect,
    )


def unit_for(
    quantity: str, flow_units: FlowUnits, pressure_option: PressureOption | None = None
) -> str:
    """Return the native unit symbol for ``quantity`` under ``flow_units``."""
    if quantity in ("flow", "demand"):
        return flow_units.value
    if quantity == "pressure":
        return engine_pressure_unit(flow_units, pressure_option)
    entry = QUANTITY_UNITS.get(quantity)
    if entry is None:
        return ""
    return entry[flow_units.system]


_PRESSURE_SETTING_VALVES = frozenset({VALVE_TYPE_PRV, VALVE_TYPE_PSV, VALVE_TYPE_PBV})


def valve_setting_unit(
    valve_type: str, flow_units: FlowUnits, pressure: DeclaredPressure
) -> str | None:
    """Return the physical unit EPANET 2.2 uses for a valve's setting, or ``None``."""
    kind = keyword_of("valve_type", valve_type)
    if kind in _PRESSURE_SETTING_VALVES:
        if not pressure.determined:
            return None
        return engine_pressure_unit(flow_units, pressure.option)
    if kind == VALVE_TYPE_FCV:
        return flow_units.value
    if kind == VALVE_TYPE_TCV:
        return ""
    return None


# --- Length and volume conversion helpers -------------------------------------
_LENGTH_TO_M = {
    "ft": M_PER_FT,
    "m": 1.0,
    "in": MM_PER_IN / 1000.0,
    "mm": 1e-3,
    "km": 1000.0,
    "kft": 304.8,
    "millift": M_PER_FT / 1000.0,
}


def convert_length(value: float, from_u: str, to_u: str) -> float:
    return value * _LENGTH_TO_M[from_u] / _LENGTH_TO_M[to_u]


_VOLUME_TO_M3 = {
    "m3": 1.0,
    "m³": 1.0,
    "ft3": M3_PER_FT3,
    "ft³": M3_PER_FT3,
    "l": 1e-3,
    "L": 1e-3,
}


def convert_volume(value: float, from_u: str, to_u: str) -> float:
    return value * _VOLUME_TO_M3[from_u] / _VOLUME_TO_M3[to_u]


QUANTITY_DIMENSION: dict[str, str] = {
    "elevation": "length",
    "head": "length",
    "length": "length",
    "diameter": "length",
    "tank_diameter": "length",
    "level": "length",
    "volume": "volume",
    "demand": "flow",
    "flow": "flow",
    "minor_loss": "dimensionless",
    "roughness": "dimensionless",
    "dw_roughness": "length",
}

_ACCEPTED_SOURCE_UNITS: dict[str, tuple[str, ...]] = {
    "length": tuple(_LENGTH_TO_M),
    "volume": tuple(_VOLUME_TO_M3),
    "flow": tuple(u.value for u in FlowUnits),
    "dimensionless": ("", "-", "none"),
}


class IncompatibleUnitError(ValueError):
    """A declared unit does not match the target hydraulic quantity's dimension."""

    def __init__(self, quantity: str, declared: str | None, dimension: str):
        self.quantity = quantity
        self.declared = declared
        self.dimension = dimension
        self.accepted = _ACCEPTED_SOURCE_UNITS.get(dimension, ())
        super().__init__(
            f"unit {declared!r} is not a {dimension} unit, so it cannot be "
            f"mapped onto {quantity!r}; accepted: {', '.join(self.accepted) or '(none)'}"
        )


def accepted_source_units(quantity: str) -> tuple[str, ...]:
    return _ACCEPTED_SOURCE_UNITS.get(QUANTITY_DIMENSION.get(quantity, ""), ())


def convert_to_native(
    value: float, quantity: str, declared_unit: str | None, flow_units: FlowUnits
) -> float:
    """Convert ``value`` from ``declared_unit`` into the network's native unit."""
    dimension = QUANTITY_DIMENSION.get(quantity)
    if dimension is None:
        raise IncompatibleUnitError(quantity, declared_unit, "unknown")
    declared = (declared_unit or "").strip()
    if dimension == "dimensionless":
        if declared.lower() not in _ACCEPTED_SOURCE_UNITS["dimensionless"]:
            raise IncompatibleUnitError(quantity, declared_unit, dimension)
        return value
    if dimension == "flow":
        try:
            source = FlowUnits(declared.upper())
        except ValueError as exc:
            raise IncompatibleUnitError(quantity, declared_unit, dimension) from exc
        return convert_flow(value, source, flow_units)
    native = unit_for(quantity, flow_units)
    table = _LENGTH_TO_M if dimension == "length" else _VOLUME_TO_M3
    if declared not in table:
        raise IncompatibleUnitError(quantity, declared_unit, dimension)
    if dimension == "length":
        return convert_length(value, declared, native)
    return convert_volume(value, declared, native)


MEASURED_FLOW_UNITS: dict[str, str] = {
    "m3/h": "CMH",
    "m3/saat": "CMH",
    "CMH": "CMH",
    "l/s": "LPS",
    "L/s": "LPS",
    "LPS": "LPS",
    "l/min": "LPM",
    "L/min": "LPM",
    "LPM": "LPM",
    "m3/d": "CMD",
    "m3/gün": "CMD",
    "CMD": "CMD",
    "ML/d": "MLD",
    "Ml/d": "MLD",
    "MLD": "MLD",
    "m3/s": "m3/s",
    "GPM": "GPM",
    "US gpm": "GPM",
    "CFS": "CFS",
    "MGD": "MGD",
    "IMGD": "IMGD",
    "AFD": "AFD",
}
MEASURED_VOLUME_UNITS: dict[str, str] = {"m3": "m3", "l": "L", "L": "L", "ft3": "ft3"}
MEASURED_VOLUME_CODES = ("m3", "L", "ft3")


def measured_unit_key(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip(" \t")


def measured_unit_code(text: str, dimension: str) -> str | None:
    if dimension == "flow":
        table = MEASURED_FLOW_UNITS
    elif dimension == "volume":
        table = MEASURED_VOLUME_UNITS
    else:
        raise ValueError(f"measured unit dimension {dimension!r} is neither 'flow' nor 'volume'")
    return table.get(measured_unit_key(text))


def measured_to_si(value: float, unit_code: str) -> float:
    if unit_code == "m3/s":
        return value * 1.0
    if unit_code in ("m3", "L", "ft3"):
        return value * _VOLUME_TO_M3[unit_code]
    return value * FLOW_TO_M3S[FlowUnits(unit_code)]


def measured_flow_from_si(value: float, unit_code: str) -> float:
    if unit_code == "m3/s":
        return value / 1.0
    return value / FLOW_TO_M3S[FlowUnits(unit_code)]


def measured_volume_from_si(value: float, unit_code: str) -> float:
    if unit_code not in MEASURED_VOLUME_CODES:
        raise ValueError(f"{unit_code!r} is not a measured volume code")
    return value / _VOLUME_TO_M3[unit_code]


#: Maximum projection point-scale distortion allowed for dimensioned coordinate checks.
MAX_DIMENSIONED_DISTORTION = 0.002


def psi_to_m(psi: float) -> float:
    """Convert psi to metres of water head using EPANET's internal constant."""
    return psi / PSI_PER_FT * M_PER_FT


def m_to_psi(m: float) -> float:
    """Convert metres of water head to psi using EPANET's internal constant."""
    return m / M_PER_FT * PSI_PER_FT
