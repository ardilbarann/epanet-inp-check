"""Classifier for EPANET 2.2 ``[OPTIONS]``, ``[TIMES]``, and ``[REPORT]`` lines.

Detects:
- Keywords written for another EPANET dialect (such as EPANET 3) that EPANET 2.2
  either rejects (``REFUSED``) or accepts silently without applying their value
  (``NOT_APPLIED``).
- Plain EPANET 2.2 multi-word ``[OPTIONS]`` keywords written with only two tokens
  (for example ``Demand 1.51``, ``Specific 0.8``, ``Emitter 0.7``, ``Minimum 5``,
  ``Required 20``, ``Pressure Exponent``, ``Hydraulics Save``), which EPANET 2.2
  accepts without error while silently ignoring the value because it reads column 3.
- Plain EPANET 2.2 lines missing required sub-keywords or node arguments
  (``QUALITY TRACE`` without a node ID, ``UNBALANCED <non-STOP/CONTINUE>``,
  missing values in ``[TIMES]`` or ``[REPORT]``).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from itertools import islice

from epanet_inp_check.epanet_limits import LINE_MAX_BYTES
from epanet_inp_check.epanet_text import check_options_line
from epanet_inp_check.epanet_tokens import (
    DIALECT_KEYWORDS,
    EPANET_SEPARATORS,
    OPTION_FLOW_UNITS,
    OPTION_PRESSURE,
    QUALITY_TRACE_WORD,
    TIME_SETTINGS_WITH_SUB_KEYWORD,
    DialectKeyword,
    DialectVerdict,
    canonical,
    epanet_option_tokens,
    first_quoted_token_abuts_text,
    keyword_of,
    resolve,
)
from epanet_inp_check.model.network import _epanet_split
from epanet_inp_check.units import pressure_line_rejected_token

DIALECT_NAME = "EPANET 3"
DIALECT_FAMILY_EN = "EPANET 3 or a version derived from it"
DIALECT_FAMILY_TR = "EPANET 3'ün ya da ondan türetilmiş bir sürümün"

LINE_REFUSED_CODE = "E_INP_LINE_REFUSED"
LINE_NOT_APPLIED_CODE = "W_INP_LINE_NOT_APPLIED"

_DIALECT_BY_PLACE = {(row.section, row.keyword): row for row in DIALECT_KEYWORDS}

# Plain EPANET 2.2 multi-word [OPTIONS] keywords measured to accept a two-token
# line silently (rc=0) without modifying any hydraulic parameter because EPANET 2.2
# reads their value from column 3 (Tok[2]).
_PLAIN_THREE_TOKEN_OPTIONS: dict[str, tuple[str, str]] = {
    "DEMAND": (
        "DEMAND MULTIPLIER <value> or DEMAND MODEL <DDA|PDA>",
        "DEMAND MULTIPLIER <değer> veya DEMAND MODEL <DDA|PDA>",
    ),
    "SPEC": ("SPECIFIC GRAVITY <value>", "SPECIFIC GRAVITY <değer>"),
    "EMIT": ("EMITTER EXPONENT <value>", "EMITTER EXPONENT <değer>"),
    "MINI": ("MINIMUM PRESSURE <value>", "MINIMUM PRESSURE <değer>"),
    "REQ": ("REQUIRED PRESSURE <value>", "REQUIRED PRESSURE <değer>"),
    "HYDR": ("HYDRAULICS SAVE|USE <file>", "HYDRAULICS SAVE|USE <dosya>"),
}
_OPTION_QUALITY = keyword_of("option_keyword", "QUALITY")
_OPTION_UNBALANCED = keyword_of("option_keyword", "UNBALANCED")

_SHOWN_CHARS = 40
_MAX_BLOCK_LINES = 1000
_MAX_BLOCK_BYTES = 64 * 1024
_LINES_LISTED = 20

#: Maximum lines classified per section to bound worst-case work on crafted inputs.
MAX_LINES_CLASSIFIED = 10_000


class FlowUnitsSource(StrEnum):
    """Where a model's flow units come from."""

    #: The last ``UNITS`` line is valid and statically resolved.
    DECLARED = "declared"
    #: No ``UNITS`` line was present and no ``[OPTIONS]`` line blocked unit resolution.
    ENGINE_DEFAULT = "engine_default"
    #: Flow units could not be reliably determined statically.
    UNRECOGNISED = "unrecognised"


