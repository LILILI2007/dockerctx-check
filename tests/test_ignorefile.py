"""Tests for Docker-compatible .dockerignore parsing and matching."""

import unittest

from dockerctx_check.ignorefile import (
    PatternMatcher,
    clean_slash_path,
    is_excluded,
    parse_ignore_text,
)


def excluded(path, *lines):
    flag, _pattern = is_excluded(path, lines)
    return flag


def explain(path, *lines):
    return is_excluded(path, lines)


class ParsingTests(unittest.TestCase):
    def test_comments_and_blank_lines_are_skipped(self):
        patterns, problems = parse_ignore_text("# comment\n\n   \n# another\nbuild\n")
        self.assertEqual([p.pattern for p in patterns], ["build"])
        self.assertEqual(problems, [])
        self.assertEqual(patterns[0].line, 5)

    def test_comment_must_start_at_column_zero(self):
        # moby/ignorefile only treats lines starting with '#' as comments; a
        # leading space makes it an ordinary pattern.
        patterns, _ = parse_ignore_text("  # note\n")
        self.assertEqual([p.pattern for p in patterns], ["# note"])

    def test_utf8_bom_is_stripped(self):
        patterns, _ = parse_ignore_text("\ufeffbuild\n")
        self.assertEqual([p.pattern for p in patterns], ["build"])

    def test_crlf_input_is_accepted(self):
        patterns, _ = parse_ignore_text("a\r\nb\r\n")
        self.assertEqual([p.pattern for p in patterns], ["a", "b"])

    def test_whitespace_is_trimmed(self):
        patterns, _ = parse_ignore_text("  build  \n\tlogs\t\n")
        self.assertEqual([p.pattern for p in patterns], ["build", "logs"])

    def test_leading_slash_and_dot_prefix(self):
        patterns, _ = parse_ignore_text("/build\n./dist/\n//a/b\n")
        self.assertEqual([p.pattern for p in patterns], ["build", "dist", "a/b"])

    def test_backslashes_are_normalised_to_slashes(self):
        patterns, _ = parse_ignore_text("docs\\build\n")
        self.assertEqual(patterns[0].pattern, "docs/build")
        self.assertTrue(excluded("docs/build", "docs\\build"))

    def test_bang_marks_exclusion_and_trims_space(self):
        patterns, problems = parse_ignore_text("*.md\n! README.md\n")
        self.assertEqual(problems, [])
        self.assertFalse(patterns[0].exclusion)
        self.assertTrue(patterns[1].exclusion)
        self.assertEqual(patterns[1].pattern, "README.md")
        self.assertTrue(excluded("CHANGELOG.md", "*.md", "! README.md"))
        self.assertFalse(excluded("README.md", "*.md", "! README.md"))

    def test_lone_bang_is_reported_as_problem(self):
        patterns, problems = parse_ignore_text("!\nbuild\n")
        self.assertEqual([p.pattern for p in patterns], ["build"])
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0].line, 1)
        self.assertIn("illegal exclusion", problems[0].message)

    def test_unclosed_character_class_is_reported_as_problem(self):
        patterns, problems = parse_ignore_text("[\nbuild\n")
        self.assertEqual([p.pattern for p in patterns], ["build"])
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0].line, 1)

    def test_clean_slash_path(self):
        self.assertEqual(clean_slash_path("."), ".")
        self.assertEqual(clean_slash_path("//a//b/"), "/a/b")
        self.assertEqual(clean_slash_path("a/./b/../c"), "a/c")
        self.assertEqual(clean_slash_path("/../a"), "/a")
        self.assertEqual(clean_slash_path("../../a"), "../../a")


