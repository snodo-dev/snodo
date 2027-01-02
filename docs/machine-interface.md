# Machine interface

Snodo's first committed machine interface (ADR 022). This is a **contract**, not
a convenience: field names and exit codes are stable, and a breaking change
bumps the schema version so a consumer can detect it before parsing.

## Conventions

- `--json` is **additive**. Human output is unchanged; `--json` only changes
  what is written to stdout.
- The delayed CLI wave indicator writes only to stderr; it does not add output
  to stdout or contaminate a `--json` document.
- Every `--json` command writes a **single JSON object** to stdout. Errors are
  emitted to stdout as that object, so stdout is always one parseable document.
- Every payload carries a `schema` field of the form `snodo.<command>.v<N>`.
  A consumer must check this field first; a mismatch means the payload shape
  changed and the consumer should refuse to parse rather than misread it.
- Field names are asserted by the test suite. A rename fails the suite rather
  than a downstream consumer.

## Commands

### `snodo tracker sync <plan> [--tracker PLUGIN[:NAME]] [--dry-run] --json`

Schema: `snodo.tracker_sync.v2`. With `--json`, the success payload contains
`schema`, `ok`, `plan`, `dry_run`, and `results`. Each entry in `results`
contains `plugin`, `name`, `ok`, `result`, and optional `error`; the CLI also
prints its target identity (for example, `memory:primary`) in human-readable
output. A target `result` contains `created`, `updated`, `unchanged`, `failed`,
`failures` (entries with `item` and `error`), and `epic_url`. If the command
cannot run, its error payload contains `schema`, `ok`, `error`, and `plan`.
Without `--tracker`, all enabled targets run; a plugin name selects that
plugin's enabled targets, and `plugin:name` selects one target. The overall
`ok` is false, and the exit status is non-zero, if any target fails or no
target can run. Dry-runs do not create tracker mapping files. Credentials and
configured settings are never included, and failure messages are redacted.


### `snodo integration list --json`

Schema: `snodo.integrations.v1`. The payload contains `schema`, `ok`, `categories` (each with its operations), `plugins` (including declared operations and status), `targets` (plugin, name, enabled, and settings key names only), and `problems` (including missing or failed plugins). Settings values are never emitted.

### `snodo plugin list --json`

Schema: `snodo.plugins.v1`. The payload contains `schema`, `ok`, `groups` (entry-point group names mapped to plugin arrays with `name`, `status`, and optional `error`, `distribution`, and `version`), and `not_installed` (catalogue entries with `name`, `distribution`, `group`, `description`, `bundled`, and `install_command`). `--group` filters both collections. A plugin that is not loaded appears only in `not_installed`, never as a plugin status.


### `snodo config validate --json`

Schema: `snodo.config.validate.v1`. Emits `{schema, ok, findings}`; each
finding contains `path`, `section`, `message`, and `hint`. Secret values are
never included. Exit code is 0 for valid configuration and 1 when findings
are present.

### `snodo status --json`

Schema: `snodo.status.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.status.v1` |
| `ok` | bool | always `true` on success |
| `project_root` | string | absolute project root |
| `protocol` | object | `{id, name}` from `protocol.yml` |
| `mode` | string \| null | active mode id, or `null` |
| `active_session` | string \| null | active session id, or `null` |
| `last_run` | object \| null | `{session_id, mode, updated_at, outcome}` |

### `snodo mode show --json`

Schema: `snodo.mode.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.mode.v1` |
| `ok` | bool | always `true` |
| `mode` | string \| null | active mode id, or `null` |
| `name` | string \| null | display name, or `null` |
| `active_session` | string \| null | active session id for this mode |

### `snodo session show <id> --json`

Schema: `snodo.session.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.session.v1` |
| `ok` | bool | `true` on success |
| `session_id` | string | session id |
| `mode` | string | session mode |
| `project_root` | string | project root |
| `project_id` | string | project identity |
| `created_at` | string | ISO timestamp |
| `updated_at` | string | ISO timestamp |
| `checkpoint` | object | `{current_task, decisions, memory_summary}` |