class LineFault(StrEnum):
    """Reason EPANET 2.2 refuses or ignores a line."""

    UNKNOWN_KEYWORD = "unknown_keyword"
    NO_VALUE = "no_value"
    NEEDS_SUB_WORD = "needs_sub_word"
    NEEDS_NODE = "needs_node"
    INVALID_SUB_WORD = "invalid_sub_word"
    MISSING_THIRD_TOKEN = "missing_third_token"


@dataclass(frozen=True)
class LineReading:
    """Classification of one ``[OPTIONS]``, ``[TIMES]``, or ``[REPORT]`` line."""

    section: str
    keyword: str
    verdict: DialectVerdict
    fault: LineFault | None = None
    entry: DialectKeyword | None = None
    #: The line's tokens joined by a single space.
    text: str = ""
    #: Expected 3-token form when ``fault is LineFault.MISSING_THIRD_TOKEN``.
    expected_form_en: str = ""
    expected_form_tr: str = ""

    @property
    def code(self) -> str:
        if self.verdict is DialectVerdict.NOT_APPLIED:
            return LINE_NOT_APPLIED_CODE
        return LINE_REFUSED_CODE


def _engine_upper(token: str) -> str:
    """Fold ASCII letters only, matching EPANET's ``match()`` behaviour."""
    return "".join(char if char.isascii() else "\0" for char in token).upper()


def _quoted(line: str) -> bool:
    return '"' in line.split(";", 1)[0]


def _bytes(line: str) -> int:
    return len(line.encode("utf-8", "surrogatepass"))


def _over_engine_limit(line: str) -> bool:
    return _bytes(line) > LINE_MAX_BYTES


def _names_a_section(tokens: list[str]) -> bool:
    return bool(tokens) and tokens[0].startswith("[")


def quotes_a_section_header(line: str) -> bool:
    """True when EPANET's tokeniser reads the first token as a ``[SECTION]`` header."""
    tokens, _ = epanet_option_tokens(line)
    return _names_a_section(tokens)


def _tokens(line: str) -> list[str] | None:
    """Return EPANET tokens when statically well-defined, or ``None`` otherwise."""
    if "\0" in line or _over_engine_limit(line) or first_quoted_token_abuts_text(line):
        return None
    tokens, unterminated = epanet_option_tokens(line)
    if unterminated or not tokens or _names_a_section(tokens):
        return None
    if any(separator in token for token in tokens for separator in EPANET_SEPARATORS):
        return None
    return tokens


def _dialect(section: str, tokens: list[str]) -> DialectKeyword | None:
    first = _engine_upper(tokens[0])
    row = _DIALECT_BY_PLACE.get((section, first))
    if row is None and len(tokens) >= 2:
        joined = _DIALECT_BY_PLACE.get((section, f"{first}_{_engine_upper(tokens[1])}"))
        if joined is not None and joined.two_words:
            return joined
    return row


def _refused(section: str, tokens: list[str], fault: LineFault) -> LineReading:
    row = _dialect(section, tokens)
    keyword = row.keyword if row is not None else tokens[0]
    return LineReading(section, keyword, DialectVerdict.REFUSED, fault, row, text=" ".join(tokens))


def read_option_line(line: str) -> LineReading | None:
    """Classify an ``[OPTIONS]`` line for EPANET 2.2 refusal or silent non-application."""
    tokens = _tokens(line)
    if tokens is None or len(tokens) < 2:
        return None
    opt_kw = keyword_of("option_keyword", _engine_upper(tokens[0]))
    if opt_kw is None:
        return _refused("OPTIONS", tokens, LineFault.UNKNOWN_KEYWORD)

    row = _dialect("OPTIONS", tokens)
    if row is not None:
        if row.verdict is DialectVerdict.REFUSED:
            if pressure_line_rejected_token(line) is None:
                return None
            return _refused("OPTIONS", tokens, LineFault.UNKNOWN_KEYWORD)
        if len(tokens) != 2 or _quoted(line):
            return None
        if row.reads_as == "QUALITY" and _engine_upper(tokens[1]).startswith(QUALITY_TRACE_WORD):
            return _refused("OPTIONS", tokens, LineFault.NEEDS_NODE)
        return LineReading("OPTIONS", row.keyword, row.verdict, entry=row, text=" ".join(tokens))

    if _quoted(line):
        return None

    # Plain EPANET 2.2 two-token lines that EPANET 2.2 either refuses or silently ignores.
    if opt_kw == _OPTION_UNBALANCED:
        second_upper = _engine_upper(tokens[1])
        if not (second_upper.startswith("STOP") or second_upper.startswith("CONT")):
            return LineReading(
                "OPTIONS",
                tokens[0],
                DialectVerdict.REFUSED,
                LineFault.INVALID_SUB_WORD,
                text=" ".join(tokens),
            )
        return None

    if len(tokens) != 2:
        return None

    if opt_kw == _OPTION_QUALITY and _engine_upper(tokens[1]).startswith(QUALITY_TRACE_WORD):
        return LineReading(
            "OPTIONS",
            tokens[0],
            DialectVerdict.REFUSED,
            LineFault.NEEDS_NODE,
            text=" ".join(tokens),
        )

    if opt_kw == OPTION_PRESSURE and (
        keyword_of("pressure_sub_option", _engine_upper(tokens[1])) is not None
    ):
        return LineReading(
            "OPTIONS",
            tokens[0],
            DialectVerdict.NOT_APPLIED,
            LineFault.MISSING_THIRD_TOKEN,
            text=" ".join(tokens),
            expected_form_en="PRESSURE EXPONENT <value>",
            expected_form_tr="PRESSURE EXPONENT <değer>",
        )

    expected = _PLAIN_THREE_TOKEN_OPTIONS.get(opt_kw)
    if expected is not None:
        return LineReading(
            "OPTIONS",
            tokens[0],
            DialectVerdict.NOT_APPLIED,
            LineFault.MISSING_THIRD_TOKEN,
            text=" ".join(tokens),
            expected_form_en=expected[0],
            expected_form_tr=expected[1],
        )
    return None


