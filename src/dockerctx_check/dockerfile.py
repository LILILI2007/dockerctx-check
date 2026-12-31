"""A small, dependency-free Dockerfile reader focused on COPY/ADD sources.

It is deliberately not a full Dockerfile implementation.  It understands the
parts that decide which files a build context must contain:

* line continuations (``\\`` or backtick via ``# escape=``) and comments,
* heredoc bodies (skipped, so shell text is never mistaken for instructions),
* ``FROM ... AS name`` stages and ``COPY --from=...`` (not a context copy),
* ``ARG`` / ``ENV`` values used to expand ``$VAR`` in COPY/ADD sources,
* JSON and shell forms of COPY/ADD, including wildcards and flags.

Anything that cannot be resolved statically is surfaced as "unresolved"
instead of being guessed.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

_DIRECTIVE_RE = re.compile(r"^#\s*([A-Za-z][A-Za-z0-9_-]*)\s*=\s*(.*?)\s*$")
_FLAG_RE = re.compile(
    r"--([A-Za-z0-9][A-Za-z0-9-]*)(?:=(\"[^\"]*\"|'[^']*'|\S+))?\s*"
)
_HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)(-?)(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
_BRACE_EXPR_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:(:-|:\+|-|\+)(.*))?$", re.S)
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_HEREDOC_INSTRUCTIONS = frozenset({"RUN", "COPY", "ADD"})


@dataclass(frozen=True)
class SourceSpec:
    """One COPY/ADD source argument."""

    raw: str
    expanded: str
    unresolved: Tuple[str, ...] = ()
    is_heredoc: bool = False


@dataclass
class CopyInstruction:
    line: int
    instruction: str  # "COPY" or "ADD"
    sources: List[SourceSpec]
    dest: str
    flags: Dict[str, str] = field(default_factory=dict)
    json_form: bool = False
    from_ref: Optional[str] = None
    heredoc: bool = False


@dataclass(frozen=True)
class ParseIssue:
    line: int
    message: str


@dataclass
class ParsedDockerfile:
    copies: List[CopyInstruction] = field(default_factory=list)
    issues: List[ParseIssue] = field(default_factory=list)
    escape_char: str = "\\"
    stage_count: int = 0


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _shlex_split(text: str) -> List[str]:
    try:
        return shlex.split(text, comments=False, posix=True)
    except ValueError:
        return text.split()


def _find_closing_brace(text: str, start: int) -> int:
    depth = 1
    index = start
    while index < len(text):
        if text[index] == "$" and index + 1 < len(text) and text[index + 1] == "{":
            depth += 1
            index += 2
            continue
        if text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def _expand(text: str, env: Dict[str, str]) -> Tuple[str, Tuple[str, ...]]:
    """Expand ``$VAR`` / ``${VAR...}`` using known values only.

    Returns ``(expanded_text, unresolved_names)``.  A variable without a known
    value is left out of the output and reported in ``unresolved_names`` so the
    caller can mark the source as dynamic instead of guessing.
    """
    out: List[str] = []
    unresolved: List[str] = []
    index = 0
    length = len(text)

    while index < length:
        ch = text[index]
        if ch != "$":
            out.append(ch)
            index += 1
            continue
        if index + 1 >= length:
            out.append("$")
            index += 1
            continue
        nxt = text[index + 1]
        if nxt == "$":
            out.append("$")
            index += 2
            continue
        if nxt == "{":
            end = _find_closing_brace(text, index + 2)
            if end == -1:
                out.append("$")
                index += 1
                continue
            inner = text[index + 2 : end]
            index = end + 1
            match = _BRACE_EXPR_RE.match(inner)
            if not match:
                unresolved.append(inner)
                continue
            name = match.group(1)
            operator = match.group(2)
            word = match.group(3) or ""
            known = name in env
            value = env.get(name, "")
            if operator is None:
                if known:
                    out.append(value)
                else:
                    unresolved.append(name)
            elif operator == ":-":
                if known and value != "":
                    out.append(value)
                else:
                    expanded_word, word_unresolved = _expand(word, env)
                    out.append(expanded_word)
                    unresolved.extend(word_unresolved)
            elif operator == "-":
                if known:
                    out.append(value)
                else:
                    expanded_word, word_unresolved = _expand(word, env)
                    out.append(expanded_word)
                    unresolved.extend(word_unresolved)
            elif operator == ":+":
                if known and value != "":
                    expanded_word, word_unresolved = _expand(word, env)
                    out.append(expanded_word)
                    unresolved.extend(word_unresolved)
            elif operator == "+":
                if known:
                    expanded_word, word_unresolved = _expand(word, env)
                    out.append(expanded_word)
                    unresolved.extend(word_unresolved)
            continue
        match = _NAME_RE.match(text, index + 1)
        if not match:
            out.append("$")
            index += 1
            continue
        name = match.group(0)
        index = match.end()
        if name in env:
            out.append(env[name])
        else:
            unresolved.append(name)

    # De-duplicate while keeping order.
    return "".join(out), tuple(dict.fromkeys(unresolved))


def _detect_escape_directive(text: str) -> Tuple[str, int]:
    """Return ``(escape_char, first_content_line_index)``.

    Only leading parser directives (``# syntax=...``, ``# escape=...``,
    ``# check=...``) are inspected, as in Docker.
    """
    lines = text.split("\n")
    escape = "\\"
    index = 0
    while index < len(lines):
        line = lines[index].rstrip("\r")
        if not line.startswith("#"):
            break
        match = _DIRECTIVE_RE.match(line)
        if not match:
            break
        name = match.group(1).lower()
        value = match.group(2).strip()
        if name == "escape" and value in ("\\", "`"):
            escape = value
        elif name not in ("escape", "syntax", "check"):
            break
        index += 1
    return escape, index


def _trailing_escape_count(line: str, escape: str) -> int:
    count = 0
    index = len(line) - 1
    while index >= 0 and line[index] == escape:
        count += 1
        index -= 1
    return count


def _logical_lines(text: str) -> Tuple[List[Tuple[int, str]], str]:
    """Join continued lines and return ``[(start_line_no, logical_text)]``."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    escape, start = _detect_escape_directive(text)
    raw_lines = text.split("\n")
    logical: List[Tuple[int, str]] = []
    index = start
    total = len(raw_lines)

    while index < total:
        line_no = index + 1
        current = raw_lines[index]
        if not current.strip() or current.lstrip().startswith("#"):
            index += 1
            continue
        chunks: List[str] = []
        while True:
            current = raw_lines[index]
            if chunks and current.lstrip().startswith("#"):
                # Comments inside a continued instruction are dropped.
                index += 1
                if index >= total:
                    break
                continue
            trimmed = current.rstrip(" \t")
            count = _trailing_escape_count(trimmed, escape)
            if count % 2 == 1:
                chunks.append(trimmed[:-1])
                index += 1
                if index >= total:
                    break
                continue
            chunks.append(current)
            index += 1
            break
        joined = "".join(chunks)
        logical.append((line_no, joined))
        # Skip heredoc bodies so they are never parsed as instructions.
        delimiters = _heredoc_delimiters(joined)
        if delimiters:
            after = _consume_heredocs(raw_lines, index, delimiters)
            if after is not None:
                index = after

    return logical, escape


def _heredoc_delimiters(logical: str) -> List[Tuple[str, bool]]:
    """Return ``[(delimiter, strip_tabs)]`` for heredoc markers in a line."""
    stripped = logical.strip()
    if not stripped:
        return []
    keyword = stripped.split(None, 1)[0].upper()
    if keyword not in _HEREDOC_INSTRUCTIONS:
        return []
    result: List[Tuple[str, bool]] = []
    for match in _HEREDOC_RE.finditer(stripped):
        result.append((match.group(3), match.group(1) == "-"))
    return result


def _consume_heredocs(
    raw_lines: Sequence[str],
    start_index: int,
    delimiters: Sequence[Tuple[str, bool]],
) -> Optional[int]:
    """Return the index right after all heredoc bodies, or ``None`` if any
    terminator is missing (in which case the markers were not real heredocs)."""
    index = start_index
    total = len(raw_lines)
    for delimiter, strip_tabs in delimiters:
        found = None
        probe = index
        while probe < total:
            candidate = raw_lines[probe]
            if strip_tabs:
                candidate = candidate.lstrip("\t")
            if candidate.rstrip("\r") == delimiter:
                found = probe
                break
            probe += 1
        if found is None:
            return None
        index = found + 1
    return index


def _apply_arg(rest: str, global_args: Dict[str, str], env: Dict[str, str], in_stage: bool) -> None:
    for token in _shlex_split(rest):
        if "=" in token:
            name, value = token.split("=", 1)
            name = name.strip()
            if not name:
                continue
            if in_stage:
                env[name] = value
            else:
                global_args[name] = value
        else:
            name = token.strip()
            if in_stage:
                if name in global_args:
                    env[name] = global_args[name]
                else:
                    env.pop(name, None)


def _apply_env(rest: str, env: Dict[str, str]) -> None:
    if not rest:
        return
    try:
        tokens = shlex.split(rest, comments=False, posix=True)
    except ValueError:
        tokens = rest.split()
    if tokens and "=" in tokens[0]:
        for token in tokens:
            if "=" not in token:
                continue
            key, value = token.split("=", 1)
            if key:
                env[key] = value
        return
    # Legacy form: ENV KEY value with spaces
    parts = rest.split(None, 1)
    if parts:
        key = parts[0]
        value = _strip_quotes(parts[1].strip()) if len(parts) > 1 else ""
        if key:
            env[key] = value


def _parse_copy(
    instruction: str,
    rest: str,
    line_no: int,
    env: Dict[str, str],
    issues: List[ParseIssue],
) -> Optional[CopyInstruction]:
    flags: Dict[str, str] = {}
    position = 0
    while rest[position:].startswith("--"):
        match = _FLAG_RE.match(rest[position:])
        if not match:
            break
        value = match.group(2)
        flags[match.group(1).lower()] = _strip_quotes(value) if value is not None else ""
        position += match.end()

    body = rest[position:].strip()
    json_form = False
    if body.startswith("["):
        try:
            parsed = json.loads(body)
        except ValueError as exc:
            issues.append(ParseIssue(line_no, "invalid JSON form for {0}: {1}".format(instruction, exc)))
            return None
        if not isinstance(parsed, list) or len(parsed) < 2 or not all(isinstance(item, str) for item in parsed):
            issues.append(
                ParseIssue(line_no, "{0} JSON form needs at least one source and a destination string".format(instruction))
            )
            return None
        raw_sources = parsed[:-1]
        dest = parsed[-1]
        json_form = True
    else:
        tokens = _shlex_split(body)
        if len(tokens) < 2:
            issues.append(ParseIssue(line_no, "{0} needs at least one source and a destination".format(instruction)))
            return None
        raw_sources = tokens[:-1]
        dest = tokens[-1]

    specs: List[SourceSpec] = []
    heredoc = False
    for raw in raw_sources:
        if raw.startswith("<<"):
            heredoc = True
            specs.append(SourceSpec(raw=raw, expanded=raw, unresolved=(), is_heredoc=True))
            continue
        expanded, unresolved = _expand(raw, env)
        specs.append(SourceSpec(raw=raw, expanded=expanded, unresolved=unresolved))

    if "from" in flags and not flags["from"]:
        issues.append(ParseIssue(line_no, "{0} has an empty --from flag".format(instruction)))

    return CopyInstruction(
        line=line_no,
        instruction=instruction,
        sources=specs,
        dest=dest,
        flags=flags,
        json_form=json_form,
        from_ref=flags.get("from") if "from" in flags else None,
        heredoc=heredoc,
    )


def parse_dockerfile(text: str) -> ParsedDockerfile:
    """Parse Dockerfile text and return COPY/ADD instructions plus issues."""
    result = ParsedDockerfile()
    logical_lines, escape_char = _logical_lines(text)
    result.escape_char = escape_char

    global_args: Dict[str, str] = {}
    env: Dict[str, str] = {}
    in_stage = False
    stage_names = set()
    stage_count = 0

    for line_no, logical in logical_lines:
        stripped = logical.strip()
        if not stripped:
            continue

        parts = stripped.split(None, 1)
        keyword = parts[0].upper()
        rest = parts[1].strip() if len(parts) > 1 else ""

        if keyword == "FROM":
            stage_count += 1
            in_stage = True
            env = {}
            tokens = rest.split()
            token_index = 0
            while token_index < len(tokens) and tokens[token_index].startswith("--"):
                token_index += 1
            remaining = tokens[token_index:]
            if len(remaining) >= 3 and remaining[1].lower() == "as":
                stage_names.add(remaining[2].lower())
            continue

        if keyword == "ARG":
            _apply_arg(rest, global_args, env, in_stage)
            continue

        if keyword == "ENV":
            if in_stage:
                _apply_env(rest, env)
            continue

        if keyword in ("COPY", "ADD"):
            copy = _parse_copy(keyword, rest, line_no, env, result.issues)
            if copy is not None:
                result.copies.append(copy)

    result.stage_count = stage_count
    return result