### `snodo task show <id> --json`

Schema: `snodo.task.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.task.v1` |
| `ok` | bool | `true` on success |
| `task_id` | string | task id |
| `session_id` | string | session holding the record |
| `mode` | string | session mode |
| `halt` | object \| null | the halt payload, or `null` |
| `failure` | object \| null | the failure context, or `null` |
| `spec` | string \| null | the task spec |
| `runs` | array | task run records, with job, plan/wave, task, start/end, and outcome fields |

For a task that is **still running** (no halt/failure record yet, a live run
record on disk) the command answers `ok: true` with `status: "running"`, null
`halt`/`failure`, and a `watch` field pointing at the live surface rather than
a record. This distinguishes a running task from an unknown one, which keeps
returning the `No record for task <id>` error.

The `halt` payload carries an `attempts` summary alongside the final
`validator_results`: `total`, `coder_dispatches`, and a bounded `history` of
`{attempt, outcome}` entries (ADR 045). A consumer can therefore tell a
first-time pass from a hard-won one, and count coder dispatches, without
parsing prose. The summary is additive to the payload.

### `snodo worktree list --json`

Schema: `snodo.worktree.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.worktree.v1` |
| `ok` | bool | always `true` |
| `project_root` | string | project root |
| `worktrees` | array | `[{task_id, path, age_days}]` |

### `snodo queue remove <plan> --json`

Schema: `snodo.queue.remove.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.queue.remove.v1` |
| `ok` | bool | `true` when the plan was removed |
| `plan` | string | Removed plan name |
| `queue` | string | Queue the plan was removed from |

### `snodo validate <task_spec> [--phase pre_execute|post_execute] [--mode <m>]`

Schema: `snodo.validate.v1`

Runs the phase's validators through the shared engine runner and returns the
validation-outcome result **without running a coder**. The shape mirrors the
engine's halt payload. The engine's canonical vocabulary is five (ADR 015);
`environment_error` is an execution halt, and because this command never
invokes a coder, it is not one of the outcomes returned here.

`--validator <id>` runs only the validator with that ID from the resolved mode
and phase. If the ID is unknown, the command returns an error naming the
requested validator, mode and phase, and lists the available validator IDs for
that mode and phase. `--model <provider/model>` overrides the model used by the
validator(s), taking precedence over protocol-pinned and configured defaults.

Each invocation is judged afresh: `snodo validate` never reads or writes the
verdict cache. These options do not by themselves change the
`snodo.validate.v1` payload or its schema: no field is added, and with
`--validator` the `results` list simply contains that one validator's result.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.validate.v1` |
| `ok` | bool | `true` on success |
| `status` | string | `pass` \| `escalate` \| `blocker` \| `validator_error` |
| `task_id` | string | derived task id |
| `phase` | string | the phase validated |
| `mode` | string | the mode validated |
| `results` | array | `[{validator_id, severity, justification}]` |
| `policy_decision` | object \| null | the policy decision |
| `instruction` | string | follow-up instruction |
| `skipped_validators` | string \| absent | present when judging a change left out validators marked `judges_spec`: one sentence naming them and saying they judge the ticket text, which a change does not have |

The same command accepts `--base <ref> --head <ref>` to validate the git
three-dot diff, or `--pr <number>` to resolve that range through the installed
code-host provider. Ref ranges are resolved locally with git. JSON output and
the exit codes below are identical to task-spec validation. When a change is
judged, validators marked `judges_spec` are not asked because a change has no
ticket text; the sentence naming them is in `skipped_validators` and in the
text output, and they do not appear in `results`. If no validator remains (or `--validator` names a skipped check), the command returns the usual no-validators error with exit code 4, the same sentence is appended to `error`, and the error payload has no `skipped_validators` field.
See [Running Snodo in CI](running-in-ci.md) for GitHub Actions and GitLab CI
examples that use this interface.