def read_time_line(line: str) -> LineReading | None:
    """Classify a ``[TIMES]`` line for EPANET 2.2 keyword/value refusals."""
    tokens = _tokens(line)
    if tokens is None:
        return None
    setting = keyword_of("time_setting", _engine_upper(tokens[0]))
    if setting is None:
        return _refused("TIMES", tokens, LineFault.UNKNOWN_KEYWORD)
    if _quoted(line):
        return None
    if len(tokens) < 2:
        return _refused("TIMES", tokens, LineFault.NO_VALUE)
    if setting in TIME_SETTINGS_WITH_SUB_KEYWORD and (
        resolve("time_sub_keyword", _engine_upper(tokens[1])) is None
    ):
        return _refused("TIMES", tokens, LineFault.NEEDS_SUB_WORD)
    return None


def read_report_line(line: str) -> LineReading | None:
    """Classify a ``[REPORT]`` line for unknown keywords or missing values."""
    tokens = _tokens(line)
    if tokens is None:
        return None
    if keyword_of("report_keyword", _engine_upper(tokens[0])) is None:
        return _refused("REPORT", tokens, LineFault.UNKNOWN_KEYWORD)
    if len(tokens) < 2 and not _quoted(line):
        return _refused("REPORT", tokens, LineFault.NO_VALUE)
    return None


def shown_text(text: str) -> str:
    """Sanitise and truncate an untrusted token for display in diagnostic messages."""
    safe = "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text[: _SHOWN_CHARS + 1]
    )
    return safe if len(safe) <= _SHOWN_CHARS else safe[: _SHOWN_CHARS - 1] + "…"


_NOUN = {
    "OPTIONS": ("an option", "seçenek"),
    "REPORT": ("a report setting", "rapor ayarı"),
    "TIMES": ("a time setting", "zaman ayarı"),
}


def _hint(entry: DialectKeyword) -> tuple[str, str]:
    if entry.counterpart is None:
        return "", ""
    return (
        f" (the EPANET 2.2 keyword is {entry.counterpart}; check the value)",
        f" (EPANET 2.2'deki anahtar sözcük {entry.counterpart}; değeri kontrol edin)",
    )


def _not_applied_messages(keyword: str, entry: DialectKeyword) -> tuple[str, str]:
    reads_as = entry.reads_as
    hint_en, hint_tr = _hint(entry)
    if reads_as == "QUALITY":
        result_en = "reads the next word as a chemical's name or an analysis type"
        result_tr = "sonraki sözcüğü kimyasal adı ya da analiz türü sayar"
    elif entry.solver:
        result_en = "does not apply a solver choice (EPANET 2.2 has no solver option)"
        result_tr = "çözücü seçimi uygulamaz (EPANET 2.2'de çözücü seçeneği yoktur)"
    else:
        result_en = "does not read its value"
        result_tr = "değerini okumaz"
    return (
        f"'{keyword}' is a keyword of {DIALECT_FAMILY_EN}: EPANET 2.2 accepts this line as "
        f"{reads_as} and {result_en}{hint_en}",
        f"'{keyword}' {DIALECT_FAMILY_TR} anahtar sözcüğü: EPANET 2.2 bu satırı {reads_as} olarak "
        f"kabul eder ve {result_tr}{hint_tr}",
    )


