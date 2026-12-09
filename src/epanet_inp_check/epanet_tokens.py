"""Registry of EPANET 2.2 tokens and tokenization rules.

Every token recogniser in ``epanet_inp_check`` resolves through this module's
``resolve()``, ``canonical()``, and ``keyword_of()`` helpers rather than keeping
local ad-hoc string sets.

Lexical rules applied by EPANET 2.2
-----------------------------------
- ``match(str, substr)`` in EPANET ``input2.c`` succeeds when ``substr`` is a
  case-insensitive ASCII **prefix** of ``str``. Keyword tables therefore store
  the shortest accepted spelling (for example, ``UNIT`` for flow units,
  ``HEADL`` for headloss formula, ``HOU`` for hours).
- Section headers are compared **whole** between ``[`` and ``]``. Trailing text
  after ``]`` is ignored (``[OPTIONS] trailing`` is accepted), while
  ``[OPTION]`` or ``[OPTIONSX]`` fails with Error 200.
- An unrecognised token aborts the file with Error 200 rather than being
  silently ignored.

Accepted and rejected boundaries below were measured directly against EPANET
2.2.0 (``EN_getversion == 20200``) via direct C toolkit calls and are
re-verified by the engine-differential test suite.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property

#: Library version used to verify the measured keyword boundaries below.
MEASURED_AGAINST = "EPANET 2.2.0 (wntr-bundled libepanet2, EN_getversion 20200)"


class MatchRule(StrEnum):
    """How a token is compared with a registered keyword."""

    #: EPANET ``match()`` — the keyword must be a prefix of the token.
    PREFIX = "prefix"
    #: The whole token is compared (section names between brackets).
    WHOLE = "whole"


class DuplicatePolicy(StrEnum):
    """How EPANET resolves repeated declarations in a family."""

    LAST_WINS = "last_wins"
    FIRST_WINS = "first_wins"
    #: A repeat aborts the file (Error 200), e.g. a duplicate element ID.
    ERROR = "error"
    #: Repetition is not applicable (one token per element field).
    NOT_APPLICABLE = "not_applicable"


class Support(StrEnum):
    """How completely the checker models a token family."""

    #: Parsed into the canonical network model and round-tripped equivalently.
    FULL = "full"
    #: Recognised by EPANET and preserved verbatim in raw lines / passthrough sections.
    PRESERVED = "preserved"
    #: Recognised by EPANET, recorded as a row in a parsed section with a dedicated hazard rule.
    MISPARSED = "misparsed"


class RoundTrip(StrEnum):
    """How the INP writer re-emits tokens from a family."""

    #: The source line is re-emitted unchanged.
    VERBATIM = "verbatim"
    #: The token is re-emitted using the family's canonical spelling.
    CANONICAL_SPELLING = "canonical_spelling"
    #: The writer emits the tokens kept by the parser so EPANET reads the same semantics.
    ENGINE_EQUIVALENT = "engine_equivalent"


@dataclass(frozen=True)
class Token:
    """One registered EPANET token with its measured acceptance boundary."""

    #: Shortest spelling EPANET accepts in ``match()``.
    keyword: str
    #: Hydraulic or structural meaning of the token.
    meaning: str
    #: Canonical spelling emitted by the writer.
    export_spelling: str
    #: Spellings measured as accepted by EPANET 2.2 and resolving to this token.
    accepted: tuple[str, ...] = ()
    #: Spellings measured as rejected (Error 200) by EPANET 2.2.
    rejected: tuple[str, ...] = ()

    def matches(self, token: str, rule: MatchRule) -> bool:
        upper = token.strip().upper()
        if rule is MatchRule.PREFIX:
            return upper.startswith(self.keyword)
        return upper == self.keyword


@dataclass(frozen=True)
class TokenFamily:
    """A set of EPANET tokens sharing a context, match rule, and duplicate policy."""

    name: str
    meaning: str
    context: str
    match_rule: MatchRule
    duplicate_policy: DuplicatePolicy
    support: Support
    round_trip: RoundTrip
    unsupported_behaviour: str
    differential_tests: tuple[str, ...]
    tokens: tuple[Token, ...] = ()
    epanet_version: str = MEASURED_AGAINST
    rejected: tuple[str, ...] = ()
    partial_note: str = ""

    def resolve(self, token: str) -> Token | None:
        """Return the token EPANET selects for ``token``, or ``None`` if rejected."""
        for entry in self._longest_first:
            if entry.matches(token, self.match_rule):
                return entry
        return None

    @cached_property
    def _longest_first(self) -> tuple[Token, ...]:
        return tuple(sorted(self.tokens, key=lambda t: -len(t.keyword)))

    def keywords(self) -> tuple[str, ...]:
        return tuple(t.keyword for t in self.tokens)

    def canonical_spellings(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(t.export_spelling for t in self.tokens))


# --- Keywords from other EPANET dialects (e.g. EPANET 3) ----------------------
# EPANET 3 renamed several [OPTIONS], [TIMES], and [REPORT] keywords and added
# others. Some prefix-match an EPANET 2.2 keyword and are silently accepted
# without applying their value; others are refused with Error 200.


class DialectVerdict(StrEnum):
    """How EPANET 2.2 treats a line written in another EPANET dialect."""

    #: EPANET 2.2 rejects the file on this line.
    REFUSED = "refused"
    #: EPANET 2.2 accepts the line without applying its intended value.
    NOT_APPLIED = "not_applied"


@dataclass(frozen=True)
class DialectKeyword:
    """One keyword from another EPANET version with EPANET 2.2's measured behaviour."""

    keyword: str
    section: str
    verdict: DialectVerdict
    #: The EPANET 2.2 keyword that prefix-matches an accepted line.
    reads_as: str | None = None
    #: Nearest EPANET 2.2 counterpart spelling, when one exists.
    counterpart: str | None = None
    #: Also written as two space-separated words (e.g. ``Total Duration``).
    two_words: bool = False
    #: Names a hydraulic solver, which EPANET 2.2 has no option to select.
    solver: bool = False
    #: Declares the model's flow units.
    declares_flow_units: bool = False


_REFUSED = DialectVerdict.REFUSED
_NOT_APPLIED = DialectVerdict.NOT_APPLIED

#: ``UNITS SI`` (and any ``SI``-prefixed spelling) is accepted by EPANET 2.2 as ``LPS``.
FLOW_UNIT_SI_ALIAS = "SI"
#: ``QUALITY_NAME Trace`` reads as ``QUALITY TRACE`` with no node ID, which 2.2 refuses.
QUALITY_TRACE_WORD = "TRACE"

