"""EPANET 2.2 <-> 2.3 compatibility rule engine.

Target ``"2.2"`` flags EPANET 2.3-only syntax and behavioural differences so
models intended for EPANET 2.2 fail cleanly before reaching the 2.2 solver:
- ``[LEAKAGE]`` section (``E_COMPAT_23_FEATURE``)
- ``PCV`` valve type and 8th-column valve curve in ``[VALVES]`` (``E_COMPAT_23_FEATURE``)
- Trailing ``DISABLED`` keyword in ``[CONTROLS]`` / ``[RULES]`` (``E_COMPAT_23_FEATURE``)
- ``EMITTER BACKFLOW`` option in ``[OPTIONS]`` (``E_COMPAT_23_FEATURE``)
- EPANET 2.3 pressure units (``PRESSURE BAR`` / ``PRESSURE FEET`` -> ``E_COMPAT_23_FEATURE``)
  and independent ``PRESSURE <unit>`` combinations that 2.2 ignores or coerces
  (``W_COMPAT_23_FEATURE``)
- Non-empty ``[TAGS]`` persistence note (``W_COMPAT_23_FEATURE``)

Target ``"2.3"`` flags EPANET 2.3 migration issues (static rules based on the
documented EPANET 2.3 specification):
- Deprecated ``[DEMANDS]`` global ``MULTIPLY`` lines (``W_COMPAT_23_DEPRECATED``)
- Non-positive pipe roughness upgraded to error (``E_COMPAT_23_NONPOSITIVE_ROUGHNESS``)
- Locale comma decimals such as ``1,5`` or ``,5`` in numeric columns
  (``E_COMPAT_23_COMMA_DECIMAL``)
- Invalid ``EMITTER BACKFLOW`` values (must be ``YES`` or ``NO``)
- Self-loop links are emitted as ``E_SELF_LOOP`` by the validation engine when targeting 2.3.
"""

from __future__ import annotations

import math
import re
from typing import Literal

from epanet_inp_check.epanet_dialect import FlowUnitsSource
from epanet_inp_check.epanet_tokens import (
    OPTION_PRESSURE,
    PUMP_POWER,
    PUMP_SPEED,
    TOKEN_REGISTRY,
    VALVE_TYPE_GPV,
    epanet_option_tokens,
    keyword_of,
)
from epanet_inp_check.inp.parser import ParseResult
from epanet_inp_check.units import (
    PRESSURE_OPTION_SYMBOL,
    parse_pressure_option,
    pressure_line_rejected_token,
)
from epanet_inp_check.validation.engine import Finding

_COMMA_DECIMAL_RE = re.compile(r"^[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?$")
_OPTION_EMITTER = keyword_of("option_keyword", "EMITTER")
_OPTION_UNBALANCED = keyword_of("option_keyword", "UNBALANCED")

# Sections whose fixed columns are numeric (0-based token indices).
_FIXED_NUMERIC_COLUMNS: dict[str, tuple[int, ...]] = {
    "JUNCTIONS": (1, 2),
    "RESERVOIRS": (1,),
    "TANKS": (1, 2, 3, 4, 5, 6),
    "PIPES": (3, 4, 5, 6),
    "DEMANDS": (1,),
    "CURVES": (1, 2),
    "COORDINATES": (1, 2),
    "VERTICES": (1, 2),
    "EMITTERS": (1,),
    "LEAKAGE": (1, 2),
    "QUALITY": (1,),
    "SOURCES": (2,),
    "MIXING": (2,),
}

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
_THIRD_NUMERIC_OPTIONS = frozenset(
    kw
    for name in ("SPECIFIC", "EMITTER", "MINIMUM", "REQUIRED")
    if (kw := keyword_of("option_keyword", name)) is not None
)
_OPTION_DEMAND = keyword_of("option_keyword", "DEMAND")