def line_messages(reading: LineReading) -> tuple[str, str]:
    """Build English and Turkish diagnostic messages for one ``LineReading``."""
    keyword = shown_text(reading.keyword)
    noun_en, noun_tr = _NOUN[reading.section]
    entry = reading.entry
    if reading.verdict is DialectVerdict.NOT_APPLIED:
        if entry is not None:
            return _not_applied_messages(keyword, entry)
        shown_line = shown_text(reading.text)
        return (
            f"'{shown_line}' has only two tokens: EPANET 2.2 accepts this line silently without "
            f"applying its value (expected three tokens: {reading.expected_form_en})",
            f"'{shown_line}' satırında yalnızca iki belirteç var: EPANET 2.2 bu satırı sessizce "
            f"kabul eder ancak değerini uygulamaz (üç belirteç beklenir: "
            f"{reading.expected_form_tr})",
        )
    refuses_en, refuses_tr = "EPANET rejects this file", "EPANET bu dosyayı reddeder"
    if reading.fault is LineFault.NEEDS_NODE:
        if entry is not None:
            return (
                f"'{keyword}' is a keyword of {DIALECT_FAMILY_EN}: EPANET 2.2 reads this line as "
                f"QUALITY TRACE, which needs a node — {refuses_en}",
                f"'{keyword}' {DIALECT_FAMILY_TR} anahtar sözcüğü: EPANET 2.2 bu satırı "
                f"QUALITY TRACE olarak okur, bu da bir düğüm ister — {refuses_tr}",
            )
        return (
            f"'{shown_text(reading.text)}' specifies QUALITY TRACE with no node ID — {refuses_en}",
            f"'{shown_text(reading.text)}' düğüm kimliği olmadan QUALITY TRACE belirtiyor — "
            f"{refuses_tr}",
        )
    if reading.fault is LineFault.INVALID_SUB_WORD:
        return (
            f"'{shown_text(reading.text)}' needs STOP or CONTINUE as its second word — "
            f"{refuses_en}",
            f"'{shown_text(reading.text)}' satırının ikinci sözcüğü STOP ya da CONTINUE olmalı "
            f"— {refuses_tr}",
        )
    if entry is not None:
        hint_en, hint_tr = _hint(entry)
        unset_en, unset_tr = (
            (
                "; the file's flow units could not be determined",
                "; dosyanın debi birimi belirlenemedi",
            )
            if entry.declares_flow_units
            else ("", "")
        )
        return (
            f"'{keyword}' is a keyword of {DIALECT_FAMILY_EN}, not {noun_en} EPANET 2.2 "
            f"reads{hint_en} — {refuses_en}{unset_en}",
            f"'{keyword}' {DIALECT_FAMILY_TR} anahtar sözcüğü, EPANET 2.2'nin okuduğu bir "
            f"{noun_tr} değil{hint_tr} — {refuses_tr}{unset_tr}",
        )
    if reading.fault is LineFault.NO_VALUE:
        return (
            f"'{keyword}' has no value — {refuses_en}",
            f"'{keyword}' satırında değer yok — {refuses_tr}",
        )
    if reading.fault is LineFault.NEEDS_SUB_WORD:
        return (
            f"'{keyword}' needs TIMESTEP or START as its second word — {refuses_en}",
            f"'{keyword}' satırının ikinci sözcüğü TIMESTEP ya da START olmalı — {refuses_tr}",
        )
    return (
        f"'{keyword}' is not {noun_en} EPANET 2.2 reads — {refuses_en}",
        f"'{keyword}' EPANET 2.2'nin okuduğu bir {noun_tr} değil — {refuses_tr}",
    )


def pressure_line_keyword(line: str) -> str | None:
    reading = read_option_line(line)
    return reading.keyword if reading is not None and reading.entry is not None else None


def rejected_pressure_keyword(option_lines: Iterable[str]) -> str | None:
    for line in option_lines:
        if pressure_line_rejected_token(line) is not None:
            return pressure_line_keyword(line)
    return None


def pressure_keyword_messages(keyword: str, token: str) -> tuple[str, str]:
    row = _DIALECT_BY_PLACE[("OPTIONS", keyword)]
    hint_en, hint_tr = _hint(row)
    token = shown_text(token)
    return (
        f"'{keyword}' is a keyword of {DIALECT_FAMILY_EN}, not an option EPANET 2.2 "
        f"reads{hint_en}: the engine takes this line for PRESSURE with the unit '{token}'",
        f"'{keyword}' {DIALECT_FAMILY_TR} anahtar sözcüğü, EPANET 2.2'nin okuduğu bir seçenek "
        f"değil{hint_tr}: motor bu satırı '{token}' birimli PRESSURE sanır",
    )