### `snodo ready --json`

Schema: `snodo.ready.v3`

The readiness payload adds `extensions`, keyed by entry-point group
(`snodo.providers`, `snodo.validators`, `snodo.validator_tools`,
`snodo.predicates`, `snodo.coders`, `snodo.trackers`).
Each value maps installed entry-point names to `{status, error}` records; group-level discovery failures use the `<discovery>` key.
`status` is `installed` or `failed`, and failed entries include their load
error. The schema version is bumped because this is a payload-shape change.

### `snodo plan list --json`

Schema: `snodo.plan.v1`. Each entry in `plans` contains the plan listing facts;
`intent_ref` is included only when the plan declares one.

### `snodo survey --json`

Schema: `snodo.survey.v1`

Reports one repository in one of two shapes, depending on whether a protocol
already exists. The `analysis` object is the same in both; `analysis.drift` is
present **only** for a repository that already has a protocol.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.survey.v1` |
| `ok` | bool | `true` on success |
| `project_root` | string | absolute project root |
| `project_id` | string | project identity |
| `scope` | string | `remote` \| `local` \| `override` |
| `display_name` | string | repository directory name |
| `analysis` | object | discovered modules, languages, tooling, decision records, test command, findings, agent judgements and the judgements not made |
| `analysis.drift` | object | **governed repositories only** — what the protocol claims against what the code shows |

`analysis.drift`:

| Field | Type | Meaning |
|-------|------|---------|
| `protocol_id` | string | the protocol surveyed |
| `uses_modules` | bool | whether the protocol declares `modules:` at all |
| `shape` | string | which shape the report is reading, in prose |
| `summary` | string | one-line account of what was weighed |
| `checks_made` | int | comparisons that were actually carried out (agreements + divergences) |
| `has_divergences` | bool | whether any comparison diverged |
| `agreements` | array | `[{check, statement, subject, evidence}]` — comparisons that agreed |
| `divergences` | array | `[{check, subject, claim, observation, evidence}]` — where the two differ; `claim` restates the protocol, `observation` restates the code, and neither names a fault |
| `not_compared` | array | `[{check, reason}]` — comparisons this protocol's shape does not support, and why |

`check` is one of `protocol-module-paths`, `module-coverage`,
`decision-records`, `test-commands`, `validator-tooling`. A protocol that
declares no modules (the common shape) gets no module-level comparisons at all:
the three module checks appear in `not_compared` with their reason, and no
discovered boundary is reported as ungoverned.

`snodo survey` **exits 0 whenever it produced a report**, including a report
that found drift: a comparison that diverged is a true observation, not a
judgement that either side is at fault, and survey adjudicates nothing. A
caller distinguishes the outcomes from the payload, not the exit code:

| Situation | Exit | Payload |
|-----------|------|---------|
| ungoverned repository | 0 | `analysis` without a `drift` field |
| governed, no divergence | 0 | `analysis.drift.has_divergences: false` |
| governed, divergence found | 0 | `analysis.drift.has_divergences: true` |
| no git repository, or a protocol that will not load | 4 | `ok: false`, `error` |

Code 4 therefore means "no report was produced" and nothing else. Surveying a
governed repository is not an error state, and `1`/`2`/`3` are validation
outcomes that survey does not emit: survey proposes and reports, it does not
judge work.

### `snodo intake --json`

Schema: `snodo.intake.v1`

Reports the validator criteria `snodo intake` would offer, drawn from the
repository's decision records. It **writes nothing** and prompts for nothing —
a machine can see the proposals, but acceptance stays a human act; the write
path is entered only by the interactive command or an explicit `--accept-all`.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.intake.v1` |
| `ok` | bool | `true` on success |
| `project_root` | string | absolute project root |
| `protocol_id` | string | the protocol the criteria would be added to |
| `proposals` | array | `[{criterion, record_path, record_title, record_section}]` — each new rule and the record it came from |
| `skipped_existing` | integer | number of proposed rules omitted because exact criterion text is already in any validator |
| `written` | bool | always `false` |