def _strip_comment_tokens(raw_line: str) -> list[str]:
    """Tokenise using EPANET's quote-aware tokeniser so quoted tokens cannot bypass checks."""
    data = raw_line.split(";", 1)[0].replace("\r", " ").strip(" \t")
    tokens, _ = epanet_option_tokens(data)
    return tokens


def _is_comma_decimal(token: str) -> bool:
    return bool(_COMMA_DECIMAL_RE.fullmatch(token))


def _is_finite_float(token: str) -> bool:
    try:
        return math.isfinite(float(token))
    except ValueError:
        return False


def _is_rule_header_line(tokens: list[str]) -> bool:
    """True for a 2-token ``RULE <name>`` header line (where ``RULE DISABLED`` is a name)."""
    return len(tokens) == 2 and tokens[0].upper().startswith("RULE")


def _check_22_compat(parse_result: ParseResult) -> list[Finding]:
    """Flag EPANET 2.3-only syntax/features when targeting EPANET 2.2."""
    findings: list[Finding] = []
    add = findings.append
    net = parse_result.network

    # 1. [LEAKAGE] section
    if "LEAKAGE" in parse_result.section_header_lines:
        line_no = parse_result.section_header_lines["LEAKAGE"]
        add(
            Finding(
                code="E_COMPAT_23_FEATURE",
                severity="error",
                line_no=line_no,
                section="LEAKAGE",
                message_en=(
                    "[LEAKAGE] section is an EPANET 2.3 feature that EPANET 2.2 rejects "
                    "(Error 200)"
                ),
                message_tr=(
                    "[LEAKAGE] bölümü EPANET 2.3 özelliğidir ve EPANET 2.2 tarafından "
                    "reddedilir (Error 200)"
                ),
                details={"feature": "leakage_section", "line_no": line_no, "section": "LEAKAGE"},
            )
        )

    # 2. PCV valve type and 8th-column valve curve in [VALVES]
    for line_no, raw_line in parse_result.section_lines.get("VALVES", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) < 5:
            continue
        valve_id = tokens[0]
        vtype_upper = tokens[4].upper()
        has_curve_col = len(tokens) >= 8 and tokens[7] != "*"
        if vtype_upper.startswith("PCV"):
            curve_note_en = (
                f" with loss curve '{tokens[7]}' in column 8" if has_curve_col else ""
            )
            curve_note_tr = (
                f" ve 8. sütunda '{tokens[7]}' kayıp eğrisi ile" if has_curve_col else ""
            )
            details: dict[str, object] = {
                "feature": "pcv_valve",
                "valve_type": tokens[4],
                "line_no": line_no,
                "section": "VALVES",
            }
            if has_curve_col:
                details["valve_curve"] = tokens[7]
            add(
                Finding(
                    code="E_COMPAT_23_FEATURE",
                    severity="error",
                    element_type="link",
                    element_id=valve_id,
                    line_no=line_no,
                    section="VALVES",
                    message_en=(
                        f"valve '{valve_id}' uses EPANET 2.3 valve type '{tokens[4]}'"
                        f"{curve_note_en}, which EPANET 2.2 rejects (Error 200)"
                    ),
                    message_tr=(
                        f"'{valve_id}' vanası EPANET 2.3 vana tipi '{tokens[4]}'{curve_note_tr} "
                        f"kullanıyor; EPANET 2.2 bu satırı reddeder (Error 200)"
                    ),
                    details=details,
                )
            )
        elif has_curve_col:
            add(
                Finding(
                    code="E_COMPAT_23_FEATURE",
                    severity="error",
                    element_type="link",
                    element_id=valve_id,
                    line_no=line_no,
                    section="VALVES",
                    message_en=(
                        f"valve '{valve_id}' specifies an 8th-column valve curve '{tokens[7]}', "
                        f"an EPANET 2.3 feature not supported by EPANET 2.2"
                    ),
                    message_tr=(
                        f"'{valve_id}' vanası 8. sütunda '{tokens[7]}' vana eğrisi belirtiyor; "
                        f"bu EPANET 2.3 özelliği EPANET 2.2 tarafından desteklenmez"
                    ),
                    details={
                        "feature": "valve_curve_column",
                        "valve_curve": tokens[7],
                        "line_no": line_no,
                        "section": "VALVES",
                    },
                )
            )

    # 3. Trailing DISABLED keyword in [CONTROLS] and [RULES]
    for sec in ("CONTROLS", "RULES"):
        for line_no, raw_line in parse_result.section_lines.get(sec, ()):
            tokens = _strip_comment_tokens(raw_line)
            if not tokens or tokens[-1].upper() != "DISABLED":
                continue
            if sec == "RULES" and _is_rule_header_line(tokens):
                # `RULE DISABLED` is a valid EPANET 2.2 rule name, not the 2.3 DISABLED clause.
                continue
            add(
                Finding(
                    code="E_COMPAT_23_FEATURE",
                    severity="error",
                    line_no=line_no,
                    section=sec,
                    message_en=(
                        f"trailing 'DISABLED' keyword in [{sec}] is an EPANET 2.3 feature "
                        f"that EPANET 2.2 rejects"
                    ),
                    message_tr=(
                        f"[{sec}] bölümündeki satır sonu 'DISABLED' anahtar sözcüğü EPANET "
                        f"2.3 özelliğidir ve EPANET 2.2 tarafından reddedilir"
                    ),
                    details={"feature": "disabled_control", "line_no": line_no, "section": sec},
                )
            )

    # 4. EMITTER BACKFLOW and PRESSURE unit options in [OPTIONS]
    units_established = net.options.flow_units_source is not FlowUnitsSource.UNRECOGNISED
    for line_no, raw_line in parse_result.section_lines.get("OPTIONS", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) < 2:
            continue
        opt_kw = keyword_of("option_keyword", tokens[0].upper())
        # Guard against EPANET 2.2 `Emitter Back 0.5` where column 3 is a valid numeric
        # exponent (2.2 ignores column 2 and reads column 3 as emitter exponent).
        if (
            opt_kw == _OPTION_EMITTER
            and tokens[1].upper().startswith("BACK")
            and (len(tokens) < 3 or not _is_finite_float(tokens[2]))
        ):
            add(
                Finding(
                    code="E_COMPAT_23_FEATURE",
                    severity="error",
                    line_no=line_no,
                    section="OPTIONS",
                    message_en=(
                        "'EMITTER BACKFLOW' in [OPTIONS] is an EPANET 2.3 option that EPANET 2.2 "
                        "does not support"
                    ),
                    message_tr=(
                        "[OPTIONS] bölümündeki 'EMITTER BACKFLOW' EPANET 2.3 seçeneğidir ve "
                        "EPANET 2.2 tarafından desteklenmez"
                    ),
                    details={
                        "feature": "emitter_backflow",
                        "line_no": line_no,
                        "section": "OPTIONS",
                    },
                )
            )
            continue

        if opt_kw == OPTION_PRESSURE:
            data = raw_line.split(";", 1)[0].replace("\r", " ").strip(" \t")
            rejected = pressure_line_rejected_token(data)
            if rejected is not None and (
                rejected.upper().startswith("BAR") or rejected.upper().startswith("FEET")
            ):
                add(
                    Finding(
                        code="E_COMPAT_23_FEATURE",
                        severity="error",
                        line_no=line_no,
                        section="OPTIONS",
                        message_en=(
                            f"[OPTIONS] PRESSURE '{rejected}' is an EPANET 2.3 pressure unit "
                            f"that EPANET 2.2 rejects (Error 200)"
                        ),
                        message_tr=(
                            f"[OPTIONS] PRESSURE '{rejected}' bir EPANET 2.3 basınç birimidir ve "
                            f"EPANET 2.2 bu dosyayı reddeder (Error 200)"
                        ),
                        details={
                            "feature": "pressure_unit_23",
                            "declared_token": rejected,
                            "line_no": line_no,
                            "section": "OPTIONS",
                        },
                    )
                )
            elif units_established and rejected is None:
                parsed_opt = parse_pressure_option(tokens[1])
                if parsed_opt is not None:
                    sem = net.options.pressure_semantics
                    if sem.declared_option == parsed_opt and sem.is_misleading:
                        claimed = PRESSURE_OPTION_SYMBOL[parsed_opt]
                        add(
                            Finding(
                                code="W_COMPAT_23_FEATURE",
                                severity="warning",
                                line_no=line_no,
                                section="OPTIONS",
                                message_en=(
                                    f"independent [OPTIONS] PRESSURE {parsed_opt.value} "
                                    f"({claimed}) with {net.options.flow_units.value} flow units "
                                    f"is honoured in EPANET 2.3 but ignored/coerced to "
                                    f"{sem.engine_unit} in EPANET 2.2"
                                ),
                                message_tr=(
                                    f"{net.options.flow_units.value} debi birimiyle bağımsız "
                                    f"[OPTIONS] PRESSURE {parsed_opt.value} ({claimed}) bildirimi "
                                    f"EPANET 2.3'te uygulanır ancak EPANET 2.2'de yok sayılır/"
                                    f"{sem.engine_unit} birimine zorlanır"
                                ),
                                details={
                                    "feature": "independent_pressure_unit",
                                    "declared_option": parsed_opt.value,
                                    "flow_units": net.options.flow_units.value,
                                    "epanet_22_unit": sem.engine_unit,
                                    "line_no": line_no,
                                    "section": "OPTIONS",
                                },
                            )
                        )

    # 5. [TAGS] persistence note (only when non-comment tag rows exist)
    tag_rows = [
        (ln, raw)
        for ln, raw in parse_result.section_lines.get("TAGS", ())
        if _strip_comment_tokens(raw)
    ]
    if tag_rows:
        tag_line = parse_result.section_header_lines.get("TAGS", tag_rows[0][0])
        add(
            Finding(
                code="W_COMPAT_23_FEATURE",
                severity="warning",
                line_no=tag_line,
                section="TAGS",
                message_en=(
                    f"[TAGS] contains {len(tag_rows)} row(s): EPANET 2.2's C toolkit ignores "
                    f"[TAGS] and omits them when saving INP files, whereas EPANET 2.3 persists "
                    f"[TAGS] natively"
                ),
                message_tr=(
                    f"[TAGS] bölümü {len(tag_rows)} satır içeriyor: EPANET 2.2 C araç takımı "
                    f"[TAGS] satırlarını yok sayar ve INP kaydederken düşürür; EPANET 2.3 ise "
                    f"doğrudan korur"
                ),
                details={
                    "feature": "tags_persistence",
                    "row_count": len(tag_rows),
                    "line_no": tag_line,
                    "section": "TAGS",
                },
            )
        )

    return findings


