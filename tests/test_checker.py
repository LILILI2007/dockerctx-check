"""Fixture-based tests for the checker engine."""

import tempfile
import unittest
from pathlib import Path

from dockerctx_check.checker import (
    CODE_BAD_WILDCARD,
    CODE_CASE_MISMATCH,
    CODE_DOCKERFILE_PARSE,
    CODE_DYNAMIC,
    CODE_EMPTY_CONTEXT,
    CODE_ESCAPE,
    CODE_IGNORED,
    CODE_IGNORE_INVALID,
    CODE_MISSING,
    CODE_NO_MATCH,
    CheckError,
    check_project,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture(name):
    return str(FIXTURES / name)


def codes(report, severity=None):
    return [
        (item.code, item.line)
        for item in report.findings
        if severity is None or item.severity == severity
    ]


class FixtureTests(unittest.TestCase):
    def test_ok_basic_has_no_findings(self):
        report = check_project(fixture("ok_basic"))
        self.assertEqual(report.findings, [])
        self.assertEqual(report.copies_checked, 6)
        self.assertEqual(report.ignore_patterns, 5)
        self.assertEqual(len(report.errors), 0)
        self.assertFalse(report.should_fail(strict=True))

    def test_blanket_allowlist_reports_non_allowlisted_sources(self):
        report = check_project(fixture("blanket_allowlist"))
        self.assertEqual(report.copies_checked, 5)
        self.assertEqual(codes(report), [(CODE_IGNORED, 5), (CODE_IGNORED, 6)])
        first, second = report.findings
        self.assertEqual(first.pattern, "*")
        self.assertEqual(first.pattern_line, 2)
        self.assertEqual(first.instruction, "COPY")
        self.assertEqual(first.source, "scripts/other.py")
        self.assertTrue(first.file.replace("\\", "/").endswith("blanket_allowlist/Dockerfile"))
        self.assertEqual(second.source, "app/main.py")
        self.assertEqual(len(report.errors), 2)
        self.assertEqual(len(report.warnings), 0)
        self.assertTrue(report.should_fail())
        self.assertTrue(report.should_fail(strict=False))

    def test_no_ignore_mode_checks_raw_tree(self):
        report = check_project(fixture("blanket_allowlist"), use_ignore=False)
        self.assertEqual(report.findings, [])
        self.assertIsNone(report.ignorefile)
        self.assertEqual(report.ignore_patterns, 0)
        self.assertEqual(report.copies_checked, 5)

    def test_case_mismatch_is_an_error(self):
        report = check_project(fixture("case_mismatch"))
        self.assertEqual(report.copies_checked, 3)
        self.assertEqual(codes(report), [(CODE_CASE_MISMATCH, 3), (CODE_CASE_MISMATCH, 4)])
        self.assertIn("app.py", report.findings[0].message)
        self.assertIn("config/settings.toml", report.findings[1].message)
        self.assertEqual(report.findings[0].source, "App.py")

    def test_missing_escape_and_absolute_source(self):
        report = check_project(fixture("missing_escape"))
        self.assertEqual(report.copies_checked, 4)
        self.assertEqual(
            codes(report),
            [(CODE_MISSING, 2), (CODE_ESCAPE, 3), (CODE_MISSING, 4)],
        )
        self.assertEqual(report.findings[0].source, "bin/tool")
        self.assertEqual(report.findings[2].source, "etc/hosts")
        self.assertIn("outside the build context", report.findings[1].message)

    def test_globs_ignored_and_unmatched(self):
        report = check_project(fixture("glob_cases"))
        self.assertEqual(report.copies_checked, 7)
        self.assertEqual(
            codes(report),
            [
                (CODE_IGNORED, 3),
                (CODE_IGNORED, 5),
                (CODE_NO_MATCH, 7),
                (CODE_BAD_WILDCARD, 8),
            ],
        )
        by_line = {item.line: item for item in report.findings}
        self.assertEqual(by_line[3].pattern, "assets/*.png")
        self.assertEqual(by_line[3].pattern_line, 1)
        self.assertIn("every match is excluded", by_line[3].message)
        self.assertEqual(by_line[5].pattern, "private")
        self.assertEqual(by_line[5].pattern_line, 2)
        self.assertIn("matches no file", by_line[7].message)
        self.assertEqual(by_line[8].severity, "warning")
        self.assertEqual(len(report.errors), 3)
        self.assertEqual(len(report.warnings), 1)

    def test_dynamic_variables_and_heredocs(self):
        report = check_project(fixture("dynamic"))
        self.assertEqual(report.copies_checked, 4)
        self.assertEqual(codes(report), [(CODE_DYNAMIC, 7), (CODE_DYNAMIC, 9)])
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.warnings), 2)
        self.assertEqual(report.findings[0].source, "$UNKNOWN_DIR/file.txt")
        self.assertIn("$UNKNOWN_DIR", report.findings[0].message)
        self.assertEqual(report.findings[1].source, "dist/$CI_TAG/app.whl")
        self.assertIn("$CI_TAG", report.findings[1].message)
        self.assertFalse(report.should_fail())
        self.assertTrue(report.should_fail(strict=True))

    def test_companion_dockerignore_takes_precedence(self):
        report = check_project(fixture("companion_ignore"), dockerfile=fixture("companion_ignore/app.Dockerfile"))
        self.assertEqual(report.ignorefile.replace("\\", "/").split("/")[-1], "app.Dockerfile.dockerignore")
        self.assertEqual(report.ignore_patterns, 1)
        self.assertEqual(codes(report), [(CODE_IGNORED, 2)])
        self.assertEqual(report.findings[0].pattern, "secrets")

    def test_empty_context_warning(self):
        report = check_project(fixture("empty_context"))
        self.assertEqual(codes(report), [(CODE_EMPTY_CONTEXT, 0)])
        self.assertEqual(report.copies_checked, 1)
        self.assertEqual(report.findings[0].severity, "warning")
        self.assertIn("excluded", report.findings[0].message)
        self.assertFalse(report.should_fail())
        self.assertTrue(report.should_fail(strict=True))

    def test_invalid_ignore_pattern_is_reported_with_ignore_file(self):
        report = check_project(fixture("invalid_ignore"))
        self.assertEqual(codes(report), [(CODE_IGNORE_INVALID, 2), (CODE_IGNORED, 2)])
        invalid = report.findings[0]
        self.assertEqual(invalid.severity, "warning")
        self.assertTrue(invalid.file.endswith(".dockerignore"))
        self.assertEqual(invalid.source, "[")
        ignored = report.findings[1]
        self.assertEqual(ignored.pattern, "build")
        self.assertEqual(ignored.pattern_line, 3)

    def test_explicit_ignore_file_overrides_default(self):
        ignore = FIXTURES / "invalid_ignore" / ".dockerignore"
        report = check_project(fixture("blanket_allowlist"), ignore_file=str(ignore))
        # The explicit file excludes `build` only; blanket_allowlist has none.
        self.assertEqual(report.errors, [])
        self.assertEqual(report.ignorefile.replace("\\", "/").split("/")[-2:], ["invalid_ignore", ".dockerignore"])
        self.assertEqual(codes(report), [(CODE_IGNORE_INVALID, 2)])