`record_path` is a repository-relative citation resolved against the
repository before the proposal is built; a criterion whose record cannot be
found is never proposed. A non-zero exit from `intake --json` means no
proposals could be produced (no git repository, no protocol, or an unloadable
one), and it writes nothing.

### `snodo models --json`

Schema: `snodo.models.v1`

Lists discovered models without the human table. With no `--provider`, the
`models` array is empty and `providers` lists configured providers with usable
credentials. With a provider, `models` contains the discovery records; filters
are applied before the payload is emitted.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.models.v1` |
| `ok` | bool | `true` on success |
| `provider` | string \| null | selected provider, or `null` when listing providers |
| `providers` | array | configured providers when no provider was selected |
| `models` | array | discovered model records, or `[]` when none match |

### `snodo models shadow-report --json`

Schema: `snodo.models.shadow-report.v1`

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.models.shadow-report.v1` |
| `ok` | bool | `true` when the report was produced; `false` on error |
| `activity` | string | reported activity |
| `decisions` | int | total decisions for the activity |
| `agreement_counts` | object | counts for `agree`, `disagree`, `abstain`, and `no_jev` |
| `agreement_rate` | number \| null | agree / (agree + disagree), or `null` without comparisons |
| `abstain_reasons` | object | scorer abstain reason to count |
| `models` | array | sorted model records with `model`, `jev_picks`, and `scorer_picks` |
| `activities` | array | when `--activity` is omitted, per-activity report objects in stable order; always present in that mode |

Without `--activity`, the command reports every activity recorded in the log, including `recon`, `coder`, and `validators` once records exist; top-level fields continue to describe `recon`, and `activities` contains every recorded activity (recon first, then alphabetically), or an empty list. With `--activity <name>`, only that activity is reported and the legacy payload shape is unchanged. The human-readable command follows the same all-activities default. Coder history currently has call counts but no reliable per-model task gate outcome, so scorer quality is unknown and decisions abstain. Exit codes: `0` success, `1` unknown activity. Errors use the same schema with
`ok: false` and an `error` message.

### `snodo models --stats --json`

Schema: `snodo.models-stats.v1`

Returns recorded usage aggregates without the human tables. Raw duration arrays
and call counts remain available so a consumer can choose its own aggregation.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.models-stats.v1` |
| `ok` | bool | `true` when the stats report was produced |
| `project_root` | string \| null | project whose records were read |
| `provider` | string \| null | provider filter, if supplied |
| `total_jobs` | int | jobs found in the project |
| `models` | object | model id to usage record, including calls, token totals, durations, costs and roles |
| `coders` | object | coder id to job totals and durations |

### `snodo models --benchmark-run --validator <id> --model <m> --json`

Schema: `snodo.models-validator-compare.v1`

Replays one recorded validator with the selected model. `baseline` is the
recorded verdict and `candidate` is the new verdict; the comparison fields make
the result and usage measurements convenient to consume. Direction is scored
from severity only (`better`, `worse`, or `same`); justification and metrics do
not affect it. None of the metric pairs are scored. A missing metric is
represented by `null`, including `difference` when either side is missing.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.models-validator-compare.v1` |
| `validator_id` | string | selected validator ID |
| `baseline` | object | recorded validator result |
| `candidate` | object | newly replayed validator result |
| `baseline_severity` | string | normalized recorded severity |
| `candidate_severity` | string | normalized replay severity |
| `direction` | string | `better`, `worse`, or `same`, based only on severity ranking |
| `justification_differs` | bool | whether the recorded and replay justifications differ |
| `justifications` | object | `{baseline, candidate}` justification values |
| `metrics` | object | metric pairs for `elapsed_seconds`, `input_tokens`, `output_tokens`, and `cost`; each has `baseline`, `candidate`, and `difference`, all `number \| null` |

### `snodo dashboard --json`

