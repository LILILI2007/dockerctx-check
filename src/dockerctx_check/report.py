"""Render a :class:`~dockerctx_check.checker.Report` as text, JSON or GitHub annotations."""

from __future__ import annotations

import json
from typing import List

from . import __version__
from .checker import Report

_ICON = {"error": "ERROR", "warning": "WARN "}


def format_text(report: Report, quiet: bool = False) -> str:
    lines: List[str] = []
    if not quiet:
        lines.append("dockerctx-check {0}".format(__version__))
        lines.append("context   : {0} ({1} entries)".format(report.context, report.context_entries))
        lines.append("dockerfile: {0}".format(report.dockerfile))
        if report.ignorefile is None:
            lines.append("ignorefile: (none)")
        else:
            lines.append(
                "ignorefile: {0} ({1} pattern{2})".format(
                    report.ignorefile, report.ignore_patterns, "" if report.ignore_patterns == 1 else "s"
                )
            )
        lines.append("")

    for finding in report.findings:
        location = finding.file or report.dockerfile
        if finding.line:
            location = "{0}:{1}".format(location, finding.line)
        if finding.instruction:
            location = "{0}  {1}".format(location, finding.instruction)
        lines.append("{0}  {1}".format(_ICON.get(finding.severity, finding.severity.upper()), location))
        lines.append("  {0} {1}: {2}".format(finding.severity, finding.code, finding.message))
        if finding.hint:
            lines.append("  hint: {0}".format(finding.hint))
        lines.append("")

    errors = len(report.errors)
    warnings = len(report.warnings)
    if errors == 0 and warnings == 0:
        lines.append(
            "OK: {0} COPY/ADD instruction{1} checked, no build-context problems found.".format(
                report.copies_checked, "" if report.copies_checked == 1 else "s"
            )
        )
    else:
        lines.append(
            "{0} error{1}, {2} warning{3}, {4} COPY/ADD instruction{5} checked.".format(
                errors,
                "" if errors == 1 else "s",
                warnings,
                "" if warnings == 1 else "s",
                report.copies_checked,
                "" if report.copies_checked == 1 else "s",
            )
        )
    return "\n".join(lines)


def _escape_annotation_property(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A").replace(",", "%2C").replace(":", "%3A")


def _escape_annotation_message(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def format_github(report: Report) -> str:
    """GitHub Actions workflow commands (one annotation per finding)."""
    lines: List[str] = []
    for finding in report.findings:
        command = "error" if finding.severity == "error" else "warning"
        properties = ["title={0}".format(_escape_annotation_property(finding.code))]
        if finding.file:
            properties.insert(0, "file={0}".format(_escape_annotation_property(finding.file)))
        if finding.line:
            properties.append("line={0}".format(finding.line))
        message = finding.message
        if finding.hint:
            message = "{0} Hint: {1}".format(message, finding.hint)
        lines.append("::{0} {1}::{2}".format(command, ",".join(properties), _escape_annotation_message(message)))
    if not lines:
        lines.append("dockerctx-check: {0} COPY/ADD instruction(s) checked, no problems found.".format(report.copies_checked))
    return "\n".join(lines)


def format_json(report: Report) -> str:
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
