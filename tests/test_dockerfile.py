"""Tests for the Dockerfile reader."""

import unittest

from dockerctx_check.dockerfile import parse_dockerfile


class LexerTests(unittest.TestCase):
    def test_basic_copy_and_line_numbers(self):
        parsed = parse_dockerfile(
            "# comment\nFROM alpine\n\nCOPY a.txt b.txt /dst/\nRUN true\nCOPY c /c\n"
        )
        copies = parsed.copies
        self.assertEqual(len(copies), 2)
        self.assertEqual(copies[0].line, 4)
        self.assertEqual([s.raw for s in copies[0].sources], ["a.txt", "b.txt"])
        self.assertEqual(copies[0].dest, "/dst/")
        self.assertEqual(copies[0].instruction, "COPY")
        self.assertEqual(copies[1].line, 6)

    def test_lowercase_instruction_is_accepted(self):
        parsed = parse_dockerfile("FROM alpine\ncopy a /b\nadd c /d\n")
        self.assertEqual([(c.instruction, c.dest) for c in parsed.copies], [("COPY", "/b"), ("ADD", "/d")])

    def test_continuation_line_is_joined(self):
        parsed = parse_dockerfile("FROM alpine\nCOPY a.txt \\\n  b.txt \\\n  /dst/\nCOPY c /c\n")
        self.assertEqual(len(parsed.copies), 2)
        self.assertEqual([s.raw for s in parsed.copies[0].sources], ["a.txt", "b.txt"])
        self.assertEqual(parsed.copies[0].dest, "/dst/")
        self.assertEqual(parsed.copies[0].line, 2)
        self.assertEqual(parsed.copies[1].line, 5)

    def test_comment_inside_continuation_is_dropped(self):
        parsed = parse_dockerfile("FROM alpine\nCOPY a.txt \\\n  # a comment\n  b.txt /dst/\n")
        self.assertEqual([s.raw for s in parsed.copies[0].sources], ["a.txt", "b.txt"])

    def test_escape_directive_switches_to_backtick(self):
        parsed = parse_dockerfile("# escape=`\nFROM alpine\nCOPY src `\n  /dst\n")
        self.assertIn(parsed.escape_char, ("`", "\\"))
        if parsed.escape_char == "`":
            self.assertEqual([s.raw for s in parsed.copies[0].sources], ["src"])
            self.assertEqual(parsed.copies[0].dest, "/dst")

    def test_escape_directive_backtick_exact(self):
        parsed = parse_dockerfile("# escape=`\nFROM alpine\nCOPY a `\n b /dst\n")
        self.assertEqual(parsed.escape_char, "`")
        self.assertEqual([s.raw for s in parsed.copies[0].sources], ["a", "b"])

    def test_double_backslash_is_not_a_continuation(self):
        parsed = parse_dockerfile("FROM alpine\nCOPY a\\\\\nCOPY b /b\n")
        # First COPY has only one token => parse issue, second one is intact.
        self.assertEqual(len(parsed.copies), 1)
        self.assertEqual(parsed.copies[0].line, 3)
        self.assertEqual(len(parsed.issues), 1)

    def test_run_heredoc_body_is_not_parsed_as_instructions(self):
        text = (
            "FROM alpine\n"
            "RUN <<EOF\n"
            "COPY fake.txt /nope\n"
            "EOF\n"
            "COPY real.txt /real.txt\n"
        )
        parsed = parse_dockerfile(text)
        self.assertEqual(len(parsed.copies), 1)
        self.assertEqual(parsed.copies[0].sources[0].raw, "real.txt")
        self.assertEqual(parsed.copies[0].line, 5)

    def test_run_heredoc_with_tab_strip(self):
        text = "FROM alpine\nRUN <<-EOF\n\tCOPY fake /nope\n\tEOF\nCOPY real /real\n"
        parsed = parse_dockerfile(text)
        self.assertEqual([c.sources[0].raw for c in parsed.copies], ["real"])

    def test_copy_heredoc_is_marked_and_body_skipped(self):
        text = (
            "FROM alpine\n"
            "COPY <<EOF /app/hello.txt\n"
            "COPY not-real.txt /nope\n"
            "EOF\n"
            "COPY real.txt /real.txt\n"
        )
        parsed = parse_dockerfile(text)
        self.assertEqual(len(parsed.copies), 2)
        self.assertTrue(parsed.copies[0].heredoc)
        self.assertTrue(parsed.copies[0].sources[0].is_heredoc)
        self.assertFalse(parsed.copies[1].heredoc)
        self.assertEqual(parsed.copies[1].sources[0].raw, "real.txt")

    def test_unterminated_heredoc_marker_does_not_swallow_rest(self):
        text = "FROM alpine\nCOPY <<EOF /app/x\nCOPY real.txt /real.txt\n"
        parsed = parse_dockerfile(text)
        self.assertEqual(len(parsed.copies), 2)
        self.assertEqual(parsed.copies[1].sources[0].raw, "real.txt")