DIALECT_KEYWORDS: tuple[DialectKeyword, ...] = (
    DialectKeyword(
        "FLOW_UNITS", "OPTIONS", _REFUSED, counterpart="UNITS", declares_flow_units=True
    ),
    DialectKeyword("MAXIMUM_TRIALS", "OPTIONS", _REFUSED, counterpart="TRIALS"),
    DialectKeyword("RELATIVE_ACCURACY", "OPTIONS", _REFUSED, counterpart="ACCURACY"),
    DialectKeyword("IF_UNBALANCED", "OPTIONS", _REFUSED, counterpart="UNBALANCED"),
    DialectKeyword("SERVICE_PRESSURE", "OPTIONS", _REFUSED, counterpart="REQUIRED PRESSURE"),
    DialectKeyword("PRESSURE_EXPONENT", "OPTIONS", _REFUSED, counterpart="PRESSURE EXPONENT"),
    DialectKeyword("HEAD_TOLERANCE", "OPTIONS", _REFUSED),
    DialectKeyword("FLOW_TOLERANCE", "OPTIONS", _REFUSED),
    DialectKeyword("FLOW_CHANGE_LIMIT", "OPTIONS", _REFUSED),
    DialectKeyword("STEP_SIZING", "OPTIONS", _REFUSED),
    DialectKeyword("VALVE_REP_TYPE", "OPTIONS", _REFUSED),
    DialectKeyword("HYD_SOLVER", "OPTIONS", _REFUSED, solver=True),
    DialectKeyword("MATRIX_SOLVER", "OPTIONS", _REFUSED),
    DialectKeyword("TIME_WEIGHT", "OPTIONS", _REFUSED),
    DialectKeyword("TEMP_DISC_PARA", "OPTIONS", _REFUSED),
    DialectKeyword("LEAKAGE_MODEL", "OPTIONS", _REFUSED),
    DialectKeyword("LEAKAGE_COEFF1", "OPTIONS", _REFUSED),
    DialectKeyword("LEAKAGE_COEFF2", "OPTIONS", _REFUSED),
    DialectKeyword("TRACE_NODE", "OPTIONS", _REFUSED),
    DialectKeyword(
        "SPECIFIC_GRAVITY",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="SPECIFIC GRAVITY",
        counterpart="SPECIFIC GRAVITY",
    ),
    DialectKeyword(
        "SPECIFIC_VISCOSITY",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="SPECIFIC GRAVITY",
        counterpart="VISCOSITY",
    ),
    DialectKeyword(
        "SPECIFIC_DIFFUSIVITY",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="SPECIFIC GRAVITY",
        counterpart="DIFFUSIVITY",
    ),
    DialectKeyword(
        "DEMAND_PATTERN", "OPTIONS", _NOT_APPLIED, reads_as="DEMAND", counterpart="PATTERN"
    ),
    DialectKeyword(
        "DEMAND_MULTIPLIER",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="DEMAND",
        counterpart="DEMAND MULTIPLIER",
    ),
    DialectKeyword("DEMAND_MODEL", "OPTIONS", _NOT_APPLIED, reads_as="DEMAND"),
    DialectKeyword(
        "EMITTER_EXPONENT",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="EMITTER EXPONENT",
        counterpart="EMITTER EXPONENT",
    ),
    DialectKeyword(
        "MINIMUM_PRESSURE",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="MINIMUM PRESSURE",
        counterpart="MINIMUM PRESSURE",
    ),
    DialectKeyword("QUALITY_NAME", "OPTIONS", _NOT_APPLIED, reads_as="QUALITY"),
    DialectKeyword("QUALITY_UNITS", "OPTIONS", _NOT_APPLIED, reads_as="QUALITY"),
    DialectKeyword(
        "QUALITY_TOLERANCE", "OPTIONS", _NOT_APPLIED, reads_as="QUALITY", counterpart="TOLERANCE"
    ),
    DialectKeyword("HYDRAULIC_SOLVER", "OPTIONS", _NOT_APPLIED, reads_as="HYDRAULICS", solver=True),
    DialectKeyword(
        "HYDRAULICS_FILE",
        "OPTIONS",
        _NOT_APPLIED,
        reads_as="HYDRAULICS",
        counterpart="HYDRAULICS SAVE / USE",
    ),
    DialectKeyword("TOTAL_DURATION", "TIMES", _REFUSED, counterpart="DURATION", two_words=True),
    DialectKeyword("REPORT_STATISTIC", "TIMES", _REFUSED, counterpart="STATISTIC", two_words=True),
    DialectKeyword("PATTERN_TIMESTEP", "TIMES", _REFUSED, counterpart="PATTERN TIMESTEP"),
    DialectKeyword("PATTERN_START", "TIMES", _REFUSED, counterpart="PATTERN START"),
    DialectKeyword("REPORT_TIMESTEP", "TIMES", _REFUSED, counterpart="REPORT TIMESTEP"),
    DialectKeyword("REPORT_START", "TIMES", _REFUSED, counterpart="REPORT START"),
    DialectKeyword("TRIALS", "REPORT", _REFUSED),
)

# --- Registry -----------------------------------------------------------------

