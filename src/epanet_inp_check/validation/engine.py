"""Deterministic topology, hydraulic, and data-quality validation rules.

Every finding carries a stable code, severity (``error``, ``warning``, or
``info``), English and Turkish messages, optional element/location metadata
(``element_type``, ``element_id``, ``line_no``, ``section``), and
machine-readable ``details``.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, Field

from epanet_inp_check.epanet_dialect import (
    DIALECT_FAMILY_EN,
    DIALECT_FAMILY_TR,
    DIALECT_NAME,
    FlowUnitsSource,
    dialect_summary,
    options_not_read,
    pressure_keyword_messages,
    rejected_pressure_keyword,
)
from epanet_inp_check.epanet_limits import IDENTIFIER_MAX_BYTES, PATTERN_CURVE_ID_MAX_BYTES
from epanet_inp_check.epanet_text import describe, unwritable_text
from epanet_inp_check.epanet_tokens import (
    LINK_STATUS_CLOSED,
    LINK_STATUS_OPEN,
    VALVE_TYPE_GPV,
    canonical,
    keyword_of,
)
from epanet_inp_check.model.network import Network, _epanet_split
from epanet_inp_check.units import (
    HEADLOSS_CHEZY_MANNING,
    HEADLOSS_DARCY_WEISBACH,
    HEADLOSS_HAZEN_WILLIAMS,
    PRESSURE_OPTION_SYMBOL,
    TOKEN_REGISTRY,
    PressureOptionEffect,
    UnitSystem,
    unit_for,
)

# Declared pipe length vs. straight-line node-to-node distance (dimensioned CRS only).
PIPE_LENGTH_RATIO_MAX = 5.0
PIPE_LENGTH_RATIO_MIN = 0.9
PIPE_MIN_COORDINATE_DISTANCE = 1e-6

# Junction elevation outlier band: quartiles +/- max(3*IQR, 15.0 native length units).
ELEVATION_OUTLIER_IQR_MULTIPLIER = 3.0
ELEVATION_OUTLIER_MIN_BAND = 15.0
ELEVATION_OUTLIER_MIN_NODES = 5

_COMMA_DECIMAL_RE = re.compile(r"^[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?$")

# Typical pipe roughness bands per EPANET headloss formula.
_ROUGHNESS_BANDS: dict[str, tuple[float, float, str, str]] = {
    HEADLOSS_HAZEN_WILLIAMS: (20.0, 160.0, "Hazen-Williams C", "Hazen-Williams katsayısı C"),
    HEADLOSS_DARCY_WEISBACH: (0.0001, 50.0, "Darcy-Weisbach roughness", "Darcy-Weisbach pürüzlülüğü"),
    HEADLOSS_CHEZY_MANNING: (0.005, 0.1, "Chezy-Manning n", "Chezy-Manning katsayısı n"),
}


class Finding(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    message_en: str
    message_tr: str
    element_type: str | None = None  # node | link | pattern | curve | None
    element_id: str | None = None
    line_no: int | None = None
    section: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    def message(self, lang: Literal["en", "tr"] = "en") -> str:
        return self.message_tr if lang == "tr" else self.message_en


class ValidationReport(BaseModel):
    findings: list[Finding] = Field(default_factory=list)

    def summary(self) -> dict[str, int]:
        counts = {"errors": 0, "warnings": 0, "infos": 0}
        for f in self.findings:
            key = {"error": "errors", "warning": "warnings", "info": "infos"}[f.severity]
            counts[key] += 1
        return counts


def _adjacency(net: Network) -> dict[str, list[tuple[str, str]]]:
    adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for link_id in net.link_ids():
        link = net.get_link(link_id)
        assert link is not None
        adj[link.start_node].append((link.end_node, link_id))
        adj[link.end_node].append((link.start_node, link_id))
    return adj


def _quartiles(values: list[float]) -> tuple[float, float]:
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, q3


def _is_finite_float(token: str) -> bool:
    try:
        return math.isfinite(float(token))
    except ValueError:
        return False


DIALECT_FINDING_CODES = ("E_INP_DIALECT", "W_INP_DIALECT")


def _dialect_finding(net: Network, source: FlowUnitsSource) -> Finding | None:
    summary = dialect_summary(
        net.options.raw_lines, net.times.raw_lines, net.unparsed_sections.get("REPORT", ())
    )
    if not summary.is_dialect:
        return None
    refused, not_applied = summary.refused_count, summary.not_applied_count
    sentences_en = [f"This file uses keywords of {DIALECT_FAMILY_EN}."]
    sentences_tr = [f"Bu dosya {DIALECT_FAMILY_TR} anahtar sözcüklerini kullanıyor."]
    if refused:
        first = summary.refused[0]
        sentences_en.append(
            f"Lines that EPANET 2.2 rejects: at least {refused}, such as '{first}'."
        )
        sentences_tr.append(
            f"EPANET 2.2'nin reddettiği satırlar: en az {refused}; örneğin '{first}'."
        )
    if not_applied:
        sentences_en.append(
            f"Lines EPANET 2.2 accepts without applying as written: at least {not_applied}."
        )
        sentences_tr.append(
            f"EPANET 2.2'nin kabul ettiği ama yazıldığı gibi uygulamadığı satırlar: en az "
            f"{not_applied}."
        )
    if source is FlowUnitsSource.UNRECOGNISED:
        sentences_en.append("Its flow units could not be determined statically.")
        sentences_tr.append("Debi birimi statik olarak belirlenemedi.")
    if summary.solver_lines:
        asked = summary.solver_lines[0]
        sentences_en.append(
            f"'{asked}' requests a hydraulic solver option that EPANET 2.2 does not provide."
        )
        sentences_tr.append(
            f"'{asked}' satırı EPANET 2.2'nin desteklemediği bir hidrolik çözücü seçeneği istiyor."
        )
    sentences_en.append("Rewrite these keywords for EPANET 2.2 syntax before running EPANET 2.2.")
    sentences_tr.append(
        "EPANET 2.2'de çalıştırmadan önce bu anahtar sözcükleri EPANET 2.2 sözdizimine çevirin."
    )

    return Finding(
        code="E_INP_DIALECT" if refused else "W_INP_DIALECT",
        severity="error" if refused else "warning",
        message_en=" ".join(sentences_en),
        message_tr=" ".join(sentences_tr),
        details={
            "dialect": DIALECT_NAME,
            "refused_count": refused,
            "not_applied_count": not_applied,
            "refused_lines": summary.refused,
            "not_applied_lines": summary.not_applied,
            "solver_lines": summary.solver_lines,
            "flow_units_source": source.value,
        },
    )


def validate_network(
    net: Network,
    *,
    geometry_is_dimensioned: bool = False,
    target: Literal["2.2", "2.3"] = "2.2",
) -> ValidationReport:
    """Run all deterministic network validation rules."""
    findings: list[Finding] = []
    add = findings.append
    node_ids = set(net.node_ids())
    link_ids = set(net.link_ids())
    flow_units_source = net.options.flow_units_source
    units_established = flow_units_source is not FlowUnitsSource.UNRECOGNISED

    dialect = _dialect_finding(net, flow_units_source)
    if dialect is not None:
        add(dialect)
    if options_not_read(net.options.raw_lines):
        add(
            Finding(
                code="W_INP_OPTIONS_NOT_READ",
                severity="warning",
                section="OPTIONS",
                message_en=(
                    "The [OPTIONS] section could not be resolved reliably as EPANET reads it: "
                    "it exceeds 1,000 lines or 64 KiB, contains a line over 1,023 bytes, a quoted "
                    "section header, or an ambiguous quoted/non-ASCII option line. Flow units "
                    "could not be established from it."
                ),
                message_tr=(
                    "[OPTIONS] bölümü EPANET'in okuduğu biçimde güvenilir olarak çözümlenemedi: "
                    "1.000 satır veya 64 KiB sınırını aşıyor, 1.023 bayttan uzun bir satır, "
                    "tırnaklı bölüm başlığı ya da belirsiz tırnaklı/ASCII dışı seçenek satırı "
                    "içeriyor. Debi birimi bu bölümden belirlenemedi."
                ),
                details={"line_count": len(net.options.raw_lines)},
            )
        )

    # --- Identifier byte-length bounds ----------------------------------------
    for id_kind, ids, id_element_type, limit in (
        ("junction", net.junctions, "node", IDENTIFIER_MAX_BYTES),
        ("reservoir", net.reservoirs, "node", IDENTIFIER_MAX_BYTES),
        ("tank", net.tanks, "node", IDENTIFIER_MAX_BYTES),
        ("pipe", net.pipes, "link", IDENTIFIER_MAX_BYTES),
        ("pump", net.pumps, "link", IDENTIFIER_MAX_BYTES),
        ("valve", net.valves, "link", IDENTIFIER_MAX_BYTES),
        ("pattern", net.patterns, "pattern", PATTERN_CURVE_ID_MAX_BYTES),
        ("curve", net.curves, "curve", PATTERN_CURVE_ID_MAX_BYTES),
    ):
        for ident in ids:
            size = len(ident.encode("utf-8"))
            if size <= limit:
                continue
            shown = ident if len(ident) <= 40 else ident[:40] + "…"
            if id_element_type in ("pattern", "curve"):
                why_en = (
                    f"which exceeds the portable {limit}-byte limit for pattern and curve IDs "
                    f"(31-byte IDs can fail lookup intermittently on some Linux EPANET 2.2 builds)"
                )
                why_tr = (
                    f"desen ve eğri kimlikleri için taşınabilir {limit} bayt sınırını aşıyor "
                    f"(31 baytlık kimlikler bazı Linux EPANET 2.2 derlemelerinde tutarsız "
                    f"şekilde bulunamayabiliyor)"
                )
                also_en, also_tr = (
                    (" (including [OPTIONS] PATTERN)", " ([OPTIONS] PATTERN dahil)")
                    if id_element_type == "pattern"
                    else ("", "")
                )
                fix_en = f"shorten the ID in its definition and every reference{also_en}"
                fix_tr = f"kimliği tanımında ve ona yapılan her başvuruda{also_tr} kısaltın"
            else:
                why_en = f"but EPANET accepts at most {limit} bytes"
                why_tr = f"ancak EPANET en fazla {limit} bayt kabul eder"
                fix_en = "shorten the ID"
                fix_tr = "kimliği kısaltın"
            add(
                Finding(
                    code="E_ID_TOO_LONG",
                    severity="error",
                    message_en=(
                        f"{id_kind} ID '{shown}' is {size} bytes in UTF-8 (multi-byte letters "
                        f"such as Turkish characters take 2 bytes), {why_en}; {fix_en}"
                    ),
                    message_tr=(
                        f"{_ID_KIND_TR[id_kind]} kimliği '{shown}' UTF-8 kodlamasında {size} "
                        f"bayt (Türkçe harfler gibi çok baytlı karakterler 2 bayt tutar), "
                        f"{why_tr}; {fix_tr}"
                    ),
                    element_type=id_element_type,
                    element_id=ident,
                    details={"bytes": size, "limit": limit, "encoding": "utf-8"},
                )
            )

    # --- Structural reference checks ------------------------------------------
    for link_id in net.link_ids():
        link = net.get_link(link_id)
        assert link is not None
        kind = net.link_kind(link_id)
        for endpoint in (link.start_node, link.end_node):
            if endpoint not in node_ids:
                add(
                    Finding(
                        code="E_LINK_NODE_MISSING",
                        severity="error",
                        message_en=f"{kind} '{link_id}' references missing node '{endpoint}'",
                        message_tr=(
                            f"'{link_id}' {_tr_kind(kind)} elemanı, tanımsız "
                            f"'{endpoint}' düğümüne bağlı"
                        ),
                        element_type="link",
                        element_id=link_id,
                        details={"missing_node": endpoint},
                    )
                )
        if link.start_node == link.end_node:
            add(
                Finding(
                    code="E_SELF_LOOP" if target == "2.3" else "E_LINK_SELF_LOOP",
                    severity="error",
                    message_en=(
                        f"{kind} '{link_id}' starts and ends at the same node '{link.start_node}'"
                    ),
                    message_tr=(
                        f"'{link_id}' {_tr_kind(kind)} elemanının başlangıç ve bitiş düğümü "
                        f"aynı ('{link.start_node}')"
                    ),
                    element_type="link",
                    element_id=link_id,
                    details={"node": link.start_node},
                )
            )

    # --- Referenced patterns, curves, [DEMANDS] nodes, and [STATUS] links -----
    def check_pattern(
        ref: str | None,
        owner_type: str,
        owner_id: str,
        *,
        source_section: str | None = None,
    ) -> None:
        if ref and ref not in net.patterns:
            details: dict[str, Any] = {"pattern": ref}
            if source_section is not None:
                details["source_section"] = source_section
            add(
                Finding(
                    code="E_PATTERN_MISSING",
                    severity="error",
                    section=source_section,
                    message_en=f"{owner_type} '{owner_id}' references missing pattern '{ref}'",
                    message_tr=f"'{owner_id}' elemanı tanımsız '{ref}' desenine başvuruyor",
                    element_type=owner_type,
                    element_id=owner_id,
                    details=details,
                )
            )

    _multiplier_keyword = TOKEN_REGISTRY["demands_keyword"]
    _multiplier_ids = {
        d.junction_id for d in net.demands if _multiplier_keyword.resolve(d.junction_id) is not None
    }

    for j in net.junctions.values():
        check_pattern(j.demand_pattern, "node", j.id)
    for r in net.reservoirs.values():
        check_pattern(r.head_pattern, "node", r.id)
    for d in net.demands:
        if d.junction_id in _multiplier_ids:
            continue
        if d.junction_id not in net.junctions:
            add(
                Finding(
                    code="E_DEMAND_NODE_MISSING",
                    severity="error",
                    section="DEMANDS",
                    element_type="node",
                    element_id=d.junction_id,
                    message_en=(
                        f"[DEMANDS] references missing junction '{d.junction_id}' — "
                        f"EPANET rejects unknown nodes (Error 203)"
                    ),
                    message_tr=(
                        f"[DEMANDS] bölümü tanımsız '{d.junction_id}' düğümüne başvuruyor — "
                        f"EPANET tanımsız düğümleri reddeder (Error 203)"
                    ),
                    details={"junction_id": d.junction_id},
                )
            )
        check_pattern(d.pattern, "node", d.junction_id, source_section="DEMANDS")

    for link_id, entry in net.initial_status.items():
        parts = _epanet_split(entry)
        if not parts:
            add(
                Finding(
                    code="E_STATUS_VALUE_INVALID",
                    severity="error",
                    section="STATUS",
                    element_type="link",
                    element_id=link_id,
                    message_en=(
                        f"[STATUS] entry for link '{link_id}' has no status or setting value — "
                        f"EPANET rejects this file (Error 201)"
                    ),
                    message_tr=(
                        f"'{link_id}' hattı için [STATUS] satırında durum veya ayar değeri yok — "
                        f"EPANET bu dosyayı reddeder (Error 201)"
                    ),
                    details={"link_id": link_id, "value": ""},
                )
            )
            continue
        # Only single-link entries resolve a link ID directly; multi-token entries
        # are lexical ID ranges (`link1 link2 CLOSED`).
        if len(parts) == 1 and link_id not in link_ids:
            add(
                Finding(
                    code="E_STATUS_LINK_MISSING",
                    severity="error",
                    section="STATUS",
                    element_type="link",
                    element_id=link_id,
                    message_en=(
                        f"[STATUS] references missing link '{link_id}' — "
                        f"EPANET rejects unknown links (Error 204)"
                    ),
                    message_tr=(
                        f"[STATUS] bölümü tanımsız '{link_id}' hattına başvuruyor — "
                        f"EPANET tanımsız hatları reddeder (Error 204)"
                    ),
                    details={"link_id": link_id},
                )
            )
        val_tok = parts[-1]
        status_kw = canonical("link_status", val_tok)
        if status_kw not in (LINK_STATUS_OPEN, LINK_STATUS_CLOSED) and not _is_finite_float(
            val_tok
        ):
            reason = (
                "comma_decimal" if _COMMA_DECIMAL_RE.fullmatch(val_tok) else "invalid_status_value"
            )
            add(
                Finding(
                    code="E_STATUS_VALUE_INVALID",
                    severity="error",
                    section="STATUS",
                    element_type="link",
                    element_id=link_id,
                    message_en=(
                        f"[STATUS] value '{val_tok}' for link '{link_id}' is neither OPEN, "
                        f"CLOSED, nor a finite numeric setting — EPANET rejects this file"
                    ),
                    message_tr=(
                        f"'{link_id}' hattı için [STATUS] değeri '{val_tok}' ne OPEN, ne CLOSED "
                        f"ne de sonlu bir sayısal ayar — EPANET bu dosyayı reddeder"
                    ),
                    details={"link_id": link_id, "value": val_tok, "reason": reason},
                )
            )

    for pump in net.pumps.values():
        check_pattern(pump.speed_pattern, "link", pump.id)
        if pump.head_curve and pump.head_curve not in net.curves:
            add(
                Finding(
                    code="E_CURVE_MISSING",
                    severity="error",
                    message_en=f"pump '{pump.id}' references missing head curve '{pump.head_curve}'",
                    message_tr=(
                        f"'{pump.id}' pompası tanımsız '{pump.head_curve}' karakteristik "
                        f"eğrisine başvuruyor"
                    ),
                    element_type="link",
                    element_id=pump.id,
                    details={"curve": pump.head_curve},
                )
            )
        if pump.head_curve is None and pump.power is None:
            add(
                Finding(
                    code="E_PUMP_NO_PROPERTIES",
                    severity="error",
                    message_en=f"pump '{pump.id}' has neither a head curve nor a power rating",
                    message_tr=(
                        f"'{pump.id}' pompası için ne karakteristik eğri ne de güç değeri tanımlı"
                    ),
                    element_type="link",
                    element_id=pump.id,
                    details={},
                )
            )
    for v in net.valves.values():
        if keyword_of("valve_type", v.valve_type.upper()) == VALVE_TYPE_GPV and (
            v.setting not in net.curves
        ):
            add(
                Finding(
                    code="E_CURVE_MISSING",
                    severity="error",
                    message_en=(
                        f"GPV valve '{v.id}' references missing headloss curve '{v.setting}'"
                    ),
                    message_tr=(
                        f"'{v.id}' GPV vanası tanımsız '{v.setting}' yük kaybı eğrisine başvuruyor"
                    ),
                    element_type="link",
                    element_id=v.id,
                    details={"curve": v.setting},
                )
            )
        if v.valve_curve and v.valve_curve not in net.curves:
            add(
                Finding(
                    code="E_CURVE_MISSING",
                    severity="error",
                    message_en=f"valve '{v.id}' references missing valve curve '{v.valve_curve}'",
                    message_tr=(
                        f"'{v.id}' vanası tanımsız '{v.valve_curve}' vana eğrisine başvuruyor"
                    ),
                    element_type="link",
                    element_id=v.id,
                    details={"curve": v.valve_curve},
                )
            )
    for t in net.tanks.values():
        if t.volume_curve and t.volume_curve not in net.curves:
            add(
                Finding(
                    code="E_CURVE_MISSING",
                    severity="error",
                    message_en=(
                        f"tank '{t.id}' references missing volume curve '{t.volume_curve}'"
                    ),
                    message_tr=(
                        f"'{t.id}' deposu tanımsız '{t.volume_curve}' hacim eğrisine başvuruyor"
                    ),
                    element_type="node",
                    element_id=t.id,
                    details={"curve": t.volume_curve},
                )
            )

    # --- Sources and connectivity ---------------------------------------------
    sources = [*net.reservoirs, *net.tanks]
    if not sources and node_ids:
        add(
            Finding(
                code="E_NO_SOURCE",
                severity="error",
                message_en="network has no reservoir or tank — no water source exists",
                message_tr="ağda rezervuar veya depo yok — su kaynağı tanımlı değil",
                element_type=None,
                element_id=None,
                details={},
            )
        )

    adj = _adjacency(net)
    for node_id in sorted(node_ids):
        if node_id not in adj:
            add(
                Finding(
                    code="E_NODE_ISOLATED",
                    severity="error",
                    message_en=f"node '{node_id}' is not connected to any link",
                    message_tr=f"'{node_id}' düğümü hiçbir hatta bağlı değil",
                    element_type="node",
                    element_id=node_id,
                    details={},
                )
            )

    if sources:
        reachable: set[str] = set()
        stack = [s for s in sources if s in node_ids]
        reachable.update(stack)
        while stack:
            current = stack.pop()
            for neighbor, _link in adj.get(current, []):
                if neighbor not in reachable:
                    reachable.add(neighbor)
                    stack.append(neighbor)
        for node_id in sorted(node_ids - reachable):
            if node_id in adj:
                add(
                    Finding(
                        code="E_NODE_UNREACHABLE",
                        severity="error",
                        message_en=f"node '{node_id}' has no path to any reservoir or tank",
                        message_tr=(
                            f"'{node_id}' düğümünün herhangi bir kaynağa "
                            f"(rezervuar/depo) bağlantısı yok"
                        ),
                        element_type="node",
                        element_id=node_id,
                        details={},
                    )
                )

    # --- Physical plausibility ------------------------------------------------
    band = _ROUGHNESS_BANDS.get(net.options.headloss_formula)
    for p in net.pipes.values():
        if p.diameter <= 0:
            add(
                Finding(
                    code="E_PIPE_DIAMETER_NONPOSITIVE",
                    severity="error",
                    message_en=f"pipe '{p.id}' has non-positive diameter ({p.diameter})",
                    message_tr=f"'{p.id}' borusunun çapı sıfır veya negatif ({p.diameter})",
                    element_type="link",
                    element_id=p.id,
                    details={"diameter": p.diameter},
                )
            )
        if p.length <= 0:
            add(
                Finding(
                    code="E_PIPE_LENGTH_NONPOSITIVE",
                    severity="error",
                    message_en=f"pipe '{p.id}' has non-positive length ({p.length})",
                    message_tr=f"'{p.id}' borusunun uzunluğu sıfır veya negatif ({p.length})",
                    element_type="link",
                    element_id=p.id,
                    details={"length": p.length},
                )
            )
        if band is not None:
            lo, hi, label_en, label_tr = band
            if not (lo <= p.roughness <= hi) and not (target == "2.3" and p.roughness <= 0):
                add(
                    Finding(
                        code="W_ROUGHNESS_RANGE",
                        severity="warning",
                        message_en=(
                            f"pipe '{p.id}' {label_en}={p.roughness} is outside "
                            f"the typical {lo:g}–{hi:g} range"
                        ),
                        message_tr=(
                            f"'{p.id}' borusunun {label_tr}={p.roughness}, "
                            f"tipik {lo:g}–{hi:g} aralığının dışında"
                        ),
                        element_type="link",
                        element_id=p.id,
                        details={
                            "roughness": p.roughness,
                            "headloss_formula": net.options.headloss_formula,
                            "typical_min": lo,
                            "typical_max": hi,
                        },
                    )
                )

    for t in net.tanks.values():
        if t.min_level > t.max_level:
            add(
                Finding(
                    code="E_TANK_LEVELS_INVERTED",
                    severity="error",
                    message_en=(
                        f"tank '{t.id}' minimum level {t.min_level} exceeds "
                        f"maximum level {t.max_level}"
                    ),
                    message_tr=(
                        f"'{t.id}' deposunun minimum seviyesi ({t.min_level}) maksimum "
                        f"seviyesinden ({t.max_level}) büyük"
                    ),
                    element_type="node",
                    element_id=t.id,
                    details={"min_level": t.min_level, "max_level": t.max_level},
                )
            )
        elif not t.min_level <= t.init_level <= t.max_level:
            add(
                Finding(
                    code="E_TANK_INIT_OUT_OF_RANGE",
                    severity="error",
                    message_en=(
                        f"tank '{t.id}' initial level {t.init_level} is outside "
                        f"[{t.min_level}, {t.max_level}]"
                    ),
                    message_tr=(
                        f"'{t.id}' deposunun başlangıç seviyesi ({t.init_level}), "
                        f"[{t.min_level}, {t.max_level}] aralığının dışında"
                    ),
                    element_type="node",
                    element_id=t.id,
                    details={"init_level": t.init_level},
                )
            )

    # --- Demands semantics ----------------------------------------------------
    demand_unit = unit_for("demand", net.options.flow_units) if units_established else None
    with_demand_unit = f" {demand_unit}" if demand_unit else ""
    demand_rows: dict[str, list[float]] = defaultdict(list)
    for d in net.demands:
        demand_rows[d.junction_id].append(d.base_demand)

    for jid in sorted(_multiplier_ids):
        values = demand_rows.pop(jid)
        is_junction = jid in net.junctions
        advice_en = (
            "rename the junction or move the multiplier to [OPTIONS] DEMAND MULTIPLIER"
            if is_junction
            else "prefer [OPTIONS] DEMAND MULTIPLIER instead of [DEMANDS] MULTIPLY"
        )
        advice_tr = (
            "düğümü yeniden adlandırın veya çarpanı [OPTIONS] DEMAND MULTIPLIER satırına taşıyın"
            if is_junction
            else "[DEMANDS] MULTIPLY yerine [OPTIONS] DEMAND MULTIPLIER kullanın"
        )
        add(
            Finding(
                code="W_DEMANDS_MULTIPLY_KEYWORD",
                severity="warning",
                section="DEMANDS",
                message_en=(
                    f"[DEMANDS] line(s) starting with '{jid}' are read by EPANET as global "
                    f"demand-MULTIPLIER directives rather than nodal demand rows (any first "
                    f"token starting with MULT, case-insensitive; the last multiplier scales "
                    f"every junction's demand basis); {advice_en}"
                ),
                message_tr=(
                    f"'{jid}' ile başlayan [DEMANDS] satırlarını EPANET düğüm talep satırı "
                    f"olarak değil genel talep ÇARPANI yönergesi olarak okur (MULT ile "
                    f"başlayan her ilk belirteç, büyük/küçük harf duyarsız; son çarpan tüm "
                    f"düğümlerin talep tabanını ölçekler); {advice_tr}"
                ),
                element_type="node" if is_junction else None,
                element_id=jid if is_junction else None,
                details={
                    "first_token": jid,
                    "multiplier_values": values,
                    "engine_meaning": "demand_multiplier",
                },
            )
        )

    for j in net.junctions.values():
        rows = demand_rows.get(j.id)
        if rows:
            basis = sum(rows)
            if basis < 0:
                add(
                    Finding(
                        code="I_NEGATIVE_DEMAND",
                        severity="info",
                        message_en=(
                            f"junction '{j.id}' has a negative demand basis "
                            f"({basis:.6g}{with_demand_unit}, the sum of its [DEMANDS] rows) — "
                            f"treated as an inflow; confirm this is intentional"
                        ),
                        message_tr=(
                            f"'{j.id}' düğümünün talep tabanı negatif "
                            f"({basis:.6g}{with_demand_unit}, [DEMANDS] satırlarının toplamı) — "
                            f"giriş debisi olarak işlenir; kasıtlı olduğunu doğrulayın"
                        ),
                        element_type="node",
                        element_id=j.id,
                        details={
                            "demand_basis": basis,
                            "source": "demands_rows",
                            "unit": demand_unit,
                        },
                    )
                )
        elif j.base_demand is not None and j.base_demand < 0:
            add(
                Finding(
                    code="I_NEGATIVE_DEMAND",
                    severity="info",
                    message_en=(
                        f"junction '{j.id}' has negative demand "
                        f"({j.base_demand:.6g}{with_demand_unit}) — "
                        f"treated as an inflow; confirm this is intentional"
                    ),
                    message_tr=(
                        f"'{j.id}' düğümünde negatif talep var "
                        f"({j.base_demand:.6g}{with_demand_unit}) — "
                        f"giriş debisi olarak işlenir; kasıtlı olduğunu doğrulayın"
                    ),
                    element_type="node",
                    element_id=j.id,
                    details={
                        "base_demand": j.base_demand,
                        "source": "junction_line",
                        "unit": demand_unit,
                    },
                )
            )

    for j in net.junctions.values():
        rows = demand_rows.get(j.id)
        if rows and j.base_demand not in (None, 0.0):
            basis = sum(rows)
            add(
                Finding(
                    code="W_DEMAND_DOUBLE_DEFINITION",
                    severity="warning",
                    message_en=(
                        f"junction '{j.id}' has a demand on its junction line "
                        f"({j.base_demand:.6g}{with_demand_unit}) and {len(rows)} [DEMANDS] "
                        f"{'entry' if len(rows) == 1 else 'entries'}; EPANET ignores "
                        f"the junction line — the [DEMANDS] rows govern, demand basis "
                        f"{basis:.6g}{with_demand_unit} (the sum of the rows' base values)"
                    ),
                    message_tr=(
                        f"'{j.id}' düğümü için hem düğüm satırında ({j.base_demand:.6g}"
                        f"{with_demand_unit}) hem [DEMANDS] bölümünde ({len(rows)} satır) talep "
                        f"tanımlı; EPANET düğüm satırını yok sayar — [DEMANDS] satırları "
                        f"geçerlidir, talep tabanı {basis:.6g}{with_demand_unit} (satırların "
                        f"taban değerleri toplamı)"
                    ),
                    element_type="node",
                    element_id=j.id,
                    details={
                        "junction_line_demand": j.base_demand,
                        "demands_row_count": len(rows),
                        "demands_base_total": basis,
                        "unit": demand_unit,
                    },
                )
            )

    # --- Elevation outliers ---------------------------------------------------
    elevation_pool = [j.elevation for j in net.junctions.values()]
    elevation_pool += [t.elevation for t in net.tanks.values()]
    if len(elevation_pool) >= ELEVATION_OUTLIER_MIN_NODES:
        q1, q3 = _quartiles(elevation_pool)
        iqr = q3 - q1
        band_val = max(ELEVATION_OUTLIER_IQR_MULTIPLIER * iqr, ELEVATION_OUTLIER_MIN_BAND)
        lower_bound = q1 - band_val
        upper_bound = q3 + band_val
        elev_unit = unit_for("elevation", net.options.flow_units) if units_established else None
        with_elev_unit = f" {elev_unit}" if elev_unit else ""
        for j in net.junctions.values():
            if j.elevation < lower_bound or j.elevation > upper_bound:
                add(
                    Finding(
                        code="W_ELEVATION_OUTLIER",
                        severity="warning",
                        message_en=(
                            f"junction '{j.id}' elevation ({j.elevation}{with_elev_unit}) is far "
                            f"outside the network's typical elevation range [{lower_bound:.1f}, "
                            f"{upper_bound:.1f}]{with_elev_unit} — check for a digitizing or "
                            f"unit error"
                        ),
                        message_tr=(
                            f"'{j.id}' düğümünün kotu ({j.elevation}{with_elev_unit}), ağın "
                            f"tipik kot aralığı olan "
                            f"[{lower_bound:.1f}, {upper_bound:.1f}]{with_elev_unit} "
                            f"dışında kalıyor — sayısallaştırma veya birim hatası olup "
                            f"olmadığını kontrol edin"
                        ),
                        element_type="node",
                        element_id=j.id,
                        details={
                            "elevation": j.elevation,
                            "lower_bound": lower_bound,
                            "upper_bound": upper_bound,
                            "q1": q1,
                            "q3": q3,
                            "unit": elev_unit,
                        },
                    )
                )

    # --- Geometry checks ------------------------------------------------------
    missing_coords = [n for n in net.node_ids() if n not in net.coordinates]
    for node_id in missing_coords:
        add(
            Finding(
                code="W_NODE_NO_COORDINATES",
                severity="warning",
                message_en=f"node '{node_id}' has no coordinates in [COORDINATES]",
                message_tr=f"'{node_id}' düğümünün [COORDINATES] bölümünde koordinatı yok",
                element_type="node",
                element_id=node_id,
                details={},
            )
        )

    seen_xy: dict[tuple[float, float], str] = {}
    for node_id, xy in net.coordinates.items():
        if xy in seen_xy:
            add(
                Finding(
                    code="W_DUPLICATE_COORDINATES",
                    severity="warning",
                    section="COORDINATES",
                    message_en=(
                        f"nodes '{seen_xy[xy]}' and '{node_id}' share the exact same "
                        f"coordinates — possible unsnapped/duplicate node"
                    ),
                    message_tr=(
                        f"'{seen_xy[xy]}' ve '{node_id}' düğümleri birebir aynı koordinatta — "
                        f"olası kopya veya birleştirilmemiş düğüm"
                    ),
                    element_type="node",
                    element_id=node_id,
                    details={"other_node": seen_xy[xy], "xy": list(xy)},
                )
            )
        else:
            seen_xy[xy] = node_id

    if geometry_is_dimensioned:
        length_unit = unit_for("length", net.options.flow_units) if units_established else None
        with_length_unit = f" {length_unit}" if length_unit else ""
        for p in net.pipes.values():
            start_xy = net.coordinates.get(p.start_node)
            end_xy = net.coordinates.get(p.end_node)
            if start_xy is None or end_xy is None or p.length <= 0:
                continue
            distance = math.hypot(start_xy[0] - end_xy[0], start_xy[1] - end_xy[1])
            if distance <= PIPE_MIN_COORDINATE_DISTANCE:
                continue
            ratio = p.length / distance
            if ratio > PIPE_LENGTH_RATIO_MAX or ratio < PIPE_LENGTH_RATIO_MIN:
                add(
                    Finding(
                        code="W_PIPE_LENGTH_GEOMETRY_MISMATCH",
                        severity="warning",
                        message_en=(
                            f"pipe '{p.id}' declared length ({p.length}{with_length_unit}) is "
                            f"{ratio:.3g}x the straight-line distance between its nodes in "
                            f"the model geometry — check length or geometry"
                        ),
                        message_tr=(
                            f"'{p.id}' borusunun tanımlı uzunluğu ({p.length}{with_length_unit}), "
                            f"model geometrisindeki düğümleri arası düz çizgi mesafesinin "
                            f"{ratio:.3g} katı — uzunluğu veya geometriyi kontrol edin"
                        ),
                        element_type="link",
                        element_id=p.id,
                        details={
                            "declared_length": p.length,
                            "coordinate_distance": distance,
                            "ratio": ratio,
                            "unit": length_unit,
                        },
                    )
                )

    # --- [OPTIONS] PRESSURE semantics -----------------------------------------
    if net.options.invalid_pressure_token is not None:
        token = net.options.invalid_pressure_token
        is_23_unit = target == "2.3" and (
            token.upper().startswith("BAR") or token.upper().startswith("FEET")
        )
        if not is_23_unit:
            accepted = list(TOKEN_REGISTRY["pressure_units"].keywords())
            accepted_text = f"{', '.join(accepted[:-1])} or {accepted[-1]}"
            accepted_tr = f"{', '.join(accepted[:-1])} veya {accepted[-1]}"
            dialect_keyword = rejected_pressure_keyword(net.options.raw_lines)
            if dialect_keyword is None:
                pressure_en = f"[OPTIONS] PRESSURE '{token}' is not a unit EPANET 2.2 accepts"
                pressure_tr = f"[OPTIONS] PRESSURE '{token}' EPANET 2.2'nin kabul ettiği bir birim"
            else:
                named_en, named_tr = pressure_keyword_messages(dialect_keyword, token)
                pressure_en = f"[OPTIONS] {named_en}, which is not a unit EPANET 2.2 accepts"
                pressure_tr = f"[OPTIONS] {named_tr}; bu, EPANET 2.2'nin kabul ettiği bir birim"
            add(
                Finding(
                    code="E_PRESSURE_OPTION_INVALID",
                    severity="error",
                    section="OPTIONS",
                    message_en=(
                        f"{pressure_en} ({accepted_text}, matched by prefix) — EPANET 2.2 "
                        f"rejects this file with Error 200"
                    ),
                    message_tr=(
                        f"{pressure_tr} değil (ön ek eşleşmesiyle {accepted_tr}) — EPANET 2.2 "
                        f"bu dosyayı Error 200 ile reddeder"
                    ),
                    details={
                        "declared_token": token,
                        "accepted": accepted,
                        "matched_by": "prefix",
                    },
                )
            )
    elif units_established and target == "2.2":
        semantics = net.options.pressure_semantics
        declared = semantics.declared_option
        if declared is not None and semantics.effect is not PressureOptionEffect.EFFECTIVE:
            claimed = PRESSURE_OPTION_SYMBOL[declared]
            actual = semantics.engine_unit
            system = net.options.unit_system.value
            reason_en = (
                f"EPANET 2.2 ignores [OPTIONS] PRESSURE under {system} flow units"
                if net.options.unit_system is UnitSystem.US
                else "EPANET 2.2 treats PRESSURE psi as metres under SI flow units"
            )
            reason_tr = (
                f"EPANET 2.2, {system} debi birimlerinde [OPTIONS] PRESSURE değerini yok sayar"
                if net.options.unit_system is UnitSystem.US
                else "EPANET 2.2, SI debi birimlerinde PRESSURE psi değerini metre olarak işler"
            )
            if semantics.is_misleading:
                add(
                    Finding(
                        code="W_PRESSURE_OPTION_IGNORED",
                        severity="warning",
                        section="OPTIONS",
                        message_en=(
                            f"model declares [OPTIONS] PRESSURE {declared.value} ({claimed}) but "
                            f"{reason_en} — results are reported in {actual}, not {claimed}"
                        ),
                        message_tr=(
                            f"model [OPTIONS] PRESSURE {declared.value} ({claimed}) bildiriyor "
                            f"ancak {reason_tr} — sonuçlar {claimed} değil {actual} biriminde "
                            f"raporlanır"
                        ),
                        details={
                            "declared_option": declared.value,
                            "declared_unit": claimed,
                            "engine_unit": actual,
                            "effect": semantics.effect.value,
                        },
                    )
                )
            else:
                add(
                    Finding(
                        code="I_PRESSURE_OPTION_NOT_EFFECTIVE",
                        severity="info",
                        section="OPTIONS",
                        message_en=(
                            f"[OPTIONS] PRESSURE {declared.value} has no effect here "
                            f"({reason_en}); results are in {actual}, which is what the "
                            f"declaration names anyway"
                        ),
                        message_tr=(
                            f"[OPTIONS] PRESSURE {declared.value} burada etkisiz "
                            f"({reason_tr}); sonuçlar zaten bildirimin adlandırdığı "
                            f"{actual} biriminde"
                        ),
                        details={
                            "declared_option": declared.value,
                            "engine_unit": actual,
                            "effect": semantics.effect.value,
                        },
                    )
                )

    # --- Unwritable / ambiguous text checks -----------------------------------
    for violation in unwritable_text(net, target=target):
        where_en, where_tr = describe(violation)
        findings.append(
            Finding(
                code="E_UNWRITABLE_TEXT",
                severity="error",
                section=violation.section,
                message_en=f"EPANET reads this text differently from standard parsers: {where_en}",
                message_tr=f"EPANET bu metni standart ayrıştırıcılardan farklı okur: {where_tr}",
                element_type=_TEXT_ELEMENT_FAMILY.get(violation.element_type or "")
                or _TEXT_SECTION_FAMILY.get(violation.section),
                element_id=violation.element_id,
                details={
                    "section": violation.section,
                    "field": violation.field,
                    "rule": violation.rule,
                    "text": violation.text,
                },
            )
        )

    return ValidationReport(findings=findings)


_TEXT_ELEMENT_FAMILY = {
    "junction": "node",
    "reservoir": "node",
    "tank": "node",
    "pipe": "link",
    "pump": "link",
    "valve": "link",
}
_TEXT_SECTION_FAMILY = {"PATTERNS": "pattern", "CURVES": "curve"}

_ID_KIND_TR = {
    "junction": "düğüm",
    "reservoir": "rezervuar",
    "tank": "depo",
    "pipe": "boru",
    "pump": "pompa",
    "valve": "vana",
    "pattern": "desen",
    "curve": "eğri",
}


def _tr_kind(kind: str | None) -> str:
    return {"pipe": "boru", "pump": "pompa", "valve": "vana"}.get(kind or "", "hat")
