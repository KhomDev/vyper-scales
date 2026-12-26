from __future__ import annotations

import json
from dataclasses import asdict

from ..report_output import markdown_cell, single_line
from .models import Report


def render_json(report: Report) -> str:
    return json.dumps(asdict(report), indent=2, sort_keys=True) + "\n"


def render_text(report: Report) -> str:
    lines = [f"seamcheck: {report.status}"]
    for result in report.seams:
        location = ", ".join(f"{site.path}:{site.line}" for site in result.sites) or "not found"
        lines.append(
            f"  {result.status:<5} {single_line(result.seam_id)} [{result.risk}] "
            f"sites={location} evidence={result.evidence_count}"
        )
        if result.missing:
            lines.append(f"        missing: {single_line(', '.join(result.missing))}")
        for error in result.errors:
            lines.append(f"        error: {single_line(error)}")
    for site in report.unregistered:
        lines.append(
            f"  UNREGISTERED {site.path}:{site.line} {site.kind} {site.target}.{site.method}"
        )
    for call in report.unassessed:
        lines.append(f"  UNASSESSED {call.path}:{call.line} {call.kind} syntax was not classified")
    for warning in report.warnings:
        lines.append(f"  warning: {warning}")
    return "\n".join(lines) + "\n"


def render_markdown(report: Report) -> str:
    lines = [
        "# Seam coverage report",
        "",
        f"Overall status: **{report.status}**",
        "",
        "| Seam | Risk | Status | Evidence | Missing |",
        "|---|---:|---:|---:|---|",
    ]
    for result in report.seams:
        missing = markdown_cell(", ".join(result.missing)) or "—"
        lines.append(
            f"| `{markdown_cell(result.seam_id)}` | {result.risk} | **{result.status}** | "
            f"{result.evidence_count} | {missing} |"
        )
    errors = [(result.seam_id, error) for result in report.seams for error in result.errors]
    if errors:
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- `{markdown_cell(name)}`: {markdown_cell(error)}" for name, error in errors)
    if report.warnings:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {warning}" for warning in report.warnings)
    if report.unregistered:
        lines.extend(["", "## Unregistered external calls", ""])
        lines.extend(
            f"- `{site.path}:{site.line}` — "
            f"`{site.kind} {markdown_cell(site.target)}.{site.method}`"
            for site in report.unregistered
        )
    if report.unassessed:
        lines.extend(["", "## Unassessed calls", ""])
        lines.extend(
            f"- `{call.path}:{call.line}` — `{call.kind}` syntax was not classified"
            for call in report.unassessed
        )
    lines.extend(
        [
            "",
            "> A PASS verifies manifest completeness over declared evidence. It does not prove",
            "> that an evidence test is a faithful model of its production neighbor.",
        ]
    )
    return "\n".join(lines) + "\n"
