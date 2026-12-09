"""Text hygiene rules ensuring canonical INP text is read identically by EPANET.

EPANET separates tokens on ASCII space, tab, CR, and LF only, ends C strings at
NUL, treats a leading ``[`` as a section header and ``;`` as a comment, opens a
quoted run on a token-initial ``"``, parses numbers with C ``atof``/``strtod``
(which accepts hex floats, ``inf``, and ``nan``), and matches ASCII keywords
only. ``unwritable_text`` inspects a ``Network`` and reports every text value
that breaks these invariants.
"""

from __future__ import annotations

import math
import re
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import TYPE_CHECKING, Literal, NamedTuple

from pydantic import BaseModel

from epanet_inp_check.epanet_tokens import (
    DEMAND_SUB_MODEL,
    OPTION_DEMAND,
    OPTION_FLOW_UNITS,
    OPTION_HEADLOSS,
    OPTION_PRESSURE,
    OPTION_SPECIFIC_GRAVITY,
    TOKEN_REGISTRY,
    VALVE_TYPE_GPV,
    epanet_option_tokens,
    keyword_of,
)
from epanet_inp_check.model.network import (
    _TIME_UNIT_SECONDS,
    Junction,
    Network,
    Pipe,
    Pump,
    Reservoir,
    Tank,
    Valve,
    _time_key,
    time_value_product,
)

if TYPE_CHECKING:
    from epanet_inp_check.validation.engine import Finding

RULES = (
    "nul",
    "line_break",
    "space_the_engine_does_not_separate_on",
    "separator",
    "empty",
    "section_header",
    "comment",
    "quote",
    "unencodable",
    "not_a_plain_number",
    "not_canonical",
    "not_printable_ascii",
    "clock",
    "time_value",
    "time_bound",
)

