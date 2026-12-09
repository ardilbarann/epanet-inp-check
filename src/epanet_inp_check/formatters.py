"""Output formatters (text, JSON, Markdown, SARIF) for check reports and semantic diffs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Literal

from epanet_inp_check.checker import CheckReport
from epanet_inp_check.diff import SemanticDiff
from epanet_inp_check.sarif import format_sarif


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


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
            loc = f"{report.filename}:{finding.line_no}" if finding.line_no is not None else report.filename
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
    """Format one or more ``CheckReport`` objects as Markdown summary tables."""
    report_list = [reports] if isinstance(reports, CheckReport) else list(reports)
    blocks: list[str] = []
    for report in report_list:
        counts = report.summary()
        units_text = report.flow_units or ("belirlenemedi" if lang == "tr" else "unrecognised")
        if lang == "tr":
            blocks.append(f"## `{report.filename}`")
            blocks.append(
                f"- **Hedef:** EPANET {report.target} | **Kodlama:** `{report.encoding}` | "
                f"**Debi Birimi:** `{units_text}` (`{report.flow_units_source}`)"
            )
            blocks.append(
                f"- **Özet:** {counts['errors']} hata, {counts['warnings']} uyarı, "
                f"{counts['infos']} bilgi"
            )
        else:
            blocks.append(f"## `{report.filename}`")
            blocks.append(
                f"- **Target:** EPANET {report.target} | **Encoding:** `{report.encoding}` | "
                f"**Flow Units:** `{units_text}` (`{report.flow_units_source}`)"
            )
            blocks.append(
                f"- **Summary:** {counts['errors']} error(s), {counts['warnings']} warning(s), "
                f"{counts['infos']} info(s)"
            )

        if not report.findings:
            blocks.append("Bulgu yok." if lang == "tr" else "No findings.")
            continue

        if lang == "tr":
            blocks.append("| Satır | Önem | Kod | Bölüm | Eleman | Mesaj |")
        else:
            blocks.append("| Line | Severity | Code | Section | Element | Message |")
        blocks.append("| ---: | --- | --- | --- | --- | --- |")
        for f in report.findings:
            line_cell = str(f.line_no) if f.line_no is not None else "-"
            sec_cell = f.section or "-"
            elem_cell = f"{f.element_type}:{f.element_id}" if f.element_id else "-"
            blocks.append(
                f"| {line_cell} | {f.severity} | `{f.code}` | {sec_cell} | "
                f"{_md_escape(elem_cell)} | {_md_escape(f.message(lang))} |"
            )
    return "\n\n".join(blocks)


def format_report(
    reports: CheckReport | Sequence[CheckReport],
    *,
    fmt: Literal["text", "json", "sarif", "markdown"] = "text",
    lang: Literal["en", "tr"] = "en",
    tool_version: str = "0.1.0",
) -> str:
    """Dispatch check report formatting by ``fmt``."""
    if fmt == "json":
        return format_report_json(reports, lang=lang)
    if fmt == "sarif":
        return format_sarif(reports, lang=lang, tool_version=tool_version)
    if fmt == "markdown":
        return format_report_markdown(reports, lang=lang)
    return format_report_text(reports, lang=lang)


# --- Semantic diff formatters -------------------------------------------------

_CHANGE_TYPE_TR = {
    "added": "eklendi",
    "removed": "kaldırıldı",
    "modified": "değiştirildi",
}


def format_diff_text(diff: SemanticDiff, *, lang: Literal["en", "tr"] = "en") -> str:
    """Format a ``SemanticDiff`` as human-readable text in English or Turkish."""
    counts = diff.summary()
    lines: list[str] = []
    if lang == "tr":
        lines.append(f"Anlamsal Fark: {diff.old_label} -> {diff.new_label}")
        status = "Eşdeğer (anlamsal fark yok)" if diff.is_equivalent else (
            f"{counts['added']} eklendi, {counts['removed']} kaldırıldı, "
            f"{counts['modified']} değiştirildi"
        )
        lines.append(f"Durum: {status}")
        lines.append(
            f"Düğümler: {diff.node_count_old} -> {diff.node_count_new} "
            f"({diff.node_count_delta:+d}) | Hatlar: {diff.link_count_old} -> "
            f"{diff.link_count_new} ({diff.link_count_delta:+d})"
        )
        lines.append(
            f"Toplam Taban Talebi: {diff.total_base_demand_old:.6g} -> "
            f"{diff.total_base_demand_new:.6g} ({diff.total_base_demand_delta:+.6g}) | "
            f"Toplam Boru Uzunluğu: {diff.total_pipe_length_old:.6g} -> "
            f"{diff.total_pipe_length_new:.6g} ({diff.total_pipe_length_delta:+.6g})"
        )
        lines.append(
            f"Debi Birimi: {diff.flow_units_old or '?'} -> {diff.flow_units_new or '?'}"
        )
    else:
        lines.append(f"Semantic Diff: {diff.old_label} -> {diff.new_label}")
        status = "Equivalent (no semantic changes)" if diff.is_equivalent else (
            f"{counts['added']} added, {counts['removed']} removed, {counts['modified']} modified"
        )
        lines.append(f"Status: {status}")
        lines.append(
            f"Nodes: {diff.node_count_old} -> {diff.node_count_new} ({diff.node_count_delta:+d}) "
            f"| Links: {diff.link_count_old} -> {diff.link_count_new} ({diff.link_count_delta:+d})"
        )
        lines.append(
            f"Total Base Demand: {diff.total_base_demand_old:.6g} -> "
            f"{diff.total_base_demand_new:.6g} ({diff.total_base_demand_delta:+.6g}) | "
            f"Total Pipe Length: {diff.total_pipe_length_old:.6g} -> "
            f"{diff.total_pipe_length_new:.6g} ({diff.total_pipe_length_delta:+.6g})"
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
    if lang == "tr":
        blocks.append(f"## Anlamsal Fark: `{diff.old_label}` -> `{diff.new_label}`")
        blocks.append(
            "\n".join(
                [
                    "| Metrik | Eski | Yeni | Fark |",
                    "| --- | ---: | ---: | ---: |",
                    f"| Düğüm sayısı | {diff.node_count_old} | {diff.node_count_new} | {diff.node_count_delta:+d} |",
                    f"| Hat sayısı | {diff.link_count_old} | {diff.link_count_new} | {diff.link_count_delta:+d} |",
                    f"| Toplam taban talebi | {diff.total_base_demand_old:.6g} | {diff.total_base_demand_new:.6g} | {diff.total_base_demand_delta:+.6g} |",
                    f"| Toplam boru uzunluğu | {diff.total_pipe_length_old:.6g} | {diff.total_pipe_length_new:.6g} | {diff.total_pipe_length_delta:+.6g} |",
                    f"| Debi birimi | {diff.flow_units_old or '?'} | {diff.flow_units_new or '?'} | - |",
                ]
            )
        )
    else:
        blocks.append(f"## Semantic Diff: `{diff.old_label}` -> `{diff.new_label}`")
        blocks.append(
            "\n".join(
                [
                    "| Metric | Old | New | Delta |",
                    "| --- | ---: | ---: | ---: |",
                    f"| Node count | {diff.node_count_old} | {diff.node_count_new} | {diff.node_count_delta:+d} |",
                    f"| Link count | {diff.link_count_old} | {diff.link_count_new} | {diff.link_count_delta:+d} |",
                    f"| Total base demand | {diff.total_base_demand_old:.6g} | {diff.total_base_demand_new:.6g} | {diff.total_base_demand_delta:+.6g} |",
                    f"| Total pipe length | {diff.total_pipe_length_old:.6g} | {diff.total_pipe_length_new:.6g} | {diff.total_pipe_length_delta:+.6g} |",
                    f"| Flow units | {diff.flow_units_old or '?'} | {diff.flow_units_new or '?'} | - |",
                ]
            )
        )

    if diff.is_equivalent:
        blocks.append("Anlamsal fark yok." if lang == "tr" else "No semantic changes.")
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
            "; ".join(f"`{fc.field}`: `{fc.old}` -> `{fc.new}`" for fc in change.fields)
            if change.fields
            else "-"
        )
        rows.append(
            f"| {change.category} | `{_md_escape(change.element_id)}` | {label} | "
            f"{_md_escape(field_text)} |"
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
