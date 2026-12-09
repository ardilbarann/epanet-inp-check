"""SARIF 2.1.0 serializer for ``epanet-inp-check`` reports."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Literal

from epanet_inp_check.checker import CheckReport

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
TOOL_NAME = "epanet-inp-check"
TOOL_INFO_URI = "https://github.com/epanet-inp-check/epanet-inp-check"

_SARIF_LEVEL: dict[str, str] = {
    "error": "error",
    "warning": "warning",
    "info": "note",
}


def to_sarif(
    reports: CheckReport | Sequence[CheckReport],
    *,
    lang: Literal["en", "tr"] = "en",
    tool_version: str = "0.1.0",
) -> dict[str, Any]:
    """Convert one or more ``CheckReport`` objects into a SARIF 2.1.0 dictionary."""
    report_list = [reports] if isinstance(reports, CheckReport) else list(reports)
    rules_by_id: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    for report in report_list:
        for finding in report.findings:
            level = _SARIF_LEVEL.get(finding.severity, "warning")
            if finding.code not in rules_by_id:
                rules_by_id[finding.code] = {
                    "id": finding.code,
                    "shortDescription": {"text": finding.code},
                    "defaultConfiguration": {"level": level},
                }

            start_line = finding.line_no if finding.line_no is not None and finding.line_no >= 1 else 1
            location: dict[str, Any] = {
                "physicalLocation": {
                    "artifactLocation": {"uri": report.filename},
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
                        "version": tool_version,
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
    tool_version: str = "0.1.0",
) -> str:
    """Render one or more ``CheckReport`` objects as formatted SARIF 2.1.0 JSON."""
    return json.dumps(
        to_sarif(reports, lang=lang, tool_version=tool_version),
        indent=2,
        ensure_ascii=False,
    )