_FAMILIES: list[TokenFamily] = [
    TokenFamily(
        name="section_header",
        meaning="which [SECTION] of the INP file the following lines belong to",
        context="anywhere; the name is the text between '[' and ']'",
        match_rule=MatchRule.WHOLE,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.CANONICAL_SPELLING,
        unsupported_behaviour="",
        differential_tests=(
            "test_section_header_spelling_matches_engine",
            "test_end_terminates_file_for_engine_and_parser",
        ),
        tokens=tuple(
            Token(keyword=name, meaning=f"[{name}] section", export_spelling=name)
            for name in (
                "TITLE",
                "JUNCTIONS",
                "RESERVOIRS",
                "TANKS",
                "PIPES",
                "PUMPS",
                "VALVES",
                "TAGS",
                "DEMANDS",
                "STATUS",
                "PATTERNS",
                "CURVES",
                "CONTROLS",
                "RULES",
                "ENERGY",
                "EMITTERS",
                "QUALITY",
                "SOURCES",
                "REACTIONS",
                "MIXING",
                "TIMES",
                "REPORT",
                "OPTIONS",
                "COORDINATES",
                "VERTICES",
                "LABELS",
                "BACKDROP",
                "ROUGHNESS",
                "END",
            )
        ),
        rejected=(
            "JUNCTION",
            "PIPE",
            "TAG",
            "CURVE",
            "PATTERN",
            "COORDINATE",
            "VERTEX",
            "LABEL",
            "OPTION",
            "TIME",
            "OPTIONSX",
            "ENDX",
            "EN",
            "FOOBAR",
            "ROUGH",
            "ROUGHNESSX",
            "DIAMETERS",
        ),
        partial_note=(
            "15 of these 29 EPANET 2.2 sections are parsed into typed structures and "
            "the remaining sections are preserved verbatim. Unknown section names are "
            "preserved in unparsed_sections and flagged because EPANET 2.2 rejects them."
        ),
    ),
    TokenFamily(
        name="report_keyword",
        meaning="which [REPORT] setting a line declares",
        context="[REPORT], first token of the line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "[REPORT] lines are preserved verbatim. Unknown first tokens or "
            "single-token lines are flagged because EPANET 2.2 rejects them."
        ),
        differential_tests=("test_report_keyword_matches_engine",),
        tokens=(
            Token("PAGE", "report page size", "PAGE", ("PAGE", "PAGESIZE"), ("PAG",)),
            Token("STATUS", "status report", "STATUS", ("STATUS", "STATUSX"), ("STATU", "STAT")),
            Token("SUMM", "summary report", "SUMMARY", ("SUMM", "SUMMARY"), ("SUM",)),
            Token("MESS", "report messages", "MESSAGES", ("MESS", "MESSAGES"), ("MES",)),
            Token("ENER", "energy report", "ENERGY", ("ENER", "ENERGY"), ("ENE",)),
            Token("NODE", "nodes to report", "NODES", ("NODE", "NODES"), ("NOD",)),
            Token("LINK", "links to report", "LINKS", ("LINK", "LINKS"), ("LIN",)),
            Token("FILE", "secondary report file", "FILE", ("FILE", "FILEX"), ("FIL",)),
            Token("ELEVATION", "elevation field", "ELEVATION", ("ELEVATION",), ("ELEV",)),
            Token("DEMAND", "demand field", "DEMAND", ("DEMAND",), ("DEMAN",)),
            Token("HEAD", "head and headloss fields", "HEAD", ("HEAD", "HEADLOSS"), ("HEA",)),
            Token("PRESSURE", "pressure field", "PRESSURE", ("PRESSURE",), ("PRESSUR", "PRES")),
            Token("QUALITY", "quality field", "QUALITY", ("QUALITY",), ("QUALIT", "QUAL")),
            Token("LENGTH", "length field", "LENGTH", ("LENGTH",), ("LENGT",)),
            Token("DIAMETER", "diameter field", "DIAMETER", ("DIAMETER",), ("DIAMETE", "DIA")),
            Token("FLOW", "flow field", "FLOW", ("FLOW",), ("FLO",)),
            Token("VELOCITY", "velocity field", "VELOCITY", ("VELOCITY",), ("VELOCIT", "VEL")),
            Token("STATE", "link status field", "STATE", ("STATE",), ("STAT",)),
            Token("SETTING", "link setting field", "SETTING", ("SETTING",), ("SETTIN",)),
            Token("REACTION", "reaction rate field", "REACTION", ("REACTION",), ("REACTIO",)),
            Token("F-FACTOR", "friction factor field", "F-FACTOR", ("F-FACTOR",), ("F-FACTO",)),
        ),
        rejected=("TRIALS", "WIBBLE", "POSITION", "FRICTION", "YES"),
    ),
    TokenFamily(
        name="option_keyword",
        meaning="which [OPTIONS] setting a line declares",
        context="[OPTIONS], first token of the line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "UNIT, HEADL, and PRESSURE are projected into typed fields on OptionsBlock; "
            "all [OPTIONS] lines are preserved verbatim in raw_lines."
        ),
        differential_tests=("test_option_keyword_shortest_accepted_prefix",),
        tokens=(
            Token(
                "UNIT",
                "flow units for the whole model",
                "UNITS",
                accepted=("UNIT", "UNITS", "UNITS-FLOW"),
                rejected=("UNI", "UN", "U"),
            ),
            Token(
                "HEADL",
                "head-loss formula",
                "HEADLOSS",
                accepted=("HEADL", "HEADLOSS", "HEADLOSSX"),
                rejected=("HEAD", "HEA"),
            ),
            Token(
                "PRESSURE",
                "nodal pressure unit, or the PDA exponent",
                "PRESSURE",
                accepted=("PRESSURE", "PRESSURES", "PRESSURE-UNITS"),
                rejected=("PRESSUR", "PRESS"),
            ),
            Token(
                "VISC",
                "kinematic viscosity multiplier",
                "VISCOSITY",
                accepted=("VISC", "VISCOSITY"),
                rejected=("VIS",),
            ),
            Token(
                "SPEC",
                "specific gravity",
                "SPECIFIC GRAVITY",
                accepted=("SPEC", "SPECIFIC"),
                rejected=("SPE",),
            ),
            Token(
                "TRIAL",
                "maximum solver trials",
                "TRIALS",
                accepted=("TRIAL", "TRIALS"),
                rejected=("TRIA",),
            ),
            Token(
                "ACCU",
                "convergence accuracy",
                "ACCURACY",
                accepted=("ACCU", "ACCURACY"),
                rejected=("ACC",),
            ),
            Token(
                "QUAL",
                "water-quality analysis type",
                "QUALITY",
                accepted=("QUAL", "QUALITY"),
                rejected=("QUA",),
            ),
            Token(
                "DEMAND",
                "demand multiplier or demand model",
                "DEMAND",
                accepted=("DEMAND", "DEMANDS"),
                rejected=("DEMAN",),
            ),
            Token(
                "EMIT",
                "emitter exponent",
                "EMITTER EXPONENT",
                accepted=("EMIT", "EMITTER"),
                rejected=("EMI",),
            ),
            Token(
                "UNBA",
                "behaviour when the solver does not converge",
                "UNBALANCED",
                accepted=("UNBA", "UNBALANCED"),
                rejected=("UNB",),
            ),
            Token(
                "PATT",
                "default demand pattern",
                "PATTERN",
                accepted=("PATT", "PATTERN"),
                rejected=("PAT",),
            ),
            Token(
                "TOLER",
                "water-quality tolerance",
                "TOLERANCE",
                accepted=("TOLER", "TOLERANCE"),
                rejected=("TOLE",),
            ),
            Token("MAP", "map file name", "MAP", accepted=("MAP", "MAPFILE"), rejected=("MA",)),
            Token(
                "HEADERROR",
                "head-error convergence limit",
                "HEADERROR",
                accepted=("HEADERROR",),
                rejected=("HEADERRO", "HEADE"),
            ),
            Token(
                "FLOWCHANGE",
                "flow-change convergence limit",
                "FLOWCHANGE",
                accepted=("FLOWCHANGE",),
                rejected=("FLOWCHANG", "FLOW"),
            ),
            Token(
                "MINI",
                "minimum pressure for pressure-driven analysis",
                "MINIMUM PRESSURE",
                accepted=("MINI", "MINIMUM"),
                rejected=("MIN", "MI"),
            ),
            Token(
                "REQ",
                "required pressure for pressure-driven analysis",
                "REQUIRED PRESSURE",
                accepted=("REQ", "REQUIRED"),
                rejected=("RE",),
            ),
            Token(
                "CHECKFREQ",
                "status-check frequency",
                "CHECKFREQ",
                accepted=("CHECKFREQ",),
                rejected=("CHECKFRE", "CHECK"),
            ),
            Token(
                "MAXCHECK",
                "maximum status checks",
                "MAXCHECK",
                accepted=("MAXCHECK",),
                rejected=("MAXCHEC", "MAX"),
            ),
            Token(
                "DAMPLIMIT",
                "damping limit",
                "DAMPLIMIT",
                accepted=("DAMPLIMIT",),
                rejected=("DAMPLIMI", "DAMP"),
            ),
            Token(
                "HYDR",
                "read or write a saved hydraulics file",
                "HYDRAULICS",
                accepted=("HYDR", "HYDRAULICS", "HYDRAULICSX"),
                rejected=("HYD", "HY"),
            ),
            Token(
                "SEGM",
                "maximum water-quality segments",
                "SEGMENTS",
                accepted=("SEGM", "SEGMENTS", "SEGMENTSX"),
                rejected=("SEG",),
            ),
            Token("HTOL", "head tolerance", "HTOL", accepted=("HTOL", "HTOLX"), rejected=("HTO",)),
            Token("QTOL", "flow tolerance", "QTOL", accepted=("QTOL", "QTOLX"), rejected=("QTO",)),
            Token(
                "RQTOL",
                "reaction-flow tolerance",
                "RQTOL",
                accepted=("RQTOL", "RQTOLX"),
                rejected=("RQTO",),
            ),
            Token(
                "DIFF",
                "molecular diffusivity multiplier",
                "DIFFUSIVITY",
                accepted=("DIFF", "DIFFUSIVITY", "DIFFUSIVITYX"),
                rejected=("DIF",),
            ),
            Token(
                "PREC",
                "reporting precision",
                "PRECISION",
                accepted=("PREC", "PRECISION", "PRECISIONX"),
                rejected=("PRE",),
            ),
            Token(
                "VERI",
                "verification file",
                "VERIFY",
                accepted=("VERI", "VERIFY", "VERIFYX"),
                rejected=("VER",),
            ),
        ),
        rejected=("WIBBLE", "XYZ"),
        partial_note=(
            "All 29 EPANET 2.2 option keywords and their shortest prefixes were "
            "measured directly against EPANET 2.2.0."
        ),
    ),
    TokenFamily(
        name="flow_units",
        meaning="the flow unit, which determines the model's unit system",
        context="[OPTIONS], value token of a UNIT line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour="",
        differential_tests=("test_flow_unit_token_selects_engine_unit_system",),
        tokens=(
            Token(
                "CFS",
                "cubic feet per second (US)",
                "CFS",
                accepted=("CFS", "CFSX"),
                rejected=("CF",),
            ),
            Token(
                "GPM",
                "US gallons per minute (US)",
                "GPM",
                accepted=("GPM", "GPMX"),
                rejected=("GP", "G"),
            ),
            Token(
                "MGD",
                "million US gallons per day (US)",
                "MGD",
                accepted=("MGD", "MGDX"),
                rejected=("MG",),
            ),
            Token(
                "IMGD",
                "million imperial gallons per day (US)",
                "IMGD",
                accepted=("IMGD", "IMGDX"),
                rejected=("IMG",),
            ),
            Token(
                "AFD",
                "acre-feet per day (US)",
                "AFD",
                accepted=("AFD", "AFDX"),
                rejected=("AF",),
            ),
            Token(
                "LPS",
                "litres per second (SI)",
                "LPS",
                accepted=("LPS", "LPSX"),
                rejected=("LP",),
            ),
            Token(
                "LPM",
                "litres per minute (SI)",
                "LPM",
                accepted=("LPM", "LPMX"),
                rejected=("LP",),
            ),
            Token(
                "MLD",
                "megalitres per day (SI)",
                "MLD",
                accepted=("MLD", "MLDX"),
                rejected=("ML",),
            ),
            Token(
                "CMH",
                "cubic metres per hour (SI)",
                "CMH",
                accepted=("CMH", "CMHX"),
                rejected=("CM",),
            ),
            Token(
                "CMD",
                "cubic metres per day (SI)",
                "CMD",
                accepted=("CMD", "CMDX"),
                rejected=("CM",),
            ),
            Token(
                "SI",
                "SI alias interpreted as litres per second (LPS) by EPANET 2.2",
                "LPS",
                accepted=("SI", "SIX"),
                rejected=("S",),
            ),
        ),
        rejected=("LITRES", "GALLONS", "XYZ"),
    ),
    TokenFamily(
        name="pressure_units",
        meaning="the declared nodal pressure unit (which EPANET 2.2 may ignore or coerce)",
        context="[OPTIONS], value token of a PRESSURE line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour="",
        differential_tests=("test_pressure_option_semantics_matches_engine",),
        tokens=(
            Token(
                "PSI", "pounds per square inch", "PSI", accepted=("PSI", "PSIG"), rejected=("PS",)
            ),
            Token("KPA", "kilopascals", "KPA", accepted=("KPA", "KPASCAL"), rejected=("KP",)),
            Token(
                "METERS",
                "metres of water",
                "METERS",
                accepted=("METERS", "METERSX"),
                rejected=("METER", "M", "MTR"),
            ),
        ),
        rejected=("BAR", "FEET", "FT", "KILOPASCALS", "M", "METER"),
    ),
    TokenFamily(
        name="pressure_sub_option",
        meaning="a PRESSURE line whose second token is not a pressure unit",
        context="[OPTIONS], second token of a PRESSURE line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "The pressure-driven analysis exponent line is preserved verbatim in raw_lines "
            "and distinguished from PRESSURE unit declarations."
        ),
        differential_tests=("test_pressure_option_semantics_matches_engine",),
        tokens=(
            Token(
                "EXP",
                "pressure-driven-analysis exponent",
                "EXPONENT",
                accepted=("EXP", "EXPO", "EXPONENT", "EXPONENTIAL", "EXPRESS"),
                rejected=("EX", "E", "EXQ"),
            ),
        ),
    ),
    TokenFamily(
        name="headloss_formula",
        meaning="which head-loss formula the solver uses for every pipe",
        context="[OPTIONS], value token of a HEADL line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour="",
        differential_tests=("test_headloss_formula_token_selects_engine_formula",),
        tokens=(
            Token(
                "H-W",
                "Hazen-Williams",
                "H-W",
                accepted=("H-W", "H-WX"),
                rejected=("H", "HW", "H-", "HAZEN"),
            ),
            Token(
                "D-W",
                "Darcy-Weisbach",
                "D-W",
                accepted=("D-W", "D-WX", "D-WEISBACH"),
                rejected=("D", "DW", "D-"),
            ),
            Token(
                "C-M",
                "Chezy-Manning",
                "C-M",
                accepted=("C-M", "C-MX"),
                rejected=("C", "CM", "C-"),
            ),
        ),
        rejected=("X", "DARCY", "MANNING"),
    ),
    TokenFamily(
        name="link_status",
        meaning="a pipe's initial status, or that it is a check valve",
        context="[PIPES], status column (8th token)",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.NOT_APPLICABLE,
        support=Support.FULL,
        round_trip=RoundTrip.CANONICAL_SPELLING,
        unsupported_behaviour="",
        differential_tests=("test_link_status_token_selects_engine_status",),
        tokens=(
            Token(
                "OPEN", "initially open", "OPEN", accepted=("OPEN", "OPENX"), rejected=("OP", "O")
            ),
            Token(
                "CLOSED",
                "initially closed",
                "CLOSED",
                accepted=("CLOSED", "CLOSEDX", "CLOSED-VALVE"),
                rejected=("CLOS", "CL", "C"),
            ),
            Token(
                "CV",
                "check valve — a pipe type rather than a binary status",
                "CV",
                accepted=("CV", "CVX", "CVALVE"),
                rejected=(),
            ),
        ),
        rejected=("X", "1", "SHUT"),
    ),
    TokenFamily(
        name="valve_type",
        meaning="which kind of control valve a [VALVES] row declares",
        context="[VALVES], type column (5th token)",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.NOT_APPLICABLE,
        support=Support.FULL,
        round_trip=RoundTrip.CANONICAL_SPELLING,
        unsupported_behaviour="",
        differential_tests=("test_valve_type_token_selects_engine_link_type",),
        tokens=(
            Token(
                "PRV",
                "pressure-reducing valve (link type 3)",
                "PRV",
                accepted=("PRV", "PRVX", "PRV-STATION"),
                rejected=("PR", "P"),
            ),
            Token(
                "PSV",
                "pressure-sustaining valve (link type 4)",
                "PSV",
                accepted=("PSV", "PSVX"),
                rejected=("PS",),
            ),
            Token(
                "PBV",
                "pressure-breaker valve (link type 5)",
                "PBV",
                accepted=("PBV", "PBVX"),
                rejected=("PB",),
            ),
            Token(
                "FCV",
                "flow-control valve (link type 6)",
                "FCV",
                accepted=("FCV", "FCVX"),
                rejected=("FC",),
            ),
            Token(
                "TCV",
                "throttle-control valve (link type 7)",
                "TCV",
                accepted=("TCV", "TCVX"),
                rejected=("TC",),
            ),
            Token(
                "GPV",
                "general-purpose valve (link type 8)",
                "GPV",
                accepted=("GPV", "GPVX"),
                rejected=("GP",),
            ),
        ),
        rejected=("X", "VALVE", "CV"),
    ),
    TokenFamily(
        name="pump_keyword",
        meaning="which property a [PUMPS] keyword/value pair declares",
        context="[PUMPS], property keywords after the two node columns",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.CANONICAL_SPELLING,
        unsupported_behaviour="",
        differential_tests=("test_pump_keyword_selects_engine_property",),
        tokens=(
            Token(
                "POWER",
                "constant-power rating",
                "POWER",
                accepted=("POWER", "POWERX"),
                rejected=("POW", "PO", "P"),
            ),
            Token(
                "HEAD", "head curve id", "HEAD", accepted=("HEAD", "HEADX"), rejected=("HEA", "H")
            ),
            Token(
                "SPEED",
                "relative speed setting",
                "SPEED",
                accepted=("SPEED", "SPEEDX"),
                rejected=("SPD", "SPE"),
            ),
            Token(
                "PATTERN",
                "speed pattern id",
                "PATTERN",
                accepted=("PATTERN", "PATTERNX"),
                rejected=("PAT", "PA"),
            ),
        ),
        rejected=("XYZ", "CURVE"),
    ),
    TokenFamily(
        name="demands_keyword",
        meaning=(
            "whether a [DEMANDS] line is a demand row or the section's global "
            "demand-MULTIPLIER line"
        ),
        context="[DEMANDS], first token of each line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.MISPARSED,
        round_trip=RoundTrip.ENGINE_EQUIVALENT,
        unsupported_behaviour=(
            "The parser stores such a line as a DemandCategory keyed by the keyword spelling; "
            "validation emits W_DEMANDS_MULTIPLY_KEYWORD and effective_demands excludes it "
            "from nodal demand totals while write_inp preserves engine-equivalent tokens."
        ),
        differential_tests=("test_demands_multiply_keyword_matches_engine",),
        tokens=(
            Token(
                "MULT",
                "global demand multiplier; last declaration wins and scales every junction demand",
                "MULTIPLY",
                accepted=(
                    "MULT",
                    "MULTI",
                    "MULTIPLY",
                    "MULTIPLYX",
                    "MULTIPLY_ZONE",
                    "MULTIPLIER",
                ),
            ),
        ),
    ),
    TokenFamily(
        name="demand_option_sub_keyword",
        meaning=(
            "whether an [OPTIONS] DEMAND line declares the demand MODEL or the "
            "global demand MULTIPLIER"
        ),
        context="[OPTIONS] DEMAND, second token of the line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "Preserved verbatim in OptionsBlock.raw_lines and interpreted read-only "
            "by effective_engine_options."
        ),
        differential_tests=("test_demand_model_and_multiplier_match_engine",),
        partial_note=(
            "A second token shorter than MODEL falls through to the numeric multiplier form "
            "rather than failing on the keyword itself."
        ),
        tokens=(
            Token(
                "MODEL",
                "demand-model declaration; the third token names DDA or PDA",
                "MODEL",
                accepted=("MODEL", "MODELS", "MODELX"),
            ),
        ),
    ),
    TokenFamily(
        name="demand_model_value",
        meaning="which demand model an [OPTIONS] DEMAND MODEL line selects",
        context="[OPTIONS] DEMAND MODEL, third token of the line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "Preserved verbatim in OptionsBlock.raw_lines and interpreted read-only "
            "by effective_engine_options."
        ),
        differential_tests=("test_demand_model_and_multiplier_match_engine",),
        tokens=(
            Token(
                "DDA",
                "demand-driven analysis — full demand delivered regardless of pressure",
                "DDA",
                accepted=("DDA", "DDAX"),
                rejected=("D", "DD"),
            ),
            Token(
                "PDA",
                "pressure-driven analysis — delivered demand depends on nodal pressure",
                "PDA",
                accepted=("PDA", "PDAX"),
                rejected=("P", "PD", "FIXED"),
            ),
        ),
    ),
    TokenFamily(
        name="time_setting",
        meaning="which [TIMES] parameter a line sets",
        context="[TIMES], first token of the line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour="",
        differential_tests=("test_time_setting_and_units_match_engine",),
        tokens=(
            Token(
                "DURA",
                "total simulation duration",
                "DURATION",
                accepted=("DURA", "DURATION", "DURATIONX"),
                rejected=("DUR", "DU"),
            ),
            Token(
                "HYDR",
                "hydraulic timestep",
                "HYDRAULIC TIMESTEP",
                accepted=("HYDR", "HYDRAULIC", "HYDRAULICX"),
                rejected=("HYD", "HY"),
            ),
            Token(
                "QUAL",
                "water-quality timestep",
                "QUALITY TIMESTEP",
                accepted=("QUAL", "QUALITY", "QUALITYX"),
                rejected=("QUA",),
            ),
            Token(
                "PATT",
                "pattern timestep or pattern start",
                "PATTERN TIMESTEP",
                accepted=("PATT", "PATTERN", "PATTERNX"),
                rejected=("PAT",),
            ),
            Token(
                "REPO",
                "report timestep or report start",
                "REPORT TIMESTEP",
                accepted=("REPO", "REPORT", "REPORTX"),
                rejected=("REP",),
            ),
            Token(
                "RULE",
                "rule evaluation timestep",
                "RULE TIMESTEP",
                accepted=("RULE", "RULEX"),
                rejected=("RUL",),
            ),
            Token(
                "STAT",
                "reporting statistic",
                "STATISTIC",
                accepted=("STAT", "STATISTIC", "STATISTICX"),
                rejected=("STA",),
            ),
            Token(
                "STAR",
                "clock time at which the simulation starts",
                "START CLOCKTIME",
                accepted=("STAR", "START", "STARTX"),
                rejected=("STA", "ST"),
            ),
            Token(
                "MINI",
                "minimum water-quality travel time",
                "MINIMUM TRAVELTIME",
                accepted=("MINI", "MINIMUM", "MINIMUMX"),
                rejected=("MIN", "MI"),
            ),
        ),
        rejected=("XYZ",),
    ),
    TokenFamily(
        name="time_sub_keyword",
        meaning="which of two parameters a PATTERN or REPORT [TIMES] line sets",
        context="[TIMES], second token of a PATTERN or REPORT line",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.LAST_WINS,
        support=Support.FULL,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour="",
        differential_tests=("test_time_setting_and_units_match_engine",),
        tokens=(
            Token(
                "TIME",
                "...TIMESTEP",
                "TIMESTEP",
                accepted=("TIME", "TIMESTEP", "TIMESTEPX"),
                rejected=("T", "TI"),
            ),
            Token(
                "STAR",
                "...START",
                "START",
                accepted=("STAR", "START", "STARX", "STARTX", "STARTED"),
                rejected=("S", "ST", "STA"),
            ),
        ),
        rejected=("XYZ",),
    ),
    TokenFamily(
        name="time_unit",
        meaning="the unit of a [TIMES] value written as '<number> <unit>'",
        context="[TIMES], token following a numeric time value",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.NOT_APPLICABLE,
        support=Support.FULL,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour="",
        differential_tests=("test_time_setting_and_units_match_engine",),
        tokens=(
            Token(
                "SEC", "seconds", "SEC", accepted=("SEC", "SECONDS", "SECX"), rejected=("SE", "S")
            ),
            Token(
                "MIN", "minutes", "MIN", accepted=("MIN", "MINUTES", "MINX"), rejected=("MI", "M")
            ),
            Token(
                "HOU",
                "hours",
                "HOURS",
                accepted=("HOU", "HOUR", "HOURS", "HOURSX"),
                rejected=("HR", "H", "HO"),
            ),
            Token("DAY", "days", "DAYS", accepted=("DAY", "DAYS", "DAYSX"), rejected=("DA", "D")),
        ),
        rejected=("HR", "XYZ", "WEEKS"),
    ),
    TokenFamily(
        name="tank_overflow",
        meaning="whether a tank may overflow rather than back up into the network",
        context="[TANKS], overflow column (9th token)",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.NOT_APPLICABLE,
        support=Support.FULL,
        round_trip=RoundTrip.CANONICAL_SPELLING,
        unsupported_behaviour="",
        differential_tests=("test_tank_overflow_token_matches_engine",),
        tokens=(
            Token("YES", "the tank overflows", "YES", accepted=("YES", "YESX"), rejected=("Y",)),
            Token(
                "NO", "the tank does not overflow", "NO", accepted=("NO", "NOX"), rejected=("N",)
            ),
        ),
        rejected=("TRUE", "FALSE", "XYZ", "Y", "N"),
    ),
    TokenFamily(
        name="clock_meridiem",
        meaning="the AM/PM suffix of a START CLOCKTIME value",
        context="[TIMES], token following a START CLOCKTIME value",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.NOT_APPLICABLE,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "Clock times are left in the raw [TIMES] line and re-emitted verbatim."
        ),
        differential_tests=("test_clock_meridiem_token_matches_engine",),
        tokens=(
            Token("AM", "before noon", "AM", accepted=("AM", "AMX"), rejected=("A",)),
            Token("PM", "after noon", "PM", accepted=("PM", "PMX"), rejected=("P",)),
        ),
    ),
    TokenFamily(
        name="reference_trace",
        meaning="QUALITY TRACE mode keyword in [OPTIONS]",
        context="[OPTIONS] QUALITY TRACE mode",
        match_rule=MatchRule.PREFIX,
        duplicate_policy=DuplicatePolicy.NOT_APPLICABLE,
        support=Support.PRESERVED,
        round_trip=RoundTrip.VERBATIM,
        unsupported_behaviour=(
            "Preserved verbatim in OptionsBlock.raw_lines; used to identify node-ID position."
        ),
        differential_tests=("test_quality_trace_matches_engine",),
        tokens=(
            Token("TRACE", "water quality trace mode", "TRACE", accepted=("TRACE", "TRACES")),
        ),
    ),
]

