"""SARIF 2.1.0 serializer for ``epanet-inp-check`` reports."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import quote

from epanet_inp_check._version import __version__
from epanet_inp_check.checker import CheckReport

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
TOOL_NAME = "epanet-inp-check"
TOOL_INFO_URI = "https://github.com/ardilbarann/epanet-inp-check"

_SARIF_LEVEL: dict[str, str] = {
    "error": "error",
    "warning": "warning",
    "info": "note",
}

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:/")

_RULE_DESCRIPTIONS: dict[str, str] = {
    "E_BINARY_NUL_BYTE": "NUL byte detected in INP input",
    "E_COMPAT_23_COMMA_DECIMAL": "Locale comma decimal separator in numeric field",
    "E_COMPAT_23_FEATURE": "EPANET 2.3-only feature incompatible with EPANET 2.2",
    "E_COMPAT_23_NONPOSITIVE_ROUGHNESS": "Non-positive pipe roughness rejected by EPANET 2.3",
    "E_CURVE_MISSING": "Element references an undefined curve",
    "E_DEMAND_NODE_MISSING": "[DEMANDS] row references an undefined junction",
    "E_DUPLICATE_ID": "Duplicate node or link identifier",
    "E_ID_TOO_LONG": "Identifier exceeds EPANET encoded byte-length limit",
    "E_INP_DIALECT": "Input uses keywords from another EPANET dialect rejected by 2.2",
    "E_INP_LINE_REFUSED": "Option, time, or report line rejected by EPANET 2.2",
    "E_LINE_TOO_LONG": "Line exceeds EPANET's 1,023-byte read buffer chunk",
    "E_LINK_NODE_MISSING": "Link endpoint references an undefined node",
    "E_LINK_SELF_LOOP": "Link starts and ends at the same node",
    "E_NO_SECTIONS": "Input contains no EPANET [SECTION] headers",
    "E_NO_SOURCE": "Network has no reservoir or tank water source",
    "E_NODE_ISOLATED": "Node is not connected to any link",
    "E_NODE_UNREACHABLE": "Node has no hydraulic path to any reservoir or tank",
    "E_PARSE_ERROR": "Malformed INP line or syntax error",
    "E_PATTERN_MISSING": "Element references an undefined time pattern",
    "E_PIPE_DIAMETER_NONPOSITIVE": "Pipe diameter is zero or negative",
    "E_PIPE_LENGTH_NONPOSITIVE": "Pipe length is zero or negative",
    "E_PRESSURE_OPTION_INVALID": "[OPTIONS] PRESSURE unit is not accepted by EPANET 2.2",
    "E_PUMP_NO_PROPERTIES": "Pump defines neither a head curve nor a power rating",
    "E_QUOTED_SECTION_HEADER": "Quoted [SECTION] header shifts sections in EPANET",
    "E_SELF_LOOP": "Link starts and ends at the same node",
    "E_STATUS_LINK_MISSING": "[STATUS] references an undefined link",
    "E_STATUS_VALUE_INVALID": "[STATUS] entry has an invalid status or setting value",
    "E_TANK_INIT_OUT_OF_RANGE": "Tank initial level falls outside [min_level, max_level]",
    "E_TANK_LEVELS_INVERTED": "Tank minimum level exceeds maximum level",
    "E_TOKEN_TOO_LONG": "Token exceeds portable byte-length limit",
    "E_UNKNOWN_PIPE_STATUS": "Unrecognised initial pipe status token",
    "E_UNKNOWN_SECTION": "Unrecognised [SECTION] header rejected by EPANET",
    "E_UNWRITABLE_TEXT": "Text value interpreted differently by EPANET and standard parsers",
    "I_ENCODING_DETECTED_CP1254": "Non-UTF-8 input decoded as CP1254 (Windows Turkish)",
    "I_NEGATIVE_DEMAND": "Junction has negative demand basis (treated as inflow)",
    "I_PRESSURE_OPTION_NOT_EFFECTIVE": "[OPTIONS] PRESSURE has no effect under these flow units",
    "W_COMPAT_23_DEPRECATED": "Directive deprecated when migrating to EPANET 2.3",
    "W_COMPAT_23_FEATURE": "Behavioural difference between EPANET 2.2 and EPANET 2.3",
    "W_DEMANDS_MULTIPLY_KEYWORD": "[DEMANDS] MULT* token sets global demand multiplier",
    "W_DEMAND_DOUBLE_DEFINITION": "Junction defines demand in both [JUNCTIONS] and [DEMANDS]",
    "W_DUPLICATE_COORDINATES": "Multiple nodes share identical coordinates",
    "W_ELEVATION_OUTLIER": "Junction elevation is a statistical outlier",
    "W_INP_DIALECT": "Input uses keywords from another EPANET dialect",
    "W_INP_LINE_NOT_APPLIED": "Line accepted silently by EPANET 2.2 without applying its value",
    "W_INP_OPTIONS_NOT_READ": "[OPTIONS] block could not be resolved statically",
    "W_LINE_BREAK_DISCREPANCY": "Embedded CR, VT, or FF before LF diverges from LF-only splitting",
    "W_NODE_NO_COORDINATES": "Node has no entry in [COORDINATES]",
    "W_PIPE_LENGTH_GEOMETRY_MISMATCH": "Pipe length disagrees with dimensioned node geometry",
    "W_PRESSURE_OPTION_IGNORED": "[OPTIONS] PRESSURE is ignored or coerced by EPANET 2.2",
    "W_ROUGHNESS_RANGE": "Pipe roughness falls outside typical range for headloss formula",
    "W_UNITS_SI_ALIAS": "UNITS SI is an EPANET 2.2 alias for LPS",
    "W_UTF8_BOM": "File begins with a UTF-8 BOM (EF BB BF)",
}


def _to_sarif_uri(filename: str) -> str:
    """Convert a filename or synthetic label to a valid RFC 3986 URI reference."""
    if filename.startswith("<") and filename.endswith(">"):
        inner = re.sub(r"[^A-Za-z0-9._-]+", "_", filename[1:-1]).strip("_") or "memory"
        return f"{inner}.inp" if not inner.endswith(".inp") else inner
    normalized = filename.replace("\\", "/")
    if _WINDOWS_DRIVE_RE.match(normalized):
        return "file:///" + quote(normalized, safe="/:")
    if normalized.startswith("/"):
        return PurePosixPath(normalized).as_uri()
    return quote(normalized, safe="/-._~")


def _rule_short_description(rule_id: str) -> str:
    return _RULE_DESCRIPTIONS.get(rule_id, rule_id.replace("_", " "))


def to_sarif(
    reports: CheckReport | Sequence[CheckReport],
    *,
    lang: Literal["en", "tr"] = "en",
    tool_version: str | None = None,
) -> dict[str, Any]:
    """Convert one or more ``CheckReport`` objects into a SARIF 2.1.0 dictionary."""
    resolved_version = __version__ if tool_version is None else tool_version
    report_list = [reports] if isinstance(reports, CheckReport) else list(reports)
    rules_by_id: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    for report in report_list:
        artifact_uri = _to_sarif_uri(report.filename)
        for finding in report.findings:
            level = _SARIF_LEVEL.get(finding.severity, "warning")
            if finding.code not in rules_by_id:
                rules_by_id[finding.code] = {
                    "id": finding.code,
                    "shortDescription": {"text": _rule_short_description(finding.code)},
                    "defaultConfiguration": {"level": level},
                }

            start_line = (
                finding.line_no
                if finding.line_no is not None and finding.line_no >= 1
                else 1
            )
            location: dict[str, Any] = {
                "physicalLocation": {
                    "artifactLocation": {"uri": artifact_uri},
                    "region": {"startLine": start_line},
                }
            }
            props: dict[str, Any] = {}
            if finding.section is not None:
                props["section"] = finding.section
            if finding.element_type is not None:
                props["elementType"] = finding.element_type
            if finding.element_id is not None:
                props["elementId"] = finding.element_id
            if finding.details:
                props["details"] = finding.details

            result_entry: dict[str, Any] = {
                "ruleId": finding.code,
                "level": level,
                "message": {"text": finding.message(lang)},
                "locations": [location],
            }
            if props:
                result_entry["properties"] = props
            results.append(result_entry)

    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": TOOL_NAME,
                        "informationUri": TOOL_INFO_URI,
                        "version": resolved_version,
                        "rules": [rules_by_id[k] for k in sorted(rules_by_id)],
                    }
                },
                "results": results,
            }
        ],
    }


def format_sarif(
    reports: CheckReport | Sequence[CheckReport],
    *,
    lang: Literal["en", "tr"] = "en",
    tool_version: str | None = None,
) -> str:
    """Render one or more ``CheckReport`` objects as formatted SARIF 2.1.0 JSON."""
    return json.dumps(
        to_sarif(reports, lang=lang, tool_version=tool_version),
        indent=2,
        ensure_ascii=False,
    )
