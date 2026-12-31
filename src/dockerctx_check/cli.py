"""Command line interface for dockerctx-check."""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from . import __version__
from .checker import CheckError, check_project
from .report import format_github, format_json, format_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dockerctx-check",
        description=(
            "Offline preflight for Docker build contexts: checks that every COPY/ADD source "
            "exists, is not excluded by .dockerignore, and matches letter case for Linux builders."
        ),
        epilog=(
            "Exit codes: 0 = no problems (or warnings without --strict), 1 = findings at or above the "
            "threshold, 2 = usage or input error."
        ),
    )
    parser.add_argument(
        "context",
        nargs="?",
        default=".",
        help="build context directory passed to `docker build` (default: current directory)",
    )
    parser.add_argument(
        "-f",
        "--dockerfile",
        metavar="PATH",
        help="path to the Dockerfile (default: <context>/Dockerfile, then <context>/Containerfile)",
    )
    parser.add_argument(
        "--ignore-file",
        metavar="PATH",
        help="ignore file to use instead of <Dockerfile>.dockerignore / <context>/.dockerignore",
    )
    parser.add_argument(
        "--no-ignore",
        action="store_true",
        help="check the raw directory tree and ignore .dockerignore files",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="treat warnings (dynamic paths, empty context, invalid ignore lines) as failures",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "github"),
        default="text",
        help="output format (default: text)",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="omit the header in text output")
    parser.add_argument("--version", action="version", version="dockerctx-check {0}".format(__version__))
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        report = check_project(
            args.context,
            dockerfile=args.dockerfile,
            ignore_file=args.ignore_file,
            use_ignore=not args.no_ignore,
        )
    except CheckError as exc:
        print("dockerctx-check: error: {0}".format(exc), file=sys.stderr)
        return 2

    if args.format == "json":
        print(format_json(report))
    elif args.format == "github":
        print(format_github(report))
    else:
        print(format_text(report, quiet=args.quiet))

    return 1 if report.should_fail(strict=args.strict) else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