TOKEN_REGISTRY: dict[str, TokenFamily] = {f.name: f for f in _FAMILIES}

#: Sections parsed into typed canonical structures; all other sections round-trip verbatim.
PARSED_SECTIONS: frozenset[str] = frozenset(
    {
        "TITLE",
        "JUNCTIONS",
        "RESERVOIRS",
        "TANKS",
        "PIPES",
        "PUMPS",
        "VALVES",
        "DEMANDS",
        "PATTERNS",
        "CURVES",
        "STATUS",
        "COORDINATES",
        "VERTICES",
        "OPTIONS",
        "TIMES",
    }
)
#: Section header that terminates EPANET input parsing.
END_SECTION = "END"

#: [TIMES] settings requiring a sub-keyword (TIMESTEP or START) in token 2.
TIME_SETTINGS_WITH_SUB_KEYWORD: frozenset[str] = frozenset({"PATT", "REPO"})
#: [TIMES] settings whose second token is a descriptive word rather than the value.
TIME_SETTINGS_WITH_DESCRIPTIVE_WORD: frozenset[str] = frozenset(
    {"HYDR", "QUAL", "RULE", "STAR", "MINI", "PATT", "REPO"}
)

# Named canonical keywords used by internal modules.
HEADLOSS_HAZEN_WILLIAMS = "H-W"
HEADLOSS_DARCY_WEISBACH = "D-W"
HEADLOSS_CHEZY_MANNING = "C-M"
LINK_STATUS_OPEN = "OPEN"
LINK_STATUS_CLOSED = "CLOSED"
LINK_STATUS_CHECK_VALVE = "CV"
PUMP_POWER = "POWER"
PUMP_HEAD_CURVE = "HEAD"
PUMP_SPEED = "SPEED"
PUMP_SPEED_PATTERN = "PATTERN"
OPTION_FLOW_UNITS = "UNIT"
OPTION_HEADLOSS = "HEADL"
OPTION_PRESSURE = "PRESSURE"
OPTION_DEMAND = "DEMAND"
DEMAND_SUB_MODEL = "MODEL"
DEMAND_MODEL_DDA = "DDA"
DEMAND_MODEL_PDA = "PDA"
OPTION_SPECIFIC_GRAVITY = "SPEC"
OPTION_PATTERN = "PATT"
TIME_DURATION = "DURA"
TIME_HYDRAULIC = "HYDR"
TIME_REPORT = "REPO"
TIME_SUB_TIMESTEP = "TIME"
TIME_QUALITY = "QUAL"
TIME_PATTERN = "PATT"
TIME_RULE = "RULE"
TIME_SUB_START = "STAR"
TANK_OVERFLOW_YES = "YES"
TANK_OVERFLOW_NO = "NO"
VALVE_TYPE_GPV = "GPV"
VALVE_TYPE_PRV = "PRV"
VALVE_TYPE_PSV = "PSV"
VALVE_TYPE_FCV = "FCV"
VALVE_TYPE_PBV = "PBV"
VALVE_TYPE_TCV = "TCV"
SECTION_COORDINATES = "COORDINATES"
SECTION_VERTICES = "VERTICES"

