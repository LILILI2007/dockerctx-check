# dockerctx-check

[![ci](https://github.com/LILILI2007/dockerctx-check/actions/workflows/ci.yml/badge.svg)](https://github.com/LILILI2007/dockerctx-check/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Catch `COPY failed: ... not found in build context or excluded by .dockerignore` before `docker build` runs.**

`dockerctx-check` is an offline, zero-dependency Python CLI that cross-checks every `COPY` / `ADD`
source in a Dockerfile against the real build context: the files on disk **and** the rules in
`.dockerignore`. No Docker daemon, no image pull, no network, no target code execution.

```
$ dockerctx-check .
ERROR  Dockerfile:5  COPY
  error CTX_IGNORED: 'scripts/other.py' exists in the build context but is excluded by
  .dockerignore pattern '*' (.dockerignore:2); the build will fail with 'not found in build context'
  hint: add '!scripts/other.py' after the excluding rule in .dockerignore, or stop copying it at Dockerfile:5

2 errors, 0 warnings, 5 COPY/ADD instructions checked.
```

---

## The pain

A `.dockerignore` line that is too greedy (or an allowlist that forgets one file) produces a build
that succeeds while the file exists in your checkout, and fails only later — on a clean clone, in CI,
or on a remote builder — with a cache-key error that does not mention `.dockerignore` at all:

```
ERROR [build 4/7] COPY scripts/check.py /opt/scripts/check.py
failed to compute cache key: failed to calculate checksum of ref ...: "/scripts/check.py": not found
```

This happened repeatedly in public projects in 2026:

- **[openclaw/openclaw#2593 → PR #2617](https://github.com/openclaw/openclaw/pull/2617) (Jan 2026)** —
  `.dockerignore` excluded the whole `apps/` and `vendor/` directories, but the Docker build needed
  `apps/shared/ClawdbotKit/Tools/CanvasA2UI` and `vendor/a2ui/renderers/lit`; Docker builds failed
  until the ignore rules were narrowed.
- **[DominikBucko/qwen38-flash-next-2x3090 PR #6](https://github.com/DominikBucko/qwen38-flash-next-2x3090/pull/6) (Sep 2026)** —
  `.dockerignore` denies everything with `**` and re-includes an explicit allowlist. One `COPY`
  source was not on the allowlist and vanished from the context. The contributor wrote:
  *"A small guard that cross-checks COPY sources in docker/Dockerfile against .dockerignore would
  catch the next one at review time."* This tool is that guard.
- **[Docker Community Forum, Apr 2026](https://forums.docker.com/t/dockerignore-is-ignored-when-build-context-is-a-remote-git-repo/151500)** —
  `.dockerignore` is silently ignored when the build context is a remote Git repository, which
  makes local and CI behaviour diverge; the docs did not mention it.
- **Case-only mismatches** (`COPY App.py` while the repo contains `app.py`) work on Windows and
  macOS checkouts and fail on case-sensitive Linux builders.
- **[mate-academy/py-docker-weather-api#1173](https://github.com/mate-academy/py-docker-weather-api/pull/1173) (Oct 2026)** —
  `.dockerignore` excluded `requirements.txt` while the Dockerfile copied it; the build could not
  succeed. Reviewers had to catch it by reading both files.

`docker build` only tells you after it has already started; `docker build --check` needs a working
Docker/BuildKit installation and is part of the build command, not a pre-commit gate. By contrast,
`dockerctx-check` runs in milliseconds on a bare Python installation.

## What it checks

| Code | Severity | Meaning |
| --- | --- | --- |
| `CTX_MISSING` | error | A `COPY` / `ADD` source does not exist in the build context. |
| `CTX_IGNORED` | error | The source exists, but a `.dockerignore` pattern removes it from the context. Reports the offending pattern and its line. For wildcards, reported when every match is excluded. |
| `CTX_CASE_MISMATCH` | error | The exact path is absent but a different letter case exists (`App.py` vs `app.py`). Fails on Linux builders. |
| `CTX_ESCAPE` | error | The source climbs out of the context root (`../shared/env.txt`). Docker forbids paths outside the context. |
| `CTX_NO_MATCH` | error | A wildcard source (`docs/*.md`) matches nothing in the context. |
| `CTX_DYNAMIC` | warning | The source uses a variable with no static value (e.g. an `ARG` supplied via `--build-arg`) or expands to an empty string. Not guessed; verify manually. |
| `CTX_BAD_WILDCARD` | warning | Malformed wildcard syntax that cannot be evaluated. |
| `CTX_EMPTY_CONTEXT` | warning | The context is empty or `.dockerignore` excludes every entry, so `COPY . /dest` would copy nothing. |
| `CTX_IGNORE_INVALID` | warning | A `.dockerignore` line Docker would reject (a lone `!`, an unclosed `[`). |
| `CTX_DOCKERFILE_PARSE` | warning | A `COPY` / `ADD` instruction could not be parsed and was skipped. |

Dockerfile features handled statically:

- shell and JSON forms of `COPY` / `ADD`, flags such as `--chown`, `--chmod`, `--link`, `--from`;
- `COPY --from=<stage|index|image>` is recognised as a non-context copy and skipped;
- multi-stage builds (`FROM ... AS name`), `ARG` / `ENV` values expanded in sources
  (`$VAR`, `${VAR}`, `${VAR:-default}`, `${VAR:+alt}`), including `ARG` redeclaration in stages;
- line continuations (`\` and backtick via `# escape=`) and comments inside continuations;
- heredocs (`RUN <<EOF ... EOF`, `COPY <<EOF /file ... EOF`) — bodies are skipped and never
  mistaken for instructions;
- remote `ADD https://...` sources are skipped; `COPY` does not fetch URLs, so a URL there is
  still checked as a path;
- `<Dockerfile>.dockerignore` takes precedence over `.dockerignore` (BuildKit behaviour).

## Install

Requires Python 3.10+ and nothing else.

```bash
# straight from GitHub
pip install git+https://github.com/LILILI2007/dockerctx-check

# or from a clone
git clone https://github.com/LILILI2007/dockerctx-check
cd dockerctx-check
pip install .

# or run without installing
PYTHONPATH=src python -m dockerctx_check .
```

Not published on PyPI (that would require an account); installing from Git or a clone gives the
same `dockerctx-check` console script.

## Usage

```
dockerctx-check [OPTIONS] [CONTEXT]
```

| Option | Description |
| --- | --- |
| `CONTEXT` | Build context directory passed to `docker build` (default: `.`). |
| `-f, --dockerfile PATH` | Dockerfile to read. Default: `<context>/Dockerfile`, then `<context>/Containerfile`. |
| `--ignore-file PATH` | Use this ignore file instead of `<Dockerfile>.dockerignore` / `<context>/.dockerignore`. |
| `--no-ignore` | Ignore `.dockerignore` and check the raw directory tree. |
| `--strict` | Treat warnings as failures too (exit code 1). |
| `--format text\|json\|github` | Output format (default: `text`). `github` prints workflow commands. |
| `-q, --quiet` | Omit the header in text output. |
| `--version` | Print the version. |

**Exit codes:** `0` no problems (warnings alone do not fail unless `--strict`), `1` findings at or
above the threshold, `2` usage error (missing context, Dockerfile or ignore file).

### Example: allowlist `.dockerignore` forgets a file

`tests/fixtures/blanket_allowlist`:

```dockerignore
# deny everything, then allow only what the image needs
*
!README.md
!scripts/check.py
!Dockerfile
!docker/**
!requirements.txt
```

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
COPY scripts/check.py /opt/scripts/check.py
COPY scripts/other.py /opt/scripts/other.py
COPY app/main.py /app/main.py
COPY . /app
```

```
$ dockerctx-check tests/fixtures/blanket_allowlist --quiet
ERROR  tests/fixtures/blanket_allowlist/Dockerfile:5  COPY
  error CTX_IGNORED: 'scripts/other.py' exists in the build context but is excluded by .dockerignore pattern '*' (tests/fixtures/blanket_allowlist/.dockerignore:2); the build will fail with 'not found in build context'
  hint: add '!scripts/other.py' after the excluding rule in tests/fixtures/blanket_allowlist/.dockerignore, or stop copying it at tests/fixtures/blanket_allowlist/Dockerfile:5

ERROR  tests/fixtures/blanket_allowlist/Dockerfile:6  COPY
  error CTX_IGNORED: 'app/main.py' exists in the build context but is excluded by .dockerignore pattern '*' (tests/fixtures/blanket_allowlist/.dockerignore:2); the build will fail with 'not found in build context'
  hint: add '!app/main.py' after the excluding rule in tests/fixtures/blanket_allowlist/.dockerignore, or stop copying it at tests/fixtures/blanket_allowlist/Dockerfile:6

2 errors, 0 warnings, 5 COPY/ADD instructions checked.
```

`requirements.txt` and `scripts/check.py` (explicitly re-included) pass, as does `COPY . /app`.

### Example: Windows/macOS-only letter case

```
$ dockerctx-check tests/fixtures/case_mismatch --quiet
ERROR  tests/fixtures/case_mismatch/Dockerfile:3  COPY
  error CTX_CASE_MISMATCH: 'App.py' does not exist with this exact letter case; the context contains 'app.py'. Builds on case-sensitive Linux builders will fail with 'not found'
  hint: fix the case in tests/fixtures/case_mismatch/Dockerfile:3 so Windows/macOS checkouts and Linux CI agree.

ERROR  tests/fixtures/case_mismatch/Dockerfile:4  COPY
  error CTX_CASE_MISMATCH: 'config/Settings.toml' does not exist with this exact letter case; the context contains 'config/settings.toml'. Builds on case-sensitive Linux builders will fail with 'not found'
  hint: fix the case in tests/fixtures/case_mismatch/Dockerfile:4 so Windows/macOS checkouts and Linux CI agree.

2 errors, 0 warnings, 3 COPY/ADD instructions checked.
```

### GitHub Actions annotations

```bash
dockerctx-check . --format github
```

```
::error file=tests/fixtures/blanket_allowlist/Dockerfile,title=CTX_IGNORED,line=5::'scripts/other.py' exists in the build context but is excluded by .dockerignore pattern '*' (tests/fixtures/blanket_allowlist/.dockerignore:2); the build will fail with 'not found in build context' Hint: add '!scripts/other.py' after the excluding rule in tests/fixtures/blanket_allowlist/.dockerignore, or stop copying it at tests/fixtures/blanket_allowlist/Dockerfile:5
```

### JSON output

`--format json` prints a stable object for custom tooling:

```json
{
  "tool": "dockerctx-check",
  "version": "0.1.0",
  "context": "/abs/path/to/context",
  "dockerfile": "Dockerfile",
  "ignorefile": ".dockerignore",
  "ignore_patterns": 6,
  "context_entries": 11,
  "copies_checked": 5,
  "summary": { "errors": 2, "warnings": 0 },
  "findings": [
    {
      "code": "CTX_IGNORED",
      "severity": "error",
      "file": "Dockerfile",
      "line": 5,
      "instruction": "COPY",
      "source": "scripts/other.py",
      "message": "'scripts/other.py' exists in the build context but is excluded by .dockerignore pattern '*' (.dockerignore:2); the build will fail with 'not found in build context'",
      "pattern": "*",
      "pattern_line": 2,
      "hint": "add '!scripts/other.py' after the excluding rule in .dockerignore, or stop copying it at Dockerfile:5"
    }
  ]
}
```

## How `.dockerignore` matching works here

The matcher is a Python port of [`moby/patternmatcher`](https://github.com/moby/patternmatcher) and
its `ignorefile.ReadAll` (the code path the Docker builder uses), so the result should agree with
what `docker build` sees:

- A UTF-8 BOM is stripped; empty lines and lines starting with `#` **in column 0** are ignored;
  other lines are trimmed. A backslash is normalised to `/`, so both `docs\build` and `docs/build`
  work on every OS.
- Leading `/` and `./`, duplicate slashes and `.` segments are cleaned; `a/../b` becomes `b`.
  A pattern is anchored at the context root: `node_modules` excludes `node_modules/...` but **not**
  `packages/app/node_modules` — write `**/node_modules` for that.
- `*` and `?` never cross `/`. `**` matches zero or more directories: `**/foo` matches `foo` and
  `a/b/foo`; `a/**/b` matches `a/b` and `a/x/y/b`; `logs/**` matches everything under `logs`;
  a bare `**` matches everything. Character classes use `[abc]` / `[^abc]` / ranges.
- A pattern that matches a directory also matches everything beneath it.
- Rules are evaluated **in order and the last matching rule wins**. A `!pattern` exception
  re-includes a path — and, unlike `.gitignore`, Docker's matcher evaluates a pattern against the
  path and all its parents, so `docs` followed by `!docs/guide.md` re-includes the nested file.
  An exception only helps when it appears *after* the rule that excluded the path.
- `**/foo*` follows moby's suffix fast path literally; avoid combining a leading `**` with further
  wildcards in one pattern (write two patterns instead).
- Ignore-file selection: `<Dockerfile-name>.dockerignore` next to the Dockerfile wins; otherwise
  `<context>/.dockerignore`. Use `--ignore-file` to force a file or `--no-ignore` to disable.

Quick comparison with `.gitignore`:

| Behaviour | `.dockerignore` | `.gitignore` |
| --- | --- | --- |
| `foo` (no slash) anchors at root | yes | no, matches at any depth |
| `!dir/file` can re-include below an excluded `dir` | yes (later rule wins) | no |
| `**` in the middle of a pattern | yes, zero or more dirs | yes |
| purpose | files visible to the build | files tracked by Git |

## Comparison with related tools

| | `dockerctx-check` | hadolint | dockerfile-sentinel | `docker build --check` (BuildKit) |
| --- | --- | --- | --- | --- |
| Runs without a Docker daemon / buildx | yes | yes | yes | no |
| Cross-checks `COPY` / `ADD` sources against `.dockerignore` | **yes**, with pattern and line | no | partly: flags missing `.dockerignore` / sensitive files only | yes (`CopyIgnoredFile`), as part of a build invocation |
| Missing files, wildcards, `../` escape | yes | no | no | partly |
| Case-only mismatch (Windows/macOS vs Linux) | yes | no | no | no |
| Understands multi-stage `--from` and `ARG` / `ENV` | yes | n/a | n/a | yes (during build) |
| Dockerfile lint / security rules | no (out of scope) | yes | yes | best-practice checks |
| Runtime dependencies | none (stdlib) | binary | Node.js | Docker |

Use it next to hadolint or a security linter, not instead of them.

## CI and pre-commit

GitHub Actions:

```yaml
name: docker-context
on: [push, pull_request]
jobs:
  dockerctx-check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install git+https://github.com/LILILI2007/dockerctx-check
      - run: dockerctx-check . --strict
      # optional: inline annotations on the PR
      # - run: dockerctx-check . --format github
```

pre-commit (local hook, requires the `dockerctx-check` console script on `PATH`):

```yaml
repos:
  - repo: local
    hooks:
      - id: dockerctx-check
        name: dockerctx-check
        entry: dockerctx-check
        language: system
        pass_filenames: false
        files: (^|/)(Dockerfile|[^/]*\.Dockerfile|Containerfile|\.dockerignore)$
```

## Limitations

- **Static only.** It checks that files are *available to be copied*; it does not run `RUN` steps,
  so it cannot see a later `RUN pnpm build` that needs assets hidden by a blanket `.dockerignore`
  (the openclaw case). `COPY . .` is always accepted as long as the context is non-empty.
- **Dynamic values are warnings, not guesses.** Variables supplied only via `--build-arg` are
  reported as `CTX_DYNAMIC`; they are never assumed to exist or not exist. Pass `--strict` to make
  such warnings fail CI if your Dockerfile has no dynamic `COPY` sources.
- **Remote Git contexts.** Docker ignores a repository's `.dockerignore` when building from a Git
  URL (see the forum thread above). This tool always checks the local context directory you pass.
- **Not every Dockerfile edge case is modelled.** `--exclude` filters, `COPY --parents` path
  rewriting, destination rules (e.g. multiple sources without a trailing `/`), symlinked directories
  inside paths and BuildKit-only features are not evaluated beyond source existence. `COPY` / `ADD`
  shell-form paths are split with shell-like quoting, so use forward slashes and quotes for spaces.
- **Secrets and image contents are out of scope.** For security and Dockerfile best-practice rules
  use dockerfile-sentinel or hadolint.
- **Performance.** The whole context is walked, including directories ignored by `.dockerignore`
  and tools such as the pattern blame needs to scan anyway. Very large contexts (hundreds of
  thousands of files) will take proportionally longer.
- The port targets the documented POSIX behaviour of `moby/patternmatcher`; a handful of odd
  patterns at the edges (an unterminated heredoc marker, `**/foo*`) follow moby's current code
  rather than intent.

## Development

```bash
# unit tests (standard library unittest, no extra packages)
PYTHONPATH=src python -m unittest discover -s tests -t . -v

# dogfood: this repository's own Dockerfile must pass
PYTHONPATH=src python -m dockerctx_check . --strict
```

Layout:

```
src/dockerctx_check/
  ignorefile.py   .dockerignore parser + moby/patternmatcher-compatible matcher
  dockerfile.py   Dockerfile lexer: continuations, heredocs, stages, ARG/ENV, COPY/ADD
  context.py      context walker, Go filepath.Match wildcards, path normalisation
  checker.py      findings, codes, report model
  report.py       text / JSON / GitHub annotation renderers
  cli.py          argument parsing and exit codes
tests/
  test_ignorefile.py   parser and matcher semantics
  test_dockerfile.py   lexer, flags, heredocs, variable expansion
  test_checker.py      end-to-end checks on fixture projects
  test_cli.py          output formats and exit codes
  test_self.py         this repository checks clean
  fixtures/            small Dockerfile/.dockerignore projects used by the tests
```

The fixtures double as regression cases for the scenarios above:
`ok_basic`, `blanket_allowlist`, `case_mismatch`, `missing_escape`, `glob_cases`, `dynamic`,
`companion_ignore`, `empty_context`, `invalid_ignore`.

## License

[MIT](LICENSE)
