# Contributing to snodo

Thanks for your interest in contributing.

## Before you start

A **Contributor License Agreement (CLA)** is required before any contribution
can be merged. The CLA bot will prompt you automatically when you open your
first pull request.

## Development setup

```bash
git clone https://github.com/snodo-dev/snodo.git
cd snodo
uv sync --all-extras
```

`snodo` is **not on PATH** outside its own checkout when developing from
source, and `uv tool install snodo` pulls the five sub-packages from PyPI, so
they are **not editable** — which defeats the purpose when patching the engine.
Develop against the editable checkout by aliasing it:

```bash
alias snodo='uv run --project ~/path/to/snodo snodo'
```

`uv run --project` resolves the `snodo` entry point from the workspace's own
dependencies (all five sub-packages are editable, so edits apply immediately).
Verify the alias before first use: `snodo --version`.

Useful entry points:

```bash
snodo init --template solo                 # scaffold a protocol in the current repo
snodo run "implement hello world" --mock   # deterministic, no API calls
```

## Workflow

1. **Every change starts as a GitHub issue.** Label it `hardening`, `bug`,
   `security`, `tech-debt`, or `documentation`.
2. **Design rationale goes in `docs/specs/`** — one markdown file per change,
   describing intent and contract. Specs are write-once design records, not a
   tracker; status lives on the issue.
3. **Decisions go in `docs/decisions/` as an ADR** when you choose between
   viable alternatives or accept a risk. Number sequentially and add it to the
   ADR index. For a new or changed decision record, write its `## Rules` section
   and change the rules of older records it affects in the same commit. Then run
   `snodo adr rules` to regenerate `docs/decisions/adr_protocol_rules.yml`; the
   test fails when the file is stale or a record in force has no Rules section.
4. **Commits reference the issue**: `Fixes #N` when the change completes it,
   `Refs #N` when partial. GitHub closes the issue on push.
5. **Every user-visible change adds a `CHANGELOG.md` entry** under `Unreleased`.
   `CHANGELOG.md` is marked `merge=union` in `.gitattributes`, so parallel
   agents each appending at the top of `### Added` merge as "keep both" with
   no conflict (see `tests/golden/test_changelog_union_merge.py`). Keep your
   entry self-contained under one bullet; do not rewrite or reorder other
   agents' entries within a single change.
    The task gate warns (with the commit and issue) when an issue-closing
    commit is missing an entry, but still passes so completed work is not
    blocked. `make release` enforces completeness and fails for missing or
    misplaced entries on commits since the last tag.
6. **If a change alters package structure, the execution path, or where an
   invariant is enforced, update `docs/architecture.md` in the same PR.** Keep it
   free of line numbers and of current findings — reference files and functions,
   and let GitHub Issues carry priorities.

## Testing and checks

There are **three checks, with different scope and authority**. For a task's own
change, run `make gate-task`; run `make gate` for the full fast suite. The CI gate
is the check that decides: only that last check is authoritative for whether a
change passes.

### Per-task check — `make gate-task`

This check runs the same ruff, import-contract and ratchet steps as `make gate`,
but selects tests touched by the diff using `scripts/select_affected_tests.py`.
When `SNODO_PLAN_INTEGRATION_BRANCH` names a local branch and `HEAD` has commits
beyond it, it compares with the merge base of `HEAD` and that plan branch, so a
ticket is tested for its own change and not earlier tickets of the plan; in
every other case it compares with the merge base of `HEAD` and the local base
branch (`SNODO_BASE_BRANCH` when set, otherwise `main`), falling back to the
merge base with `origin/main` as before when `HEAD` has no commits beyond that
branch or the local branch does not exist, so unpushed work on the base or plan
branch is still tested. The changelog check always uses `GATE_BASE`. Changes to
shared files such as the root or workspace-package `pyproject.toml`, the scripts
of the gate itself, or the protocol select the whole suite, since their impact
cannot be confined safely. Another script under `scripts/` selects the tests that
name it.
Documentation-only changes run no tests unless the documentation is a runtime
input with mapped consumers, such as the MCP guide. E2E tests run in the CI/release
gate, not `make gate-task`; if you change e2e tests or their conftest, include an
ordinary non-e2e test that `make gate-task` selects and executes. An e2e-only
diff has no tests for this gate to run, and the gate must not report a pass when
nothing ran. See the [test-tiering notes](docs/specs/w6-01_test-tiering.md).

### Full fast suite — `make gate`

```bash
make gate
```

This runs the full non-e2e suite along with ruff, import contracts and the
ratchets. It is a broader local check, but it is not the deciding gate.

### CI gate — this is what decides

CI runs the whole suite, including e2e, plus total-coverage and patch-coverage
checks. Only this gate decides whether the change passes; neither `make gate-task`
nor `make gate` can substitute for it.

The full test suite runs in two places: in the regular CI workflow on every push
and pull request, and on the operator's side as part of `make release` before it
sets the tag. The tag-triggered release workflow does not repeat the suite; it
runs the release checks through package build, then installs the built packages
from `dist` into a clean environment and smoke-tests them before publishing. The
**Release dry run** workflow runs those same release checks through the
built-package smoke test on pushes to `main` and on manual dispatch, without
publishing packages or creating a GitHub Release. Use it to catch GitHub Actions
environment differences before tagging; tag/CHANGELOG validation is performed
only by the tag-triggered release workflow.