class _UnitsLine(Enum):
    READ = "read"
    UNREAD = "unread"
    REFUSED = "refused"


def _units_line(line: str) -> _UnitsLine | None:
    text = line.split(";", 1)[0]
    words = [tok.upper() for tok in _epanet_split(text.replace('"', " "))]
    if not words or keyword_of("option_keyword", words[0]) != OPTION_FLOW_UNITS:
        return None
    if '"' in text or check_options_line(text) is not None:
        return _UnitsLine.UNREAD
    if len(words) < 2:
        return None
    if canonical("flow_units", words[1]) is not None:
        return _UnitsLine.READ
    return _UnitsLine.REFUSED


def block_too_long_to_read(option_lines: Iterable[str]) -> bool:
    lines = list(option_lines)
    if len(lines) > _MAX_BLOCK_LINES:
        return True
    sizes = [_bytes(line) for line in lines]
    return max(sizes, default=0) > LINE_MAX_BYTES or sum(sizes) > _MAX_BLOCK_BYTES


def _keyword_left_unread(line: str) -> bool:
    if _tokens(line) is not None:
        return False
    tokens, _ = epanet_option_tokens(line)
    return bool(tokens) and keyword_of("option_keyword", _engine_upper(tokens[0])) is None


def _read_block(option_lines: Iterable[str]) -> tuple[FlowUnitsSource, bool]:
    lines = list(option_lines)
    if block_too_long_to_read(lines):
        return FlowUnitsSource.UNRECOGNISED, True
    last: _UnitsLine | None = None
    refused = False
    unread = False
    for line in lines:
        if quotes_a_section_header(line):
            return FlowUnitsSource.UNRECOGNISED, True
        declared = _units_line(line)
        if declared is _UnitsLine.REFUSED:
            return FlowUnitsSource.UNRECOGNISED, False
        if declared is not None:
            last = declared
            continue
        reading = read_option_line(line)
        if reading is None:
            unread = unread or _keyword_left_unread(line)
        elif reading.verdict is DialectVerdict.REFUSED:
            if reading.entry is not None and reading.entry.declares_flow_units:
                return FlowUnitsSource.UNRECOGNISED, False
            refused = True
    if last is _UnitsLine.READ:
        return FlowUnitsSource.DECLARED, False
    if last is _UnitsLine.UNREAD or unread:
        return FlowUnitsSource.UNRECOGNISED, True
    if refused:
        return FlowUnitsSource.UNRECOGNISED, False
    return FlowUnitsSource.ENGINE_DEFAULT, False


def options_not_read(option_lines: Iterable[str]) -> bool:
    return _read_block(option_lines)[1]


def flow_units_source(option_lines: Iterable[str]) -> FlowUnitsSource:
    """Determine whether flow units are declared, engine default, or unrecognised."""
    return _read_block(option_lines)[0]


@dataclass
class DialectSummary:
    """Aggregate counts and examples of dialect lines in ``[OPTIONS]``, ``[TIMES]``, ``[REPORT]``."""

    refused_count: int = 0
    not_applied_count: int = 0
    refused: list[str] = field(default_factory=list)
    not_applied: list[str] = field(default_factory=list)
    solver_lines: list[str] = field(default_factory=list)
    is_dialect: bool = False


def readings_of(
    option_lines: Iterable[str], time_lines: Iterable[str], report_lines: Iterable[str]
) -> Iterator[LineReading]:
    for read, lines in (
        (read_option_line, option_lines),
        (read_time_line, time_lines),
        (read_report_line, report_lines),
    ):
        for line in islice(lines, MAX_LINES_CLASSIFIED):
            if quotes_a_section_header(line):
                break
            reading = read(line)
            if reading is not None:
                yield reading


def dialect_summary(
    option_lines: Iterable[str], time_lines: Iterable[str], report_lines: Iterable[str]
) -> DialectSummary:
    summary = DialectSummary()
    for reading in readings_of(option_lines, time_lines, report_lines):
        quoted = shown_text(reading.text)
        if reading.verdict is DialectVerdict.NOT_APPLIED:
            summary.not_applied_count += 1
            if len(summary.not_applied) < _LINES_LISTED:
                summary.not_applied.append(quoted)
        else:
            summary.refused_count += 1
            if len(summary.refused) < _LINES_LISTED:
                summary.refused.append(quoted)
        if reading.entry is not None:
            summary.is_dialect = True
            if reading.entry.solver and len(summary.solver_lines) < _LINES_LISTED:
                summary.solver_lines.append(quoted)
    return summary