Schema: `snodo.dashboard.v1`

Prints one snapshot of the current project and exits without starting the terminal
or web interface. The option cannot be combined with `--web`, `--port`, or
`--root`. Sections unavailable because their source data could not be read are
`null`; `notes` explains unavailable sections and known omissions. `notes` is
always an array and may be empty.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.dashboard.v1` |
| `generated_at` | string | UTC timestamp when the snapshot was assembled |
| `project` | string | project display name |
| `header` | object \| null | dashboard header state |
| `tiles` | array \| null | dashboard metric tiles |
| `in_flight` | array \| null | plans and tasks currently in progress |
| `waiting` | array \| null | tasks waiting to run |
| `outcomes` | array \| null | recent task outcomes |
| `plans` | array \| null | plan summaries |
| `history` | object \| null | delivery and gate history summaries |
| `notes` | array | explanations of unavailable data or omitted details |

### `snodo requests --json`

Schema: `snodo.requests.v1`

Lists the project's open requests from agents, oldest first, without running
anything. Each entry carries `id`, `text`, `asked_by`, and `asked_at`, plus
optional `command`, `plan`, and `task` when the request has them. Request text
and commands are agent texts; likely credentials such as bearer tokens, API
keys, and webhook URLs are replaced with `[REDACTED]` before output. With no
open requests the payload has an empty `requests` array and exits 0.

`snodo requests --done <id> --json` emits `{schema, ok, ended}` on success. An
unknown id or a call outside a Snodo project returns `{schema, ok: false,
error}` with exit code 1.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.requests.v1` |
| `ok` | bool | `true` when the listing succeeded or the request was ended |
| `requests` | array | open requests, oldest first: `id`, `text`, `asked_by`, `asked_at`, optional `command`, `plan`, `task` |
| `ended` | string | id ended by `--done` (only on `--done --json` success) |
| `error` | string | failure reason (only on error) |

### `snodo logs <id>`: JSON

Schema: `snodo.logs.v1`

JSON is supported for recon IDs (`rec_...`) and job IDs (`j_...`), including plan-run
jobs. Task IDs, unresolved plan names, `--watch`, unknown IDs, and calls outside
a Snodo project return the uniform error object below. Recon payloads have
`kind: "recon"` and agent records; job payloads have `kind: "job"`, raw per-call
usage records, and a `by_role` summary with `role`, `calls`, `input_tokens`,
`output_tokens`, `model_time_seconds`, and `output_tokens_per_second`. Job totals
contain `input_tokens`, `output_tokens`, `model_call_time_seconds`, and `calls`.
A job with no usage has empty `usage` and `by_role` arrays and zero totals. The
command rejects combining `--json` with `--watch`.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.logs.v1` |
| `ok` | bool | `true` when the record was produced |
| `id` | string | recon or job ID |
| `kind` | string | `recon` or `job` |
| `status` | string \| null | persisted recon or job status |
| `elapsed_seconds` | number \| null | wall time between creation and completion (recon) or recorded job elapsed time |
| `agents` | array | recon only: agent records with `agent`, `model`, optional `served_model`, `status`, and raw `usage` records |
| `usage` | array | job only: raw per-call usage records |
| `by_role` | array | job only: role-grouped calls, tokens, model time, and output rate |
| `totals` | object | recon: `input_tokens`, `output_tokens`, `model_call_time_seconds`, `output_tokens_per_second`; job: `input_tokens`, `output_tokens`, `model_call_time_seconds`, `calls` |

### `snodo models --benchmark --json`

Schema: `snodo.models-benchmark.v1`

Runs the same fixed prompt and performs the same measurements as human mode,
but emits one JSON object instead of the intent and report prose. The model may
be selected with `snodo models --benchmark <provider>/<model> --json` or the
equivalent `snodo models --provider <provider> --id <model> --benchmark --json`;
both forms produce this same `snodo.models-benchmark.v1` output. A failed API
call is still a sample, so `attempted_runs` can exceed `succeeded_runs`.
Aggregates in `statistics` cover successful samples only; consumers that need
to combine runs retain the individual `samples`.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.models-benchmark.v1` |
| `ok` | bool | `true` when at least one run succeeded |
| `model` | string | fully qualified model selected for the benchmark |
| `snodo_version` | string | snodo version that produced the result |
| `prompt` | object | `{file, chars, sha256}` identity of the measured prompt |
| `attempted_runs` | int | requested and attempted calls |
| `succeeded_runs` | int | calls that returned a measurement |
| `samples` | array | one `{run, ok, ...metrics}` object per attempt; failures have `error` |
| `statistics` | object | successful-sample-only median and mean for first-token and throughput metrics |
| `sessions` | int (optional) | parallel session count when `--parallel-sessions` is above 1 |

