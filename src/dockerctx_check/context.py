"""Build-context scanning and COPY-source wildcard matching."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

KIND_FILE = "file"
KIND_DIR = "dir"
KIND_SYMLINK = "symlink"


def _translate_glob(pattern: str) -> str:
    """Translate Go ``filepath.Match`` syntax into a Python regex body.

    ``*`` and ``?`` never cross ``/``; ``[...]`` supports ranges and a leading
    ``^`` negation; ``\\`` escapes the next character.
    """
    out: List[str] = []
    index = 0
    length = len(pattern)
    while index < length:
        ch = pattern[index]
        if ch == "*":
            out.append("[^/]*")
            index += 1
        elif ch == "?":
            out.append("[^/]")
            index += 1
        elif ch == "\\":
            if index + 1 >= length:
                raise ValueError("bad wildcard: trailing escape character")
            out.append(re.escape(pattern[index + 1]))
            index += 2
        elif ch == "[":
            probe = index + 1
            negate = False
            if probe < length and pattern[probe] == "^":
                negate = True
                probe += 1
            body: List[str] = []
            if probe < length and pattern[probe] == "]":
                body.append("\\]")
                probe += 1
            closed = False
            while probe < length:
                current = pattern[probe]
                if current == "]":
                    closed = True
                    probe += 1
                    break
                if current == "\\" and probe + 1 < length:
                    body.append(re.escape(pattern[probe + 1]))
                    probe += 2
                    continue
                if current == "[":
                    body.append("\\[")
                    probe += 1
                    continue
                body.append(current)
                probe += 1
            if not closed:
                raise ValueError("bad wildcard: missing ']' in character class")
            out.append("[" + ("^" if negate else "") + "".join(body) + "]")
            index = probe
        else:
            out.append(re.escape(ch))
            index += 1
    return "".join(out)


_GLOB_CACHE: Dict[str, "re.Pattern[str]"] = {}


def has_glob(pattern: str) -> bool:
    return any(ch in pattern for ch in "*?[")


def match_copy_pattern(pattern: str, path: str) -> bool:
    """Return True when ``path`` matches a COPY/ADD wildcard ``pattern``.

    Raises ``ValueError`` for malformed wildcard syntax.
    """
    compiled = _GLOB_CACHE.get(pattern)
    if compiled is None:
        translated = _translate_glob(pattern)
        try:
            compiled = re.compile(translated + r"\Z", re.DOTALL)
        except re.error as exc:
            raise ValueError("bad wildcard {0!r}: {1}".format(pattern, exc)) from exc
        _GLOB_CACHE[pattern] = compiled
    return compiled.fullmatch(path) is not None


class ContextIndex:
    """Read-only snapshot of every file/dir/symlink under the context root."""

    def __init__(self, root: Path, entries: Dict[str, str]):
        self.root = root
        self._entries = entries
        self._lower: Dict[str, List[str]] = {}
        for path in entries:
            self._lower.setdefault(path.lower(), []).append(path)

    @classmethod
    def scan(cls, root: Path) -> "ContextIndex":
        root = Path(root).resolve()
        entries: Dict[str, str] = {}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            filenames.sort()
            relative_dir = os.path.relpath(dirpath, root)
            prefix = "" if relative_dir == "." else relative_dir.replace(os.sep, "/") + "/"
            for name in dirnames:
                full = os.path.join(dirpath, name)
                kind = KIND_SYMLINK if os.path.islink(full) else KIND_DIR
                entries[prefix + name] = kind
            for name in filenames:
                full = os.path.join(dirpath, name)
                kind = KIND_SYMLINK if os.path.islink(full) else KIND_FILE
                entries[prefix + name] = kind
        return cls(root, entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, path: str) -> bool:
        return path in self._entries

    def paths(self) -> Iterable[str]:
        return self._entries.keys()

    def kind(self, path: str) -> Optional[str]:
        return self._entries.get(path)

    def case_variants(self, path: str) -> List[str]:
        """Paths that differ from ``path`` only by letter case."""
        return [candidate for candidate in self._lower.get(path.lower(), []) if candidate != path]

    def glob(self, pattern: str) -> List[str]:
        """All context entries matching a COPY/ADD wildcard, sorted."""
        return sorted(path for path in self._entries if match_copy_pattern(pattern, path))


def normalize_source_path(source: str) -> Tuple[str, bool]:
    """Normalise a COPY/ADD source to a context-relative POSIX path.

    Returns ``(path, escapes_context)``.  Like Docker, a leading ``/`` is
    treated as relative to the context root, while ``..`` segments that climb
    above the context root are reported as escaping the context.
    """
    candidate = source.replace("\\", "/").lstrip("/")
    parts: List[str] = []
    for segment in candidate.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            else:
                parts.append("..")
            continue
        parts.append(segment)
    if not parts:
        return ".", False
    if parts[0] == "..":
        return "/".join(parts), True
    return "/".join(parts), False