def _check_23_compat(parse_result: ParseResult) -> list[Finding]:
    """Flag EPANET 2.3 migration issues when targeting EPANET 2.3."""
    findings: list[Finding] = []
    add = findings.append
    net = parse_result.network

    # 1. Deprecated [DEMANDS] global MULTIPLY directives
    demands_kw = TOKEN_REGISTRY["demands_keyword"]
    for line_no, raw_line in parse_result.section_lines.get("DEMANDS", ()):
        tokens = _strip_comment_tokens(raw_line)
        if tokens and demands_kw.resolve(tokens[0]) is not None:
            add(
                Finding(
                    code="W_COMPAT_23_DEPRECATED",
                    severity="warning",
                    line_no=line_no,
                    section="DEMANDS",
                    message_en=(
                        f"[DEMANDS] global multiplier directive '{tokens[0]}' is deprecated for "
                        f"EPANET 2.3 migration — move it to [OPTIONS] DEMAND MULTIPLIER"
                    ),
                    message_tr=(
                        f"[DEMANDS] bölümündeki genel çarpan yönergesi '{tokens[0]}' EPANET 2.3 "
                        f"geçişinde kullanımdan kaldırılmıştır — [OPTIONS] DEMAND MULTIPLIER "
                        f"satırına taşıyın"
                    ),
                    details={
                        "feature": "demands_multiply",
                        "token": tokens[0],
                        "line_no": line_no,
                        "section": "DEMANDS",
                    },
                )
            )

    # 2. Non-positive pipe roughness upgraded to error
    for p in net.pipes.values():
        if p.roughness <= 0:
            loc = parse_result.element_lines.get(("link", p.id))
            pipe_line_no: int | None = loc[0] if loc else None
            section = loc[1] if loc else "PIPES"
            details: dict[str, object] = {
                "roughness": p.roughness,
                "section": section,
            }
            if pipe_line_no is not None:
                details["line_no"] = pipe_line_no
            add(
                Finding(
                    code="E_COMPAT_23_NONPOSITIVE_ROUGHNESS",
                    severity="error",
                    element_type="link",
                    element_id=p.id,
                    line_no=pipe_line_no,
                    section=section,
                    message_en=(
                        f"pipe '{p.id}' has non-positive roughness ({p.roughness}) — EPANET 2.3 "
                        f"requires positive pipe roughness"
                    ),
                    message_tr=(
                        f"'{p.id}' borusunun pürüzlülüğü sıfır veya negatif ({p.roughness}) — "
                        f"EPANET 2.3 pozitif boru pürüzlülüğü gerektirir"
                    ),
                    details=details,
                )
            )

    # 3. Validate EPANET 2.3 EMITTER BACKFLOW value (YES or NO)
    for line_no, raw_line in parse_result.section_lines.get("OPTIONS", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) >= 2:
            opt_kw = keyword_of("option_keyword", tokens[0].upper())
            if opt_kw == _OPTION_EMITTER and tokens[1].upper().startswith("BACK"):
                val = tokens[2].upper() if len(tokens) >= 3 else ""
                if not (val.startswith("YES") or val.startswith("NO")):
                    add(
                        Finding(
                            code="E_PARSE_ERROR",
                            severity="error",
                            line_no=line_no,
                            section="OPTIONS",
                            message_en=(
                                f"[OPTIONS] EMITTER BACKFLOW expects YES or NO (got '{val or '<missing>'}')"
                            ),
                            message_tr=(
                                f"[OPTIONS] EMITTER BACKFLOW seçeneği YES veya NO bekler "
                                f"(bulunan: '{val or '<eksik>'}')"
                            ),
                            details={
                                "feature": "emitter_backflow",
                                "value": val,
                                "line_no": line_no,
                                "section": "OPTIONS",
                            },
                        )
                    )

    # 4. Locale comma decimals (e.g. 1,5 or ,5) in numeric columns across sections
    def report_comma(line_no: int, section: str, token: str, column: int) -> None:
        add(
            Finding(
                code="E_COMPAT_23_COMMA_DECIMAL",
                severity="error",
                line_no=line_no,
                section=section,
                message_en=(
                    f"locale comma decimal '{token}' in [{section}] (column {column + 1}) — "
                    f"EPANET 2.3 uses locale-independent '.' decimal points"
                ),
                message_tr=(
                    f"[{section}] bölümünde ({column + 1}. sütun) yerel virgüllü ondalık "
                    f"'{token}' kullanılmış — EPANET 2.3 yerel ayardan bağımsız '.' ondalık "
                    f"ayırıcısı kullanır"
                ),
                details={
                    "token": token,
                    "column": column + 1,
                    "line_no": line_no,
                    "section": section,
                },
            )
        )

    for section, cols in _FIXED_NUMERIC_COLUMNS.items():
        for line_no, raw_line in parse_result.section_lines.get(section, ()):
            tokens = _strip_comment_tokens(raw_line)
            for col in cols:
                if col < len(tokens) and _is_comma_decimal(tokens[col]):
                    report_comma(line_no, section, tokens[col], col)

    for line_no, raw_line in parse_result.section_lines.get("PATTERNS", ()):
        tokens = _strip_comment_tokens(raw_line)
        for col in range(1, len(tokens)):
            if _is_comma_decimal(tokens[col]):
                report_comma(line_no, "PATTERNS", tokens[col], col)

    for line_no, raw_line in parse_result.section_lines.get("VALVES", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) > 3 and _is_comma_decimal(tokens[3]):
            report_comma(line_no, "VALVES", tokens[3], 3)
        is_gpv = len(tokens) > 4 and keyword_of("valve_type", tokens[4].upper()) == VALVE_TYPE_GPV
        if not is_gpv and len(tokens) > 5 and _is_comma_decimal(tokens[5]):
            report_comma(line_no, "VALVES", tokens[5], 5)
        if len(tokens) > 6 and _is_comma_decimal(tokens[6]):
            report_comma(line_no, "VALVES", tokens[6], 6)

    for line_no, raw_line in parse_result.section_lines.get("PUMPS", ()):
        tokens = _strip_comment_tokens(raw_line)
        i = 3
        while i + 1 < len(tokens):
            kw = keyword_of("pump_keyword", tokens[i].upper())
            if kw in (PUMP_POWER, PUMP_SPEED) and _is_comma_decimal(tokens[i + 1]):
                report_comma(line_no, "PUMPS", tokens[i + 1], i + 1)
            i += 2

    for line_no, raw_line in parse_result.section_lines.get("REACTIONS", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) >= 3 and _is_comma_decimal(tokens[2]):
            report_comma(line_no, "REACTIONS", tokens[2], 2)

    for line_no, raw_line in parse_result.section_lines.get("ENERGY", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) >= 3 and tokens[0].upper().startswith(("GLOB", "DEM")) and _is_comma_decimal(
            tokens[2]
        ):
            report_comma(line_no, "ENERGY", tokens[2], 2)
        elif len(tokens) >= 4 and tokens[0].upper().startswith("PUMP") and _is_comma_decimal(
            tokens[3]
        ):
            report_comma(line_no, "ENERGY", tokens[3], 3)

    for line_no, raw_line in parse_result.section_lines.get("STATUS", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) >= 2 and _is_comma_decimal(tokens[-1]):
            report_comma(line_no, "STATUS", tokens[-1], len(tokens) - 1)

    for line_no, raw_line in parse_result.section_lines.get("OPTIONS", ()):
        tokens = _strip_comment_tokens(raw_line)
        if len(tokens) < 2:
            continue
        opt_kw = keyword_of("option_keyword", tokens[0].upper())
        if opt_kw in _SINGLE_NUMERIC_OPTIONS and _is_comma_decimal(tokens[1]):
            report_comma(line_no, "OPTIONS", tokens[1], 1)
        elif (
            len(tokens) >= 3
            and _is_comma_decimal(tokens[2])
            and (
                opt_kw in _THIRD_NUMERIC_OPTIONS
                or opt_kw in (_OPTION_DEMAND, _OPTION_UNBALANCED)
                or (
                    opt_kw == OPTION_PRESSURE
                    and keyword_of("pressure_sub_option", tokens[1].upper()) is not None
                )
            )
        ):
            report_comma(line_no, "OPTIONS", tokens[2], 2)

    for line_no, raw_line in parse_result.section_lines.get("TIMES", ()):
        tokens = _strip_comment_tokens(raw_line)
        for col in range(1, len(tokens)):
            if _is_comma_decimal(tokens[col]):
                report_comma(line_no, "TIMES", tokens[col], col)

    return findings


def check_compat(
    parse_result: ParseResult, *, target: Literal["2.2", "2.3"] = "2.2"
) -> list[Finding]:
    """Run EPANET 2.2 / 2.3 compatibility checks for ``target``."""
    if target == "2.3":
        return _check_23_compat(parse_result)
    return _check_22_compat(parse_result)
