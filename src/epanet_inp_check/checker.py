"""High-level public API for checking EPANET INP files, bytes, and text."""

from __future__ import annotations

import codecs
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from epanet_inp_check.compat import check_compat
from epanet_inp_check.epanet_dialect import FlowUnitsSource, line_messages
from epanet_inp_check.epanet_limits import (
    IDENTIFIER_BYTES,
    LINE_BYTES,
    QUOTED_HEADER,
    TOKEN_BYTES,
    InputLimitViolation,
    engine_input_violations,
)
from epanet_inp_check.epanet_tokens import OPTION_PRESSURE, keyword_of
from epanet_inp_check.inp.encoding import decode_inp
from epanet_inp_check.inp.parser import ParseResult, parse_inp
from epanet_inp_check.model.network import _epanet_split
from epanet_inp_check.units import pressure_line_rejected_token
from epanet_inp_check.validation.engine import Finding, validate_network

_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}


class CheckReport(BaseModel):
    """Complete diagnostic report for one EPANET INP input."""

    filename: str
    target: Literal["2.2", "2.3"] = "2.2"
    encoding: str
    flow_units: str | None = None
    flow_units_source: str = FlowUnitsSource.ENGINE_DEFAULT.value
    findings: list[Finding] = Field(default_factory=list)

    def summary(self) -> dict[str, int]:
        counts = {"errors": 0, "warnings": 0, "infos": 0}
        for finding in self.findings:
            key = {"error": "errors", "warning": "warnings", "info": "infos"}[finding.severity]
            counts[key] += 1
        return counts

    def has_failures(self, fail_on: Literal["error", "warning", "info"] = "error") -> bool:
        if fail_on == "error":
            return any(f.severity == "error" for f in self.findings)
        if fail_on == "warning":
            return any(f.severity in ("error", "warning") for f in self.findings)
        return bool(self.findings)


def _bom_finding(encoding: str) -> Finding:
    return Finding(
        code="W_UTF8_BOM",
        severity="warning",
        line_no=1,
        message_en=(
            "file starts with a UTF-8 BOM (EF BB BF) — EPANET's C parser does not strip "
            "a BOM and may reject the first [SECTION] header; re-save as UTF-8 without BOM"
        ),
        message_tr=(
            "dosya UTF-8 BOM (EF BB BF) ile başlıyor — EPANET'in C ayrıştırıcısı BOM "
            "baytlarını temizlemez ve ilk [BÖLÜM] başlığını reddedebilir; BOM'suz UTF-8 "
            "olarak yeniden kaydedin"
        ),
        details={"encoding": encoding, "line_no": 1},
    )


def _limit_finding(v: InputLimitViolation) -> Finding:
    where_en = f" in [{v.section}]" if v.section else ""
    where_tr = f" [{v.section}] bölümünde" if v.section else ""
    details = v.as_dict()
    if v.rule == QUOTED_HEADER:
        return Finding(
            code="E_QUOTED_SECTION_HEADER",
            severity="error",
            line_no=v.line_no,
            section=v.section,
            message_en=(
                f"quoted section header '{v.text}'{where_en} — EPANET treats a quoted "
                f"[SECTION] token as a section header, which can silently shift sections or units"
            ),
            message_tr=(
                f"{where_tr} tırnaklı bölüm başlığı '{v.text}' — EPANET tırnak içindeki "
                f"[BÖLÜM] belirtecini bölüm başlığı olarak okur; bu durum bölüm veya birimlerin "
                f"sessizce kaymasına yol açabilir"
            ),
            details=details,
        )
    if v.rule == LINE_BYTES:
        return Finding(
            code="E_LINE_TOO_LONG",
            severity="error",
            line_no=v.line_no,
            section=v.section,
            message_en=(
                f"line {v.line_no}{where_en} is {v.bytes} bytes, exceeding EPANET's "
                f"{v.limit}-byte line read chunk — trailing bytes are parsed as a new line"
            ),
            message_tr=(
                f"{v.line_no}. satır{where_tr} {v.bytes} bayt uzunluğunda ve EPANET'in "
                f"{v.limit} baytlık satır okuma sınırını aşıyor — taşan kısım yeni satır "
                f"olarak ayrıştırılır"
            ),
            details=details,
        )
    if v.rule == TOKEN_BYTES:
        return Finding(
            code="E_TOKEN_TOO_LONG",
            severity="error",
            line_no=v.line_no,
            section=v.section,
            message_en=(
                f"token '{v.text}'{where_en} is {v.bytes} bytes, exceeding the portable "
                f"{v.limit}-byte token limit"
            ),
            message_tr=(
                f"{where_tr} '{v.text}' belirteci {v.bytes} bayt uzunluğunda ve taşınabilir "
                f"{v.limit} baytlık belirteç sınırını aşıyor"
            ),
            details=details,
        )
    return Finding(
        code="E_ID_TOO_LONG",
        severity="error",
        line_no=v.line_no,
        section=v.section,
        message_en=(
            f"identifier '{v.text}'{where_en} is {v.bytes} bytes, exceeding the "
            f"{v.limit}-byte EPANET identifier limit"
        ),
        message_tr=(
            f"{where_tr} '{v.text}' kimliği {v.bytes} bayt uzunluğunda ve {v.limit} baytlık "
            f"EPANET kimlik sınırını aşıyor"
        ),
        details=details,
    )