class MatchingTests(unittest.TestCase):
    def test_exact_and_parent_directory(self):
        self.assertTrue(excluded("vendor", "vendor"))
        self.assertTrue(excluded("vendor/lib/x.js", "vendor"))
        self.assertFalse(excluded("vendorized/x.js", "vendor"))

    def test_trailing_slash_pattern(self):
        self.assertTrue(excluded("node_modules/left-pad/index.js", "node_modules/"))
        self.assertTrue(excluded(".git/HEAD", ".git/"))

    def test_slashless_pattern_is_root_anchored(self):
        self.assertTrue(excluded("node_modules", "node_modules"))
        self.assertFalse(excluded("packages/a/node_modules", "node_modules"))
        self.assertTrue(excluded("packages/a/node_modules", "**/node_modules"))

    def test_star_does_not_cross_slash(self):
        self.assertTrue(excluded("src/a.py", "src/*.py"))
        self.assertFalse(excluded("src/pkg/a.py", "src/*.py"))
        self.assertTrue(excluded("src/pkg/a.py", "src/**/*.py"))

    def test_double_star_prefix_matches_zero_or_more_dirs(self):
        self.assertTrue(excluded("a.pyc", "**/*.pyc"))
        self.assertTrue(excluded("x/y/a.pyc", "**/*.pyc"))
        self.assertFalse(excluded("x/y/a.py", "**/*.pyc"))

    def test_trailing_double_star_matches_descendants_only(self):
        self.assertTrue(excluded("logs/a.log", "logs/**"))
        self.assertTrue(excluded("logs/2026/01/a.log", "logs/**"))
        self.assertFalse(excluded("logs", "logs/**"))
        self.assertFalse(excluded("logsx/a.log", "logs/**"))

    def test_middle_double_star_matches_zero_or_more_dirs(self):
        self.assertTrue(excluded("a/b", "a/**/b"))
        self.assertTrue(excluded("a/x/b", "a/**/b"))
        self.assertTrue(excluded("a/x/y/b", "a/**/b"))
        self.assertFalse(excluded("a/x/c", "a/**/b"))

    def test_bare_double_star_excludes_everything(self):
        self.assertTrue(excluded("anything", "**"))
        self.assertTrue(excluded("deep/path/file.txt", "**"))

    def test_question_mark_and_character_class(self):
        self.assertTrue(excluded("file1.txt", "file?.txt"))
        self.assertFalse(excluded("file10.txt", "file?.txt"))
        self.assertTrue(excluded("data3.bin", "data[0-9].bin"))
        self.assertFalse(excluded("datax.bin", "data[0-9].bin"))

    def test_negated_character_class(self):
        self.assertTrue(excluded("datax.bin", "data[^0-9].bin"))
        self.assertFalse(excluded("data3.bin", "data[^0-9].bin"))

    def test_last_matching_pattern_wins(self):
        self.assertTrue(excluded("debug.log", "*.log", "!important.log"))
        self.assertFalse(excluded("important.log", "*.log", "!important.log"))
        # A later exclusion overrides an earlier exception.
        self.assertTrue(excluded("important.log", "*.log", "!important.log", "important.log"))
        # ... and a still later exception wins again.
        self.assertFalse(excluded("important.log", "*.log", "!important.log", "important.log", "!important.log"))

    def test_exception_before_any_match_is_ignored(self):
        # An exception cannot create an exclusion; '*' then excludes it again.
        self.assertTrue(excluded("a.txt", "!a.txt", "*"))
        self.assertFalse(excluded("b.txt", "!a.txt"))

    def test_file_can_be_reincluded_below_excluded_directory(self):
        # moby/patternmatcher evaluates patterns against the path and its
        # parents, so a later '!' exception re-includes a file even below an
        # excluded directory (unlike .gitignore).
        lines = ("docs", "!docs/guide.md")
        self.assertFalse(excluded("docs/guide.md", *lines))
        self.assertTrue(excluded("docs/api.md", *lines))

    def test_star_allowlist(self):
        lines = ("*", "!README.md", "!scripts/check.py")
        self.assertFalse(excluded("README.md", *lines))
        self.assertFalse(excluded("scripts/check.py", *lines))
        self.assertTrue(excluded("scripts/other.py", *lines))
        self.assertTrue(excluded("app/main.py", *lines))

    def test_regex_metacharacters_are_literal(self):
        self.assertTrue(excluded("a+b(c).txt", "a+b(c).txt"))
        self.assertTrue(excluded("a+b(c).txt", "*.txt"))
        self.assertFalse(excluded("a+b(c)xtxt", "*.txt"))
        self.assertTrue(excluded("release-1.2.tar.gz", "release-*.tar.gz"))
        # '.' in the pattern must match a literal dot, not any character.
        self.assertFalse(excluded("release-1x2x1.tar.gz", "release-1.2.tar.gz"))
        self.assertFalse(excluded("v1x0", "v1.0"))

    def test_pattern_blame_is_reported(self):
        flag, pattern = explain("build/out.o", "*.o", "build")
        self.assertTrue(flag)
        self.assertEqual(pattern.pattern, "build")

    def test_root_is_never_excluded(self):
        matcher = PatternMatcher.from_text("**")[0]
        self.assertFalse(matcher.is_excluded("."))
        self.assertFalse(matcher.is_excluded(""))


if __name__ == "__main__":
    unittest.main()
