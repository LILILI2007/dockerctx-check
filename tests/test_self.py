"""Dogfood: the repository's own Dockerfile must pass dockerctx-check."""

import unittest
from pathlib import Path

from dockerctx_check.checker import check_project

REPO_ROOT = Path(__file__).resolve().parent.parent


class SelfCheckTests(unittest.TestCase):
    def test_repository_dockerfile_passes(self):
        report = check_project(str(REPO_ROOT))
        self.assertEqual(report.findings, [])
        self.assertEqual(report.copies_checked, 2)
        self.assertEqual(report.dockerfile, "Dockerfile")

    def test_repository_has_expected_root_files(self):
        for name in ("README.md", "LICENSE", "pyproject.toml", "Dockerfile", ".dockerignore"):
            self.assertTrue((REPO_ROOT / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
