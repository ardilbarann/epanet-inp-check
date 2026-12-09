"""EPANET parser and engine input size limits and structural bounds.

EPANET 2.2 imposes fixed byte-level bounds on identifiers, lines, and tokens:

- **Element identifiers** (``[JUNCTIONS]``, ``[RESERVOIRS]``, ``[TANKS]``,
  ``[PIPES]``, ``[PUMPS]``, ``[VALVES]``): at most 31 bytes as encoded (UTF-8
  multi-byte characters count by byte length, not character count).
- **Pattern and curve identifiers** (``[PATTERNS]``, ``[CURVES]``): held to at
  most 30 bytes for cross-platform portability across EPANET 2.2 builds, where
  31-byte pattern/curve IDs can fail lookup intermittently on some Linux builds.
- **General tokens**: bounded at 128 bytes as a conservative portability guard
  for EPANET's fixed-size diagnostic and token buffers.
- **Line length**: EPANET reads lines in chunks of 1,023 bytes; any trailing
  portion of a longer line (including long comments) is parsed as a new line.
- **Quoted section headers**: EPANET's tokeniser strips surrounding quotes from
  a leading token like ``"[OPTIONS]"`` or ``"[END]"``, interpreting it as a
  section header whereas unquoted line parsers treat it as ordinary data.

``engine_input_violations`` scans raw INP bytes using EPANET's byte-level
splitting rules and reports every place an input exceeds these bounds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from epanet_inp_check.epanet_tokens import (
    END_SECTION,
    epanet_option_tokens,
    is_known_section,
    section_name,
)

#: Maximum encoded byte length for node and link identifiers in EPANET 2.2.
IDENTIFIER_MAX_BYTES = 31
#: Maximum portable byte length for pattern and curve identifiers across 2.2 builds.
PATTERN_CURVE_ID_MAX_BYTES = 30
#: Conservative maximum byte length for a single token in interpreted sections.
TOKEN_MAX_BYTES = 128
#: EPANET's line-read buffer chunk size in bytes; longer lines split into multiple lines.
LINE_MAX_BYTES = 1023

#: Sections whose first token defines an identifier, mapped to its byte-length bound.
IDENTIFIER_LIMITS: dict[str, int] = {
    **dict.fromkeys(
        ("JUNCTIONS", "RESERVOIRS", "TANKS", "PIPES", "PUMPS", "VALVES"), IDENTIFIER_MAX_BYTES
    ),
    **dict.fromkeys(("PATTERNS", "CURVES"), PATTERN_CURVE_ID_MAX_BYTES),
}
DEFINING_SECTIONS = frozenset(IDENTIFIER_LIMITS)
PATTERN_CURVE_SECTIONS = frozenset({"PATTERNS", "CURVES"})
PATTERNS_SECTION = "PATTERNS"
_SHORTEST_LIMIT = min(IDENTIFIER_LIMITS.values())

#: Sections whose rows EPANET 2.2 does not parse as hydraulic parameters.
#: Exempt from the per-token length bound, but line length and header tracking still apply.
UNINTERPRETED_SECTIONS = frozenset({"TITLE", "LABELS", "BACKDROP", "TAGS", "ROUGHNESS"})

IDENTIFIER_BYTES = "identifier_bytes"
TOKEN_BYTES = "token_bytes"
LINE_BYTES = "line_bytes"
#: A section header written inside double quotes (e.g. ``"[OPTIONS]"`` or ``"[END]"``).
QUOTED_HEADER = "quoted_header"

_SEPARATORS = " \t\r"
_PLAIN_TOKEN = re.compile(r"[^ \t\r\n]+")
_SHOWN_CHARACTERS = 40


@dataclass(frozen=True)
class InputLimitViolation:
    """One place where raw INP bytes exceed a parser/engine bound.

    ``section`` is the active unquoted section name (or ``None`` before the first
    header); ``line_no`` is 1-based by LF; ``bytes`` is the exact encoded byte
    count; ``limit`` is the exceeded bound (``None`` for ``QUOTED_HEADER``);
    ``text`` is a truncated display preview.
    """

    rule: str
    section: str | None
    line_no: int
    bytes: int
    limit: int | None
    text: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "section": self.section,
            "line_no": self.line_no,
            "bytes": self.bytes,
            "limit": self.limit,
            "text": self.text,
        }


class EngineInputLimitExceeded(Exception):
    """Raised when INP bytes exceed EPANET parser/engine input bounds."""

    def __init__(self, violations: list[InputLimitViolation]):
        self.violations = violations
        first = violations[0]
        where = f" [{first.section}]" if first.section else ""
        bound = f" > {first.limit}" if first.limit is not None else ""
        super().__init__(
            f"EPANET input exceeds limits at {len(violations)} place(s); first: "
            f"{first.rule} {first.bytes}{bound} bytes on line {first.line_no}{where}"
        )


def _shown(raw: str) -> str:
    head = raw[: _SHOWN_CHARACTERS * 4 + 4].encode("latin-1").decode("utf-8", errors="replace")
    return head if len(head) <= _SHOWN_CHARACTERS else head[:_SHOWN_CHARACTERS] + "…"


def _tokens(line: str) -> list[str]:
    data = line.split(";", 1)[0]
    if '"' in data:
        return epanet_option_tokens(data)[0]
    return _PLAIN_TOKEN.findall(data)


def engine_input_violations(data: bytes) -> list[InputLimitViolation]:
    """Scan ``data`` using EPANET's byte-level line rules and return all limit violations."""
    violations: list[InputLimitViolation] = []
    section: str | None = None
    exempt = False

    def report(rule: str, line_no: int, raw: str, limit: int | None) -> None:
        violations.append(InputLimitViolation(rule, section, line_no, len(raw), limit, _shown(raw)))

    # Decode as latin-1 so each string character represents exactly one byte.
    for line_no, line in enumerate(data.decode("latin-1").split("\n"), start=1):
        if len(line) > LINE_MAX_BYTES:
            report(LINE_BYTES, line_no, line, LINE_MAX_BYTES)
            continue
        head = line.lstrip(_SEPARATORS)
        if head.startswith(("[", '"[')):
            tokens = _tokens(line)
            if tokens and tokens[0].startswith("["):
                for token in tokens:
                    if len(token) > TOKEN_MAX_BYTES:
                        report(TOKEN_BYTES, line_no, token, TOKEN_MAX_BYTES)
                if not head.startswith("["):
                    # Quoted header: non-portable and ambiguous across parsers;
                    # do not trust it to close the file or preserve any exemption.
                    report(QUOTED_HEADER, line_no, tokens[0], None)
                    exempt = False
                    continue
                name = section_name(tokens[0])
                if name is not None and is_known_section(name):
                    if name == END_SECTION:
                        break
                    section = name
                    exempt = name in UNINTERPRETED_SECTIONS
                else:
                    section = None
                    exempt = False
                continue
        if exempt or len(line) <= _SHORTEST_LIMIT:
            continue
        id_limit = IDENTIFIER_LIMITS.get(section) if section is not None else None
        for index, token in enumerate(_tokens(line)):
            if index == 0 and id_limit is not None:
                if len(token) > id_limit:
                    report(IDENTIFIER_BYTES, line_no, token, id_limit)
            elif len(token) > TOKEN_MAX_BYTES:
                report(TOKEN_BYTES, line_no, token, TOKEN_MAX_BYTES)
    return violations
