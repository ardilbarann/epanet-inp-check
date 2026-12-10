"""EPANET INP -> canonical Network parser.

Sections modelled semantically are parsed into typed elements; all other
sections are preserved verbatim in ``Network.unparsed_sections``. Parsing
accumulates ``ParseIssue`` records instead of aborting on the first malformed
line so callers receive a complete report.

Line splitting follows EPANET's LF-only ``fgets()`` rule (stripping only a
single trailing CR from CRLF), while detecting embedded CR (``\\r``), VT
(``\\x0b``), and FF (``\\x0c``) characters that cause Python ``splitlines()``
to split lines differently from EPANET.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from epanet_inp_check.epanet_dialect import (
    MAX_LINES_CLASSIFIED,
    LineReading,
    pressure_keyword_messages,
    pressure_line_keyword,
    quotes_a_section_header,
    read_option_line,
    read_report_line,
    read_time_line,
    shown_text,
)
from epanet_inp_check.epanet_tokens import (
    FLOW_UNIT_SI_ALIAS,
    epanet_option_tokens,
    is_known_section,
)
from epanet_inp_check.model.network import (
    Curve,
    DemandCategory,
    Junction,
    Network,
    Pattern,
    Pipe,
    Pump,
    Reservoir,
    Tank,
    Valve,
    _epanet_split,
    refresh_options_typed_fields,
)
from epanet_inp_check.units import (
    END_SECTION,
    LINK_STATUS_OPEN,
    OPTION_FLOW_UNITS,
    OPTION_HEADLOSS,
    PUMP_HEAD_CURVE,
    PUMP_POWER,
    PUMP_SPEED,
    PUMP_SPEED_PATTERN,
    TANK_OVERFLOW_YES,
    TOKEN_REGISTRY,
    canonical,
    epanet_section_name,
    is_parsed_section,
    keyword_of,
    pressure_line_rejected_token,
    resolve,
)

PARSER_VERSION = "5"

_EMBEDDED_BREAK_CHARS: tuple[tuple[str, str], ...] = (
    ("\r", "CR (\\r)"),
    ("\x0b", "VT (\\x0b)"),
    ("\x0c", "FF (\\x0c)"),
)
_COMMA_DECIMAL_RE = re.compile(r"^[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?$")


def _split_lf_lines(text: str) -> list[str]:
    """Split ``text`` on LF (``\\n``) only, stripping a single trailing CR per line.

    Matches EPANET's ``fgets()`` line boundaries for LF and CRLF files while
    leaving embedded ``\\r``, ``\\x0b``, and ``\\x0c`` intact on the physical line.
    """
    if not text:
        return []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


@dataclass
class ParseIssue:
    line_no: int
    section: str
    message_en: str
    message_tr: str
    raw: str
    severity: Literal["error", "warning", "info"] = "error"
    code: str = "E_PARSE_ERROR"
    details: dict[str, Any] = field(default_factory=dict)


_TR_KIND = {
    "junction": "düğüm",
    "reservoir": "rezervuar",
    "tank": "depo",
    "pipe": "boru",
    "pump": "pompa",
    "valve": "vana",
}


@dataclass
class LocatedReading:
    """An ``[OPTIONS]``, ``[TIMES]``, or ``[REPORT]`` line refused or ignored by EPANET 2.2."""

    line_no: int
    raw: str
    reading: LineReading


MAX_LINE_READINGS = 50


@dataclass
class ParseResult:
    network: Network
    issues: list[ParseIssue] = field(default_factory=list)
    line_readings: list[LocatedReading] = field(default_factory=list)
    unlisted_readings: Counter[str] = field(default_factory=Counter)
    #: Maps ``(element_type, element_id)`` -> ``(1-based line_no, section_name)``.
    #: ``element_type`` is one of ``"node"``, ``"link"``, ``"pattern"``, ``"curve"``.
    element_lines: dict[tuple[str, str], tuple[int, str]] = field(default_factory=dict)
    #: 1-based physical line number for each entry in ``network.options.raw_lines``.
    option_line_numbers: list[int] = field(default_factory=list)
    #: 1-based physical line number for each entry in ``network.times.raw_lines``.
    time_line_numbers: list[int] = field(default_factory=list)
    #: 1-based physical line number of each section's first ``[SECTION]`` header.
    section_header_lines: dict[str, int] = field(default_factory=dict)
    #: 1-based ``(line_no, raw_line)`` entries recorded per section before ``[END]``.
    section_lines: dict[str, list[tuple[int, str]]] = field(default_factory=dict)

    @property
    def has_errors(self) -> bool:
        return any(i.severity == "error" for i in self.issues)


class NonFiniteToken(ValueError):
    """A numeric token that parses as NaN or infinity."""

    def __init__(self, token: str) -> None:
        super().__init__(f"not a finite number: {token!r}")
        self.token = token


class CommaDecimalToken(ValueError):
    """A numeric token formatted with a locale comma decimal separator (e.g. ``1,5``)."""

    def __init__(self, token: str) -> None:
        super().__init__(f"locale comma decimal: {token!r}")
        self.token = token


def _number(token: str) -> float:
    if _COMMA_DECIMAL_RE.fullmatch(token):
        raise CommaDecimalToken(token)
    value = float(token)
    if not math.isfinite(value):
        raise NonFiniteToken(token)
    return value


def _floats(tokens: list[str], n: int) -> list[float]:
    return [_number(t) for t in tokens[:n]]


def _is_23_pressure_unit(token: str) -> bool:
    upper = token.upper()
    return upper.startswith("BAR") or upper.startswith("FEET")


def parse_inp(text: str, *, target: Literal["2.2", "2.3"] = "2.2") -> ParseResult:
    """Parse EPANET INP text into a canonical ``Network`` with full location metadata."""
    net = Network()
    issues: list[ParseIssue] = []
    line_readings: list[LocatedReading] = []
    listed_readings: Counter[str] = Counter()
    unlisted_readings: Counter[str] = Counter()
    classified: Counter[str] = Counter()
    element_lines: dict[tuple[str, str], tuple[int, str]] = {}
    option_line_numbers: list[int] = []
    time_line_numbers: list[int] = []
    section_header_lines: dict[str, int] = {}
    section_lines: dict[str, list[tuple[int, str]]] = {}
    seen_nodes: dict[str, tuple[str, int]] = {}
    seen_links: dict[str, tuple[str, int]] = {}
    section = ""
    in_malformed_section = False

    def issue(
        line_no: int,
        msg_en: str,
        msg_tr: str,
        raw: str,
        severity: Literal["error", "warning", "info"] = "error",
        code: str | None = None,
        details: dict[str, Any] | None = None,
        section_override: str | None = None,
    ) -> None:
        resolved_code = code or ("W_PARSE_WARNING" if severity == "warning" else "E_PARSE_ERROR")
        issues.append(
            ParseIssue(
                line_no=line_no,
                section=section if section_override is None else section_override,
                message_en=msg_en,
                message_tr=msg_tr,
                raw=raw,
                severity=severity,
                code=resolved_code,
                details=details or {},
            )
        )

    def note_reading(
        line_no: int, raw: str, read: Callable[[str], LineReading | None], data: str
    ) -> None:
        if classified[section] >= MAX_LINES_CLASSIFIED:
            return
        classified[section] += 1
        if quotes_a_section_header(data):
            classified[section] = MAX_LINES_CLASSIFIED
            return
        reading = read(data)
        if reading is None:
            return
        if listed_readings[reading.code] < MAX_LINE_READINGS:
            listed_readings[reading.code] += 1
            line_readings.append(LocatedReading(line_no, raw, reading))
        else:
            unlisted_readings[reading.code] += 1

    def check_namespace_dup(
        line_no: int,
        namespace: str,
        kind: str,
        ident: str,
        seen: dict[str, tuple[str, int]],
        raw: str,
    ) -> bool:
        if ident not in seen:
            return False
        prev_kind, prev_line = seen[ident]
        if prev_kind == kind:
            issue(
                line_no,
                f"duplicate {kind} ID '{ident}' (first defined on line {prev_line}) — "
                f"first definition kept",
                f"'{ident}' kimlikli {_TR_KIND[kind]} yinelenmiş (ilk tanım satır "
                f"{prev_line}) — ilk tanım korundu",
                raw,
                code="E_DUPLICATE_ID",
                details={
                    "element_id": ident,
                    "kind": kind,
                    "first_kind": prev_kind,
                    "first_line_no": prev_line,
                },
            )
        else:
            ns_tr = "düğüm" if namespace == "node" else "hat"
            issue(
                line_no,
                f"duplicate {namespace} ID '{ident}': already defined as {prev_kind} on "
                f"line {prev_line}, cannot redefine as {kind} (EPANET Error 215)",
                f"yinelenen {ns_tr} kimliği '{ident}': satır {prev_line}'de "
                f"{_TR_KIND[prev_kind]} olarak tanımlı, {_TR_KIND[kind]} olarak yeniden "
                f"tanımlanamaz (EPANET Error 215)",
                raw,
                code="E_DUPLICATE_ID",
                details={
                    "element_id": ident,
                    "kind": kind,
                    "first_kind": prev_kind,
                    "first_line_no": prev_line,
                    "cross_type": True,
                },
            )
        return True

    ended = False
    for line_no, raw_line in enumerate(_split_lf_lines(text), start=1):
        if ended:
            net.trailing_lines.append(raw_line.rstrip())
            continue

        # Detect NUL bytes (binary/corrupted input — EPANET truncates lines at NUL).
        if "\x00" in raw_line:
            issue(
                line_no,
                "line contains NUL byte (\\x00) — binary or corrupted input; EPANET "
                "terminates the line at the first NUL byte",
                "satır NUL baytı (\\x00) içeriyor — ikili veya bozuk girdi; EPANET "
                "satırı ilk NUL baytında sonlandırır",
                raw_line,
                severity="error",
                code="E_BINARY_NUL_BYTE",
            )
            if not section:
                continue

        # Detect embedded CR / VT / FF before LF, where Python splitlines()
        # diverges from EPANET's LF-only fgets() line splitting.
        embedded = [label for ch, label in _EMBEDDED_BREAK_CHARS if ch in raw_line]
        if embedded:
            joined = ", ".join(embedded)
            issue(
                line_no,
                f"embedded line-break character ({joined}) before LF — EPANET splits lines "
                f"only on LF (\\n), whereas standard text tools split on {joined}",
                f"LF öncesinde satır içi satır sonu karakteri ({joined}) — EPANET satırları "
                f"yalnızca LF (\\n) ile bölerken standart metin araçları {joined} ile böler",
                raw_line,
                severity="warning",
                code="W_LINE_BREAK_DISCREPANCY",
                details={"characters": embedded},
            )

        # Strip UTF-8 BOM only at byte 0 of line 1, never mid-file.
        line = raw_line[1:] if (line_no == 1 and raw_line.startswith("\ufeff")) else raw_line
        # Strip comments first so `; comment\rUnits LPS` stays commented out like in EPANET.
        before_comment = line.split(";", 1)[0]
        # EPANET treats embedded CR as an in-line separator (SEPSTR = " \t\n\r"),
        # whereas VT/FF are NOT EPANET separators and stay untouched.
        data = before_comment.replace("\r", " ").strip(" \t")

        if not data and not (section == "TITLE" and line.strip(" \t\r")):
            if section and not is_parsed_section(section) and line.strip(" \t\r"):
                net.unparsed_sections.setdefault(section, []).append(raw_line.rstrip())
                section_lines.setdefault(section, []).append((line_no, raw_line))
            continue

        # Quoted section headers are interpreted as headers by EPANET's tokeniser
        # anywhere in the file, including [COORDINATES], [VERTICES], and [TITLE].
        if data.startswith('"') and quotes_a_section_header(data):
            q_tokens, _ = epanet_option_tokens(data)
            header_preview = shown_text(q_tokens[0]) if q_tokens else shown_text(data)
            issue(
                line_no,
                f"quoted section header '{header_preview}' — EPANET treats a quoted [SECTION] "
                f"token as a section header, which can silently shift sections or units",
                f"tırnaklı bölüm başlığı '{header_preview}' — EPANET tırnak içindeki [BÖLÜM] "
                f"belirtecini bölüm başlığı olarak okur; bu durum bölüm veya birimlerin "
                f"sessizce kaymasına yol açabilir",
                raw_line,
                severity="error",
                code="E_QUOTED_SECTION_HEADER",
                details={"header": header_preview},
            )
            continue

        if data.startswith("["):
            sec = epanet_section_name(data)
            if not sec:
                issue(
                    line_no,
                    f"malformed section header '{shown_text(data)}' — missing closing ']' "
                    f"or empty section name",
                    f"hatalı bölüm başlığı '{shown_text(data)}' — kapanış ']' eksik veya "
                    f"bölüm adı boş",
                    raw_line,
                    severity="error",
                    code="E_PARSE_ERROR",
                )
                section = ""
                in_malformed_section = True
                continue
            in_malformed_section = False
            if sec == END_SECTION:
                section_header_lines.setdefault(END_SECTION, line_no)
                section, ended = "", True
                continue
            section = sec
            section_header_lines.setdefault(sec, line_no)
            if sec != "LEAKAGE" and not is_known_section(sec):
                issue(
                    line_no,
                    f"unknown section header '[{shown_text(sec)}]' — EPANET rejects this "
                    f"file (Error 200)",
                    f"bilinmeyen bölüm başlığı '[{shown_text(sec)}]' — EPANET bu dosyayı "
                    f"reddeder (Error 200)",
                    raw_line,
                    severity="error",
                    code="E_UNKNOWN_SECTION",
                    details={"section_name": sec},
                    section_override=sec,
                )
            continue

        if not section:
            if not in_malformed_section:
                issue(
                    line_no,
                    f"unexpected content '{shown_text(data)}' before the first [SECTION] header",
                    f"ilk [BÖLÜM] başlığından önce beklenmeyen içerik '{shown_text(data)}'",
                    raw_line,
                    severity="error",
                    code="E_PARSE_ERROR",
                )
            continue

        section_lines.setdefault(section, []).append((line_no, raw_line))

        if not is_parsed_section(section):
            net.unparsed_sections.setdefault(section, []).append(raw_line.rstrip())
            if section == "REPORT":
                note_reading(line_no, raw_line, read_report_line, data)
            continue

        if section == "TITLE":
            net.title.append(line.rstrip())
            continue

        if section == "OPTIONS":
            net.options.raw_lines.append(data)
            option_line_numbers.append(line_no)
            issues_before = len(issues)
            up = [tok.upper() for tok in _epanet_split(data)]
            option = keyword_of("option_keyword", up[0]) if up else None
            if len(up) >= 2 and option == OPTION_FLOW_UNITS:
                flow_entry = resolve("flow_units", up[1])
                if flow_entry is None:
                    issue(
                        line_no,
                        f"unknown flow units '{up[1]}'",
                        f"bilinmeyen debi birimi '{up[1]}'",
                        raw_line,
                    )
                elif flow_entry.keyword == FLOW_UNIT_SI_ALIAS:
                    issue(
                        line_no,
                        f"flow units '{up[1]}' is an EPANET 2.2 alias for LPS (litres per "
                        f"second) — write 'UNITS LPS' explicitly for clarity and portability",
                        f"'{up[1]}' debi birimi EPANET 2.2'de LPS (litre/saniye) için bir "
                        f"takma addır — açıklık ve taşınabilirlik için açıkça 'UNITS LPS' yazın",
                        raw_line,
                        severity="warning",
                        code="W_UNITS_SI_ALIAS",
                        details={"declared_token": up[1], "resolved_units": "LPS"},
                    )
            elif (rejected := pressure_line_rejected_token(data)) is not None:
                if not (target == "2.3" and _is_23_pressure_unit(rejected)):
                    accepted = ", ".join(TOKEN_REGISTRY["pressure_units"].keywords())
                    dialect = pressure_line_keyword(data)
                    body_en, body_tr = (
                        (
                            f"pressure unit '{rejected}' is not one of {accepted}",
                            f"basınç birimi '{rejected}' şunlardan biri değil: {accepted}",
                        )
                        if dialect is None
                        else pressure_keyword_messages(dialect, rejected)
                    )
                    issue(
                        line_no,
                        f"{body_en} — EPANET rejects this file",
                        f"{body_tr} — EPANET bu dosyayı reddeder",
                        raw_line,
                        details={"reason": "pressure_unit_invalid", "declared_token": rejected},
                    )
            elif (
                len(up) >= 2
                and option == OPTION_HEADLOSS
                and canonical("headloss_formula", up[1]) is None
            ):
                issue(
                    line_no,
                    f"unknown headloss formula '{up[1]}'",
                    f"bilinmeyen yük kaybı formülü '{up[1]}'",
                    raw_line,
                )
            if len(issues) == issues_before:
                note_reading(line_no, raw_line, read_option_line, data)
            continue

        if section == "TIMES":
            net.times.raw_lines.append(data)
            time_line_numbers.append(line_no)
            note_reading(line_no, raw_line, read_time_line, data)
            continue

        tokens = _epanet_split(data)
        try:
            if section == "JUNCTIONS":
                ident = tokens[0]
                if check_namespace_dup(line_no, "node", "junction", ident, seen_nodes, raw_line):
                    continue
                net.junctions[ident] = Junction(
                    id=ident,
                    elevation=_number(tokens[1]),
                    base_demand=_number(tokens[2]) if len(tokens) > 2 else None,
                    demand_pattern=tokens[3] if len(tokens) > 3 else None,
                )
                seen_nodes[ident] = ("junction", line_no)
                element_lines.setdefault(("node", ident), (line_no, "JUNCTIONS"))
            elif section == "RESERVOIRS":
                ident = tokens[0]
                if check_namespace_dup(line_no, "node", "reservoir", ident, seen_nodes, raw_line):
                    continue
                net.reservoirs[ident] = Reservoir(
                    id=ident,
                    head=_number(tokens[1]),
                    head_pattern=tokens[2] if len(tokens) > 2 else None,
                )
                seen_nodes[ident] = ("reservoir", line_no)
                element_lines.setdefault(("node", ident), (line_no, "RESERVOIRS"))
            elif section == "TANKS":
                ident = tokens[0]
                if check_namespace_dup(line_no, "node", "tank", ident, seen_nodes, raw_line):
                    continue
                elev, init_l, min_l, max_l, diam, min_v = _floats(tokens[1:], 6)
                vol_curve = tokens[7] if len(tokens) > 7 and tokens[7] != "*" else None
                overflow = False
                if len(tokens) > 8:
                    ov_canonical = canonical("tank_overflow", tokens[8])
                    if ov_canonical is None:
                        issue(
                            line_no,
                            f"unknown tank overflow flag '{tokens[8]}' — expected YES or NO; "
                            f"EPANET rejects this file",
                            f"bilinmeyen depo taşma bayrağı '{tokens[8]}' — YES veya NO "
                            f"beklenir; EPANET bu dosyayı reddeder",
                            raw_line,
                            severity="error",
                            code="E_PARSE_ERROR",
                        )
                    else:
                        overflow = ov_canonical == TANK_OVERFLOW_YES
                net.tanks[ident] = Tank(
                    id=ident,
                    elevation=elev,
                    init_level=init_l,
                    min_level=min_l,
                    max_level=max_l,
                    diameter=diam,
                    min_volume=min_v,
                    volume_curve=vol_curve,
                    overflow=overflow,
                )
                seen_nodes[ident] = ("tank", line_no)
                element_lines.setdefault(("node", ident), (line_no, "TANKS"))
            elif section == "PIPES":
                ident = tokens[0]
                if check_namespace_dup(line_no, "link", "pipe", ident, seen_links, raw_line):
                    continue
                length, diam, rough = _floats(tokens[3:], 3)
                minor = _number(tokens[6]) if len(tokens) > 6 else 0.0
                declared_status = tokens[7] if len(tokens) > 7 else LINK_STATUS_OPEN
                status = canonical("link_status", declared_status)
                if status is None:
                    issue(
                        line_no,
                        f"unknown pipe status '{declared_status.upper()}' — EPANET "
                        f"rejects this file (Error 200)",
                        f"bilinmeyen boru durumu '{declared_status.upper()}' — EPANET "
                        f"bu dosyayı reddeder (Error 200)",
                        raw_line,
                        severity="error",
                        code="E_UNKNOWN_PIPE_STATUS",
                    )
                    status = LINK_STATUS_OPEN
                net.pipes[ident] = Pipe(
                    id=ident,
                    start_node=tokens[1],
                    end_node=tokens[2],
                    length=length,
                    diameter=diam,
                    roughness=rough,
                    minor_loss=minor,
                    initial_status=status,
                )
                seen_links[ident] = ("pipe", line_no)
                element_lines.setdefault(("link", ident), (line_no, "PIPES"))
            elif section == "PUMPS":
                ident = tokens[0]
                if check_namespace_dup(line_no, "link", "pump", ident, seen_links, raw_line):
                    continue
                pump = Pump(id=ident, start_node=tokens[1], end_node=tokens[2])
                i = 3
                while i < len(tokens):
                    kw = keyword_of("pump_keyword", tokens[i])
                    if kw is None or i + 1 >= len(tokens):
                        issue(
                            line_no,
                            f"unrecognized pump property '{tokens[i]}'",
                            f"tanınmayan pompa özelliği '{tokens[i]}'",
                            raw_line,
                        )
                        break
                    val = tokens[i + 1]
                    if kw == PUMP_POWER:
                        pump.power = _number(val)
                    elif kw == PUMP_HEAD_CURVE:
                        pump.head_curve = val
                    elif kw == PUMP_SPEED:
                        pump.speed = _number(val)
                    elif kw == PUMP_SPEED_PATTERN:
                        pump.speed_pattern = val
                    i += 2
                net.pumps[ident] = pump
                seen_links[ident] = ("pump", line_no)
                element_lines.setdefault(("link", ident), (line_no, "PUMPS"))
            elif section == "VALVES":
                ident = tokens[0]
                if check_namespace_dup(line_no, "link", "valve", ident, seen_links, raw_line):
                    continue
                vtype = canonical("valve_type", tokens[4])
                if vtype is None:
                    if target == "2.3" and tokens[4].upper().startswith("PCV"):
                        vtype = "PCV"
                    else:
                        reason = (
                            "unknown_valve_pcv"
                            if tokens[4].upper().startswith("PCV")
                            else "unknown_valve_type"
                        )
                        issue(
                            line_no,
                            f"unknown valve type '{tokens[4].upper()}'",
                            f"bilinmeyen vana tipi '{tokens[4].upper()}'",
                            raw_line,
                            details={"reason": reason},
                        )
                        continue
                valve_curve = tokens[7] if len(tokens) > 7 and tokens[7] != "*" else None
                net.valves[ident] = Valve(
                    id=ident,
                    start_node=tokens[1],
                    end_node=tokens[2],
                    diameter=_number(tokens[3]),
                    valve_type=vtype,
                    setting=tokens[5],
                    minor_loss=_number(tokens[6]) if len(tokens) > 6 else 0.0,
                    valve_curve=valve_curve,
                )
                seen_links[ident] = ("valve", line_no)
                element_lines.setdefault(("link", ident), (line_no, "VALVES"))
            elif section == "DEMANDS":
                net.demands.append(
                    DemandCategory(
                        junction_id=tokens[0],
                        base_demand=_number(tokens[1]),
                        pattern=tokens[2] if len(tokens) > 2 else None,
                    )
                )
            elif section == "PATTERNS":
                if len(tokens) < 2:
                    ident = tokens[0]
                    shown = ident if len(ident) <= 40 else ident[:39] + "…"
                    issue(
                        line_no,
                        f"malformed line: pattern '{shown}' has no multiplier"
                        " — EPANET rejects this file",
                        f"hatalı satır: '{shown}' deseninin çarpanı yok"
                        " — EPANET bu dosyayı reddeder",
                        raw_line,
                    )
                    continue
                multipliers = [_number(t) for t in tokens[1:]]
                pat = net.patterns.setdefault(tokens[0], Pattern(id=tokens[0]))
                pat.multipliers.extend(multipliers)
                element_lines.setdefault(("pattern", tokens[0]), (line_no, "PATTERNS"))
            elif section == "CURVES":
                point = (_number(tokens[1]), _number(tokens[2]))
                curve = net.curves.setdefault(tokens[0], Curve(id=tokens[0]))
                curve.points.append(point)
                element_lines.setdefault(("curve", tokens[0]), (line_no, "CURVES"))
            elif section == "STATUS":
                net.initial_status[tokens[0]] = " ".join(tokens[1:])
            elif section == "COORDINATES":
                net.coordinates[tokens[0]] = (_number(tokens[1]), _number(tokens[2]))
            elif section == "VERTICES":
                vertex = (_number(tokens[1]), _number(tokens[2]))
                net.vertices.setdefault(tokens[0], []).append(vertex)
        except CommaDecimalToken as exc:
            shown = exc.token if len(exc.token) <= 40 else exc.token[:39] + "…"
            issue(
                line_no,
                f"malformed line: '{shown}' uses a comma decimal separator instead of '.'",
                f"hatalı satır: '{shown}' değeri '.' yerine virgüllü ondalık ayırıcı kullanıyor",
                raw_line,
                details={"reason": "comma_decimal", "token": exc.token},
            )
        except NonFiniteToken as exc:
            shown = exc.token if len(exc.token) <= 40 else exc.token[:39] + "…"
            issue(
                line_no,
                f"malformed line: '{shown}' does not read as a finite number",
                f"hatalı satır: '{shown}' sonlu bir sayı olarak okunmuyor",
                raw_line,
            )
        except (ValueError, IndexError) as exc:
            issue(
                line_no,
                f"malformed line: {exc}",
                f"hatalı satır: {exc}",
                raw_line,
            )

    if not section_header_lines and not any(
        i.code
        in ("E_BINARY_NUL_BYTE", "E_PARSE_ERROR", "E_QUOTED_SECTION_HEADER", "E_UNKNOWN_SECTION")
        for i in issues
    ):
        issue(
            1,
            "file contains no EPANET [SECTION] headers",
            "dosyada hiç EPANET [BÖLÜM] başlığı yok",
            "",
            severity="error",
            code="E_NO_SECTIONS",
            section_override="",
        )

    refresh_options_typed_fields(net.options)

    return ParseResult(
        network=net,
        issues=issues,
        line_readings=line_readings,
        unlisted_readings=unlisted_readings,
        element_lines=element_lines,
        option_line_numbers=option_line_numbers,
        time_line_numbers=time_line_numbers,
        section_header_lines=section_header_lines,
        section_lines=section_lines,
    )
