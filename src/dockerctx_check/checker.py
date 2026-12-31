"""Core engine: cross-check COPY/ADD sources against the build context."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__
from .context import ContextIndex, has_glob, normalize_source_path
from .dockerfile import parse_dockerfile
from .ignorefile import PatternMatcher, parse_ignore_text

ERROR = "error"
WARNING = "warning"

#: Machine-readable finding codes.
CODE_MISSING = "CTX_MISSING"
CODE_IGNORED = "CTX_IGNORED"
CODE_CASE_MISMATCH = "CTX_CASE_MISMATCH"
CODE_ESCAPE = "CTX_ESCAPE"
CODE_NO_MATCH = "CTX_NO_MATCH"
CODE_DYNAMIC = "CTX_DYNAMIC"
CODE_BAD_WILDCARD = "CTX_BAD_WILDCARD"
CODE_EMPTY_CONTEXT = "CTX_EMPTY_CONTEXT"
CODE_IGNORE_INVALID = "CTX_IGNORE_INVALID"
CODE_DOCKERFILE_PARSE = "CTX_DOCKERFILE_PARSE"

_REMOTE_PREFIXES = ("http://", "https://", "git://", "ssh://", "git@")


class CheckError(Exception):
    """Raised when the check cannot run (bad paths, unreadable inputs)."""


@dataclass
class Finding:
    code: str
    severity: str
    message: str
    file: str
    line: int = 0
    instruction: str = ""
    source: str = ""
    pattern: str = ""
    pattern_line: int = 0
    hint: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "instruction": self.instruction,
            "source": self.source,
            "message": self.message,
            "pattern": self.pattern,
            "pattern_line": self.pattern_line,
            "hint": self.hint,
        }


@dataclass
class Report:
    context: str = ""
    dockerfile: str = ""
    ignorefile: Optional[str] = None
    ignore_patterns: int = 0
    context_entries: int = 0
    copies_checked: int = 0
    findings: List[Finding] = field(default_factory=list)

    @property
    def errors(self) -> List[Finding]:
        return [item for item in self.findings if item.severity == ERROR]

    @property
    def warnings(self) -> List[Finding]:
        return [item for item in self.findings if item.severity == WARNING]

    def should_fail(self, strict: bool = False) -> bool:
        if self.errors:
            return True
        return bool(strict and self.warnings)

    def to_dict(self) -> Dict[str, object]:
        return {
            "tool": "dockerctx-check",
            "version": __version__,
            "context": self.context,
            "dockerfile": self.dockerfile,
            "ignorefile": self.ignorefile,
            "ignore_patterns": self.ignore_patterns,
            "context_entries": self.context_entries,
            "copies_checked": self.copies_checked,
            "summary": {
                "errors": len(self.errors),
                "warnings": len(self.warnings),
            },
            "findings": [item.to_dict() for item in self.findings],
        }


def _display(path: Path, base: Optional[Path] = None) -> str:
    """Stable display path: relative to ``base`` (default: cwd) if possible."""
    base = (base or Path.cwd()).resolve()
    target = Path(path).resolve()
    try:
        return target.relative_to(base).as_posix()
    except ValueError:
        try:
            relative = os.path.relpath(str(target), str(base))
        except ValueError:
            return target.as_posix()
        if not relative.startswith(".."):
            return relative.replace(os.sep, "/")
        return target.as_posix()


def _is_remote(source: str) -> bool:
    return source.strip().lower().startswith(_REMOTE_PREFIXES)


def _read_text(path: Path, what: str) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CheckError("cannot read {0} {1}: {2}".format(what, path, exc)) from exc


def _resolve_dockerfile(context_root: Path, dockerfile: Optional[str]) -> Path:
    if dockerfile:
        candidate = Path(dockerfile)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        candidate = candidate.resolve()
        if not candidate.is_file():
            raise CheckError("Dockerfile not found: {0}".format(dockerfile))
        return candidate
    default = context_root / "Dockerfile"
    if default.is_file():
        return default.resolve()
    containerfile = context_root / "Containerfile"
    if containerfile.is_file():
        return containerfile.resolve()
    raise CheckError(
        "no Dockerfile found in {0} (use -f/--dockerfile to point at one)".format(context_root)
    )


def _resolve_ignorefile(
    dockerfile_path: Path,
    context_root: Path,
    ignore_file: Optional[str],
    use_ignore: bool,
) -> Optional[Path]:
    if not use_ignore:
        return None
    if ignore_file:
        candidate = Path(ignore_file)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        candidate = candidate.resolve()
        if not candidate.is_file():
            raise CheckError("ignore file not found: {0}".format(ignore_file))
        return candidate
    # BuildKit: <Dockerfile-name>.dockerignore next to the Dockerfile wins.
    companion = dockerfile_path.parent / (dockerfile_path.name + ".dockerignore")
    if companion.is_file():
        return companion.resolve()
    default = context_root / ".dockerignore"
    if default.is_file():
        return default.resolve()
    return None


def check_project(
    context_root: str,
    dockerfile: Optional[str] = None,
    ignore_file: Optional[str] = None,
    use_ignore: bool = True,
) -> Report:
    """Run all checks and return a :class:`Report` (never raises for findings)."""
    root = Path(context_root)
    if not root.exists():
        raise CheckError("build context does not exist: {0}".format(context_root))
    if not root.is_dir():
        raise CheckError("build context is not a directory: {0}".format(context_root))
    root = root.resolve()

    dockerfile_path = _resolve_dockerfile(root, dockerfile)
    ignore_path = _resolve_ignorefile(dockerfile_path, root, ignore_file, use_ignore)

    dockerfile_display = _display(dockerfile_path)
    ignore_display = _display(ignore_path) if ignore_path is not None else None

    report = Report(
        context=str(root),
        dockerfile=dockerfile_display,
        ignorefile=ignore_display,
    )

    matcher = PatternMatcher([])
    if ignore_path is not None:
        patterns, problems = parse_ignore_text(_read_text(ignore_path, "ignore file"))
        matcher = PatternMatcher(patterns)
        report.ignore_patterns = len(patterns)
        for problem in problems:
            report.findings.append(
                Finding(
                    code=CODE_IGNORE_INVALID,
                    severity=WARNING,
                    message="line {0}: {1}".format(problem.line, problem.message),
                    file=ignore_display or "",
                    line=problem.line,
                    source=problem.raw,
                    hint="Docker rejects this pattern; fix or remove the line.",
                )
            )

    parsed = parse_dockerfile(_read_text(dockerfile_path, "Dockerfile"))
    for issue in parsed.issues:
        report.findings.append(
            Finding(
                code=CODE_DOCKERFILE_PARSE,
                severity=WARNING,
                message=issue.message,
                file=dockerfile_display,
                line=issue.line,
                hint="This instruction was skipped by the checker.",
            )
        )

    index = ContextIndex.scan(root)
    report.context_entries = len(index)

    remaining = [path for path in index.paths() if not matcher.is_excluded(path)]
    if not remaining:
        if not index:
            message = "build context {0} contains no files at all".format(root)
        else:
            message = (
                "all {0} entries in the build context are excluded by {1}; "
                "COPY . /dest would copy nothing".format(len(index), ignore_display)
            )
        report.findings.append(
            Finding(
                code=CODE_EMPTY_CONTEXT,
                severity=WARNING,
                message=message,
                file=dockerfile_display,
                line=0,
                hint="Check the first rule of the ignore file; a leading '*' hides everything not re-included with '!'.",
            )
        )

    for copy in parsed.copies:
        # COPY --from=<stage|image> reads from another stage or image, not the context.
        if copy.from_ref is not None or copy.heredoc:
            continue
        report.copies_checked += 1

        for spec in copy.sources:
            if spec.is_heredoc:
                continue
            if copy.instruction == "ADD" and _is_remote(spec.expanded):
                continue
            if spec.unresolved:
                names = ", ".join("${0}".format(name) for name in spec.unresolved)
                report.findings.append(
                    Finding(
                        code=CODE_DYNAMIC,
                        severity=WARNING,
                        message=(
                            "source '{0}' uses variable(s) without a static value: {1}; "
                            "the path cannot be verified offline".format(spec.raw, names)
                        ),
                        file=dockerfile_display,
                        line=copy.line,
                        instruction=copy.instruction,
                        source=spec.raw,
                        hint="Declare the value with ARG/ENV in the Dockerfile, or verify the build-arg supplied by CI manually.",
                    )
                )
                continue

            if not spec.expanded.strip():
                report.findings.append(
                    Finding(
                        code=CODE_DYNAMIC,
                        severity=WARNING,
                        message=(
                            "source '{0}' expands to an empty string; the path cannot be verified offline".format(
                                spec.raw
                            )
                        ),
                        file=dockerfile_display,
                        line=copy.line,
                        instruction=copy.instruction,
                        source=spec.raw,
                        hint="Check the variable expansion in the COPY/ADD source.",
                    )
                )
                continue

            normalized, escapes = normalize_source_path(spec.expanded)
            if escapes:
                report.findings.append(
                    Finding(
                        code=CODE_ESCAPE,
                        severity=ERROR,
                        message=(
                            "source '{0}' points outside the build context ('{1}'); "
                            "Docker forbids paths outside the context".format(spec.expanded, normalized)
                        ),
                        file=dockerfile_display,
                        line=copy.line,
                        instruction=copy.instruction,
                        source=spec.expanded,
                        hint="COPY/ADD paths are relative to the context root; copy from another stage with --from instead.",
                    )
                )
                continue

            if normalized == ".":
                # The context root itself always exists; emptiness is reported once above.
                continue

            if has_glob(normalized):
                _check_glob(
                    report, index, matcher, copy, spec.expanded, normalized,
                    dockerfile_display, ignore_display,
                )
                continue

            if normalized in index:
                excluded, pattern = matcher.explain(normalized)
                if excluded and pattern is not None:
                    where = "{0}:{1}".format(ignore_display, pattern.line)
                    report.findings.append(
                        Finding(
                            code=CODE_IGNORED,
                            severity=ERROR,
                            message=(
                                "'{0}' exists in the build context but is excluded by .dockerignore "
                                "pattern '{1}' ({2}); the build will fail with 'not found in build context'".format(
                                    normalized, pattern.pattern, where
                                )
                            ),
                            file=dockerfile_display,
                            line=copy.line,
                            instruction=copy.instruction,
                            source=normalized,
                            pattern=pattern.pattern,
                            pattern_line=pattern.line,
                            hint=(
                                "add '!{0}' after the excluding rule in {1}, or stop copying it at {2}:{3}".format(
                                    normalized, ignore_display, dockerfile_display, copy.line
                                )
                            ),
                        )
                    )
                continue

            variants = index.case_variants(normalized)
            if variants:
                report.findings.append(
                    Finding(
                        code=CODE_CASE_MISMATCH,
                        severity=ERROR,
                        message=(
                            "'{0}' does not exist with this exact letter case; the context contains "
                            "'{1}'. Builds on case-sensitive Linux builders will fail with 'not found'".format(
                                normalized, variants[0]
                            )
                        ),
                        file=dockerfile_display,
                        line=copy.line,
                        instruction=copy.instruction,
                        source=normalized,
                        hint="fix the case in {0}:{1} so Windows/macOS checkouts and Linux CI agree.".format(
                            dockerfile_display, copy.line
                        ),
                    )
                )
                continue

            report.findings.append(
                Finding(
                    code=CODE_MISSING,
                    severity=ERROR,
                    message=(
                        "'{0}' does not exist in the build context ({1})".format(normalized, root)
                    ),
                    file=dockerfile_display,
                    line=copy.line,
                    instruction=copy.instruction,
                    source=normalized,
                    hint=(
                        "COPY/ADD sources are relative to the context root, not to the Dockerfile's folder; "
                        "check the spelling or the build context passed to docker build."
                    ),
                )
            )

    return report


def _check_glob(
    report: Report,
    index: ContextIndex,
    matcher: PatternMatcher,
    copy,
    expanded: str,
    normalized: str,
    dockerfile_display: str,
    ignore_display: Optional[str],
) -> None:
    try:
        matches = index.glob(normalized)
    except ValueError as exc:
        report.findings.append(
            Finding(
                code=CODE_BAD_WILDCARD,
                severity=WARNING,
                message="cannot evaluate wildcard source '{0}': {1}".format(expanded, exc),
                file=dockerfile_display,
                line=copy.line,
                instruction=copy.instruction,
                source=expanded,
                hint="Use Go filepath.Match syntax: *, ?, [abc]; '*' does not cross '/' and '**' is not special.",
            )
        )
        return

    if not matches:
        report.findings.append(
            Finding(
                code=CODE_NO_MATCH,
                severity=ERROR,
                message=(
                    "wildcard '{0}' matches no file or directory in the build context".format(normalized)
                ),
                file=dockerfile_display,
                line=copy.line,
                instruction=copy.instruction,
                source=expanded,
                hint=(
                    "COPY wildcards follow Go filepath.Match rules: '*' does not cross '/' and '**' is not "
                    "special; check the path relative to the context root."
                ),
            )
        )
        return

    available: List[str] = []
    first_pattern = None
    for match in matches:
        excluded, pattern = matcher.explain(match)
        if not excluded:
            available.append(match)
        elif first_pattern is None and pattern is not None:
            first_pattern = pattern

    if available or first_pattern is None:
        return

    where = "{0}:{1}".format(ignore_display, first_pattern.line)
    report.findings.append(
        Finding(
            code=CODE_IGNORED,
            severity=ERROR,
            message=(
                "wildcard '{0}' matches {1} path(s) in the build context, but every match is excluded by "
                ".dockerignore (e.g. '{2}' hit by pattern '{3}' at {4})".format(
                    normalized, len(matches), matches[0], first_pattern.pattern, where
                )
            ),
            file=dockerfile_display,
            line=copy.line,
            instruction=copy.instruction,
            source=expanded,
            pattern=first_pattern.pattern,
            pattern_line=first_pattern.line,
            hint=(
                "re-include at least one match with '!...' after the excluding rule in {0}, or change the "
                "COPY source.".format(ignore_display)
            ),
        )
    )