def _find_pressure_line(parse_result: ParseResult, *, rejected_only: bool) -> int | None:
    found: int | None = None
    for line_no, raw_line in parse_result.section_lines.get("OPTIONS", ()):
        data = raw_line.split(";", 1)[0].replace("\r", " ").strip(" \t")
        tokens = _epanet_split(data)
        if len(tokens) < 2:
            continue
        if keyword_of("option_keyword", tokens[0].upper()) != OPTION_PRESSURE:
            continue
        if rejected_only:
            if pressure_line_rejected_token(data) is not None:
                return line_no
        else:
            if keyword_of("pressure_sub_option", tokens[1].upper()) is None:
                found = line_no
    return found


def _find_section_row_line(
    parse_result: ParseResult,
    section: str,
    first_token: str,
    *,
    case_insensitive: bool = False,
    third_token: str | None = None,
) -> int | None:
    target = first_token.upper() if case_insensitive else first_token
    for ln, raw in parse_result.section_lines.get(section, ()):
        toks = _epanet_split(raw.split(";", 1)[0].replace("\r", " "))
        if not toks:
            continue
        tok0 = toks[0].upper() if case_insensitive else toks[0]
        if tok0 != target:
            continue
        if third_token is not None and (len(toks) < 3 or toks[2] != third_token):
            continue
        return ln
    return None


def _attach_location(finding: Finding, parse_result: ParseResult) -> None:
    """Populate ``line_no``, ``section``, and matching ``details`` keys accurately.

    Code- and section-specific rules execute BEFORE the generic ``element_lines``
    fallback so findings originating in ``[DEMANDS]``, ``[COORDINATES]``,
    ``[STATUS]``, ``[TITLE]``, or unparsed sections point to their exact lines.
    """
    if finding.line_no is None:
        if finding.code == "W_DEMANDS_MULTIPLY_KEYWORD":
            first_tok = str(finding.details.get("first_token", ""))
            finding.section = "DEMANDS"
            finding.line_no = _find_section_row_line(
                parse_result, "DEMANDS", first_tok, case_insensitive=True
            )
        elif finding.code == "E_DEMAND_NODE_MISSING":
            jid = str(finding.details.get("junction_id", finding.element_id or ""))
            finding.section = "DEMANDS"
            finding.line_no = _find_section_row_line(parse_result, "DEMANDS", jid)
        elif finding.code == "E_PATTERN_MISSING" and (
            finding.details.get("source_section") == "DEMANDS" or finding.section == "DEMANDS"
        ):
            jid = finding.element_id or ""
            pat = str(finding.details.get("pattern", ""))
            finding.section = "DEMANDS"
            finding.line_no = _find_section_row_line(
                parse_result, "DEMANDS", jid, third_token=pat
            )
        elif finding.code == "W_DUPLICATE_COORDINATES" and finding.element_id:
            finding.section = "COORDINATES"
            finding.line_no = _find_section_row_line(
                parse_result, "COORDINATES", finding.element_id
            )
        elif finding.code in ("E_STATUS_LINK_MISSING", "E_STATUS_VALUE_INVALID"):
            lid = str(finding.details.get("link_id", finding.element_id or ""))
            finding.section = "STATUS"
            finding.line_no = _find_section_row_line(parse_result, "STATUS", lid)
        elif finding.code == "E_PRESSURE_OPTION_INVALID":
            finding.line_no = _find_pressure_line(parse_result, rejected_only=True)
        elif finding.code in ("W_PRESSURE_OPTION_IGNORED", "I_PRESSURE_OPTION_NOT_EFFECTIVE"):
            finding.line_no = _find_pressure_line(parse_result, rejected_only=False)
        elif finding.code == "W_INP_OPTIONS_NOT_READ":
            finding.line_no = parse_result.section_header_lines.get("OPTIONS")
        elif finding.code == "E_UNWRITABLE_TEXT":
            sec = str(finding.details.get("section", ""))
            fld = finding.details.get("field", "")
            if isinstance(fld, str) and fld.startswith("line "):
                try:
                    idx = int(fld.removeprefix("line ")) - 1
                except ValueError:
                    idx = -1
                if sec == "OPTIONS" and 0 <= idx < len(parse_result.option_line_numbers):
                    finding.line_no = parse_result.option_line_numbers[idx]
                elif sec == "TIMES" and 0 <= idx < len(parse_result.time_line_numbers):
                    finding.line_no = parse_result.time_line_numbers[idx]
                elif sec in parse_result.section_lines and 0 <= idx < len(
                    parse_result.section_lines[sec]
                ):
                    finding.line_no = parse_result.section_lines[sec][idx][0]
            elif sec in ("STATUS", "DEMANDS", "COORDINATES", "VERTICES") and finding.element_id:
                finding.line_no = _find_section_row_line(parse_result, sec, finding.element_id)

        if finding.line_no is None and finding.element_type and finding.element_id:
            loc = parse_result.element_lines.get((finding.element_type, finding.element_id))
            if loc is not None:
                finding.line_no, section = loc
                if finding.section is None:
                    finding.section = section

    if finding.line_no is not None:
        finding.details.setdefault("line_no", finding.line_no)
    if finding.section is not None:
        finding.details.setdefault("section", finding.section)