_NAMED_KEYWORDS: tuple[tuple[str, str, str], ...] = (
    ("headloss_formula", "HEADLOSS_HAZEN_WILLIAMS", HEADLOSS_HAZEN_WILLIAMS),
    ("headloss_formula", "HEADLOSS_DARCY_WEISBACH", HEADLOSS_DARCY_WEISBACH),
    ("headloss_formula", "HEADLOSS_CHEZY_MANNING", HEADLOSS_CHEZY_MANNING),
    ("link_status", "LINK_STATUS_OPEN", LINK_STATUS_OPEN),
    ("link_status", "LINK_STATUS_CLOSED", LINK_STATUS_CLOSED),
    ("link_status", "LINK_STATUS_CHECK_VALVE", LINK_STATUS_CHECK_VALVE),
    ("pump_keyword", "PUMP_POWER", PUMP_POWER),
    ("pump_keyword", "PUMP_HEAD_CURVE", PUMP_HEAD_CURVE),
    ("pump_keyword", "PUMP_SPEED", PUMP_SPEED),
    ("pump_keyword", "PUMP_SPEED_PATTERN", PUMP_SPEED_PATTERN),
    ("option_keyword", "OPTION_FLOW_UNITS", OPTION_FLOW_UNITS),
    ("option_keyword", "OPTION_HEADLOSS", OPTION_HEADLOSS),
    ("option_keyword", "OPTION_PRESSURE", OPTION_PRESSURE),
    ("option_keyword", "OPTION_DEMAND", OPTION_DEMAND),
    ("demand_option_sub_keyword", "DEMAND_SUB_MODEL", DEMAND_SUB_MODEL),
    ("demand_model_value", "DEMAND_MODEL_DDA", DEMAND_MODEL_DDA),
    ("demand_model_value", "DEMAND_MODEL_PDA", DEMAND_MODEL_PDA),
    ("option_keyword", "OPTION_SPECIFIC_GRAVITY", OPTION_SPECIFIC_GRAVITY),
    ("option_keyword", "OPTION_PATTERN", OPTION_PATTERN),
    ("flow_units", "FLOW_UNIT_SI_ALIAS", FLOW_UNIT_SI_ALIAS),
    ("time_setting", "TIME_DURATION", TIME_DURATION),
    ("time_setting", "TIME_HYDRAULIC", TIME_HYDRAULIC),
    ("time_setting", "TIME_REPORT", TIME_REPORT),
    ("time_sub_keyword", "TIME_SUB_TIMESTEP", TIME_SUB_TIMESTEP),
    ("time_setting", "TIME_QUALITY", TIME_QUALITY),
    ("time_setting", "TIME_PATTERN", TIME_PATTERN),
    ("time_setting", "TIME_RULE", TIME_RULE),
    ("time_sub_keyword", "TIME_SUB_START", TIME_SUB_START),
    ("tank_overflow", "TANK_OVERFLOW_YES", TANK_OVERFLOW_YES),
    ("tank_overflow", "TANK_OVERFLOW_NO", TANK_OVERFLOW_NO),
    ("valve_type", "VALVE_TYPE_GPV", VALVE_TYPE_GPV),
    ("valve_type", "VALVE_TYPE_PRV", VALVE_TYPE_PRV),
    ("valve_type", "VALVE_TYPE_PSV", VALVE_TYPE_PSV),
    ("valve_type", "VALVE_TYPE_FCV", VALVE_TYPE_FCV),
    ("valve_type", "VALVE_TYPE_PBV", VALVE_TYPE_PBV),
    ("valve_type", "VALVE_TYPE_TCV", VALVE_TYPE_TCV),
    ("section_header", "SECTION_COORDINATES", SECTION_COORDINATES),
    ("section_header", "SECTION_VERTICES", SECTION_VERTICES),
)