class InputErrorTests(unittest.TestCase):
    def test_missing_context_raises(self):
        with self.assertRaises(CheckError):
            check_project(str(FIXTURES / "does-not-exist"))

    def test_context_must_be_directory(self):
        with self.assertRaises(CheckError):
            check_project(str(FIXTURES / "ok_basic" / "Dockerfile"))

    def test_missing_dockerfile_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(CheckError):
                check_project(tmp)

    def test_containerfile_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Containerfile").write_text("FROM alpine\nCOPY a.txt /a.txt\n", encoding="utf-8")
            (root / "a.txt").write_text("x", encoding="utf-8")
            report = check_project(tmp)
            self.assertEqual(report.findings, [])
            self.assertEqual(report.copies_checked, 1)
            self.assertTrue(report.dockerfile.endswith("Containerfile"))

    def test_missing_explicit_ignore_file_raises(self):
        with self.assertRaises(CheckError):
            check_project(fixture("ok_basic"), ignore_file="no-such-ignore-file")

    def test_empty_expansion_is_dynamic_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Dockerfile").write_text("FROM alpine\nENV EMPTY=\nCOPY ${EMPTY:-} /x\n", encoding="utf-8")
            report = check_project(tmp)
            self.assertEqual(codes(report), [(CODE_DYNAMIC, 3)])
            self.assertEqual(report.findings[0].severity, "warning")

    def test_parse_issue_surfaces_as_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Dockerfile").write_text("FROM alpine\nCOPY onlyone\n", encoding="utf-8")
            report = check_project(tmp)
            self.assertEqual(codes(report), [(CODE_DOCKERFILE_PARSE, 2)])
            self.assertEqual(report.copies_checked, 0)


if __name__ == "__main__":
    unittest.main()