def _run_checks(
    text: str,
    raw_bytes: bytes,
    *,
    filename: str,
    target: Literal["2.2", "2.3"],
    encoding: str,
    prefix_findings: list[Finding] | None = None,
) -> CheckReport:
    findings: list[Finding] = list(prefix_findings or [])
    parse_result = parse_inp(text, target=target)
    compat_findings = check_compat(parse_result, target=target)

    pcv_compat_lines = {
        f.line_no
        for f in compat_findings
        if f.code == "E_COMPAT_23_FEATURE"
        and f.details.get("feature") == "pcv_valve"
        and f.line_no is not None
    }
    pressure_23_compat_lines = {
        f.line_no
        for f in compat_findings
        if f.code == "E_COMPAT_23_FEATURE"
        and f.details.get("feature") == "pressure_unit_23"
        and f.line_no is not None
    }
    emitter_backflow_compat_lines = {
        f.line_no
        for f in compat_findings
        if f.code == "E_COMPAT_23_FEATURE"
        and f.details.get("feature") == "emitter_backflow"
        and f.line_no is not None
    }
    comma_decimal_lines = {
        f.line_no
        for f in compat_findings
        if f.code == "E_COMPAT_23_COMMA_DECIMAL" and f.line_no is not None
    }

    # 1. Parse issues (surgical deduplication only — never shadow unrelated errors)
    quoted_header_lines: set[int] = set()
    for p_issue in parse_result.issues:
        reason = p_issue.details.get("reason")
        if p_issue.code == "E_PARSE_ERROR":
            if reason == "unknown_valve_pcv" and p_issue.line_no in pcv_compat_lines:
                continue
            if reason == "pressure_unit_invalid":
                # Superseded either by E_COMPAT_23_FEATURE (BAR/FEET) or E_PRESSURE_OPTION_INVALID.
                if p_issue.line_no in pressure_23_compat_lines:
                    continue
                if parse_result.network.options.invalid_pressure_token is not None:
                    continue
            if reason == "comma_decimal" and p_issue.line_no in comma_decimal_lines:
                continue
        if p_issue.code == "E_QUOTED_SECTION_HEADER":
            quoted_header_lines.add(p_issue.line_no)
        details = dict(p_issue.details)
        details.setdefault("line_no", p_issue.line_no)
        if p_issue.section:
            details.setdefault("section", p_issue.section)
        findings.append(
            Finding(
                code=p_issue.code,
                severity=p_issue.severity,
                line_no=p_issue.line_no,
                section=p_issue.section or None,
                message_en=p_issue.message_en,
                message_tr=p_issue.message_tr,
                details=details,
            )
        )

    # 2. Dialect & unread [OPTIONS]/[TIMES]/[REPORT] line readings
    for located in parse_result.line_readings:
        if located.line_no in emitter_backflow_compat_lines:
            continue
        msg_en, msg_tr = line_messages(located.reading)
        severity: Literal["error", "warning"] = (
            "warning" if located.reading.code == "W_INP_LINE_NOT_APPLIED" else "error"
        )
        findings.append(
            Finding(
                code=located.reading.code,
                severity=severity,
                line_no=located.line_no,
                section=located.reading.section,
                message_en=msg_en,
                message_tr=msg_tr,
                details={
                    "section": located.reading.section,
                    "keyword": located.reading.keyword,
                    "line_no": located.line_no,
                    "raw": located.raw,
                },
            )
        )

    # 3. Network validation findings (with accurate line/section attachment)
    val_report = validate_network(parse_result.network, target=target)
    id_too_long_seen: set[tuple[str | None, str]] = set()
    id_too_long_lines: set[int] = set()
    for finding in val_report.findings:
        _attach_location(finding, parse_result)
        if finding.code == "E_PRESSURE_OPTION_INVALID" and pressure_23_compat_lines:
            tok = str(finding.details.get("declared_token", "")).upper()
            if tok.startswith("BAR") or tok.startswith("FEET"):
                continue
        if finding.code == "E_UNWRITABLE_TEXT":
            if finding.line_no in emitter_backflow_compat_lines:
                continue
            if (
                finding.line_no in comma_decimal_lines
                and finding.details.get("rule") == "not_a_plain_number"
            ):
                continue
        if (
            finding.code == "E_STATUS_VALUE_INVALID"
            and finding.details.get("reason") == "comma_decimal"
            and finding.line_no in comma_decimal_lines
        ):
            continue
        if finding.code == "E_ID_TOO_LONG":
            if finding.line_no is not None:
                id_too_long_lines.add(finding.line_no)
            if finding.element_id is not None:
                shown_id = (
                    finding.element_id
                    if len(finding.element_id) <= 40
                    else finding.element_id[:40] + "…"
                )
                id_too_long_seen.add((finding.section, shown_id))
        findings.append(finding)

    # 4. Byte-level engine input limit violations (deduplicating quoted headers and multi-row IDs)
    for violation in engine_input_violations(raw_bytes):
        if violation.rule == QUOTED_HEADER and violation.line_no in quoted_header_lines:
            continue
        if violation.rule == IDENTIFIER_BYTES:
            key = (violation.section, violation.text)
            if violation.line_no in id_too_long_lines or key in id_too_long_seen:
                continue
            id_too_long_seen.add(key)
        findings.append(_limit_finding(violation))

    # 5. Compatibility findings
    for cf in compat_findings:
        _attach_location(cf, parse_result)
        findings.append(cf)

    # Deterministic ordering: line number, then severity, then code, then element_id.
    findings.sort(
        key=lambda f: (
            f.line_no if f.line_no is not None else 10**9,
            _SEVERITY_RANK[f.severity],
            f.code,
            f.element_id or "",
        )
    )

    source = parse_result.network.options.flow_units_source
    resolved_units = (
        parse_result.network.options.flow_units.value
        if source is not FlowUnitsSource.UNRECOGNISED
        else None
    )

    return CheckReport(
        filename=filename,
        target=target,
        encoding=encoding,
        flow_units=resolved_units,
        flow_units_source=source.value,
        findings=findings,
    )