# --- Resolvers ----------------------------------------------------------------


def epanet_match(keyword: str, token: str) -> bool:
    """EPANET's ``match()`` rule: True when ``keyword`` is a prefix of ``token``."""
    return token.upper().startswith(keyword)


def resolve(family: str, token: str) -> Token | None:
    """Return the token EPANET selects for ``token`` in ``family``, or ``None``."""
    return TOKEN_REGISTRY[family].resolve(token)


def canonical(family: str, token: str) -> str | None:
    """Return the canonical export spelling for ``token``, or ``None``."""
    entry = resolve(family, token)
    return entry.export_spelling if entry else None


def keyword_of(family: str, token: str) -> str | None:
    """Return the registered keyword that ``token`` resolves to, or ``None``."""
    entry = resolve(family, token)
    return entry.keyword if entry else None


def section_name(line: str) -> str | None:
    """Extract the ``[SECTION]`` name EPANET reads from a header line, or ``None``.

    EPANET compares the exact text between ``[`` and ``]`` and discards anything
    after ``]`` (so ``[OPTIONS] trailing`` resolves to ``"OPTIONS"``, whereas
    ``[ OPTIONS ]`` returns ``" OPTIONS "`` which is not a known section).
    """
    text = line.strip()
    if not text.startswith("["):
        return None
    close = text.find("]")
    if close < 0:
        return None
    return text[1:close].upper()


