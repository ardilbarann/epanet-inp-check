"""epanet-inp-check: standalone static checker and semantic diff tool for EPANET .inp files."""

from __future__ import annotations

from epanet_inp_check._version import __version__
from epanet_inp_check.checker import CheckReport, check_bytes, check_file, check_text
from epanet_inp_check.diff import (
    ElementChange,
    FieldChange,
    SemanticDiff,
    diff_files,
    diff_networks,
    diff_texts,
)
from epanet_inp_check.formatters import (
    format_diff,
    format_diff_json,
    format_diff_markdown,
    format_diff_text,
    format_report,
    format_report_json,
    format_report_markdown,
    format_report_text,
)
from epanet_inp_check.inp.encoding import (
    SUPPORTED_ENCODINGS,
    DecodedSource,
    UndecodableInputError,
    UndecodableUploadError,
    decode_inp,
)
from epanet_inp_check.inp.parser import ParseIssue, ParseResult, parse_inp
from epanet_inp_check.inp.writer import write_inp
from epanet_inp_check.model.network import (
    Curve,
    DemandCategory,
    Junction,
    Network,
    OptionsBlock,
    Pattern,
    Pipe,
    Pump,
    Reservoir,
    Tank,
    TimesBlock,
    Valve,
)
from epanet_inp_check.sarif import format_sarif, to_sarif
from epanet_inp_check.units import FlowUnits, PressureOption, UnitSystem
from epanet_inp_check.validation.engine import Finding, ValidationReport, validate_network

__all__ = [
    "SUPPORTED_ENCODINGS",
    "CheckReport",
    "Curve",
    "DecodedSource",
    "DemandCategory",
    "ElementChange",
    "FieldChange",
    "Finding",
    "FlowUnits",
    "Junction",
    "Network",
    "OptionsBlock",
    "ParseIssue",
    "ParseResult",
    "Pattern",
    "Pipe",
    "PressureOption",
    "Pump",
    "Reservoir",
    "SemanticDiff",
    "Tank",
    "TimesBlock",
    "UndecodableInputError",
    "UndecodableUploadError",
    "UnitSystem",
    "ValidationReport",
    "Valve",
    "__version__",
    "check_bytes",
    "check_file",
    "check_text",
    "decode_inp",
    "diff_files",
    "diff_networks",
    "diff_texts",
    "format_diff",
    "format_diff_json",
    "format_diff_markdown",
    "format_diff_text",
    "format_report",
    "format_report_json",
    "format_report_markdown",
    "format_report_text",
    "format_sarif",
    "parse_inp",
    "to_sarif",
    "validate_network",
    "write_inp",
]