Each successful sample preserves `output_tokens`, `prompt_tokens`,
`counts_basis`, `time_to_first_token`, `wall_seconds`, `decode_tok_per_sec`,
and `overall_tok_per_sec`. When parallel sessions are used, the payload adds
top-level `sessions`, and every sample, successful or failed, also carries
`session` (the 1-based session number) and `sessions` (the session count). In a
multi-model payload, each entry in `models` has this shape and its own
`sessions` field. `--json` without `--benchmark` therefore has the
separate listing or stats schema above; it never mixes those payloads with a
benchmark result.

### `snodo models --compare --json` and `snodo models --benchmark-run --json`

Schema: `snodo.models-compare.v1` for both commands. `--benchmark-run` dispatches
and waits for a candidate, then returns the same comparison payload as
`--compare`; it does not add a second JSON shape. The comparison is against the
stored task baseline.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.models-compare.v1` |
| `ok` | bool | `true` on success |
| `direction` | string | overall score direction: `better`, `worse`, or `same` |
| `delta_score` | number | combined comparison score; positive is better, negative is worse |
| `signals` | object | scored `content`, `validator_outcome`, and `changed_surface` signals, plus unscored `change_size`; details below |
| `models` | object | `{baseline, candidate}` model names; either value may be `null` if unavailable |
| `paths` | object | `{baseline, candidate, overlap}` sorted path arrays |
| `run_metrics` | object | display-only measurements for the baseline and candidate; never included in `delta_score` |
| `plan` | string | compared plan name |
| `task` | string | compared task id |
| `job` | string | candidate job id |
| `baseline` | string | baseline record directory path |
| `candidate_patch_sha256` | string | SHA-256 of the candidate diff text |
| `status` | string | candidate job status |
| `halt_type` | string \| null | candidate halt type/final decision, or `null` when unavailable |
| `reason` | string (optional) | sanitized candidate halt/blocker reason; omitted when unavailable |
| `benchmark` | object (optional) | present when a benchmark branch is available; contains `branch`, `base` (string or `null`), `status`, `halt_type` (string or `null`), and optional sanitized `reason` |

`signals.content` contains `baseline_lines`, `candidate_lines`, `matched_lines`,
`precision`, `recall`, `f1`, `delta`, and `direction`. `signals.validator_outcome`
contains baseline and candidate outcome strings, `delta`, and `direction`.
`signals.changed_surface` contains `baseline_files`, `candidate_files`,
`overlap_files`, `coverage_pct`, `extra_files`, sorted `extra_paths`, `delta`,
and `direction`. These three signals are scored. `signals.change_size` contains
`baseline_lines`, `candidate_lines`, `difference_lines`, `baseline_files`,
`candidate_files`, and `scored: false`; size is reported only, not scored.

`run_metrics.baseline` and `run_metrics.candidate` each contain
`coder_time_seconds`, `elapsed_seconds`, `coder_turns`, `coder_turns_source`,
`coder_input_tokens`, `coder_output_tokens`, `coder_output_tokens_per_second`,
`coder_rate_source`, `validator_input_tokens`, `validator_output_tokens`,
`cost`, and `post_validation_findings`. The findings value is a severity-count
object (`blocker`, `warn`, `escalate`, `pass`, `validator_error`,
`internal_error`) or `null`. The `run_metrics` object also has
`token_comparability_note`. All run metrics are shown only, not scored. A
measurement that is unavailable is represented as JSON `null` in these metrics
(and in nullable model/halt/base fields); optional `reason` and `benchmark`
fields are omitted when unavailable. Numeric zero is a measured value, not a
missing-value marker.

### `snodo review --json`

Schema: `snodo.review.v1`. `snodo review` reads a change from git or a pull
request, asks each chosen model the same review question on its own, joins
findings that describe the same fault, and reports the result as advice. It is
read-only, needs no `.snodo` folder, and leaves the repository unchanged. With
`--json` the report data is one JSON object on stdout; progress stays on
stderr. `--output FILE` writes the Markdown form of the same report.

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | string | `snodo.review.v1` |
| `summary` | string | one-sentence count of findings, models asked and models that failed |
| `advisory` | bool | always `true`; the report is advice |
| `blocks` | bool | always `false`; a review never blocks a merge |
| `advice` | string | the fixed note that says the report advises and does not block |
| `finding_count` | int | number of joined finding groups |
| `shown_finding_count` | int | groups included in the Markdown report |
| `missing_finding_count` | int | groups left out of the Markdown because the report was too long |
| `missing_findings` | int | same count as `missing_finding_count` |
| `models` | array of string | models named by the answers and groups, in order |
| `answered_models` | array of string | models that gave an answer |
| `failed` | array of object | `{model, reason}` for each model that could not answer |
| `unreadable` | array of object | `{model, reason}` for each answer whose findings could not be parsed |
| `groups` | array of object | one entry per fault: `file`, `line` (int or null), `wrong`, `effect`, `models` (array), `model_count`, `of_models`, and `others` (array of `{model, file, line, wrong, effect}`) |
| `seconds` | number | wall-clock seconds for the longest answer, or the measured total |
| `model_seconds` | number | sum of the models' answer times |
| `input_tokens` | int | total input tokens reported by the models |
| `output_tokens` | int | total output tokens reported by the models |
| `tokens` | int | total tokens reported by the models |
| `cost_usd` | number \| null | reported cost, or `null` when no model reported one |
| `cost_reported` | bool | whether a cost was reported |
| `omitted_files` | array of string | changed files whose diff was too large to show the models |
| `diff_truncated` | bool | whether part of the diff was not shown to the models |
| `truncated` | bool | whether findings were left out of the Markdown report |
| `report_truncated` | bool | same as `truncated` |
| `comparison` | object \| null | `{compared, reason}` from the joining call; `null` when no join was attempted |

`snodo review` uses only two exit codes, and neither judges the change:

| Exit code | Situation | Payload |
|-----------|-----------|---------|
| 0 | a review was made: at least one model answered, whatever it found | the report data |
| 4 | no review was made: no change, no API key, not inside a git repository, an unreadable change, or no model answered | `{schema: "snodo.review.v1", ok: false, error}` with the missing variable or next step |

No other exit code is used, so a caller never mistakes a review for a check that
blocks. Only `snodo validate` returns blocking validation codes.

## Exit codes

`snodo validate` (and any command that returns a validation outcome) uses exit
codes that distinguish the validation outcomes, so a caller can branch without
parsing prose:

| Exit code | Outcome |
|-----------|---------|
| 0 | `pass` |
| 1 | `blocker` |
| 2 | `escalate` |
| 3 | `validator_error` |
| 4 | `internal_error` |

No command adds a sixth code. `snodo review` uses only code 0 (a review was
made) and code 4 (no review was made); it never emits the validation
judgement codes 1–3, because a review advises and does not judge the change. `environment_error` is an engine execution halt
(ADR 015), not a validation outcome, so it has no code here. `snodo survey` deliberately uses none of the
judgement codes (1–3): it adjudicates nothing, so a governed repository whose
protocol has diverged from its code exits **0** like any other successful run
and reports the divergence in its payload
(`analysis.drift.has_divergences`). A non-zero exit from survey means no report
was produced at all — see `snodo survey --json` above.

## Error shape

When a `--json` command cannot produce its normal payload (not inside a
project, missing argument, unknown id), it emits a uniform error object and a
non-zero exit code:

```json
{
  "schema": "snodo.<command>.v1",
  "ok": false,
  "error": "human-readable reason"
}
```

## MCP tool reference

MCP tools are exposed according to the active mode's capability grant. The
dispatch surface provides the following task loop:

- `validate_task` takes required `task_id`, with optional `task_spec` and
  `plan_name`. It runs pre-execute validators and reports the quorum outcome
  without running a coder. A passing validation records a single-use token;
  the next `dispatch_task` consumes it as the audit link. The caller does not
  hold a token, and no tool call is refused for lack of one.
- `dispatch_task` takes required `task_spec`, with optional `coding_model` and
  `module`. It returns a job id for background execution. Use `get_job_status`,
  `get_job_logs`, or `watch_job` to follow the job. `list_jobs` returns compact
  rows (id, type, status, timestamps, and available plan/wave/parent/task identity and brief error),
  defaults to 50 rows and caps `limit` at 100. Filter with an exact `status`
  (queued, running, completed, failed, cancelled, or unmerged); `truncated` indicates
  whether more matching rows remain. Specs and logs are available from the detail tools.
- `retry_job` takes required `job_id`. By default it keeps the recorded
  specification and continues from the previous attempt's worktree and changes.
  `fresh_start: true` starts from main instead. `append_spec` adds guidance to
  the existing specification; `revised_spec` replaces it, with the replaced
  specification audited as `spec_replaced` and recoverable.

The read-only project diagnostic tools are always available, independent of
mode capabilities:

- `survey` reports a repository survey. Its optional `agent: true` allows
  configured agent boundary judgements and may call models; the default is a
  deterministic pass without a model call.
- `intake` reports proposed validator criteria and never writes or prompts.
- `ready` reports a project readiness assessment. Optional `mode` filters
  displayed findings; optional `protocol` selects the protocol file (default
  `.snodo/protocol.yml`). It does not append an audit event.
- `protocol_schema` takes no arguments and returns the versioned
  `snodo.protocol.v1` JSON Schema publication also emitted by
  `snodo protocol schema --json`. It does not read or write the project's
  `.snodo/protocol.yml`.

The `pr` capability exposes vendor-neutral change-request tools:
`create_change_request` creates one from `branch`, `title`, and `body`;
`read_change_request_diff` and `read_change_request_discussion` read by
`change_request_id`; `post_change_request_comment` takes that id and `comment`;
`approve_change_request` approves by id;
`request_change_request_changes` takes the id and a `reason`; and
`merge_change_request` merges by id. The older `create_pr`, `read_pr_diff`,
`post_review_comment`, `approve_pr`, `reject_pr`, and `merge_pr` names remain
available as deprecated aliases, respectively.


### `snodo intent record --json`

Schema: `snodo.intent.record.v1`. Emits `{schema, ok, intent}`.

### `snodo intent show --json`

Schema: `snodo.intent.show.v1`. Emits `{schema, ok, intent}`; `intent` carries a `plans` array of `{name, status_counts}` for the plans that name it.

### `snodo intent list --json`

Schema: `snodo.intent.list.v1`. Emits `{schema, ok, intents}` (newest first).

### `get_intent`

The intent record is returned with a `plans` array. Each linked plan contains
its `name` and `status_counts`, derived from that plan's `status.json`. Intent
listing omits this lookup so it remains inexpensive.

The intent object may also include `from_message` as
`{message_id, from_project, from_orchestrator}`. Older intent records do not
have this field. A message may include an optional `plan` reference as
`{plan, task}`; older message records do not have it.