def is_known_section(name: str) -> bool:
    """Return True when EPANET 2.2 accepts ``name`` as a section header."""
    return resolve("section_header", name) is not None


def is_parsed_section(name: str) -> bool:
    """Return True when ``name`` is parsed into typed canonical model structures."""
    return name in PARSED_SECTIONS


def declared_tokens(family: str) -> tuple[str, ...]:
    """Return every registered accepted spelling for ``family``."""
    fam = TOKEN_REGISTRY[family]
    out: list[str] = []
    for entry in fam.tokens:
        out.append(entry.keyword)
        out.extend(entry.accepted)
    return tuple(dict.fromkeys(out))


def resolve_last(family: str, tokens: Iterable[str]) -> Token | None:
    """Apply ``family``'s duplicate policy across repeated declarations."""
    fam = TOKEN_REGISTRY[family]
    chosen: Token | None = None
    for token in tokens:
        entry = fam.resolve(token)
        if entry is None:
            continue
        if fam.duplicate_policy is DuplicatePolicy.FIRST_WINS and chosen is not None:
            continue
        chosen = entry
    return chosen


# --- Structural invariants ----------------------------------------------------


def validate_registry() -> list[str]:
    """Return structural inconsistencies in the token registry (empty == valid)."""
    problems: list[str] = []
    for name, fam in TOKEN_REGISTRY.items():
        if name != fam.name:
            problems.append(f"{name}: registry key does not match family name {fam.name!r}")
        if not fam.tokens:
            problems.append(f"{name}: family registers no tokens")
        if not fam.differential_tests:
            problems.append(f"{name}: family names no engine-differential test")
        if fam.support is Support.PRESERVED and not fam.unsupported_behaviour:
            problems.append(
                f"{name}: preserved-but-uninterpreted family must document its handling"
            )
        if fam.support is Support.FULL and fam.unsupported_behaviour:
            problems.append(f"{name}: a fully supported family has no unsupported behaviour")
        if fam.support is Support.MISPARSED:
            if fam.round_trip is not RoundTrip.ENGINE_EQUIVALENT:
                problems.append(
                    f"{name}: a MISPARSED family must declare ENGINE_EQUIVALENT round-trip"
                )
            if not fam.unsupported_behaviour:
                problems.append(f"{name}: a MISPARSED family must describe its behaviour")
        keywords = [t.keyword for t in fam.tokens]
        if len(set(keywords)) != len(keywords):
            problems.append(f"{name}: duplicate keywords {keywords}")
        for entry in fam.tokens:
            if not entry.meaning.strip():
                problems.append(f"{name}.{entry.keyword}: no semantic meaning recorded")
            if not entry.export_spelling.strip():
                problems.append(f"{name}.{entry.keyword}: no canonical export spelling")
            for spelling in entry.accepted:
                if not entry.matches(spelling, fam.match_rule):
                    problems.append(
                        f"{name}.{entry.keyword}: accepted spelling {spelling!r} does not "
                        f"match its own keyword under {fam.match_rule.value} matching"
                    )
            for spelling in entry.rejected:
                if fam.resolve(spelling) is not None:
                    problems.append(
                        f"{name}.{entry.keyword}: {spelling!r} is registered as rejected "
                        f"but the registry resolves it"
                    )
        if fam.match_rule is MatchRule.PREFIX:
            for a in keywords:
                for b in keywords:
                    if a != b and b.startswith(a):
                        problems.append(
                            f"{name}: keyword {a!r} is a prefix of {b!r}, making resolution "
                            f"order-dependent"
                        )
        for spelling in fam.rejected:
            if fam.resolve(spelling) is not None:
                problems.append(
                    f"{name}: {spelling!r} is registered as rejected but the registry resolves it"
                )
    known = {t.keyword for t in TOKEN_REGISTRY["section_header"].tokens}
    unknown = PARSED_SECTIONS - known
    if unknown:
        problems.append(f"section_header: parsed sections not registered: {sorted(unknown)}")
    for name, fam in TOKEN_REGISTRY.items():
        if fam.duplicate_policy in (DuplicatePolicy.FIRST_WINS, DuplicatePolicy.ERROR):
            problems.append(
                f"{name}: duplicate_policy {fam.duplicate_policy.value!r} is declared "
                f"but only LAST_WINS and NOT_APPLICABLE are implemented by resolve_last"
            )
    for family, name, value in _NAMED_KEYWORDS:
        if value not in TOKEN_REGISTRY[family].keywords():
            problems.append(f"{name} = {value!r} is not a registered keyword of family {family!r}")
    time_keywords = set(TOKEN_REGISTRY["time_setting"].keywords())
    for label, subset in (
        ("TIME_SETTINGS_WITH_SUB_KEYWORD", TIME_SETTINGS_WITH_SUB_KEYWORD),
        ("TIME_SETTINGS_WITH_DESCRIPTIVE_WORD", TIME_SETTINGS_WITH_DESCRIPTIVE_WORD),
    ):
        stray = subset - time_keywords
        if stray:
            problems.append(f"{label}: not registered time_setting keywords: {sorted(stray)}")
    if not TIME_SETTINGS_WITH_SUB_KEYWORD <= TIME_SETTINGS_WITH_DESCRIPTIVE_WORD:
        problems.append(
            "TIME_SETTINGS_WITH_SUB_KEYWORD must be a subset of TIME_SETTINGS_WITH_DESCRIPTIVE_WORD"
        )
    return problems