### Documentation links

Run `make docs` after documentation changes. It checks local in-page anchors
with `scripts/enforce_docs_anchors.py`, using the site's Markdown extensions,
then uses the deployment's `mkdocs.yml` and builds with `--strict`; unresolved,
absolute local, and unrecognized local links are warnings and therefore fail
the build.
Only files served from `docs/` can be local site targets. For repository-only
files, show the repository path as code and provide the repository URL, as the
three example references in `docs/extending.md` do. Do not copy examples into
the site without a drift check against their sources.

To verify that link validation still fails closed:

1. Run `make docs` and confirm it succeeds.
2. Create a temporary `docs/link-validation-canary.md` (do not overwrite an
   existing file) containing `[missing page](link-validation-missing-page.md)`.
   Ensure the target does not exist, and add the canary page to the `nav` in
   `mkdocs.yml` so it cannot trigger a missing-navigation warning.
3. Run `make docs` again. The single failure should report the unresolved
   `link-validation-missing-page.md` target.
4. Remove the temporary nav entry and `docs/link-validation-canary.md`, then run
   `make docs` once more. Confirm the clean build succeeds, and do not commit the
   canary or generated `site/` output.

Keep the link validation levels at warning or higher; fix invalid targets
rather than excluding documents or lowering validation to pass the build.

### Always-pass checks (local and CI)

```bash
uv run ruff check .           # lint
uv run lint-imports           # architecture layering contract
uv run python scripts/enforce_file_length.py     # file-length ratchet
uv run python scripts/enforce_docs_coverage.py   # docs-coverage ratchet
uv run python scripts/enforce_vocabularies.py    # closed-vocabulary check
uv run --extra docs python scripts/enforce_docs_anchors.py  # local docs anchors
make docs                    # strict documentation build
```

`enforce_vocabularies.py` is the gate behind ADR 045. The engine's vocabularies
are closed: a validator returns one of three severities, a halt resolves to a
fixed set of outcomes, and a task carries a fixed set of statuses. The check
reads them from the code (the `ValidatorResult.severity` annotation, the
`_CANONICAL_HALT` map, and the task-status anchors) and fails when a value appears
that is not in `scripts/vocabularies_baseline.txt`. A new value is a decision,
not an edit: write a decision record and add the baseline line in the same
change. `--update-baseline` refuses while the check is red, so it cannot launder
one in.

Test suites you can target individually:

```bash
uv run pytest tests/engine -v
uv run pytest tests/ -m e2e        # subprocess CLI journeys
uv run pytest tests/ -m property   # hypothesis invariant suite
```

Notes:

- `tests/golden/` snapshots protocol templates and the tool registry; if a change
  is intentional, regenerate the goldens and say so in the PR.
- **A new verification gate ships with a canary proving it can fail.** A gate that
  has never been observed failing cannot be trusted to gate. For every gate, add
  a test that injects the violation the gate exists to catch and asserts that the gate fails (Fixes #58).
- `tests/properties/test_invariants.py` covers INV1–INV5. Changes touching tokens,
  capability boundaries, blockers, the audit chain, or session resumability should
  extend it rather than only adding unit tests.

### Where the gate runs

`make gate`, `make gate-ci` and `make gate-task` run on the gate host over ssh
when `ssh` is on `PATH` and `~/.ssh/config` defines a host named `GPU2`. In
every other case they run `scripts/gate_remote.sh` in the current checkout. Set
`GATE_MODE=remote` or `GATE_MODE=local` to force one path.

The local path needs `uv` on `PATH`, runs up to `GATE_JOBS` workers (default:
the CPU count, at most 8), and tests the working tree rather than a pushed
commit.

`make gate-task` runs the tests the diff touches (the whole suite when a
shared file changed), then the lint and ratchet checks. `make gate` runs the
fast suite, and `make gate-ci` adds the end-to-end tests and coverage.

## Pull requests

- One concern per PR.
- Tests required for new behaviour.
- All existing tests must pass, including e2e.
- Keep commits focused — squash noise before opening the PR.

## Issues

Use GitHub Issues for bugs and feature requests. For security issues see
[SECURITY.md](SECURITY.md) — do not open a public issue.

## Dependency updates

Dependabot checks Python dependencies in the workspace and each package, along
with GitHub Actions, weekly. Routine minor and patch updates are grouped into
one pull request per configured ecosystem and directory; major updates are
grouped separately. GitHub security updates are configured independently and
remain individual, immediate pull requests rather than joining these routine
version-update groups.

Note the project's threat model (ADR 014): snodo assumes the repository it is
initialised in is **trusted**. Reports that depend on running snodo against
hostile third-party code are out of scope.

## Coverage reporting

Coverage is part of the CI gate above, not the local fast gate. CI enforces a
**80% total repo coverage floor** (`--cov-fail-under=80`) and an **80% patch
coverage** floor (`scripts/enforce_patch_coverage.py`), and publishes live to
[Codecov](https://codecov.io/gh/snodo-dev/snodo). Reproduce both locally with the
full-gate command from [Testing and checks](#testing-and-checks):

```bash
uv run pytest tests/ -m "" -n auto --cov --cov-report=term-missing --cov-fail-under=80
uv run python scripts/enforce_patch_coverage.py
```

## Code of conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md).

The `@snodo/guard` package version is synchronized from the root Python version
by `make sync-versions`; maintainers publish it to npm separately after release.