def check_bytes(
    raw: bytes,
    *,
    filename: str = "<memory>",
    target: Literal["2.2", "2.3"] = "2.2",
    declared_encoding: str | None = None,
) -> CheckReport:
    """Decode and check raw EPANET INP bytes."""
    decoded = decode_inp(raw, declared_encoding=declared_encoding)
    prefix_findings: list[Finding] = []
    if decoded.had_bom:
        prefix_findings.append(_bom_finding(decoded.encoding))
    elif not decoded.declared and decoded.encoding == "cp1254":
        prefix_findings.append(
            Finding(
                code="I_ENCODING_DETECTED_CP1254",
                severity="info",
                message_en=(
                    "bytes are not valid UTF-8 and were decoded as CP1254 (Windows Turkish); "
                    "consider converting to UTF-8 for cross-platform portability"
                ),
                message_tr=(
                    "baytlar geçerli UTF-8 değil ve CP1254 (Windows Türkçe) olarak çözüldü; "
                    "platformlar arası taşınabilirlik için UTF-8'e dönüştürmeyi düşünün"
                ),
                details={"encoding": decoded.encoding},
            )
        )
    scan_bytes = raw[len(codecs.BOM_UTF8) :] if decoded.had_bom else raw
    return _run_checks(
        decoded.text,
        scan_bytes,
        filename=filename,
        target=target,
        encoding=decoded.encoding,
        prefix_findings=prefix_findings,
    )


def check_file(
    path: str | Path,
    *,
    target: Literal["2.2", "2.3"] = "2.2",
    declared_encoding: str | None = None,
) -> CheckReport:
    """Read and check an EPANET INP file from disk."""
    file_path = Path(path)
    raw = file_path.read_bytes()
    return check_bytes(
        raw,
        filename=str(file_path),
        target=target,
        declared_encoding=declared_encoding,
    )


def check_text(
    text: str,
    *,
    filename: str = "<memory>",
    target: Literal["2.2", "2.3"] = "2.2",
) -> CheckReport:
    """Check already-decoded EPANET INP text."""
    prefix_findings: list[Finding] = []
    encoding = "utf-8"
    if text.startswith("\ufeff"):
        encoding = "utf-8-sig"
        prefix_findings.append(_bom_finding(encoding))
        scan_text = text[1:]
    else:
        scan_text = text
    raw_bytes = scan_text.encode("utf-8", errors="surrogatepass")
    return _run_checks(
        text,
        raw_bytes,
        filename=filename,
        target=target,
        encoding=encoding,
        prefix_findings=prefix_findings,
    )
