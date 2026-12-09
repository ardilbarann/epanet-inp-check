"""Output formatters (text, JSON, Markdown, SARIF) for check reports and semantic diffs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Literal

from epanet_inp_check._version import __version__
from epanet_inp_check.checker import CheckReport
from epanet_inp_check.diff import SemanticDiff
from epanet_inp_check.sarif import format_sarif


def _md_escape(text: str) -> str:
    return (
        text.replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
        .replace("`", "\\`")
    )


def format_report_text(
    reports: CheckReport | Sequence[CheckReport],
    *,
    lang: Literal["en", "tr"] = "en",
) -> str:
    """Format one or more ``CheckReport`` objects as human-readable lines."""
    report_list = [reports] if isinstance(reports, CheckReport) else list(reports)
    lines: list[str] = []
    total_err = total_warn = total_info = 0

    for report in report_list:
        for finding in report.findings:
            loc = (
                f"{report.filename}:{finding.line_no}"
                if finding.line_no is not None
                else report.filename
            )
            lines.append(
                f"{loc}: {finding.severity.upper()} {finding.code} {finding.message(lang)}"
            )
        counts = report.summary()
        total_err += counts["errors"]
        total_warn += counts["warnings"]
        total_info += counts["infos"]

    if lang == "tr":
        lines.append(
            f"Özet: {total_err} hata, {total_warn} uyarı, {total_info} bilgi "
            f"({len(report_list)} dosya)"
        )
    else:
        lines.append(
            f"Summary: {total_err} error(s), {total_warn} warning(s), {total_info} info(s) "
            f"({len(report_list)} file(s))"
        )
    return "\n".join(lines)


def format_report_json(
    reports: CheckReport | Sequence[CheckReport],
    *,
    lang: Literal["en", "tr"] = "en",
) -> str:
    """Format one or more ``CheckReport`` objects as machine-readable JSON."""
    if isinstance(reports, CheckReport):
        payload: object = _report_dict(reports, lang=lang)
    else:
        payload = [_report_dict(r, lang=lang) for r in reports]
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _report_dict(report: CheckReport, *, lang: Literal["en", "tr"]) -> dict[str, object]:
    data = report.model_dump()
    data["summary"] = report.summary()
    data["lang"] = lang
    return data


def format_report_markdown(
    reports: CheckReport | Sequence[CheckReport],
    *,
    lang: Literal["en", "tr"] = "en",
) -> str:
    """Format one or more ``CheckReport`` objects as valid GFM Markdown tables."""
    report_list = [reports] if isinstance(reports, CheckReport) else list(reports)
    blocks: list[str] = []
    for report in report_list:
        counts = report.summary()
        units_text = report.flow_units or ("belirlenemedi" if lang == "tr" else "unrecognised")
        if lang == "tr":
            blocks.append(f"## `{_md_escape(report.filename)}`")
            blocks.append(
                f"- **Hedef:** EPANET {report.target} | **Kodlama:** `{report.encoding}` | "
                f"**Debi Birimi:** `{units_text}` (`{report.flow_units_source}`)\n"
                f"- **Özet:** {counts['errors']} hata, {counts['warnings']} uyarı, "
                f"{counts['infos']} bilgi"
            )
        else:
            blocks.append(f"## `{_md_escape(report.filename)}`")
            blocks.append(
                f"- **Target:** EPANET {report.target} | **Encoding:** `{report.encoding}` | "
                f"**Flow Units:** `{units_text}` (`{report.flow_units_source}`)\n"
                f"- **Summary:** {counts['errors']} error(s), {counts['warnings']} warning(s), "
                f"{counts['infos']} info(s)"
            )

        if not report.findings:
            blocks.append("Bulgu yok." if lang == "tr" else "No findings.")
            continue

        table_rows = [
            "| Satır | Önem | Kod | Bölüm | Eleman | Mesaj |"
            if lang == "tr"
            else "| Line | Severity | Code | Section | Element | Message |",
            "| ---: | --- | --- | --- | --- | --- |",
        ]
        for f in report.findings:
            line_cell = str(f.line_no) if f.line_no is not None else "-"
            sec_cell = _md_escape(f.section) if f.section else "-"
            if f.element_type and f.element_id:
                elem_cell = f"{f.element_type}:{f.element_id}"
            elif f.element_id:
                elem_cell = f.element_id
            else:
                elem_cell = "-"
            table_rows.append(
                f"| {line_cell} | {f.severity} | `{f.code}` | {sec_cell} | "
                f"{_md_escape(elem_cell)} | {_md_escape(f.message(lang))} |"
            )
        blocks.append("\n".join(table_rows))
    return "\n\n".join(blocks)


def format_report(
    reports: CheckReport | Sequence[CheckReport],
    *,
    fmt: Literal["text", "json", "sarif", "markdown"] = "text",
    lang: Literal["en", "tr"] = "en",
    tool_version: str | None = None,
) -> str:
    """Dispatch check report formatting by ``fmt``."""
    resolved_version = __version__ if tool_version is None else tool_version
    if fmt == "json":
        return format_report_json(reports, lang=lang)
    if fmt == "sarif":
        return format_sarif(reports, lang=lang, tool_version=resolved_version)
    if fmt == "markdown":
        return format_report_markdown(reports, lang=lang)
    return format_report_text(reports, lang=lang)


# --- Semantic diff formatters -------------------------------------------------

_CHANGE_TYPE_TR = {
    "added": "eklendi",
    "removed": "kaldırıldı",
    "modified": "değiştirildi",
}


def _fmt_qty(value: float, unit: str | None) -> str:
    return f"{value:.6g} {unit}" if unit else f"{value:.6g}"


def _fmt_delta(delta: float | None, unit: str | None, *, lang: Literal["en", "tr"]) -> str:
    if delta is None:
        return "Uygulanamaz (birimler farklı)" if lang == "tr" else "N/A (units differ)"
    return f"{delta:+.6g} {unit}" if unit else f"{delta:+.6g}"


def format_diff_text(diff: SemanticDiff, *, lang: Literal["en", "tr"] = "en") -> str:
    """Format a ``SemanticDiff`` as human-readable text in English or Turkish."""
    counts = diff.summary()
    lines: list[str] = []
    dem_old = _fmt_qty(diff.total_base_demand_old, diff.flow_units_old)
    dem_new = _fmt_qty(diff.total_base_demand_new, diff.flow_units_new)
    dem_delta = _fmt_delta(diff.total_base_demand_delta, diff.flow_units_new, lang=lang)
    len_old = _fmt_qty(diff.total_pipe_length_old, diff.length_units_old)
    len_new = _fmt_qty(diff.total_pipe_length_new, diff.length_units_new)
    len_delta = _fmt_delta(diff.total_pipe_length_delta, diff.length_units_new, lang=lang)

    if lang == "tr":
        lines.append(f"Anlamsal Fark: {diff.old_label} -> {diff.new_label}")
        if diff.is_equivalent:
            status = "Eşdeğer (anlamsal fark yok)"
        else:
            status = (
                f"{counts['added']} eklendi, {counts['removed']} kaldırıldı, "
                f"{counts['modified']} değiştirildi"
            )
            if diff.parse_errors_old or diff.parse_errors_new:
                status += (
                    f" | ayrıştırma hataları: eski={diff.parse_errors_old}, "
                    f"yeni={diff.parse_errors_new}"
                )
        lines.append(f"Durum: {status}")
        lines.append(
            f"Düğümler: {diff.node_count_old} -> {diff.node_count_new} "
            f"({diff.node_count_delta:+d}) | Hatlar: {diff.link_count_old} -> "
            f"{diff.link_count_new} ({diff.link_count_delta:+d})"
        )
        lines.append(
            f"Toplam Taban Talebi: {dem_old} -> {dem_new} ({dem_delta}) | "
            f"Toplam Boru Uzunluğu: {len_old} -> {len_new} ({len_delta})"
        )
        lines.append(
            f"Debi Birimi: {diff.flow_units_old or '?'} -> {diff.flow_units_new or '?'}"
        )
    else:
        lines.append(f"Semantic Diff: {diff.old_label} -> {diff.new_label}")
        if diff.is_equivalent:
            status = "Equivalent (no semantic changes)"
        else:
            status = (
                f"{counts['added']} added, {counts['removed']} removed, "
                f"{counts['modified']} modified"
            )
            if diff.parse_errors_old or diff.parse_errors_new:
                status += (
                    f" | parse errors: old={diff.parse_errors_old}, new={diff.parse_errors_new}"
                )
        lines.append(f"Status: {status}")
        lines.append(
            f"Nodes: {diff.node_count_old} -> {diff.node_count_new} ({diff.node_count_delta:+d}) "
            f"| Links: {diff.link_count_old} -> {diff.link_count_new} ({diff.link_count_delta:+d})"
        )
        lines.append(
            f"Total Base Demand: {dem_old} -> {dem_new} ({dem_delta}) | "
            f"Total Pipe Length: {len_old} -> {len_new} ({len_delta})"
        )
        lines.append(
            f"Flow Units: {diff.flow_units_old or '?'} -> {diff.flow_units_new or '?'}"
        )

    for change in diff.changes:
        prefix = {"added": "+", "removed": "-", "modified": "~"}[change.change_type]
        label = _CHANGE_TYPE_TR[change.change_type] if lang == "tr" else change.change_type
        if change.fields:
            field_desc = ", ".join(f"{fc.field}: {fc.old!r} -> {fc.new!r}" for fc in change.fields)
            lines.append(
                f"  {prefix} [{change.category}] {change.element_id} ({label}): {field_desc}"
            )
        else:
            lines.append(f"  {prefix} [{change.category}] {change.element_id} ({label})")
    return "\n".join(lines)


def format_diff_json(diff: SemanticDiff) -> str:
    """Format a ``SemanticDiff`` as JSON."""
    data = diff.model_dump()
    data["summary"] = diff.summary()
    return json.dumps(data, indent=2, ensure_ascii=False)


def format_diff_markdown(diff: SemanticDiff, *, lang: Literal["en", "tr"] = "en") -> str:
    """Format a ``SemanticDiff`` as a Markdown report."""
    blocks: list[str] = []
    dem_old = _fmt_qty(diff.total_base_demand_old, diff.flow_units_old)
    dem_new = _fmt_qty(diff.total_base_demand_new, diff.flow_units_new)
    dem_delta = _fmt_delta(diff.total_base_demand_delta, diff.flow_units_new, lang=lang)
    len_old = _fmt_qty(diff.total_pipe_length_old, diff.length_units_old)
    len_new = _fmt_qty(diff.total_pipe_length_new, diff.length_units_new)
    len_delta = _fmt_delta(diff.total_pipe_length_delta, diff.length_units_new, lang=lang)

    if lang == "tr":
        blocks.append(
            f"## Anlamsal Fark: `{_md_escape(diff.old_label)}` -> `{_md_escape(diff.new_label)}`"
        )
        metric_rows = [
            "| Metrik | Eski | Yeni | Fark |",
            "| --- | ---: | ---: | ---: |",
            f"| Düğüm sayısı | {diff.node_count_old} | {diff.node_count_new} | {diff.node_count_delta:+d} |",
            f"| Hat sayısı | {diff.link_count_old} | {diff.link_count_new} | {diff.link_count_delta:+d} |",
            f"| Toplam taban talebi | {dem_old} | {dem_new} | {dem_delta} |",
            f"| Toplam boru uzunluğu | {len_old} | {len_new} | {len_delta} |",
            f"| Debi birimi | {diff.flow_units_old or '?'} | {diff.flow_units_new or '?'} | - |",
        ]
        if diff.parse_errors_old or diff.parse_errors_new:
            metric_rows.append(
                f"| Ayrıştırma hataları | {diff.parse_errors_old} | {diff.parse_errors_new} | - |"
            )
        blocks.append("\n".join(metric_rows))
    else:
        blocks.append(
            f"## Semantic Diff: `{_md_escape(diff.old_label)}` -> `{_md_escape(diff.new_label)}`"
        )
        metric_rows = [
            "| Metric | Old | New | Delta |",
            "| --- | ---: | ---: | ---: |",
            f"| Node count | {diff.node_count_old} | {diff.node_count_new} | {diff.node_count_delta:+d} |",
            f"| Link count | {diff.link_count_old} | {diff.link_count_new} | {diff.link_count_delta:+d} |",
            f"| Total base demand | {dem_old} | {dem_new} | {dem_delta} |",
            f"| Total pipe length | {len_old} | {len_new} | {len_delta} |",
            f"| Flow units | {diff.flow_units_old or '?'} | {diff.flow_units_new or '?'} | - |",
        ]
        if diff.parse_errors_old or diff.parse_errors_new:
            metric_rows.append(
                f"| Parse errors | {diff.parse_errors_old} | {diff.parse_errors_new} | - |"
            )
        blocks.append("\n".join(metric_rows))

    if diff.is_equivalent:
        blocks.append("Anlamsal fark yok." if lang == "tr" else "No semantic changes.")
        return "\n\n".join(blocks)
    if not diff.changes:
        blocks.append(
            "Ayrıştırma hataları nedeniyle eşdeğerlik doğrulanamadı."
            if lang == "tr"
            else "Equivalence could not be established due to parse errors."
        )
        return "\n\n".join(blocks)

    rows = [
        "| Kategori | Eleman | Değişiklik | Alanlar |"
        if lang == "tr"
        else "| Category | Element | Change | Fields |",
        "| --- | --- | --- | --- |",
    ]
    for change in diff.changes:
        label = _CHANGE_TYPE_TR[change.change_type] if lang == "tr" else change.change_type
        field_text = (
            "; ".join(
                f"`{_md_escape(fc.field)}`: `{_md_escape(str(fc.old))}` -> `{_md_escape(str(fc.new))}`"
                for fc in change.fields
            )
            if change.fields
            else "-"
        )
        rows.append(
            f"| {change.category} | `{_md_escape(change.element_id)}` | {label} | {field_text} |"
        )
    blocks.append("\n".join(rows))
    return "\n\n".join(blocks)


def format_diff(
    diff: SemanticDiff,
    *,
    fmt: Literal["text", "json", "markdown"] = "text",
    lang: Literal["en", "tr"] = "en",
) -> str:
    if fmt == "json":
        return format_diff_json(diff)
    if fmt == "markdown":
        return format_diff_markdown(diff, lang=lang)
    return format_diff_text(diff, lang=lang)
