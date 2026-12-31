"""CLI behaviour: output formats, exit codes, error handling."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from dockerctx_check import __version__
from dockerctx_check.cli import main

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def run_cli(args):
    out = io.StringIO()
    err = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(args)
        except SystemExit as exc:  # argparse --version / usage errors
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_clean_project_exits_zero_with_summary(self):
        code, out, err = run_cli([str(FIXTURES / "ok_basic")])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("dockerctx-check " + __version__, out)
        self.assertIn("ignorefile: ", out)
        self.assertIn("OK: 6 COPY/ADD instructions checked, no build-context problems found.", out)

    def test_errors_exit_one_and_list_findings_with_hints(self):
        code, out, _err = run_cli([str(FIXTURES / "missing_escape")])
        self.assertEqual(code, 1)
        self.assertIn("CTX_MISSING", out)
        self.assertIn("CTX_ESCAPE", out)
        self.assertIn("hint:", out)
        self.assertIn("3 errors, 0 warnings, 4 COPY/ADD instructions checked.", out)

    def test_warnings_pass_unless_strict(self):
        code, out, _err = run_cli([str(FIXTURES / "dynamic")])
        self.assertEqual(code, 0)
        self.assertIn("WARN", out)
        self.assertIn("2 warnings", out)

        code, _out, _err = run_cli([str(FIXTURES / "dynamic"), "--strict"])
        self.assertEqual(code, 1)

    def test_strict_does_not_change_clean_result(self):
        code, _out, _err = run_cli([str(FIXTURES / "ok_basic"), "--strict"])
        self.assertEqual(code, 0)

    def test_json_output_is_machine_readable(self):
        code, out, _err = run_cli([str(FIXTURES / "blanket_allowlist"), "--format", "json"])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["tool"], "dockerctx-check")
        self.assertEqual(data["version"], __version__)
        self.assertEqual(data["summary"], {"errors": 2, "warnings": 0})
        self.assertEqual(data["copies_checked"], 5)
        self.assertEqual(data["ignore_patterns"], 6)
        finding = data["findings"][0]
        self.assertEqual(finding["code"], "CTX_IGNORED")
        self.assertEqual(finding["line"], 5)
        self.assertEqual(finding["instruction"], "COPY")
        self.assertEqual(finding["source"], "scripts/other.py")
        self.assertEqual(finding["pattern"], "*")
        self.assertEqual(finding["pattern_line"], 2)
        self.assertTrue(finding["hint"])
        self.assertTrue(data["findings"][0]["file"].replace("\\", "/").endswith("blanket_allowlist/Dockerfile"))

    def test_json_output_clean_project(self):
        code, out, _err = run_cli([str(FIXTURES / "ok_basic"), "--format", "json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["summary"], {"errors": 0, "warnings": 0})

    def test_github_annotations(self):
        code, out, _err = run_cli([str(FIXTURES / "blanket_allowlist"), "--format", "github"])
        self.assertEqual(code, 1)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("::error "))
        self.assertIn("title=CTX_IGNORED", lines[0])
        self.assertIn("line=5", lines[0])
        self.assertIn("file=", lines[0])
        self.assertIn("::'scripts/other.py' exists in the build context but is excluded by .dockerignore", lines[0])
        self.assertIn("Hint:", lines[0])

    def test_github_annotations_clean_project(self):
        code, out, _err = run_cli([str(FIXTURES / "ok_basic"), "--format", "github"])
        self.assertEqual(code, 0)
        self.assertIn("no problems found", out)
        self.assertNotIn("::error", out)

    def test_quiet_hides_header(self):
        code, out, _err = run_cli([str(FIXTURES / "missing_escape"), "--quiet"])
        self.assertEqual(code, 1)
        self.assertNotIn("dockerctx-check " + __version__, out)
        self.assertIn("CTX_MISSING", out)

    def test_no_ignore_flag(self):
        code, out, _err = run_cli([str(FIXTURES / "blanket_allowlist"), "--no-ignore"])
        self.assertEqual(code, 0)
        self.assertIn("ignorefile: (none)", out)

    def test_missing_dockerfile_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = run_cli([tmp])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("no Dockerfile found", err)

    def test_missing_context_is_usage_error(self):
        code, _out, err = run_cli([str(FIXTURES / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("build context does not exist", err)

    def test_missing_ignore_file_is_usage_error(self):
        code, _out, err = run_cli([str(FIXTURES / "ok_basic"), "--ignore-file", "missing.dockerignore"])
        self.assertEqual(code, 2)
        self.assertIn("ignore file not found", err)

    def test_dockerfile_flag_relative_to_working_directory(self):
        code, out, err = run_cli([str(FIXTURES / "companion_ignore"), "-f", str(FIXTURES / "companion_ignore" / "app.Dockerfile")])
        self.assertEqual(code, 1, err)
        self.assertIn("app.Dockerfile.dockerignore", out)
        self.assertIn("CTX_IGNORED", out)

    def test_version_flag(self):
        code, out, _err = run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "dockerctx-check " + __version__)


if __name__ == "__main__":
    unittest.main()
