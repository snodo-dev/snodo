
# Snodo protocol.yml — DSL Reference

## Validate a protocol

Run `snodo protocol validate` to check `.snodo/protocol.yml` against the published
schema, including registered capabilities, closed vocabulary choices, and
documented cross-field rules. Pass a path to check another file. The command
is read-only and exits non-zero when it finds an error; `--json` emits
machine-readable findings with a JSON path, message, and existing severity.
This command validates protocol content; `snodo protocol schema --json` instead
prints the generated authoring schema without reading the project protocol.

```console
$ snodo protocol validate .snodo/protocol.yml
.snodo/protocol.yml: valid
$ snodo protocol validate .snodo/protocol.yml --json
[]
```

## Generated editor schema

Run `snodo protocol schema --json` to emit the versioned JSON Schema generated
from Snodo's Pydantic `Protocol` models. The output includes the schema ID,
Snodo producer version, model-derived defaults/descriptions/ranges/enums, and
choices loaded from the live capability, coder, validator, provider, and
template registries. The command is read-only and does not inspect or modify
`.snodo/protocol.yml`.

The same publication is available to every running `snodo serve` MCP client
through the always-available `protocol_schema` tool. It takes no arguments and
does not read or write the project's protocol file.

The released publication is committed at
[`schemas/protocol-v1.json`](https://github.com/snodo-dev/snodo/blob/main/schemas/protocol-v1.json), so editors can pin
to the schema at a snodo release without installing snodo. The `v1` filename
tracks `schema_id` (`snodo.protocol.v1`), not the package release. The
publication records a normalized `<release-version>` in `snodo_version` so a
package version bump alone does not change the contract snapshot. Installed
providers vary by environment and are runtime-only, so the committed artifact
and drift check publish an empty `x-snodo-choices.providers`; coder, validator,
and template choices remain generated in the snapshot.

After an intentional protocol-model/publication change, regenerate the artifact
with `uv run python scripts/protocol_schema.py --write`, review the resulting
diff, and commit it with the change. `uv run pytest tests/scripts -q` checks
that the generated publication matches the committed file and names this
command when drift is found. The release process runs the test suite before
tagging; schema changes should update this artifact in that release's change.

The publication's `x-snodo-cross-field-rules` documents constraints that
standard JSON Schema cannot encode, including delivery/legacy `auto_merge`
exclusivity, exclusive-tool ownership, unique IDs, and validator references.
The schema uses `x-snodo-open: true` on free-form dictionaries (metadata,
tooling, coder configuration, and predicate parameters); editors should allow
arbitrary keys there and may provide raw YAML editing. Runtime choices that do
not correspond to protocol string fields (providers and selectable templates)
are published at `schema.x-snodo-choices`.

The protocol file (`protocol.yml`) declares your team's intent: what work can be done, by whom, under which rules, and with what enforcement. The engine reads this declaration and enforces it structurally — no after-the-fact review.

> **Security note: protocol files are executable input.**
>
> A `protocol.yml` is not passive configuration. Protocol fields such as
> `tooling.test_command` and `prepare_command` (for example
> `execution.prepare_command`) are executed through `shell=True`, and snodo does
> **not** sandbox protocol-authored commands. Trust a protocol file like you
> would trust a `Makefile`, `package.json` script, or CI config. Running a
> protocol you did not write is running code you did not read.

## Minimal protocol

```yaml
protocol_id: "my_protocol"
name: "My Protocol"
version: "1.0.0"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["security"]
validators:
  - validator_id: "security"
    validator_type: "security"
    criteria:
      - "Check for injection risks"
disagreement_policy: "unanimous"
initial_mode: "producer"
```

This declares one mode (producer) with one tool (edit) and one validator (security checks). The unanimous disagreement policy requires the validator to pass before execution proceeds.

Job notification targets are configured per user in
[`~/.snodo/config.yml`](configuration.md) under `notifications:`. They contain
personal endpoints and credentials, so they do not belong in a project
`protocol.yml`. Supported target types are `ntfy`, `webhook`, `slack`,
`discord`, and `teams`; the default events are `job_finished`, `task_halted`,
`authorization_needed`, and `job_silent`. See the
[notification configuration reference](configuration.md#notifications) for
payloads, environment references, and the test command.

---

## `Protocol` — top-level

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `protocol_id` | string | yes | Unique identifier |
| `name` | string | yes | Human-readable name |
| `version` | string | no | Semantic version (default `"1.0.0"`) |
| `modes` | list[Mode] | yes | One or more operational modes |
| `roles` | list[Role] | no | Participant roles |
| `validators` | list[Validator] | yes | One or more validator configurations |
| `disagreement_policy` | DisagreementPolicy | no | How to resolve validator conflicts: `"unanimous"`, `"majority"`, `"quorum"`, `"any"` (default `"unanimous"`) |
| `initial_mode` | string | yes | Mode ID to start in |
| `global_constraints` | list[Constraint] | no | Protocol-wide constraints (see Constraints) |
| `execution` | ExecutionConfig | no | Execution and recovery configuration (see Execution configuration) |
| `queue` | QueueConfig | no | Default behaviour for queue runs (see Queue configuration) |
| `model_selection` | ModelSelectionConfig | no | Optional model selector configuration; `applied_to` accepts `recon`, `adr`, `acceptance`, `coder`, and `validators`. Selection currently takes effect for `recon`, `coder`, and `validators`. |
| `decision_rules` | string or null | no | Project-relative path to the decision rules file, for example `docs/decisions/adr_protocol_rules.yml`; its folder is the folder of the decision records. See [Decision rules](#decision-rules). |
| `protected_paths` | list[string] | no | Repository-relative paths a task must not change; shown to CLI coders before execution as guidance, then checked after execution against task-branch changes since the common ancestor with the base branch |
| `write_allowed_prefixes` | list[string] | no | Project-relative prefixes writable through MCP `write`; default `[".snodo/"]` |
| `exclusive_tools` | set[string] | no | Tools that must be exclusive to one mode; always includes `approve` and `merge` |
| `modules` | list[Module] | no | Optional named repository scopes (see Modules) |
| `integrations` | list[IntegrationTarget] | no | Optional named integration targets for this project (see Integrations) |
| `metadata` | dict | no | Arbitrary key/value metadata |

## Decision rules

The optional top-level `decision_rules` setting links a protocol to the
collected rules of its decision records instead of copying those rules into
validator criteria. The value is a path from the project root to the generated
`adr_protocol_rules.yml` file:

```yaml
decision_rules: docs/decisions/adr_protocol_rules.yml
```

The path must be relative, stay inside the project, and end with `.yml` or
`.yaml`; any other value is refused when the protocol is loaded. The file does
not need to exist when the protocol is loaded.

The folder containing the file is the folder of the decision records. At each
use, the rules are collected from the records in that folder, so a generated
file that is behind the records does not mislead a check or a coder. A check
with `decision_shortlist_path` then works with these rules instead of the short
list. Without `decision_rules`, nothing changes and the protocol is written out
exactly as before.

## Integrations

The optional top-level `integrations` list carries shared default targets for a
project. These are useful when the team intends to commit the target with the
repository. A person's own tracker settings, including a site address or
project key, belong in the integrations file in the snodo home
(`~/.snodo/integrations.yml`, or the path named by `integrations_file` in
`config.yml`). For a public repository, keep those values in the user file.
See [Integration targets](configuration.md#integration-targets) for the file
format, its `project_name` field, and the merge rule. Keep credentials in named
credentials or the environment; see
[Integration credentials](configuration.md#integration-credentials).

An orchestrator can inspect integrations and run supported operations through
MCP tools. Mode `tools` lists grant these tools through capabilities:

| MCP tool | Purpose | Granting capabilities |
|----------|---------|-----------------------|
| `integration_list` | Inspect integration contracts, plugins, and configured targets | `edit`, `review`, `read` |
| `integration_run` | Run a supported integration operation, such as tracker sync | `plan`, `queue` |

For example, a mode with `tools: [read, plan]` lets its orchestrator list
integrations and run a tracker sync. A sync runs only when someone or an
orchestrator asks for it. See the tracker setup guides for [Jira](jira-tracker.md), [Notion](notion-tracker.md), and [Linear](linear-tracker.md), and the [GitHub issues intent source](github-issues-source.md) setup guide.

Each target has these fields:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `category` | string | yes | Integration category: `trackers` or `intent_sources` |
| `plugin` | string | yes | Installed integration plugin name |
| `name` | string | no | Instance name (default `default`; letters, digits, `-`, and `_` only) |
| `enabled` | bool | no | Whether the target is enabled (default `true`) |
| `settings` | dict | no | Project-specific settings passed to the plugin (default `{}`) |

The combination of `category`, `plugin`, and `name` must be unique. A plugin can
appear more than once when each target has a different name. A user entry in
the integrations file has the same fields plus a required `project_name`, and
an entry with the same `category`, `plugin`, and `name` replaces the protocol
target as a whole.

The example below shows two shared targets committed to the protocol. Use that
form when the team intends to share the site address and project key, for
example on a private repository. For a public repository, keep those values in
the user integrations file described under
[Integration targets](configuration.md#integration-targets).

```yaml
# Shared defaults for a team that intends to commit them.
integrations:
  - category: trackers
    plugin: jira
    name: product
    settings:
      site: https://example.atlassian.net
      project_key: DEMO
      status_mapping:
        pending: To Do
        in_progress: In Progress
        completed: Done
  - category: trackers
    plugin: jira
    name: platform
    settings:
      site: https://example.atlassian.net
      project_key: PLAT
  - category: trackers
    plugin: notion
    name: product
    settings:
      data_source_id: 01234567-89ab-cdef-0123-456789abcdef
      credentials: notion
  - category: trackers
    plugin: linear
    name: product
    settings:
      team_key: ENG
      credentials: linear
  - category: intent_sources
    plugin: github-issues
    name: product
    settings:
      repository: example/repo
      credentials: github
```

A tracker sync writes a plan item whose title is the plan name and whose description is the plan intent. Each wave item uses the plan name and wave number as its title; its description lists its dependencies and tasks, with a one-line summary for each task. Each task item uses its task number and name as its title and the full task specification as its description, cut when very long. A later sync refreshes the title and description of items it created, so manual edits to either field in the tracker are overwritten by the next sync.

For Jira, `settings.status_mapping` maps Snodo statuses to Jira workflow status names. The default mapping is `pending: To Do`, `in_progress: In Progress`, and `completed: Done`. A mapping you provide replaces the default mapping. Statuses without an entry leave the tracker item where it is. Jira status names must match the project's workflow.

For Notion, `settings.status_mapping` maps Snodo statuses to option names of the `Status` column. The default mapping is `pending: Not started`, `in_progress: In progress`, and `completed: Done`. A mapping you provide replaces the default mapping. Statuses without an entry leave the page where it is. See the [Notion tracker setup guide](notion-tracker.md).

For Linear, `settings.status_mapping` maps Snodo statuses to workflow state names of the team. The default mapping is `pending: Todo`, `in_progress: In Progress`, and `completed: Done`. A mapping you provide replaces the default mapping. Statuses without an entry leave the item where it is. See the [Linear tracker setup guide](linear-tracker.md).

For the GitHub issues source, `settings.repository` is required in `owner/name` form, and `settings.labels` is an optional list of label names. `settings.api_url` defaults to `https://api.github.com`, and `settings.credentials` names an optional credential. See the [GitHub issues intent source setup guide](github-issues-source.md).

---

## Execution configuration

```yaml
execution:
  max_retries: 3
  branch_ttl_days: 7
  branch_prefix: task
  max_recovery_depth: 3
  max_total_fix_attempts: 10
  delivery: push_branch
  prepare_command: "uv sync"
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `max_retries` | int | no | Maximum retries allowed for a pending task after failed attempts (default `3`, range 0–10) |
| `branch_ttl_days` | int | no | Branch lifetime in days (default `7`, range 1–30) |
| `branch_prefix` | string | no | Prefix used for task branches (default `"task"`) |
| `max_recovery_depth` | int | no | Maximum recursive recovery-subtask depth along a task branch (default `3`, range 0–20); modes may override it with `mode.max_recovery_depth` (see `max_recovery_depth_for` below) |
| `max_total_fix_attempts` | int | no | Maximum fix subtasks spawned across the entire task/recovery tree (default `10`, range 1–100) |
| `delivery` | `local_merge`, `push_branch`, `change_request` | no | How completed work is delivered. `local_merge` merges locally; `push_branch` pushes the task branch to `delivery_remote` (default `origin`) without changing the local base branch; `change_request` pushes the branch and opens a change request into the base branch through the configured code-host plugin. Change requests require an installed plugin and its credentials. Push or provider failures leave the task unmerged and the pushed branch intact. Omitted settings preserve the legacy default of leaving work unmerged. |
| `delivery_remote` | string | no | Remote used by `push_branch` (default `origin`). |
| `base_branch` | string | no | Branch name, commit sha, or the reserved word `current` where task work starts and returns. A branch name starts work from that branch. `current` resolves the checked-out branch once at launch and stays fixed for the run. A commit sha starts work from that commit and leaves the result on the plan's integration branch for a manual merge. The base branch launch option overrides this field, which overrides the remote default. Unset uses today's resolution. Empty values, whitespace, and leading dashes are rejected. |
| `auto_merge` | bool | no | Deprecated compatibility setting: `true` maps to `local_merge`; `false` preserves the existing leave-unmerged behavior. Do not set alongside `delivery`. |
| `prepare_command` | string | no | Command executed after worktree setup to prepare environment (e.g. `npm ci`, `uv sync`) |

Security note: `execution.prepare_command` is protocol-authored shell input.
snodo does not sandbox it. Treat it like a `Makefile` target, `package.json`
script, or CI config.

---

## Queue configuration

Queue defaults are optional; protocols without a `queue` section use strict,
one-plan-at-a-time runs.

```yaml
queue:
  non_blocking: false
  parallel_runs: 1
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `non_blocking` | bool | no | Pass over a failed plan and continue with later plans (default `false`) |
| `parallel_runs` | int | no | Maximum plans run at once for a non-blocking queue run; positive integer, default `1`. Read only when `non_blocking` is `true`. |

The protocol's top-level `queue` field defaults to `non_blocking: false` and
`parallel_runs: 1` when omitted.

## Model selection configuration

The optional top-level `model_selection` key configures model selection; omitting it preserves the configured model behavior. It configures the selector (`selector: jev`), objective (`quality`, `success_rate`, `cost`, `speed`, or `balanced`; default `balanced`), activities (`applied_to`: `recon`, `adr`, `acceptance`, `coder`, or `validators`; default empty), and scorer (`off` or `shadow`; default `off`). All five activity names are accepted, but selection currently takes effect only for `recon`, `coder`, and `validators`; `adr` and `acceptance` are accepted but not wired. A project `.snodo/protocol.yml` `model_selection` block replaces the user-level block as a whole; its fields are not merged individually.

## Modules

Modules are optional named scopes, not operational modes. A repository has one
`.snodo` folder, in its top folder. A task may name a module to bound writable
paths and select module-specific tooling and validators.
The CLI accepts `--module` for `snodo run`, `snodo plan run`, and
`snodo plan add-task`; MCP `dispatch_task` and `generate_spec` accept a
`module`. The named module is returned in plan/job status. An omitted module
preserves project-wide task behavior.

```yaml
modules:
  - module_id: "api"
    paths: ["src/api/**"]
    decisions_path: "docs/api-decisions"
    tooling: {test_command: "pytest tests/api"}
    validators: ["security"]
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `module_id` | string | yes | Unique slug-safe module identifier |
| `paths` | list[string] | yes | One or more non-empty repository roots owned by the module |
| `decisions_path` | string or null | no | Decision-record directory; falls back to protocol-level setting |
| `tooling` | dict | no | Per-module tooling; empty falls back to protocol-level tooling |
| `validators` | list[string] | no | Validator IDs applying within this module |

`protected_paths` declares repository-relative paths that the task should not
change. The declarations are shown to CLI coders before they run as guidance;
they are a request, not a sandbox or a write boundary. Snodo checks them after
execution by comparing the task branch with its common ancestor (merge base)
with the base branch. A change to a declared path, including a descendant of a
declared directory, is rejected by the post-execution guard. Changes that came
from the base branch are not counted as task changes merely because the base ref
advanced or moved during a rebase.

`write_allowed_prefixes` separately controls the MCP `write` capability; it
defaults to `[".snodo/"]` and does not grant `write` to any mode by itself.

Mode `tools` entries are logical capability grants, translated by the MCP
server using the mapping below. Unknown grant names do not expose operations;
Snodo warns about them when creating an MCP server, including the mode,
unknown name, and known capability names; `snodo ready` reports the same
warning in its diagnostics. Remove misspelled or obsolete grants.
Grant `write` only to modes that need its `write_file` operation; the default
write path allowlist is `.snodo/`, and it does not stage or commit files.

`snodo serve` without `--mode` serves only the current project mode from
`.snodo/state.json`, falling back to `initial_mode`. Passing `--mode` pins the
server to that mode. In either case, planning tools require the mode's `plan`
capability; read-only diagnostics `survey`, `intake`, and `ready`, plus the
`guide`, remain available in every mode. MCP install creates one explicitly
mode-pinned entry per protocol mode.

### `max_recovery_depth` tradeoff

The recovery depth cap controls how deep the engine recurses when spawning subtasks to fix validator rejections. It is configured at the protocol level (`execution.max_recovery_depth`, default `3`) and can be overridden per mode (`mode.max_recovery_depth`). When a mode is silent (`null`), it inherits the protocol's setting.

- **Established Repositories / Feature Build Modes (`max_recovery_depth: 3`, default)**: When a codebase has a stable, verified build and test harness, validator rejections stem from implementation bugs or criterion mismatches. Legitimate fixes often require 2–3 incremental subtask turns (e.g., fixing the primary implementation, then addressing edge-case test failures). Recovery stall detection (which halts after 2 identical validator verdicts) and `max_total_fix_attempts` prevent runaway loops if non-convergence occurs.
- **Greenfield Setup Modes (`max_recovery_depth: 1`)**: In bootstrap phases like `decide` or `scaffold`, early validator failures are setup or environment faults (unrecorded ADRs, missing lockfiles, an unset placeholder test command) that subtasks cannot fix without human intervention. Setting `max_recovery_depth: 1` on setup modes bounds expenditure to a single recovery attempt, while allowing the downstream `build` mode to use `max_recovery_depth: 3` once the harness is verified.

---

## `Mode`: operational stages

Each mode defines what tools are available, which validators run, and what happens when work is complete. The engine runs single-mode per invocation; cross-mode handoffs are explicit user actions.

```yaml
modes:
  - mode_id: "producer"
    name: "Producer Mode"
    tools:
      - "edit"
      - "dispatch"
    validators:
      - "security"
      - "architecture"
    transitions:
      complete: "reviewer"
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `mode_id` | string | yes | Unique identifier within the protocol |
| `name` | string | yes | Human-readable name |
| `description` | string or null | no | Human-readable mode description |
| `tools` | list[string] | no | Available logical tools — see Tool table below |
| `validators` | list[string] | no | Validator IDs active in this mode |
| `transitions` | dict[string, string] | no | Declarative event→target-mode mappings (documented, not engine-executed) |
| `constraints` | list[Constraint] | no | Mode-specific constraints |
| `coder` | string | no | Registered coder backend: `"litellm"`, `"mock"`, `"openai"`, `"anthropic"`, `"gemini"`, `"opencode"`, `"opencode-cli"`, `"agy"`, `"codex-cli"`, or `"claude-cli"`; `"opencode"` and `"opencode-cli"` are **experimental** — see [Coder backends](#coder-backends) and [docs/coders.md](coders.md) |
| `coder_config` | dict | no | Coder backend configuration |
| `delivery` | `local_merge`, `push_branch`, `change_request` | no | Override protocol-level `execution.delivery` for this mode (default `null`). `change_request` pushes the branch and opens a request through the configured code-host plugin; it requires that plugin and its credentials. Failures leave the task unmerged (and retain a pushed branch). |
| `auto_merge` | bool | no | Deprecated compatibility override: `true` maps to `local_merge`, `false` to leave-unmerged. Do not set alongside `delivery`. |
| `max_recovery_depth` | int | no | Override protocol-level `execution.max_recovery_depth` for this mode (default `null`) |
| `concurrency` | int | no | Per-mode concurrency ceiling (positive integer); absent uses `coder_config.concurrency` if set, otherwise `1` |

`concurrency` is resolved per mode: `mode.concurrency` takes precedence,
then `mode.coder_config.concurrency` is used when present, otherwise the
ceiling is `1`. There is no protocol-level `execution.concurrency` setting.

### Coder backends

snodo supports interchangeable code generation backends declared via `--coder` or a mode's `coder` field:

- **`litellm`** *(default, supported)*: Routes completions via LiteLLM (~100+ providers). The engine writes artifacts via `WorkspaceMCP` and manages commits and per-turn telemetry.
- **`agy`** *(host CLI)*: Shells out to Antigravity CLI (`agy -p`) on the host. Edits files in place and commits to git upon completion.
- **`codex-cli`** *(host CLI)*: Runs `codex exec --json` in `workspace-write` mode using the operator's Codex subscription. Edits files in place and commits to git upon completion.
- **`claude-cli`** *(host CLI)*: Runs Claude Code's `claude -p` with `stream-json` output using the CLI's own login. Edits files in place and commits to git upon completion.
- **`opencode-cli`** *(host CLI, experimental)*: Shells out to host `opencode run`. Edits files in place and commits to git upon completion.
- **`opencode`** *(container, experimental)*: OpenCode server running in Docker over HTTP (`POST /session`, `POST /session/{id}/message`). Edits files in place in the volume-mounted workspace and commits to git upon completion.
- **`mock`** *(supported)*: Deterministic stub for dry runs and testing.

#### Selection Precedence

1. `--mock` / `use_mock_coder=True` option (always returns `'mock'`).
2. `--coder <name>` CLI option on `snodo run` / `snodo plan run`.
3. `coder: <name>` field in the active protocol mode definition.
4. Model prefix mapping (`claude-cli/`, `codex-cli/`, `opencode-cli/`, `opencode/`, `agy/`, `gpt`/`o1`/`o3`, `claude`, `gemini`).
5. Default (`litellm`).

#### Model Role Separation (Judging vs Execution)

- **`-m` / `--model` sets the JUDGING model**: Passing `-m` specifies the model used by LiteLLM for **validators** (pre/post-execute gates) and the **classifier**.
- **External CLI Coders use their own model catalogs**: External CLI tools (`agy`, `codex-cli`, `claude-cli`, `opencode-cli`) use their own CLI configuration and internal catalogs. Non-prefixed model names passed to `-m` are stripped by `SubprocessCoderAdapter._bare_model()` so the CLI uses its own default model.
- **Explicit Coder Model**: To set an external coder's model explicitly while keeping `-m` for validators, use the adapter namespace prefix (e.g. `--model codex-cli/gpt-5-codex`, `--model agy/gemini-2.5-pro`, or `--model opencode-cli/claude-3-7-sonnet`).

#### In-Place Coders & Governance

External in-place coders (`opencode`, `opencode-cli`, `agy`, `codex-cli`, `claude-cli`) inherit `InPlaceCoderAdapter` (`skip_engine_commit = True`, `skip_workspace_write = True`). They write directly to the working tree, snapshot and enforce `.snodo/` mutation boundaries (ADR 027), and commit the result so post-execute validators reviewing `git diff HEAD~1..HEAD` see the exact change (ADR 030).

Per **ADR 034**, the absence of per-turn usage or token metrics for external coders is a stated decision (non-goal), not an attestation gap: token and cost metrics reside in per-job `state.json` telemetry (`snodo meta`), while snodo's audit log attests to governance decisions and verification evidence.

### Tool set restrictions (WF1)

Approval-conferring tools (`approve`, `merge` by default) must appear in at most one mode. If any two modes share an exclusive tool, the protocol fails to load with `WF1Violation`. Non-exclusive tools (e.g. `edit`, `test`) may be shared across modes. This preserves the no-self-approval guarantee — the producer (which holds `edit`) and the reviewer (which holds `approve`/`merge`) can never both hold an approval tool — without requiring total disjointness. The exclusive set is declared via `exclusive_tools` at the protocol root and defaults to `{approve, merge}`; it may be extended but not shrunk.

### Concrete tool mapping

Each logical tool maps to one or more MCP operations:

| Protocol tool | Concrete MCP tools |
|---------------|-------------------|
| `edit` | `read_file`, `list_files`, `list_models`, `resolve_model`, `recon`, `get_recon_status`, `get_recon_results` |
| `write` | `write_file` |
| `decide` | `propose_adjudicate`, `propose_set_model`, `propose_protocol_edit` |
| `dispatch` | `dispatch_task`, `get_job_status`, `list_jobs`, `get_job_logs`, `watch_job`, `retry_job` |
| `test` | `run_tests` |
| `validate` | `run_tests` |
| `review` | `read_file`, `list_files`, `read_diff`, `get_status`, `recon`, `get_recon_status`, `get_recon_results` |
| `approve` | `stage_files`, `commit` |
| `commit` | `stage_files`, `commit` |
| `merge` | `create_branch`, `stage_files`, `commit`, `merge_branch`, `delete_branch` |
| `pr` | `create_change_request`, `read_change_request_diff`, `post_change_request_comment`, `approve_change_request`, `request_change_request_changes`, `merge_change_request`, `read_change_request_discussion`; deprecated aliases: `create_pr`, `read_pr_diff`, `post_review_comment`, `approve_pr`, `reject_pr`, `merge_pr` (provider operations use the neutral change-request contract described in [Code-host providers](extending.md#5-code-host-providers)) |
| `plan` | `decompose`, `generate_spec`, `validate_plan`, `propose_plan`, `get_plan`, `run_plan`, `record_task_status`, `queue_list`, `queue_create`, `queue_move`, `queue_remove`, `queue_validate`, `queue_run` |
| `queue` | `queue_list`, `queue_create`, `queue_move`, `queue_remove`, `queue_validate`, `queue_run` |
| `read` | `read_file`, `list_files` |

`decide` includes `propose_protocol_edit`, which stores a proposal in the
active session's pending decisions without writing `.snodo/protocol.yml`. The
proposal carries edits against the protocol file's etag, a justification and
optional evidence references; the operator applies it, not the agent.
`snodo protocol apply` shows the justification, evidence references and unified
diff at a terminal, asks for confirmation defaulting to no, backs up
`.snodo/protocol.yml` beside the file as `.snodo/protocol.yml.bak-<UTC timestamp>`
(for example `protocol.yml.bak-20260110T000000Z`, with `-1`, `-2` and so on
when that name already exists), and writes the previewed text with the etag
check; stale or invalid proposals write nothing. `snodo authorize` does not
handle protocol proposals and refuses them in favor of `snodo protocol apply`.
`snodo protocol analyze` is read-only and reports validator verdicts, halts,
first-pass outcomes, review outcomes and model usage for time-based cohorts
between saved protocol backups, as text or with `--json`; it writes nothing and
does not apply proposals.

For dispatched jobs, suggest the cloud live view at the configured cloud
liveness/app URL with `?task_ref=<task_ref>` when cloud sync is configured and
the job has a task reference; it shows task status and progress. Always suggest
`snodo logs <job_id> --watch` for live output. The MCP Apps panel is optional
and only some hosts render it; other clients receive a plain-text snapshot.

### Reference modes

Shipped templates define modes suited to their workflows; common roles include:

**Producer mode** — generates code. Typical tools: `edit`, `dispatch`, `test`, `validate`. Validators check security, architecture, conventions before execution.

**Reviewer mode** — reviews and integrates. Typical tools: `review`, `approve`, `merge`, `pr`. Validators re-check security at review time.

**Planner mode** — decomposes and manages work plans. Typical tool: `plan`, which grants decomposition, spec generation, plan lifecycle, task status, and queue operations. Validators check intent clarity, scope, and completeness.

Shipped templates grant these capabilities to match their workflows. `solo`
gives its producer mode the complete single-operator loop, including plan and
queue control plus `.snodo/`-confined `write_file`. `team` gives plan/queue
control and `.snodo/`-confined writing to its separate planner mode, while
reviewer retains approval and merge. `2+n` gives its producer plan/queue
control and `.snodo/`-confined writing, with reviewer-only approval and merge.
The greenfield template has a planning mode with the same confined authoring
surface. See the shipped YAML files for each complete grant set.

---

## `Role` — participant identity

```yaml
roles:
  - role_id: "lead"
    name: "Tech Lead"
    permissions: ["review", "approve"]
    responsibilities: ["architecture decisions", "code review"]
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `role_id` | string | yes | Unique role identifier |
| `name` | string | yes | Human-readable name |
| `permissions` | list[string] | no | Allowed actions |
| `responsibilities` | list[string] | no | Expected duties |

Roles declare intent; the engine does not enforce role-based access at runtime. They are reference documentation for protocols with human-in-the-loop participants.

---

## `Validator` — evaluation gate

```yaml
validators:
  - validator_id: "security"
    validator_type: "security"
    evaluation_phase: "pre_execute"
    criteria:
      - "Check for SQL injection"
      - "Validate input sanitization"
    severity_cap: "blocker"
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `validator_id` | string | yes | Unique identifier |
| `validator_type` | string | yes | Backend type: `"security"`, `"architecture"`, `"quality"`, `"conventions"`, `"planning"`, `"protocol"`, or custom |
| `evaluation_phase` | string | no | When to run: `"pre_execute"`, `"post_execute"`, `"mode_transition"` (default `"pre_execute"`) |
| `criteria` | list[string] | no | Prompts for LLM-backed validators; ignored by non-LLM backends |
| `constraints` | list[Constraint] | no | Additional predicate constraints |
| `tooling` | dict | no | Backend tooling configuration (e.g. `test_command` for the quality validator) |
| `severity_cap` | string | no | Maximum severity this validator can emit, and whether its blockers can go back to the coder: `"warn"` caps a blocker to an advisory warning; `"blocker"` keeps full power and makes a post-execute blocker recoverable; absent keeps full power and ends the task at the first blocker. See [Severity cap and recovery](#severity-cap-and-recovery). |
| `scope` | `"task"` or `"wave"` | no | Unit judged (default `"task"`); wave scope is valid only for `pre_execute` |
| `tools` | list[string] | no | Read-only tool allowlist; empty means no tool access |
| `check_tool_access` | bool | no | When true, refuse rather than pass criteria requiring a capability outside the validator's declared tools (default `false`) |
| `model` | string or null | no | Validator-specific LLM model override; otherwise falls back to coder model / `default_model` |
| `max_tool_turns` | int or null | no | Read-tool-loop turn budget override (1–200); otherwise uses configured `llm.validator.max_tool_turns` |
| `decision_shortlist_path` | string or null | no | Directory of decision records to rank; opt-in only. The check also gets the titles and statuses of all other records in the directory, with their paths. A check with a short list opens at most 16 different records of this directory; further reads of other records are refused and the judge is asked for its verdict. Other files, `list_files` and `summarize_directory` are not counted. When the protocol sets `decision_rules`, a check before the work first asks which rules the ticket touches, then judges with all collected rules and the full text of the records of those rules (at most five) in place of the short list and the titles; it can still read files, the bound of 16 opened records still holds, and the records given in the prompt do not count. A missing or out-of-date rules file is noted once in the check progress, naming `snodo adr rules`, and the check uses the records |
| `decision_shortlist_limit` | int or null | no | Maximum shortlist size (1–100); used with `decision_shortlist_path` |
| `validator_tools` | list | no | Opt this LLM validator into plugin-provided tools by name, optionally `{name: ..., options: {...}}`; absent or empty preserves current behavior. Tool availability is resolved at runtime. |
| `judges_spec` | bool | no | Whether critique is about spec wording and may feed the spec-authoring rewriter (default `false`) |

A validator marked `judges_spec` is not asked when a finished change is judged (`snodo validate --pr` or `--base`/`--head`), because a change has no ticket text.

Security note: `tooling.test_command` (used by the `quality` validator) is
protocol-authored shell input. snodo does not sandbox it. Treat it like a
`Makefile` target, `package.json` script, or CI config.

When a quality test command fails in a job, its result names a project-relative
file in `.snodo/jobs/<job-id>/` containing its stdout and stderr. The filename
identifies the check and round; the file is owner-readable only and is removed
with the job folder. Output over 5 MiB retains the beginning and end with an
omission notice. The file stays local: its contents are not added to cloud
payloads, audit records, or model prompts. Existing shortened failure evidence
continues to be used as before. If there is no job folder or writing fails,
the check behaves as before.

Every shipped template sets a `test_command` default that runs on any POSIX
shell and exits zero, so a project with no test framework yet can always run.
Auto-detection (marker files) and `snodo init --test-command` take precedence
over the default; when the default itself runs, the quality validator records
audit outcome `no_tests` — it states that no tests were executed rather than
claiming a pass (Fixes #215).

A protocol with no quality-type validator runs as a plain agent loop and may
merge without verification evidence; snodo prints an ungated notice and warns
rather than blocking the merge. If a quality validator is declared, merge still
requires passing or `no_tests` verification for the exact commit. For a gated
merge, the passing quality verification must be for the commit being delivered
and recorded for the task or one of its own recovery sub-tasks. A verification
for a different commit or a different task does not count.

### Validator types

| Type | Backend | What it does |
|------|---------|-------------|
| `security` | LLM | Reviews task spec against security criteria |
| `architecture` | LLM | Reviews task spec against design criteria |
| `conventions` | LLM | Reviews against naming/file/doc conventions |
| `planning` | LLM | Reviews plan intents against planning criteria |
| `performance` | LLM | Reviews performance criteria |
| `testing` | LLM | Reviews testing criteria |
| `protocol` | LLM | Checks whether work belongs in the current mode |
| `quality` | subprocess | Runs the repo's test suite (auto-detects test command) |
| `acceptance` | built-in | Judges produced artifacts against task acceptance criteria |
| `review` | built-in | Checks the finished ticket for missing parts and, first round only, faults; flags promised new files that are missing |
| custom | your code | Register any string via the ValidatorRegistry |

### The review check

The `review` type runs after the code and after the test results it waits for,
like acceptance. It asks one model one fixed question about the finished
ticket. In the first round a missing part of the ticket and at most three
checked faults in the change each return a blocker; the faults are advice for
the coder, who fixes what is true or explains in the closing report why not. A
later repair round asks only whether the ticket is complete, so a finding never
blocks after the first round. A new file the ticket promised and that does not
exist is a missing part in every round, found without a model. When a test
check failed the review does not ask a model. With
`severity_cap: "blocker"` a blocker goes back to the coder in a repair round.
See [ADR 086](decisions/086-a-review-checks-the-finished-ticket.md).

```yaml
validators:
  - validator_id: "review"
    validator_type: "review"
    evaluation_phase: "post_execute"
    tools: ["read_file", "list_files"]
    max_tool_turns: 12
    severity_cap: "blocker"
```

The acceptance check stays available for projects that have it, and a protocol
may have both checks.

### Severity

Every validator result carries one of three severities, ordered `pass < warn < blocker`:

| Severity | Meaning | Effect on execution |
|----------|---------|-------------------|
| `pass` | No issues found | Counts toward policy threshold |
| `warn` | Advisory concern | A genuine warning withholds approval — it does NOT count toward policy threshold. A warning lowered from blocker by `severity_cap: "warn"` is advisory and does not break unanimity; it is logged when the policy proceeds. |
| `blocker` | Critical issue | Overrides every policy threshold unconditionally (INV3). Ends the task at once unless the validator sets `severity_cap: "blocker"`, in which case a post-execute blocker can go back to the coder for recovery. |

### Severity cap and recovery

`severity_cap` has three forms. Each decides what happens to a blocker from
that validator.

| `severity_cap` | A blocker from this validator becomes | What happens after a blocker |
|----------------|--------------------------------------|------------------------------|
| `"warn"` | `warn` | It never halts the task. A warning lowered from a blocker by this cap is advisory under every disagreement policy: it is logged and execution proceeds. A `warn` the validator emits directly is a genuine warning and follows the normal policy rules. |
| `"blocker"` | `blocker` | In post-execute validation, the blocker is recoverable: a recovery subtask goes back to the coder with the failure, up to `max_recovery_depth` attempts (or the mode's override), within the shared fix-attempt and stall limits. If the work still fails after those attempts, the task ends with `recovery_exhausted`. |
| absent | `blocker` | The task ends at once with no recovery attempt. |

Validator errors are terminal regardless of the cap: they halt as
`validator_error` and are not sent back for recovery. Pre-execute blockers halt
without recovery in every case.

### A judge is made to decide

A validator returns a verdict: `pass`, `warn`, or `blocker`. There is no
fourth thing it can return.

At the boundary of its tool budget a judge is asked for a verdict and given no
way to keep reading — the final turn offers `submit_verdict` alone, and the
read tools are withdrawn. A verdict reached on incomplete reading is a real
verdict: `warn` exists for exactly that, and a `warn` escalating to a human is
the flow working, not failing. The judge is told to say in its justification
that its view was partial.

A judge that still returns nothing — prose, an empty reply, or a read tool call
on the final turn — is an error. It takes the path errors already take:
fail-closed. An engine that cannot get a verdict out of its quorum must not
proceed, and nothing new is added to express this. The record of what a failing
judge examined travels on the error result (`examined`), so a human can still
see how far the inspection got.

### The halt payload records the attempts, not only the result

The halt payload's `validator_results` are the final verdicts. Alongside them,
`attempts` states how the task got there, so a clean pass and a hard-won one are
distinguishable without reading the logs:

| Field | Meaning |
|-------|---------|
| `attempts.total` | How many judged attempts the task took (root + recovery subtasks) |
| `attempts.coder_dispatches` | How many coder runs the chain cost |
| `attempts.history` | `{attempt, outcome}` per attempt, most recent `_MAX_ATTEMPT_HISTORY` entries |
| `attempts.omitted` | Count dropped from the front of a truncated `history` |

Each `outcome` is one of `passed`, `warned`, `blocked`, or `error` — canonical
tokens, not prose, so payloads aggregate across projects. A task that passed
first time reports one attempt. The pre-execute `pre_validation` verdicts feed
the outcome only when a task halted before execution. Halt types and
`validator_results` are unchanged: `attempts` is the history that precedes them.

---

## `DisagreementPolicy` — validator consensus

Four policies determine how validator results combine into a proceed/block decision. All threshold on `pass_count` only. A genuine `warn` withholds approval, including under unanimous; a warning lowered from blocker by `severity_cap: "warn"` is advisory and does not break unanimity. Majority behavior is unchanged: it thresholds on passes as before.

```yaml
disagreement_policy: "majority"
```

| Policy | Rule | When used |
|--------|------|-----------|
| `"unanimous"` | Every validator must pass or return a warning lowered from blocker by `severity_cap: "warn"` | Every validator must approve; genuine warnings withhold approval — critical systems |
| `"majority"` | `pass_count > total_count / 2.0` | >50% approval — team workflow |
| `"quorum"` | `pass_count >= total_count * 0.67` | Configurable 2/3 threshold |
| `"any"` | `pass_count >= 1` | At least one approval — permissive front-end |

The threshold is evaluated **per phase**, and `total_count` is the number of
validators that ran in that phase. Under `"unanimous"` a phase with exactly one
validator is therefore an **unopposed veto**: that validator alone decides
whether the phase passes. This is worth noticing for `post_execute` — the phase
that reviews completed work — because `quality` and `acceptance` both run there
in the shipped templates, and a single post-execute validator under unanimous
can block every task on operational noise (a flaky test, a tool outage) with no
second opinion. The verifier warns at load time when a protocol has exactly one
`post_execute` validator under `"unanimous"`; either add a second post-execute
judge or choose a different policy.

**INV3**: `blocker_count > 0` halts execution **before** any policy logic runs. A single blocker overrides every policy — by design. This is the structural guarantee that no critical defect can be voted down.

### Actions

| Action | When |
|--------|------|
| `PROCEED` | Policy threshold met, zero warns |
| `PROCEED_WITH_LOG` | Policy threshold met, one or more warns present |
| `ESCALATE` | Policy threshold not met, no blockers — requires human resolution |
| `HALT` | One or more blockers present (INV3 override) |

When ESCALATE fires, the task is blocked and a structured payload is emitted. Use `snodo authorize <task_id>` to review and sign the pending decision. The engine tracks the decision in the session checkpoint and takes the declared action on resume.

---

## `Constraint` — predicate-enforced rules

```yaml
global_constraints:
  - constraint_id: "files_in_scope"
    description: "Modified files must be within project scope"
    predicate: "files_in_scope"
    params:
      scope_paths: ["src/**", "tests/**"]
    severity: "blocker"
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `constraint_id` | string | yes | Unique identifier |
| `description` | string | yes | Human-readable description |
| `expression` | string | no | Boolean expression (legacy; documentation-only when predicate is set) |
| `predicate` | string | no | Registered predicate name to evaluate |
| `params` | dict | no | Parameters passed to the predicate |
| `severity` | string | no | `"pass"`, `"warn"`, or `"blocker"` (default `"blocker"`) |

Constraints can be placed at three levels:
- `global_constraints` — enforced on every task
- `mode.constraints` — enforced only in that mode
- `validator.constraints` — enforced by that validator

Shipped predicates: `files_in_scope`, `tests_exist_for_modified`, `no_secrets_in_diff`. Custom predicates can be registered via the PredicateRegistry API.

A task scoped to a module (ADR 041) is bounded by that module's declared `paths`
instead of `scope_paths` — writes outside the module fail the constraint even
when the protocol scope covers the repository. Unscoped tasks are judged against
`scope_paths` unchanged, and module scope never restricts reads.

---

## Token

The engine issues a JWT validation token when the policy threshold is met with no blockers, verifies it at the execute boundary, and consumes it there — single-use per task, expiring at the configured TTL (default 600 seconds). This discipline lives in the engine loop, not at the MCP tool surface: `validate_task` on the MCP path runs the same pre-execute quorum and records the token that the next `dispatch_task` consumes as the audit link, but no MCP tool call is refused for want of a token the caller holds (ADR 047).

Configure in `~/.snodo/config.yml`:
```yaml
engine:
  token_ttl_seconds: 600
```

Or in code via `TokenIssuer(ttl_seconds=...)`.

---

## Well-formedness — WF1 through WF5

Every protocol is verified at load time. A violation raises a `ProtocolWellFormednessError` with a list of specific failures. The protocol will not load if any check fails.

| Check | Enforces |
|-------|----------|
| **WF1** — Mode Separation | Approval-conferring tools (`approve`, `merge` by default) must be exclusive to one mode. Non-exclusive tools may be shared. |
| **WF2** — Role Uniqueness | Role IDs must be unique across the protocol. |
| **WF3** — Validator Coverage | Every validator referenced by a mode must exist in the `validators` list. The `initial_mode` must exist. Any mode with `dispatch` must have at least one `pre_execute` validator. |
| **WF4** — Policy Completeness | Disagreement policy must match the validator count: unanimous needs ≥1, majority needs ≥2, quorum warns at <3. |
| **WF5** — Constraint Consistency | Constraint IDs must be unique. Predicate names, if set, must be registered. |

---

## Templates

The template registry is derived from the YAML files in `snodo/protocols/templates/` — adding a template file is sufficient to make it selectable. Shipped templates:

| Template | Modes | Signature |
|----------|-------|-----------|
| `solo` | producer only | Single-coder, no reviewer handoff |
| `team` | producer → reviewer → planner | Two-stage with separate approval authority |
| `2+n` | producer → reviewer | Paper's reference config with predicate constraints (`files_in_scope`, `tests_exist_for_modified`, `no_secrets_in_diff`) |
| `intent` | producer | Intent-driven; warn-only spec validators |
| `bugfix-surgeon` | producer | Bug-fix flow with post-execute review gate |
| `feature-warden` | producer | Feature flow with scope guard |
| `greenfield` | decide → scaffold → build | Phased greenfield build with per-phase exit gates |
| `product` | producer | Product Markdown with role-specific validation and change-request delivery |
| `design` | producer | Design briefs, UX specifications, UI copy, and component specifications |
| `docs` | producer | Technical documentation with accuracy, example, and link checks |
| `research` | producer | Evidence-led Markdown reports and decision memos |

Use `snodo init --template <name>` to start from a template, or run `snodo init` to choose from the interactive menu.
See [templates for product, design, docs, and research](non-engineering-roles.md) for their deliverables and review flow.

## Joining a project

When you clone a repository that tracks `.snodo/protocol.yml`, the project is already set up: run `snodo start` or `snodo run "your task description"`, and use `snodo init --project-id <id>` only to give the clone its own identity without changing the rules. Running `snodo init` without `--force` leaves the tracked protocol untouched, while `snodo init --force` replaces the rules.

The review looks for faults in the first round in which it is asked, even if earlier rounds failed tests. In subsequent reviews it checks only for missing parts.