#: Unicode whitespace characters that Python ``str.split()`` splits on but EPANET does not.
PYTHON_ONLY_SEPARATORS = frozenset(
    "\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)

_PLAIN_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_HOURS_MINUTES = re.compile(r"^[0-9]+:[0-9]{1,2}(:[0-9]{1,2})?$")
_CLOCK = re.compile(r"^([0-9]{1,2})(:[0-5][0-9]){0,2}$")

#: Upper bound for written ``[TIMES]`` durations in seconds (1e10 hours).
TIMES_MAX_SECONDS = 10**10 * 3600


class TextViolation(NamedTuple):
    section: str
    element_type: str | None
    element_id: str | None
    field: str
    rule: str
    text: str


class UnwritableText(Exception):
    """Raised by ``write_inp`` when a ``Network`` contains ambiguous or unwriteable text."""

    def __init__(self, violations: list[TextViolation]):
        super().__init__(f"{len(violations)} text(s) the engine would read differently")
        self.violations = violations


def plain_number(token: str) -> bool:
    """Return True iff ``token`` is a finite ASCII decimal number."""
    return bool(_PLAIN_NUMBER.fullmatch(token)) and math.isfinite(float(token))


def _begins_like_a_number(token: str) -> bool:
    return bool(token) and (token[0] in "0123456789+-." or token[:3].lower() in ("inf", "nan"))


def _printable_ascii(text: str, space: bool = False) -> bool:
    return all(0x21 <= ord(c) <= 0x7E or (space and c == " ") for c in text)


def _unencodable(text: str) -> bool:
    return any(0xD800 <= ord(c) <= 0xDFFF for c in text)


def _characters(text: str, *, python_only: bool = True) -> str | None:
    if "\x00" in text:
        return "nul"
    if "\r" in text or "\n" in text:
        return "line_break"
    if python_only and not PYTHON_ONLY_SEPARATORS.isdisjoint(text):
        return "space_the_engine_does_not_separate_on"
    return None


def check_id(text: str) -> str | None:
    """Validate an element, pattern, or curve identifier."""
    if (
        text.isascii()
        and text.isprintable()
        and " " not in text
        and ";" not in text
        and text[:1] not in ("", "[", '"')
    ):
        return None
    if rule := _characters(text, python_only=False):
        return rule
    if " " in text or "\t" in text:
        return "separator"
    if text == "":
        return "empty"
    if text.startswith("["):
        return "section_header"
    if ";" in text:
        return "comment"
    if text.startswith('"'):
        return "quote"
    if _unencodable(text):
        return "unencodable"
    return None


def check_number(text: str) -> str | None:
    if rule := _characters(text):
        return rule
    if " " in text or "\t" in text:
        return "separator"
    if text == "":
        return "empty"
    if _unencodable(text):
        return "unencodable"
    return None if plain_number(text) else "not_a_plain_number"


def check_keyword(family: str, text: str) -> str | None:
    """Validate that ``text`` is a canonical export spelling in ``family``."""
    if rule := _characters(text):
        return rule
    if " " in text or "\t" in text:
        return "separator"
    return None if text in TOKEN_REGISTRY[family].canonical_spellings() else "not_canonical"


def _check_bound(text: str) -> str | None:
    if rule := check_id(text):
        return rule
    return None if _printable_ascii(text) else "not_printable_ascii"


def _status_tokens(text: str) -> list[str]:
    return [token for token in text.replace("\t", " ").split(" ") if token]


def check_status_entry(text: str, *, one_token: bool = False) -> str | None:
    """Validate a ``[STATUS]`` value or range entry."""
    if rule := _characters(text):
        return rule
    tokens = _status_tokens(text)
    if not tokens:
        return "empty"
    if one_token and len(tokens) != 1:
        return "separator"
    if '"' in text:
        return "quote"
    *bounds, value = tokens
    for bound in bounds:
        if rule := _check_bound(bound):
            return rule
    if _unencodable(value):
        return "unencodable"
    if _begins_like_a_number(value) and not plain_number(value):
        return "not_a_plain_number"
    if not _printable_ascii(value):
        return "not_printable_ascii"
    return None


# --- [OPTIONS] ----------------------------------------------------------------

_KEYWORD, _WORD, _NUMBER, _ID, _NAME = "keyword", "word", "number", "id", "name"


def _option(spelling: str) -> str:
    keyword = keyword_of("option_keyword", spelling)
    if keyword is None:  # pragma: no cover
        raise RuntimeError(f"[OPTIONS] keyword {spelling!r} no longer resolves")
    return keyword


_OPTION_POSITIONS: dict[str, tuple[str, ...]] = {
    OPTION_FLOW_UNITS: (_KEYWORD,),
    OPTION_HEADLOSS: (_KEYWORD,),
    **dict.fromkeys(
        map(
            _option,
            (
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
            ),
        ),
        (_NUMBER,),
    ),
    **dict.fromkeys(
        (OPTION_SPECIFIC_GRAVITY, *map(_option, ("EMITTER", "MINIMUM", "REQUIRED"))),
        (_WORD, _NUMBER),
    ),
    _option("UNBALANCED"): (_KEYWORD, _NUMBER),
    _option("PATTERN"): (_ID,),
    _option("MAP"): (_NAME,),
    _option("VERIFY"): (_NAME,),
    _option("HYDRAULICS"): (_KEYWORD, _NAME),
}
_OPTION_QUALITY = _option("QUALITY")
_OPTION_EMITTER = _option("EMITTER")
_SPLIT_READ_OPTIONS = frozenset({OPTION_FLOW_UNITS, OPTION_HEADLOSS})


def _option_positions(
    keyword: str, tokens: list[str], *, target: Literal["2.2", "2.3"] = "2.2"
) -> tuple[str, ...]:
    second = tokens[1].upper() if len(tokens) > 1 else ""
    if keyword == OPTION_PRESSURE:
        if keyword_of("pressure_sub_option", second) is not None:
            return (_WORD, _NUMBER)
        return (_KEYWORD,)
    if keyword == OPTION_DEMAND:
        if keyword_of("demand_option_sub_keyword", second) == DEMAND_SUB_MODEL:
            return (_WORD, _KEYWORD)
        return (_WORD, _NUMBER)
    if keyword == _OPTION_EMITTER and target == "2.3" and second.startswith("BACK"):
        return (_WORD, _KEYWORD)
    if keyword == _OPTION_QUALITY:
        if keyword_of("reference_trace", second) is not None:
            return (_KEYWORD, _ID)
        return (_NAME, _NAME)
    return _OPTION_POSITIONS.get(keyword, ())


def _token_kind(kind: str, token: str) -> str | None:
    if _unencodable(token):
        return "unencodable"
    if kind == _NUMBER:
        return None if plain_number(token) else "not_a_plain_number"
    if kind in (_KEYWORD, _WORD):
        return None if _printable_ascii(token, space=True) else "not_printable_ascii"
    return None


def check_options_line(line: str, *, target: Literal["2.2", "2.3"] = "2.2") -> str | None:
    """Validate one stored ``[OPTIONS]`` line."""
    if rule := _characters(line):
        return rule
    if line.lstrip(" \t").startswith("["):
        return "section_header"
    if ";" in line:
        return "comment"
    tokens, _unterminated = epanet_option_tokens(line)
    if not tokens:
        return None
    first = line.split()[0]
    if not _printable_ascii(first):
        return "not_printable_ascii"
    keyword = keyword_of("option_keyword", tokens[0].upper())
    if keyword is None:
        return None
    if keyword in _SPLIT_READ_OPTIONS and '"' in line:
        return "quote"
    positions = _option_positions(keyword, tokens, target=target)
    for index, token in enumerate(tokens[1:]):
        kind = positions[index] if index < len(positions) else _WORD
        if rule := _token_kind(kind, token):
            return rule
    return None


# --- [TIMES] ------------------------------------------------------------------

_TIME_START = keyword_of("time_setting", "START")
_TIME_STATISTIC = keyword_of("time_setting", "STATISTIC")


def check_clock(value: str) -> str | None:
    """Validate a ``START CLOCKTIME`` value."""
    if rule := _characters(value):
        return rule
    words = value.split()
    if not 1 <= len(words) <= 2:
        return "clock"
    match = _CLOCK.match(words[0])
    if match is None:
        return "clock"
    hour = int(match.group(1))
    if len(words) == 1:
        return None if hour <= 23 else "clock"
    meridiem = words[1]
    if not _printable_ascii(meridiem) or keyword_of("clock_meridiem", meridiem.upper()) is None:
        return "clock"
    return None if 1 <= hour <= 12 else "clock"


def _decimal_context() -> Context:
    return Context(
        prec=28,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


def _exact_seconds(words: list[str]) -> Decimal:
    if _HOURS_MINUTES.match(words[0]):
        hours, minutes, *rest = (int(part) for part in words[0].split(":"))
        return Decimal(hours * 3600 + minutes * 60 + (rest[0] if rest else 0))
    with localcontext(_decimal_context()):
        if len(words) == 1:
            return Decimal(words[0]) * 3600
        unit = keyword_of("time_unit", words[1].upper())
        if unit is None:  # pragma: no cover
            raise ValueError(f"not a time unit: {words[1]!r}")
        return Decimal(words[0]) * Decimal(_TIME_UNIT_SECONDS[unit])


def check_time_value(value: str) -> str | None:
    """Validate a ``[TIMES]`` duration/timestep value."""
    if rule := _characters(value):
        return rule
    words = value.split()
    if not words or len(words) > 2:
        return "time_value"
    if not (_HOURS_MINUTES.match(words[0]) or plain_number(words[0])):
        return "time_value"
    if len(words) == 2 and (
        not _printable_ascii(words[1]) or keyword_of("time_unit", words[1].upper()) is None
    ):
        return "time_value"
    try:
        seconds = time_value_product(value)
    except (ValueError, OverflowError):
        return "time_value"
    if seconds is None or not math.isfinite(seconds):
        return "time_value"
    try:
        exact = _exact_seconds(words)
    except (ArithmeticError, ValueError):
        return "time_value"
    if exact < 0 or exact != exact.to_integral_value():
        return "time_value"
    return "time_bound" if seconds > TIMES_MAX_SECONDS else None


def time_value_seconds(value: str) -> int:
    """Return whole seconds for a value accepted by ``check_time_value``."""
    return int(_exact_seconds(value.split()))


def check_times_line(line: str) -> str | None:
    """Validate one stored ``[TIMES]`` line."""
    if rule := _characters(line):
        return rule
    if line.lstrip(" \t").startswith("["):
        return "section_header"
    if ";" in line:
        return "comment"
    if '"' in line:
        return "quote"
    resolved = _time_key(line)
    if resolved is None:
        return None
    words = line.split()
    if not all(_printable_ascii(word) for word in words[: resolved[2]]):
        return "not_printable_ascii"
    value = " ".join(words[resolved[2] :])
    if resolved[0] == _TIME_START:
        return check_clock(value)
    if resolved[0] == _TIME_STATISTIC:
        return (
            None
            if all(_printable_ascii(w) for w in words[resolved[2] :])
            else "not_printable_ascii"
        )
    return check_time_value(value)


def check_structure(line: str, *, title: bool) -> str | None:
    """Validate a ``[TITLE]`` or passthrough section line."""
    if "\r" in line or "\n" in line:
        return "line_break"
    data = line if title else line.split(";", 1)[0]
    if not title and "\x00" in data:
        return "nul"
    return "section_header" if data.lstrip(" \t").startswith("[") else None


# --- Whole-network check ------------------------------------------------------

_NODE_REFERENCES = ("start_node", "end_node")
_PATTERN_REFERENCES = ("demand_pattern", "head_pattern", "speed_pattern")
_CURVE_REFERENCES = ("volume_curve", "head_curve", "valve_curve")


class _Table(NamedTuple):
    attr: str
    section: str
    kind: str
    node_refs: tuple[str, ...]
    pattern_refs: tuple[str, ...]
    curve_refs: tuple[str, ...]


def _table(attr: str, section: str, kind: str, cls: type[BaseModel]) -> _Table:
    def present(names: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(name for name in names if name in cls.model_fields)

    return _Table(
        attr,
        section,
        kind,
        present(_NODE_REFERENCES),
        present(_PATTERN_REFERENCES),
        present(_CURVE_REFERENCES),
    )


_ELEMENT_TABLES = (
    _table("junctions", "JUNCTIONS", "junction", Junction),
    _table("reservoirs", "RESERVOIRS", "reservoir", Reservoir),
    _table("tanks", "TANKS", "tank", Tank),
    _table("pipes", "PIPES", "pipe", Pipe),
    _table("pumps", "PUMPS", "pump", Pump),
    _table("valves", "VALVES", "valve", Valve),
)
_SHOWN = 80


def _shown(text: str) -> str:
    return ascii(text)[:_SHOWN]


def unwritable_text(
    net: Network, *, target: Literal["2.2", "2.3"] = "2.2"
) -> list[TextViolation]:
    """Return every place where ``write_inp`` would emit text EPANET reads differently."""
    found: list[TextViolation] = []

    def record(
        section: str,
        element_type: str | None,
        element_id: str | None,
        field: str,
        rule: str | None,
        text: str,
    ) -> None:
        if rule is not None:
            found.append(
                TextViolation(section, element_type, element_id, field, rule, _shown(text))
            )

    nodes = set(net.node_ids())
    links = set(net.link_ids())
    for attr, section, kind, node_refs, pattern_refs, curve_refs in _ELEMENT_TABLES:
        for ident, element in getattr(net, attr).items():
            record(section, kind, ident, "id", check_id(ident), ident)
            for name in node_refs:
                value = getattr(element, name)
                if value is not None and value not in nodes:
                    record(section, kind, ident, name, check_id(value), value)
            for name in pattern_refs:
                value = getattr(element, name)
                if value and value not in net.patterns:
                    record(section, kind, ident, name, check_id(value), value)
            for name in curve_refs:
                value = getattr(element, name)
                if value and value not in net.curves:
                    record(section, kind, ident, name, check_id(value), value)
            if attr == "pipes":
                record(
                    section,
                    kind,
                    ident,
                    "initial_status",
                    check_keyword("link_status", element.initial_status),
                    element.initial_status,
                )
            elif attr == "valves":
                vtype_rule = (
                    None
                    if target == "2.3" and element.valve_type.upper() == "PCV"
                    else check_keyword("valve_type", element.valve_type)
                )
                record(section, kind, ident, "valve_type", vtype_rule, element.valve_type)
                gpv = keyword_of("valve_type", element.valve_type.upper()) == VALVE_TYPE_GPV
                if gpv:
                    if element.setting not in net.curves:
                        record(
                            section,
                            kind,
                            ident,
                            "setting",
                            check_id(element.setting),
                            element.setting,
                        )
                else:
                    record(
                        section,
                        kind,
                        ident,
                        "setting",
                        check_number(element.setting),
                        element.setting,
                    )
    for pattern_id in net.patterns:
        record("PATTERNS", None, pattern_id, "id", check_id(pattern_id), pattern_id)
    for curve_id in net.curves:
        record("CURVES", None, curve_id, "id", check_id(curve_id), curve_id)
    for row in net.demands:
        if row.junction_id not in nodes:
            record(
                "DEMANDS",
                "junction",
                row.junction_id,
                "junction_id",
                check_id(row.junction_id),
                row.junction_id,
            )
        if row.pattern and row.pattern not in net.patterns:
            record(
                "DEMANDS",
                "junction",
                row.junction_id,
                "pattern",
                check_id(row.pattern),
                row.pattern,
            )
    for link_id, entry in net.initial_status.items():
        link_kind = net.link_kind(link_id)
        if len(_status_tokens(entry)) > 1:
            record("STATUS", link_kind, link_id, "id", _check_bound(link_id), link_id)
        elif link_kind is None:
            record("STATUS", None, link_id, "id", check_id(link_id), link_id)
        record("STATUS", link_kind, link_id, "status", check_status_entry(entry), entry)
    for node_id in net.coordinates:
        if node_id not in nodes:
            record("COORDINATES", None, node_id, "id", check_id(node_id), node_id)
    for link_id in net.vertices:
        if link_id not in links:
            record("VERTICES", None, link_id, "id", check_id(link_id), link_id)
    for number, line in enumerate(net.options.raw_lines, 1):
        record(
            "OPTIONS",
            None,
            None,
            f"line {number}",
            check_options_line(line, target=target),
            line,
        )
    for number, line in enumerate(net.times.raw_lines, 1):
        record("TIMES", None, None, f"line {number}", check_times_line(line), line)
    for name, lines in net.unparsed_sections.items():
        for number, line in enumerate(lines, 1):
            record(name, None, None, f"line {number}", check_structure(line, title=False), line)
    for number, line in enumerate(net.title, 1):
        record("TITLE", None, None, f"line {number}", check_structure(line, title=True), line)
    return found


RULE_REASONS: dict[str, tuple[str, str]] = {
    "nul": (
        "it contains a NUL character, where EPANET terminates the text",
        "NUL karakteri içeriyor; EPANET metni burada sonlandırır",
    ),
    "line_break": (
        "it contains an embedded line-break character (CR or LF), which splits lines "
        "differently across tools",
        "satır içi satır sonu karakteri (CR veya LF) içeriyor; farklı araçlar satırları "
        "farklı böler",
    ),
    "space_the_engine_does_not_separate_on": (
        "it contains a whitespace character other than ASCII space or tab, which Python "
        "splits on and EPANET does not",
        "ASCII boşluk ya da sekme dışında bir boşluk karakteri içeriyor; Python bunu "
        "ayırıcı sayar ancak EPANET saymaz",
    ),
    "separator": (
        "it contains a space or tab, which EPANET splits into separate tokens",
        "boşluk ya da sekme içeriyor; EPANET bunu ayrı belirteçlere böler",
    ),
    "empty": ("it is empty", "boş"),
    "section_header": (
        "it begins with '[', which EPANET reads as a section header",
        "'[' ile başlıyor; EPANET bunu bölüm başlığı olarak okur",
    ),
    "comment": (
        "it contains ';', where EPANET starts a comment",
        "';' içeriyor; EPANET burada açıklama başlatır",
    ),
    "quote": (
        "it contains a double quote, which EPANET tokenises differently from plain splitting",
        "çift tırnak içeriyor; EPANET bunu düz boşluk ayırmadan farklı belirteçler",
    ),
    "unencodable": (
        "it contains an unpaired surrogate code point that cannot be encoded as UTF-8",
        "UTF-8 olarak kodlanamayan eşlenmemiş bir vekil kod noktası içeriyor",
    ),
    "not_a_plain_number": (
        "it is not a plain finite ASCII decimal number (such as 30 or 0.25); EPANET may "
        "parse it differently",
        "0-9 rakamlarıyla yazılmış sonlu bir ondalık sayı değil (30 veya 0.25 gibi); EPANET "
        "bunu farklı okuyabilir",
    ),
    "not_canonical": (
        "it is not written in a canonical EPANET spelling",
        "standart EPANET yazımında değil",
    ),
    "not_printable_ascii": (
        "it contains a character outside printable ASCII where EPANET expects a keyword or number",
        "EPANET'in anahtar sözcük ya da sayı beklediği yerde yazdırılabilir ASCII dışında "
        "karakter içeriyor",
    ),
    "clock": (
        "it is not a valid clock time: H, H:MM, or H:MM:SS followed by AM/PM (hour 1-12) "
        "or nothing (hour 0-23)",
        "geçerli bir saat değeri değil: S, S:DD ya da S:DD:SS; ardından 1-12 saatle AM/PM "
        "ya da 0-23 saatle tek başına",
    ),
    "time_value": (
        "it is not a portable time value: H:MM, H:MM:SS, or a plain number with at most "
        "one unit, resolving to a non-negative whole number of seconds",
        "taşınabilir bir zaman değeri değil: S:DD, S:DD:SS ya da en çok bir birimle düz "
        "sayı; negatif olmayan tam saniyeye çözümlenmeli",
    ),
    "time_bound": (
        "it exceeds 10,000,000,000 hours, approaching EPANET's numeric overflow boundary",
        "10.000.000.000 saati aşıyor ve EPANET'in sayısal taşma sınırına yaklaşıyor",
    ),
}
if set(RULE_REASONS) != set(RULES):  # pragma: no cover
    raise RuntimeError("every text rule needs a reason in both languages")


def input_rule(text: str) -> str | None:
    """Check whether text contains characters EPANET handles differently from Python split."""
    if "\x00" in text:
        return "nul"
    if "\r" in text or "\n" in text:
        return "line_break"
    if any(c in PYTHON_ONLY_SEPARATORS for c in text):
        return "space_the_engine_does_not_separate_on"
    if any(ord(c) < 0x20 and c != "\t" for c in text) or "\x7f" in text:
        return "not_printable_ascii"
    return None


def printable_ascii(text: str) -> bool:
    return _printable_ascii(text)


def describe(violation: TextViolation) -> tuple[str, str]:
    """Format one ``TextViolation`` in English and Turkish."""
    where = f"[{violation.section}]"
    if violation.element_id is not None:
        where += f" {ascii(violation.element_id)[:_SHOWN]}"
    reason_en, reason_tr = RULE_REASONS[violation.rule]
    if violation.field.startswith("line "):
        field_tr = "satır " + violation.field.removeprefix("line ")
    else:
        field_tr = f"'{violation.field}' alanı"
    return (
        f"{where} {violation.field} {violation.text}: {reason_en}",
        f"{where} {field_tr} {violation.text}: {reason_tr}",
    )


UNWRITABLE_RECORDS_SHOWN = 50


def unwritable_text_finding(violations: list[TextViolation]) -> Finding:
    """Build a summary ``E_UNWRITABLE_TEXT`` finding from a non-empty violation list."""
    from epanet_inp_check.validation.engine import Finding

    count = len(violations)
    first_en, first_tr = describe(violations[0])
    return Finding(
        code="E_UNWRITABLE_TEXT",
        severity="error",
        message_en=(
            f"The model contains {count} text value(s) that EPANET reads differently from "
            f"standard whitespace-based parsers. First: {first_en}."
        ),
        message_tr=(
            f"Model, EPANET'in standart boşluk tabanlı ayrıştırıcılardan farklı okuyacağı "
            f"{count} metin değeri içeriyor. İlki: {first_tr}."
        ),
        details={
            "count": count,
            "violations": [v._asdict() for v in violations[:UNWRITABLE_RECORDS_SHOWN]],
        },
    )