_REGISTRY_PROBLEMS = validate_registry()
if _REGISTRY_PROBLEMS:  # pragma: no cover
    raise RuntimeError(
        "epanet_inp_check.epanet_tokens registry is inconsistent:\n  - "
        + "\n  - ".join(_REGISTRY_PROBLEMS)
    )


# --- EPANET line tokeniser (restated from EPANET 2.2 input2.c gettokens) ------

EPANET_SEPARATORS = " \t\n\r"


def epanet_option_tokens(raw: str) -> tuple[list[str], bool]:
    """Tokenise one INP line following EPANET 2.2 ``gettokens()`` semantics.

    Key rules (differing from Python ``str.split()`` and from shell quoting):

    * ``"`` opens a quoted run only when it is the **first** character of a token.
    * The run ends at the next ``"``, and the character immediately after that
      quote starts a new token (``"1"2`` yields ``["1", "2"]``).
    * ``""`` produces an empty token ``""``.
    * A ``"`` inside a token is a literal character.
    * An unterminated ``"`` extends to the end of the line and sets the
      ``unterminated`` flag to ``True``.

    Returns ``(tokens, unterminated)``.
    """
    line = raw.split(";", 1)[0]
    tokens: list[str] = []
    unterminated = False
    index = 0
    length = len(line)
    while index < length:
        char = line[index]
        if char in EPANET_SEPARATORS:
            index += 1
            continue
        if char == '"':
            index += 1
            end = index
            while end < length and line[end] not in '"\n':
                end += 1
            if end >= length:
                unterminated = True
        else:
            end = index
            while end < length and line[end] not in EPANET_SEPARATORS:
                end += 1
        tokens.append(line[index:end])
        index = end + 1
    return tokens, unterminated


def any_quoted_token_abuts_text(raw: str) -> bool:
    """Return True when any quoted token's closing ``"`` abuts a non-separator character."""
    line = raw.split(";", 1)[0]
    index = 0
    length = len(line)
    while index < length:
        while index < length and line[index] in EPANET_SEPARATORS:
            index += 1
        if index >= length:
            return False
        if line[index] == '"':
            closing = line.find('"', index + 1)
            if closing == -1:
                return False
            after = closing + 1
            if after < length and line[after] not in EPANET_SEPARATORS:
                return True
            index = after
            continue
        while index < length and line[index] not in EPANET_SEPARATORS:
            index += 1
    return False


def first_quoted_token_abuts_text(raw: str) -> bool:
    """Return True when the first token is a quoted run whose closing ``"`` abuts text."""
    line = raw.split(";", 1)[0]
    index = 0
    length = len(line)
    while index < length and line[index] in EPANET_SEPARATORS:
        index += 1
    if index >= length or line[index] != '"':
        return False
    closing = line.find('"', index + 1)
    if closing == -1:
        return False
    after = closing + 1
    return after < length and line[after] not in EPANET_SEPARATORS


# --- Recogniser inventory -----------------------------------------------------


@dataclass(frozen=True)
class Recogniser:
    """A code site inside ``epanet_inp_check`` that classifies an EPANET token."""

    module: str
    site: str
    family: str
    note: str = field(default="")


RECOGNISERS: tuple[Recogniser, ...] = (
    Recogniser("epanet_inp_check.inp.parser", "section dispatch", "section_header"),
    Recogniser("epanet_inp_check.inp.parser", "[OPTIONS] keyword dispatch", "option_keyword"),
    Recogniser("epanet_inp_check.inp.parser", "[OPTIONS] UNITS value", "flow_units"),
    Recogniser("epanet_inp_check.inp.parser", "[OPTIONS] HEADLOSS value", "headloss_formula"),
    Recogniser("epanet_inp_check.inp.parser", "[PIPES] status column", "link_status"),
    Recogniser("epanet_inp_check.inp.parser", "[VALVES] type column", "valve_type"),
    Recogniser("epanet_inp_check.inp.parser", "[PUMPS] property keywords", "pump_keyword"),
    Recogniser("epanet_inp_check.inp.parser", "[TANKS] overflow column", "tank_overflow"),
    Recogniser("epanet_inp_check.epanet_dialect", "[OPTIONS] line reading", "option_keyword"),
    Recogniser("epanet_inp_check.epanet_dialect", "[OPTIONS] UNITS value", "flow_units"),
    Recogniser("epanet_inp_check.epanet_dialect", "[TIMES] line reading", "time_setting"),
    Recogniser("epanet_inp_check.epanet_dialect", "[TIMES] second word", "time_sub_keyword"),
    Recogniser("epanet_inp_check.epanet_dialect", "[REPORT] line reading", "report_keyword"),
    Recogniser("epanet_inp_check.epanet_dialect", "section header guard", "section_header"),
    Recogniser("epanet_inp_check.units", "resolve_pressure_option", "pressure_units"),
    Recogniser("epanet_inp_check.units", "PRESSURE option-line classifier", "option_keyword"),
    Recogniser("epanet_inp_check.units", "FlowUnits enum members", "flow_units"),
    Recogniser("epanet_inp_check.units", "PRESSURE sub-option", "pressure_sub_option"),
    Recogniser("epanet_inp_check.units", "valve_setting_unit valve type", "valve_type"),
    Recogniser("epanet_inp_check.model.network", "TimesBlock.get_raw", "time_setting"),
    Recogniser("epanet_inp_check.model.network", "TimesBlock sub-keyword", "time_sub_keyword"),
    Recogniser("epanet_inp_check.model.network", "time_value_product units", "time_unit"),
    Recogniser("epanet_inp_check.model.network", "time_value_product clock suffix", "clock_meridiem"),
    Recogniser("epanet_inp_check.inp.writer", "canonical section order", "section_header"),
    Recogniser(
        "epanet_inp_check.epanet_limits",
        "engine-input limit section sets",
        "section_header",
        note="sections defining IDs and uninterpreted sections",
    ),
    Recogniser("epanet_inp_check.inp.writer", "[PUMPS] property keywords", "pump_keyword"),
    Recogniser("epanet_inp_check.inp.writer", "[TANKS] overflow column", "tank_overflow"),
    Recogniser("epanet_inp_check.model.network", "Pipe.initial_status default", "link_status"),
    Recogniser(
        "epanet_inp_check.model.network",
        "effective_link_status binary-status filter",
        "link_status",
    ),
    Recogniser(
        "epanet_inp_check.model.network",
        "OptionsBlock.headloss_formula default",
        "headloss_formula",
    ),
    Recogniser(
        "epanet_inp_check.model.network",
        "specific_gravity_of [OPTIONS] scan",
        "option_keyword",
    ),
    Recogniser(
        "epanet_inp_check.validation.engine",
        "declared pressure option symbols",
        "pressure_units",
    ),
    Recogniser(
        "epanet_inp_check.validation.engine",
        "headloss formula band selection",
        "headloss_formula",
    ),
    Recogniser(
        "epanet_inp_check.validation.engine",
        "[DEMANDS] first-token multiplier keyword",
        "demands_keyword",
    ),
    *(
        Recogniser("epanet_inp_check.epanet_text", "canonical writer text checks", name)
        for name in (
            "section_header",
            "option_keyword",
            "pressure_sub_option",
            "demand_option_sub_keyword",
            "reference_trace",
            "valve_type",
            "link_status",
            "time_setting",
            "time_unit",
            "clock_meridiem",
        )
    ),
)