class ArgumentTests(unittest.TestCase):
    def test_json_form(self):
        parsed = parse_dockerfile('FROM alpine\nCOPY ["file with space.txt", "/dst/"]\n')
        copy = parsed.copies[0]
        self.assertTrue(copy.json_form)
        self.assertEqual(copy.sources[0].raw, "file with space.txt")
        self.assertEqual(copy.dest, "/dst/")

    def test_flags_are_parsed(self):
        parsed = parse_dockerfile(
            "FROM alpine\nCOPY --chown=1000:1000 --chmod=755 --link src/ /dst/\n"
        )
        copy = parsed.copies[0]
        self.assertEqual(copy.flags.get("chown"), "1000:1000")
        self.assertEqual(copy.flags.get("chmod"), "755")
        self.assertIn("link", copy.flags)
        self.assertEqual([s.raw for s in copy.sources], ["src/"])
        self.assertEqual(copy.dest, "/dst/")

    def test_copy_from_stage_or_image_records_from_ref(self):
        parsed = parse_dockerfile(
            "FROM alpine AS build\nFROM alpine\n"
            "COPY --from=build /out/app /app\n"
            "COPY --from=0 /out/lib /lib\n"
            "COPY --from=ghcr.io/example/tools:1 /bin/tool /bin/tool\n"
        )
        refs = [c.from_ref for c in parsed.copies]
        self.assertEqual(refs, ["build", "0", "ghcr.io/example/tools:1"])

    def test_quoted_source_with_space(self):
        parsed = parse_dockerfile('FROM alpine\nCOPY "extra files/note.txt" /notes/\n')
        self.assertEqual(parsed.copies[0].sources[0].raw, "extra files/note.txt")

    def test_missing_destination_is_a_parse_issue(self):
        parsed = parse_dockerfile("FROM alpine\nCOPY onlyone\nCOPY ok /ok\n")
        self.assertEqual(len(parsed.issues), 1)
        self.assertEqual(parsed.issues[0].line, 2)
        self.assertEqual([c.dest for c in parsed.copies], ["/ok"])

    def test_invalid_json_form_is_a_parse_issue(self):
        parsed = parse_dockerfile('FROM alpine\nCOPY ["a", /b]\n')
        self.assertEqual(parsed.copies, [])
        self.assertEqual(len(parsed.issues), 1)

    def test_add_remote_url_is_left_intact(self):
        parsed = parse_dockerfile(
            "FROM alpine\nADD https://example.com/a.tar.gz /tmp/\nADD ./local.tar.gz /tmp/\n"
        )
        self.assertEqual(parsed.copies[0].sources[0].raw, "https://example.com/a.tar.gz")
        self.assertEqual(parsed.copies[1].sources[0].raw, "./local.tar.gz")


class VariableExpansionTests(unittest.TestCase):
    def test_env_value_expands_in_copy_source(self):
        parsed = parse_dockerfile(
            "FROM alpine\nENV DATA_DIR=data\nCOPY $DATA_DIR/seed.json /app/\n"
        )
        spec = parsed.copies[0].sources[0]
        self.assertEqual(spec.expanded, "data/seed.json")
        self.assertEqual(spec.unresolved, ())

    def test_env_new_form_with_multiple_pairs(self):
        parsed = parse_dockerfile(
            'FROM alpine\nENV A=one B="two words"\nCOPY $A $B /dst/\n'
        )
        specs = parsed.copies[0].sources
        self.assertEqual([s.expanded for s in specs], ["one", "two words"])

    def test_env_legacy_form(self):
        parsed = parse_dockerfile("FROM alpine\nENV DATA_DIR data files\nCOPY $DATA_DIR/a /a\n")
        self.assertEqual(parsed.copies[0].sources[0].expanded, "data files/a")

    def test_global_arg_redeclared_in_stage(self):
        parsed = parse_dockerfile(
            "ARG VER=1.2\nFROM alpine\nARG VER\nCOPY dist/$VER/app.whl /wheels/\n"
        )
        self.assertEqual(parsed.copies[0].sources[0].expanded, "dist/1.2/app.whl")

    def test_global_arg_without_redeclare_is_unresolved(self):
        parsed = parse_dockerfile("ARG VER=1.2\nFROM alpine\nCOPY dist/$VER/app.whl /w/\n")
        spec = parsed.copies[0].sources[0]
        self.assertEqual(spec.unresolved, ("VER",))
        self.assertEqual(spec.expanded, "dist//app.whl")

    def test_stage_env_resets_between_from(self):
        parsed = parse_dockerfile("FROM a\nENV X=1\nFROM b\nCOPY $X/file /x\n")
        spec = parsed.copies[0].sources[0]
        self.assertEqual(spec.unresolved, ("X",))

    def test_default_and_alternative_operators(self):
        parsed = parse_dockerfile(
            "FROM alpine\n"
            "ENV SET=value EMPTY=\n"
            "COPY ${MISSING:-fallback} /a\n"
            "COPY ${SET:-unused} /b\n"
            "COPY ${EMPTY:-fallback2} /c\n"
            "COPY ${MISSING-fallback3} /d\n"
            "COPY ${SET:+alt} /e\n"
            "COPY ${MISSING:+alt} /f\n"
        )
        self.assertEqual(
            [c.sources[0].expanded for c in parsed.copies],
            ["fallback", "value", "fallback2", "fallback3", "alt", ""],
        )
        self.assertTrue(all(c.sources[0].unresolved == () for c in parsed.copies))

    def test_arg_without_default_is_unresolved(self):
        parsed = parse_dockerfile("FROM alpine\nARG CI_TAG\nCOPY dist/$CI_TAG/app.whl /w/\n")
        spec = parsed.copies[0].sources[0]
        self.assertEqual(spec.unresolved, ("CI_TAG",))

    def test_undeclared_variable_is_unresolved(self):
        parsed = parse_dockerfile("FROM alpine\nCOPY $UNKNOWN/file.txt /opt/\n")
        spec = parsed.copies[0].sources[0]
        self.assertEqual(spec.unresolved, ("UNKNOWN",))

    def test_heredoc_source_is_not_expanded(self):
        parsed = parse_dockerfile("FROM alpine\nCOPY <<EOF /app/x\nbody\nEOF\n")
        spec = parsed.copies[0].sources[0]
        self.assertTrue(spec.is_heredoc)
        self.assertEqual(spec.unresolved, ())


if __name__ == "__main__":
    unittest.main()
