"""Docker-compatible ``.dockerignore`` parsing and path matching.

This module mirrors the behaviour of ``moby/patternmatcher`` (the library the
Docker builder uses), specifically:

* ``ignorefile.ReadAll`` -- BOM stripping, comments, whitespace, ``!`` prefix,
  ``filepath.Clean`` then slash normalisation, one leading ``/`` removed.
* ``patternmatcher.New`` / ``Pattern.compile`` -- ``*``, ``?``, ``**``,
  character classes and the exact/prefix/suffix/regexp fast paths.
* ``PatternMatcher.MatchesOrParentMatches`` -- sequential evaluation where the
  last matching pattern wins and a pattern also matches any parent directory.

Paths handled here are always relative, slash-separated paths such as
``"src/app.py"``.  The context root itself (``"."``) is never excluded, just as
Docker never lets ``.dockerignore`` exclude the context root.

No third-party dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

_REGEX_SPECIAL = frozenset(".+()|{}$")


def clean_slash_path(path: str) -> str:
    """Approximate Go's ``filepath.Clean`` for slash-separated paths.

    Returns ``"."`` for an empty path.  Unlike ``posixpath.normpath`` this
    collapses leading double slashes too (``//a`` -> ``/a``), matching Go.
    """
    rooted = path.startswith("/")
    parts: List[str] = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            elif not rooted:
                parts.append("..")
            continue
        parts.append(segment)
    joined = "/".join(parts)
    if rooted:
        return "/" + joined
    return joined or "."


@dataclass(frozen=True)
class Pattern:
    """One compiled line of a ``.dockerignore`` file."""

    raw: str
    pattern: str  # cleaned pattern body, without the leading "!"
    exclusion: bool
    kind: str  # "exact" | "prefix" | "suffix" | "regexp"
    regex: Optional[re.Pattern] = None
    line: int = 0

    def matches(self, path: str) -> bool:
        if self.kind == "exact":
            return path == self.pattern
        if self.kind == "prefix":
            return path.startswith(self.pattern[:-2])
        if self.kind == "suffix":
            suffix = self.pattern[2:]
            if path.endswith(suffix):
                return True
            # "**/foo" also matches a top-level "foo".
            return bool(suffix) and suffix[0] == "/" and path == suffix[1:]
        if self.regex is not None:
            return self.regex.match(path) is not None
        return False


@dataclass(frozen=True)
class IgnoreProblem:
    line: int
    raw: str
    message: str


class PatternError(ValueError):
    """Raised internally when a pattern cannot be compiled."""


def _compile_pattern(pattern: str) -> Tuple[str, Optional[re.Pattern]]:
    """Port of ``(*Pattern).compile`` from moby/patternmatcher."""
    # Fast path: a pattern without any wildcard characters is an exact match.
    if not any(ch in pattern for ch in "*?[]\\"):
        return "exact", None

    reg: List[str] = ["^"]
    kind = "exact"
    index = 0
    length = len(pattern)
    token_index = 0  # mirrors Go's loop counter ``i`` (one per token step)

    while index < length:
        ch = pattern[index]
        if ch == "*":
            if index + 1 < length and pattern[index + 1] == "*":
                index += 2
                if index < length and pattern[index] == "/":
                    index += 1
                if index >= length:
                    # Trailing "**": accepts everything below the prefix.
                    if kind == "exact":
                        kind = "prefix"
                    else:
                        reg.append(".*")
                        kind = "regexp"
                else:
                    # "**/" in the middle: zero or more directories.
                    reg.append("(.*/)?")
                    kind = "regexp"
                if token_index == 0:
                    # moby classifies every pattern starting with "**" as a
                    # suffix match; keep that behaviour for parity.
                    kind = "suffix"
                token_index += 1
                continue
            reg.append("[^/]*")
            kind = "regexp"
            index += 1
        elif ch == "?":
            reg.append("[^/]")
            kind = "regexp"
            index += 1
        elif ch in _REGEX_SPECIAL:
            reg.append("\\" + ch)
            index += 1
        elif ch == "\\":
            if index + 1 < length:
                reg.append("\\" + pattern[index + 1])
                kind = "regexp"
                index += 2
            else:
                reg.append("\\\\")
                index += 1
        elif ch in "[]":
            reg.append(ch)
            kind = "regexp"
            index += 1
        else:
            reg.append(ch)
            index += 1
        token_index += 1

    if kind == "regexp":
        reg.append("$")
        try:
            compiled = re.compile("".join(reg))
        except re.error as exc:  # malformed character class etc.
            raise PatternError(str(exc)) from exc
        return kind, compiled
    return kind, None


def parse_ignore_text(text: str) -> Tuple[List[Pattern], List[IgnoreProblem]]:
    """Parse ``.dockerignore`` content.

    Returns ``(patterns, problems)``.  Lines that Docker would reject (such as
    a lone ``!`` or an unparseable character class) are reported as problems
    and skipped instead of aborting the whole check.
    """
    patterns: List[Pattern] = []
    problems: List[IgnoreProblem] = []

    if text.startswith("\ufeff"):
        text = text[1:]

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if raw_line.startswith("#"):
            continue
        candidate = raw_line.strip()
        if not candidate:
            continue

        invert = candidate.startswith("!")
        if invert:
            candidate = candidate[1:].strip()

        if candidate:
            candidate = candidate.replace("\\", "/")
            candidate = clean_slash_path(candidate)
            if len(candidate) > 1 and candidate.startswith("/"):
                candidate = candidate[1:]
        if invert:
            candidate = "!" + candidate

        working = clean_slash_path(candidate)
        exclusion = working.startswith("!")
        if exclusion:
            if len(working) == 1:
                problems.append(
                    IgnoreProblem(line_no, raw_line.strip(), "illegal exclusion pattern '!'")
                )
                continue
            working = working[1:]

        try:
            kind, regex = _compile_pattern(working)
        except PatternError as exc:
            problems.append(
                IgnoreProblem(
                    line_no,
                    raw_line.strip(),
                    "invalid pattern {0!r}: {1}".format(raw_line.strip(), exc),
                )
            )
            continue
        patterns.append(
            Pattern(
                raw=raw_line.strip(),
                pattern=working,
                exclusion=exclusion,
                kind=kind,
                regex=regex,
                line=line_no,
            )
        )

    return patterns, problems


class PatternMatcher:
    """Evaluates paths against an ordered list of :class:`Pattern` objects."""

    def __init__(self, patterns: Sequence[Pattern]):
        self.patterns = list(patterns)

    @classmethod
    def from_text(cls, text: str) -> Tuple["PatternMatcher", List[IgnoreProblem]]:
        patterns, problems = parse_ignore_text(text)
        return cls(patterns), problems

    def explain(self, path: str) -> Tuple[bool, Optional[Pattern]]:
        """Return ``(excluded, blaming_pattern)`` for a relative context path.

        Equivalent to ``MatchesOrParentMatches``: patterns are evaluated in
        order, each pattern may match the path or any of its parent
        directories, and the last matching pattern decides the result.
        """
        path = path.strip("/")
        if not path or path == ".":
            return False, None

        parent_dirs: List[str] = []
        if "/" in path:
            parent_dirs = path.rsplit("/", 1)[0].split("/")

        matched = False
        last_hit: Optional[Pattern] = None

        for pattern in self.patterns:
            # Inclusion patterns only matter while not excluded; exclusion
            # patterns only matter while excluded.
            if pattern.exclusion != matched:
                continue
            hit = pattern.matches(path)
            if not hit and parent_dirs:
                for end in range(1, len(parent_dirs) + 1):
                    if pattern.matches("/".join(parent_dirs[:end])):
                        hit = True
                        break
            if hit:
                matched = not pattern.exclusion
                last_hit = pattern

        if not matched:
            return False, None
        return True, last_hit

    def is_excluded(self, path: str) -> bool:
        return self.explain(path)[0]


def is_excluded(path: str, lines: Iterable[str]) -> Tuple[bool, Optional[Pattern]]:
    """Convenience helper: match one path against raw ``.dockerignore`` lines."""
    patterns, _problems = parse_ignore_text("\n".join(lines))
    return PatternMatcher(patterns).explain(path)
