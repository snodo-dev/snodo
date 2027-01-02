# Command reference

This index matches the Typer command registrations. `snodo <command> --help`
shows each command's argument descriptions and defaults. `--help` is available
on all commands; top-level options are `--version`, `--upgrade`, `--yes`/`-y`,
`--verbose`/`-v`, `--install-completion`, and `--show-completion`.

The top-level help groups commands into **Daily loop** (init, ready, run, recon,
review, status, logs, requests, dashboard), **Work records** (job, task, plan, intent, queue,
meta, worktree), **Governance** (survey, intake, validate, mode, session, audit,
authorize), **Setup** (config, models, cloud, serve, install, uninstall, cache,
protocol, plugins, integration), and **Advanced** (agent). Bare `snodo` shows the project readiness
view and next step (with the wordmark on a terminal); it exits successfully even
when the view includes attention markers. Top-level `snodo --help` also starts
with the wordmark on a terminal. `snodo --version` keeps its version on stdout
and, when a newer release is found on a terminal, prints an update hint to
stderr naming `snodo --upgrade`. The notice uses a cached PyPI lookup refreshed
at most once an hour. Set `SNODO_NO_UPDATE_CHECK=1` to disable the update check;
the notice is also suppressed in CI.

`snodo --upgrade` checks PyPI for the newest stable release at that moment and
says when snodo is already up to date. When a newer release is available, it
shows the installer command and asks for confirmation on a terminal. Use
`snodo --upgrade --yes` (or `-y`) to run the installer without confirmation.
When an upgrade is available and stdin is not a terminal, omitting `--yes`
causes exit status 2 and runs nothing. On Windows, an available upgrade reports
that the installer needs a Unix shell. If the release lookup fails, the command
reports the failure and exits with status 1.

`snodo integration list` shows integration categories and operations, installed plugin operations, and configured targets; missing plugins are flagged. It is read-only and never displays settings values. It is the quickest check that a tracker target and its plugin are in place. `--json` emits `snodo.integrations.v1`.

`snodo plugin list` inventories loaded and failed plugins across entry-point groups, then lists catalogue plugins not loaded with their install command. It works outside a Snodo project; `--group` filters by entry-point group and `--json` emits `snodo.plugins.v1`. Use `snodo plugin install <name>` to install a catalogue plugin (short name or distribution), or `snodo plugin uninstall <name>` to remove one. `install --dry-run` prints the exact command without running it. For uncatalogued packages, use `snodo plugin install --package <distribution>`; Snodo shows the command and asks before running third-party code, while `--yes` skips that confirmation.

## Project, configuration, and services

| Command | Arguments and options |
|---|---|
| `snodo init` | `--template`/`-t`, `--force`/`-f`, `--mode`/`-m`, `--project-id`, `--force-keygen`, `--yes`/`-y`, `--no-input`, `--test-command`/`-c`, `--delivery` |
| `snodo start` | `--again`, `--json` |
| `snodo config show` | — |
| `snodo config add` | asks `API key for <provider>: ` (hidden input) when no key or `--ref` is given; otherwise `<provider> [key]`, `--ref env:NAME\|command:COMMAND`, `--credential`, `--user <user>` |
| `snodo config remove` | `<provider>` |
| `snodo config test` | — |
| `snodo config validate` | `[--json]` |
| `snodo config set` | `<key> <value>` |
| `snodo config get` | `<key>` |
| `snodo config unset` | `<key>` |
| `snodo config pull` | `[--named-config <name>]`, `[--out <file>]`, `[--yes]` |
| `snodo config` (group options) | `--encrypt-provider-keys`, `--notify-test` |
| `snodo mode show` | `--json` |
| `snodo mode change` | `<new_mode>` |
| `snodo session list` | `--mode`, `--project`, `--status` |
| `snodo session show` | `<session_id>`, `--json` |
| `snodo session new` | `--mode`, `--yes`/`-y`, `--force`/`-f` |
| `snodo session switch` | `<session_id>` |
| `snodo session delete` | `<session_id>` |
| `snodo session prune` | `--days` |
| `snodo models shadow-report` | `--activity <name>` (omit to report all recorded activities), `--json` |
| `snodo models` | `--provider`/`-p`, `--provider-list`, `--authenticate`, `--flush`, `--stats`, `--provenance`, `--provenance-limit`, `--check`, `--benchmark[=<provider>/<model>]`, `--benchmark-runs`, `--context-tokens` (repeatable), `--parallel-sessions` (1–10, default 1), `--mixed-sessions`, `--workload`, `--set-baseline`, `--compare`, `--benchmark-run`, `--validator`, `--model`, `--plan`, `--task`/`--task-id`, `--job`, `--json`, `--id`, `--id-contains`, `--max-output-cost`, `--min-output-cost`, `--max-input-cost`, `--min-context`, `--usage-stats`, `--days`, `--role`; `--check` checks Jev when enabled by the project protocol or user config, and reports when Jev is not enabled |
| `snodo cloud connect` | `<api_key>` |
| `snodo cloud discover` | `[<url>]`, `--yes`, `--dry-run`, `--no-browser` |
| `snodo cloud set-base-url` | `<url>`, `--lease-url`, `--liveness-url`, `--models-url`, `--tunnel-api-url`, `--oauth-metadata-url`, `--config-api-url`, `--dry-run` |
| `snodo cloud login` | `--no-browser` |
| `snodo cloud logout` | — |
| `snodo cloud disconnect` | — |
| `snodo cloud status` | — |
| `snodo cloud sync` | `--all`, `--session`, `--force`/`--retry`, `--include-mock` |
| `snodo cloud schema` | `--json` |
| `snodo protocol schema` | `--json` |
| `snodo protocol validate` | `[PATH]`, `--json` |
| `snodo protocol diff` | `[PATH]`, `--template NAME`, `--json` |
| `snodo protocol apply` | — (interactive terminal only) |
| `snodo protocol analyze` | `--json` |
| `snodo install` | `--protocol` |
| `snodo integration list` | `--json` |
| `snodo plugin list` | `--json`, `--group <entry-point-group>` |
| `snodo plugin install` | `<name>` or `--package <distribution>`, `--yes`/`-y`, `--dry-run` |
| `snodo plugin uninstall` | `<name>` |
| `snodo uninstall` | `--mode`, `--all`, `--purge`, `--orphans`, `--yes`/`-y` |

Run `snodo models shadow-report` to report Jev/scorer agreement for every activity in the local shadow log, or add `--activity coder` or `--activity validators` (or another activity) to show just one. Add `--json` for machine-readable output; with no activity filter, the payload includes an `activities` array. A coder activity appears once coder records exist. The scorer abstains until each candidate has at least 10 recorded calls.

`snodo models --provider-list` prints one line for each provider with its name, where its key comes from (the config file, an encrypted key file, an environment variable named with it, a command, a sign-in, or no key needed), and the roles that use it. A provider written in the config with no key is still listed as `no key`, with the unset variable when one is named; known providers absent from the config without a key are omitted. It sends no request, runs no command reference, and never shows a key or command arguments. `--json` emits `snodo.models-provider-list.v1` with `schema`, `ok`, and `providers`; each provider has `name`, `source` (`config_file`, `encrypted_key_file`, `env`, `command`, `sign_in`, `no_key_needed`, or `no_key`), `env_var`, `key_available`, and `roles`. Running `snodo models` without an option keeps its current list and names `--provider-list` in its last line.

For a ChatGPT subscription, configure `auth: chatgpt-oauth` and run `snodo models --provider chatgpt --authenticate` to sign in; see the [ChatGPT provider guide](providers/chatgpt.md).

Benchmark one model by its fully qualified name with `snodo models --benchmark <provider>/<model>`; for example, `snodo models --benchmark openai/gpt-4o`. This is equivalent to `snodo models --provider <provider> --id <model> --benchmark`. The benchmark reports measurements for the selected model; benchmark results can be compared with stored task baselines using `snodo models --compare` (with `--plan` and `--task`). Add repeatable `--context-tokens N` (1,000–1,000,000) to prepend about N tokens of neutral filler and run cold then cache-warm calls for each requested size. Context sizes run in ascending order, with a blank line between sizes. Rows appear as calls finish, so long runs show progress; failed calls print an error to stderr and have no row, while `--json` prints once at the end. A plain benchmark prints a one-row table with `-` in Cache. The table has Context, Cache, TTFT, Decode, and Overall columns, and no memory column because Snodo sees API responses rather than model-server RAM. See [choosing models](choosing-models.md) for field meanings and an example. `--workload adr-judge` benchmarks a scored ADR-judge task. `snodo models --usage-stats [--days N] [--role <role>] [--json]` reports recorded validator usage per route.

`--benchmark` also accepts a comma-separated list of `<provider>/<model>` names. For example, `snodo models --benchmark m5/qwen4,m5/mistral5-nano --context-tokens 32000 --context-tokens 128000` benchmarks two models at two context sizes. Each model runs through all its context sizes (cold then cache-warm for each size) before the next model starts; this keeps a local server's model loaded, so the warm rows stay meaningful. The opening lines state the number of models, sizes, and total calls. With several models the table gains a leading Model column and prints each row as its call finishes. A model that fails to resolve or to answer reports its error, and the run moves on to the next model. Without `--context-tokens`, each model gets one call and one table row. `--benchmark-runs` is ignored when several models are named, and `--workload adr-judge` supports one model. With `--json`, the result is an object with a `models` list holding one entry per model, each shaped like the single model result; the schema version and [machine interface](machine-interface.md) field list for multi-model output will be documented in a follow-up. A single model value works exactly as before.

Add `--parallel-sessions N` (1 to 10, default 1) to run N simultaneous sessions for each model and context size row. Cold text is new from the beginning for every session, size, and command run; each warm call reuses its session’s cold text. For a context size, the cold pass finishes completely before the warm pass starts. Each pass prints one row showing the per-session averages for TTFT, Decode, and Overall, plus `Sess` (sessions that succeeded) and `Total` (combined tokens per second). The measurements describe the endpoint behind the provider as a whole, so a provider that routes requests across several machines is measured together. Without `--mixed-sessions`, models run one after another. With `--mixed-sessions`, all listed models run at the same time, with at most N sessions in flight overall, where N is the `--parallel-sessions` value. `--benchmark-runs` is ignored when sessions or context sizes are used, and `--workload adr-judge` does not support parallel sessions. For example:

```sh
snodo models --benchmark openai/gpt-4o --context-tokens 32000 --parallel-sessions 4
snodo models --benchmark m5/qwen4,m5/mistral5-nano --context-tokens 32000 --parallel-sessions 4 --mixed-sessions
```

Before `snodo models --set-baseline --plan <plan> --task <task>`, the live
plan must be in `.snodo/plans/<plan>/` and have a completed recorded task run
with a recorded change range. The baseline captures that run's model provenance
when available, along with its solution diff, under
`.snodo/baselines/<plan>/<task>/baseline.json` (and `solution.diff`). If usage
was recorded, its summary and coder-turn count are kept in the baseline JSON.

`--benchmark-runs` applies to the fixed-prompt `--benchmark` call: it makes that
many sequential calls, from 1 to 10, and reports the distribution of successful
runs. For a task candidate, run
`snodo models --benchmark-run --plan <plan> --task <task> --model <provider/model>`.
Here `--model` selects the task's coder model; validators use the models
configured in the selected protocol. Each candidate runs from the baseline's
recorded base commit on a disposable `benchmark/<plan>/<task>/<id>` branch and
is never merged. The preflight notice names the baseline and candidate coder
and model and flags a different coder harness. Even if the candidate does not
complete, the comparison reports its status, halt type, and available reason.

Add `--validator <id>` to replay just that validator instead of rerunning the
whole task. It uses the baseline's recorded spec and the commit recorded for
that validator's phase, in a temporary worktree, with `--model` as the
validator's model override. The replay does not use a verdict cache and does not
merge anything. It compares severity using the existing severity ordering,
justification, elapsed time, tokens, and cost; only severity contributes to the
score. `--benchmark-run --validator` requires `--model` (otherwise it errors
with `--benchmark-run requires --model`), and the validator ID must be recorded
in the baseline and defined in the protocol.

Use `snodo models --compare --plan <plan> --task <task>` to compare the latest
matching candidate job with the stored baseline, or specify `--job <job-id>`.
The scored signals are patch content, validator outcome, and changed files.
Change size and the run-metrics block are shown only: coder time, total elapsed
time, coder turns, coder and validator input/output tokens, coder output-token
rate, cost, and post-validation findings. Missing values are `n/a`. Token counts
may not be comparable across different coder harnesses; the output notes this.
For example, a candidate with `status: failed` still appears in the comparison
with its halt type/reason and metrics, but those metrics do not affect the score.
Use `--json` for machine-readable comparison output.

`snodo config set/get` take dotted configuration keys (for example
`llm.coder.max_tokens`). Only the top-level `model`, `engine.*`, and `llm.*`
keys are supported by the setter; edit other settings, including cloud and
notification targets, in `~/.snodo/config.yml`. `snodo config unset <key>`
removes any dotted path or whole section that is present in the file, including
unknown keys left over from an older config, after writing a timestamped
backup beside the file. It keeps comments, order and line endings. See the
[configuration reference](configuration.md). `snodo config pull` fetches
the organisation's default shared config (or `--named-config <name>`) after a
kept backup, keeping the local `cloud` section and `integrations_file`; see
[Pulling a shared config](configuration.md#pulling-a-shared-config). `snodo cloud schema --json`
prints the generated cloud interface schema. `snodo config --notify-test` sends
a test to every valid notification target, regardless of the delivery strategy.
`snodo protocol schema --json` prints the generated, versioned JSON Schema for
protocol authoring without reading the project's protocol file.
`snodo protocol diff` compares `.snodo/protocol.yml` with its recorded shipped
template (or inferred `protocol_id`); `--template NAME` selects a comparison
explicitly. Human-readable output and `--json` separate template/project
validator and mode changes, general settings, and project-local settings. Exit
code 0 means no drift (or a bespoke protocol with no inferred template); code 1
means drift, and code 2 means the protocol/template could not be loaded or
selected. The command is read-only: review the report and adopt changes by
editing `.snodo/protocol.yml` or, when appropriate, running `snodo init --force`.

`snodo protocol apply` reviews the protocol edit proposal an agent stored through
MCP (`propose_protocol_edit`). It prints the justification, evidence references
and unified diff, then asks for confirmation defaulting to no. It has no
non-interactive bypass and refuses to run without a terminal on stdin and
stdout. On yes it backs up `.snodo/protocol.yml` beside the file as
`.snodo/protocol.yml.bak-<UTC timestamp>` (for example
`protocol.yml.bak-20260110T000000Z`, with `-1`, `-2` and so on when that name
already exists), writes the previewed text with the etag check, and consumes
that proposal; stale or invalid proposals write nothing. `snodo authorize` does
not handle protocol proposals; it refuses them and points to this command.

`snodo protocol analyze` is read-only and writes nothing. Its only option is
`--json`. It splits finished tasks into time-based cohorts at saved protocol
backups (not protocol versions); with no saved backup, the project has one
cohort. The text output starts with a compact note giving the count and first
few unassigned task IDs and distinct unmatched review IDs. It then shows a
summary table across cohorts, a validator table for each cohort sorted by
blocker rate, and a small usage table. Validators with fewer than five runs in
a cohort are folded into one `Other` row. Recoveries and escalations per task
are shown as compact decimal values (up to four decimal places). Rates include their counts; a cohort with no
finished tasks shows dashes for unavailable measures. First pass means the
first coder attempt passed or warned. The `--json` output remains
`snodo.protocol_analysis.v1` and carries the complete unassigned-task and
unmatched-review lists. Read the comparison as an association, not proof that a
protocol change caused the difference.

All CLI commands show a delayed wave when silent on an interactive terminal,
for example `[▁▃▅▇▅] testing providers… 1.2s`. It is written only to stderr,
starts after 0.3 seconds, and clears before command output or prompts. Commands
that take over the terminal are excluded: `dashboard` (full-screen UI),
`serve` (long-running server). The indicator is automatically
disabled unless stderr is a terminal, and when
`CI` is set, `NO_COLOR` is present, `TERM=dumb`, or running as the MCP server or
a background job. Set `SNODO_NO_SPINNER=1` to turn it off.

`snodo cloud discover [<url>]` fetches and previews a deployment’s service settings,
then asks before applying them. You can leave out the address to use the Snodo cloud
at https://app.snodo.dev/. At a terminal, Snodo asks
`Do you want to use https://app.snodo.dev/ for discovery? [Y/n]`; press Enter or
answer yes to continue with that address. With no address, `--yes` or `--dry-run`
uses the default address without asking. The apply confirmation still follows.
Use `--yes` to apply without that confirmation or `--dry-run` to preview only.
Services the cloud does not offer are left unset. After applying the settings it
signs you in; use `--no-browser` for the pasted-code flow. When the deployment
offers no sign-in service, it says so and points to `snodo cloud connect <key>`.

`snodo cloud set-base-url <url>` sets `cloud.base_url`, validates the URL and optional service overrides, and prints each resolved service URL with its source. Each service uses its own key, then the base URL where applicable, then its default; models, tunnel, config and OAuth metadata require explicit values when the resolved ingest URL is custom. Use `--dry-run` to inspect without writing. Changing the resolved ingest URL clears stored sign-in and sync refusals while keeping cursors. Restart running `snodo serve` processes to refresh their links. `snodo cloud status` lists each service URL and source, with set options for missing values. See [self-hosted cloud](configuration.md#self-hosted-cloud).

Use `snodo cloud login` to sign in through a browser and enable cloud sync;
`snodo cloud login --no-browser` prints an authorization URL for a browser on
another machine, then prompts for the code shown by the page. Paste either the
code or its complete `code#state` value; the cloud redirect lets a headless
machine finish sign-in without a browser callback reaching its localhost. The
PKCE verifier remains on the machine. OAuth credentials are stored in
`~/.snodo/cloud_oauth.json` (or `$SNODO_HOME/cloud_oauth.json`) and do not
replace the configured API key. If both exist, OAuth takes priority. Run
`snodo cloud connect <api_key>` to store the key and switch to API-key
authentication; this clears any OAuth login and best-effort revokes its refresh
token when the authorization server advertises a revocation endpoint. A failed
or unavailable revocation does not prevent the switch. `snodo cloud logout`
signs out of OAuth while retaining any configured API key.
`snodo cloud disconnect` clears the configured API key and OAuth tokens, and
disables sync. A failed sign-in prints a `Reason:` line with the cause of the
failed step. `snodo cloud status` reports the active authentication method,
OAuth expiry and account details when known, without displaying credential
values.

`snodo install` (and `snodo serve --mcp-install`) detects Claude Desktop,
Claude Code, Cursor, Gemini CLI, GitHub Copilot (VS Code and CLI) and Codex-family clients and installs mode-pinned
MCP entries into each detected user's configuration. It uses Claude Code's
`~/.claude.json`, Cursor's `~/.cursor/mcp.json`, Gemini CLI's
`~/.gemini/settings.json`, and Codex's `~/.codex/config.toml` (or `CODEX_HOME`);
Claude Desktop uses its platform-specific user config. Project-level Cursor,
Gemini CLI and Claude Code files are not selected. Existing unrelated server
entries are preserved, and output identifies updated and undetected clients.

`snodo init` creates `.snodo/protocol.yml` and project state from a shipped
protocol template. `--template` selects a shipped protocol by name: `solo`
(Solo Developer), `team` (Default Snodo), `2+n` (2+N Reference), `intent`
(Intent-Driven), `greenfield` (Greenfield Project), `bugfix-surgeon` (Bug-Fix
Surgeon), `feature-warden` (Feature-Development Warden), `product`, `design`,
`docs`, or `research`; omit it for the interactive picker. See the
[non-engineering role templates](non-engineering-roles.md) guide for deliverables,
validation, and human review.
`--test-command` sets the quality validator's test command when the template
value is empty or a placeholder; otherwise init tries detection from project
marker files and may prompt on an interactive terminal. `--project-id`
overrides detected/configured identity and caches it with override scope.
`--mode` selects the starting mode rather than prompting. `--force-keygen`
regenerates the RS256 signing keypair; without it existing key files are kept.
`--force` permits overwriting an existing
`.snodo/` directory or initializing a git repository of its own that lies inside a Snodo project, but it does not set up a second Snodo in a folder of the same repository. `--yes` and
`--no-input` acknowledge the trusted-repository warning without prompting,
including in non-interactive use.
`--delivery` accepts `local_merge`, `push_branch`, `change_request`, or
`leave_unmerged` (the latter leaves delivery unset for a human to merge). In
interactive init, omitting it prompts with the selected template's delivery
default; `--yes`, `--no-input`, and non-interactive init keep that default.

## Work and planning

| Command | Arguments and options |
|---|---|
| `snodo run` | `[description]`; `--protocol`, `--model`/`-m`, `--coder`, `--mode`, `--module`, `--verbose`, `--mock`, `--plan`/`-p`, `--wave`/`-w`, `--interactive`/`-i`, `--from-pr`, `--background`/`-b`, `--resume`, `--retry`, `--append-spec`, `--replace-spec`, `--retain-worktree`, `--no-isolation`, `--fixture`, `--base-branch` |
| `snodo plan list` | `--json`, `--tree` |
| `snodo plan status` | `<name>` |
| `snodo plan create` | `<description>`, `--name`/`-n`, `--protocol`, `--model`/`-m`, `--mock` |
| `snodo plan validate` | `<name>`, `--json`, `--protocol` |
| `snodo plan run` | `<name>`, `--wave`/`-w`, `--interactive`/`-i`, `--protocol`, `--model`/`-m`, `--coder`, `--mode`, `--module`, `--verbose`, `--mock`, `--retain-worktree`, `--no-isolation`, `--fixture`, `--base-branch` |
| `snodo plan add-task` | `<plan> <task_id>`, `--spec-file` (required), `--parent`, `--replace`, `--module` |
| `snodo plan add-wave` | `<plan> <id>`, `--depends-on` |
| `snodo plan delete` | `<name>`, `--force` |
| `snodo queue create` | `<name>`, `--json` |
| `snodo queue move` | `<plan>`, `--front`, `--before`, `--after`, `--to`, `--json` |
| `snodo queue remove` | `<plan>`, `--json` |
| `snodo queue run` | `[queues]`, `--all`, `--non-blocking`, `--parallel-run`, `--protocol`, `--base-branch`, `--mock` |
| `snodo queue validate` | `[queue]`, `--json` |
| `snodo queue` (group option) | `--json` |
| `snodo validate` | `<task_spec>`, `--phase`, `--protocol`, `--mode`, `--validator`, `--model`, `--base`, `--head`, `--pr`, `--json` |
| `snodo ready` | `--mode`/`-m`, `--protocol`, `--json` |
| `snodo readiness` | `--mode`/`-m`, `--protocol`, `--json` (deprecated alias for `ready`) |
| `snodo recon` | `<query> [paths...]`, `--agents`/`-n` |
| `snodo review` | `--base`, `--head`, `--pr`, repeatable `--model`, `--output`/`--json` |
| `snodo survey` | `--json`, `--agent` |
| `snodo intake` | `--validator`, `--json`, `--accept-all`, `--reject-all`, `--no-input`, `--generate-adr` |
| `snodo adr rules` | `--check`, `--draft`, `--model`, `--accept-all` |
| `snodo adr link` | `--yes`/`-y` |
| `snodo authorize` | `[task_id]`, `--yes`/`-y`, `--reject-all` |

`snodo intake --generate-adr` asks the first configured recon model to propose
decision records for code patterns found in at least three places without a
counterexample. Review and accept or reject each proposal; accepted records are
written with **Proposed** status, not treated as approved decisions. See
[Propose decision records from code](evolving-the-protocol.md#propose-decision-records-from-code).

Decision records are direct Markdown files whose names start with a number or letters followed by a hyphen, underscore, or space and a number (case-insensitive).

A record counts as replaced only when its own status clearly says the whole record is superseded or replaced, or another record says it supersedes or replaces the whole record. Partial or unclear replacements leave the record in force; the command reports excluded files and their reasons.

`snodo adr rules` reads the decision records in the project's decisions folder
and writes the rules of all records in force into `adr_protocol_rules.yml` in
that folder. It prints in one line how many rules from how many records it
wrote, or says that nothing changed, and it lists any record in force that has
no `## Rules` section together with what to add; the file is written either
way. The file is replaced in one step so a reader never sees a partial file.
With `--check`, the command writes nothing: it exits with status 0 when the
file is up to date and no record is missing its section, and with status 1
otherwise, naming what to run or what to add. When there is no decisions
folder, `snodo adr rules` says how to start one and exits with status 0. The
collect and check forms use no model or the network.

With `--draft`, `snodo adr rules` asks the first configured recon model for one
to three short rules for each record in force that has no `## Rules` section.
A truncated answer is retried once with low reasoning effort when supported; an unusable list is retried once with the original settings. Other call failures are not retried.

Use `--model <name>` with `--draft` to choose another model. Before the first call it shows the record count, model, and estimated total input tokens and asks for confirmation; up to three questions are prepared concurrently while suggestions are reviewed in record order. The model
gets the record, the titles, states and existing rules of every other record,
and the records that name this one, and is told that a rule says what holds
today. For each record the person sees its title and the suggested rules and
answers accept, edit, skip or stop. Accepted rules are appended as the last
section of the record, `## Rules`; the rest of the record stays byte for byte
and the file is saved as soon as the rules are accepted. Skip and stop write
nothing for that record; a later start continues with the records that still
have no Rules section. A failed call, or an answer that is not a list of rules,
is named for that record and does not stop the others. At the end the rules
file is made as without `--draft` and the next step `snodo adr link` is named.
`--accept-all` accepts every drafted rule without asking, for scripts; without
a terminal and without `--accept-all`, nothing is written. No MCP tool gets
this command.

`snodo adr link` links the protocol to the collected rules file instead of
copying decision rules into validator criteria. It first collects the rules as
`snodo adr rules` does; when a record in force has no `## Rules` section it
names the record, says what to add, and changes nothing. It shows a unified
diff of `.snodo/protocol.yml` that adds `decision_rules` with the path to
`adr_protocol_rules.yml`, removes only criteria whose trailing source is a
record in the decisions folder, and leaves every other criterion and comment
in place. A validator that judged decisions only with those copies gets
`decision_shortlist_path` for the folder when it has none, and a validator
never ends up without a criterion: when its copies are all removed, one
criterion stays that says a ticket must not break a decision in force.

If an active pre-execution check already has a `decision_shortlist_path`, the
command leaves it in use. Otherwise, it looks for active pre-execution checks
whose criteria mention the decisions folder. It prefers checks whose name or
criteria also mention decisions or ADRs. If more than one check is equally
preferred, it asks which one to use; an invalid answer or no terminal leaves
the protocol unchanged, even with `--yes`. The chosen check gets the folder as
its `decision_shortlist_path`. The command also points out a criterion that asks
to read the whole folder, since the rules make that unnecessary. If no such
check exists, the proposed change adds a decision check to modes that already
have pre-execution checks.

The command validates the proposed protocol and shows the diff before asking
whether to apply it, with No as the answer when only Enter is pressed. After a
yes it backs up the old file, writes the protocol, and names the backup.
`--yes` (`-y`) skips this final confirmation for scripts. Without a terminal
and without `--yes` it shows the diff and writes nothing. A changed protocol
that would not load is never written. When no change is needed, it says so and
changes nothing. No model, network call, or MCP tool is involved.

`--module` names a declared protocol module for a task; it selects that
module's test command and bounds writable paths. Plans with no tasks across all
waves are refused. `snodo plan create` makes an authoring scaffold, not a
generated or runnable plan. A task can be run directly; waves group parallel
tasks, plans order multiple waves, and queues schedule multiple plans. See
[Authoring a plan](authoring-a-plan.md) and the canonical
[queue guide](queues.md).

`--fixture` is used only when `snodo run --plan` is supplied; it is ignored for
a direct `snodo run` task. Candidate benchmark results are compared with a
stored task baseline through `snodo models --compare` (with `--plan` and
`--task`).

`snodo run`, `snodo plan run`, and `snodo queue run` accept `--base-branch`
with a branch name, `current`, or a commit sha. For example:

```bash
snodo run "Fix the login test" --base-branch current
snodo plan run example --base-branch main
snodo queue run default --base-branch "$(git rev-parse HEAD)"
```

See [choosing the base branch](configuration.md#choosing-the-base-branch) for
how the base is resolved and what happens with a commit base.

`snodo queue run` warns before the `Base branch:` line when the main checkout
has uncommitted changes to tracked files, when its branch differs from the
resolved base, or when the disk that holds the worktrees has less than 10 GB
free. The warnings do not stop the run. The low-space warning names the free
space and says that `snodo worktree list` shows old worktrees that can be
removed; when the free space cannot be read, there is no warning or error.

`snodo recon <query> [paths...]` runs read-only codebase exploration, applying
the configured `llm.recon.deadline_seconds` per agent (default 300 seconds) on
the CLI as well as through MCP. At startup it prints a `Per-agent budget:` line
showing the deadline and tool-turn limit, then prints each agent's answer. `--agents`/`-n` requests the
number of agent lanes; if omitted, the configured count is used. Configured
models supply the lanes in order unless Jev recon selection applies. For a
single lane Jev chooses the head of the ordered failover list; for multiple
lanes, without explicit models or agents, Jev ranks the full configured pool
except `luna` and assigns up to N distinct underlying models, keeping the highest-
ranked entry when the same model appears under multiple providers. It prefers
different model families before a second model from one family. If fewer distinct
models are available than requested, fewer agents run and Jev prints a warning.
Explicit choices or Jev abstention use configured order; abstention prints one
warning. Failed model attempts are
reported to stderr. To choose models directly, use repeatable `--model <provider/model>`
(one model per agent) or `--models <provider/model,...>` (a comma-separated
list). For example, `snodo recon "Find the cache implementation" --models
openai/gpt-4o,anthropic/claude-sonnet-4` runs two agents. The number of listed
models determines the number of agents; a model may be repeated. Explicit
models always override configured recon models. `--model`/`--models` cannot be
combined with `--agents`/`-n`, and CLI model lists do not support failover
chains. Without either explicit model option, the configured count and models
are used as described above. See [CLI recon](decompose-and-recon.md#cli-recon).

`snodo review` asks several models what they think about a change and prints
one report with each finding and the number of models that found it. By default
it compares the current branch (HEAD) with the repository's default branch;
`--base` alone compares that ref with HEAD, `--head` alone compares the
default branch with that ref, both name two refs, and `--pr` reads a pull
request through the code-host provider. Repeat `--model <provider/model>` to
choose the models, as for `snodo recon`; without it, the first three configured recon
models are used. While the models work, a terminal shows one line above them
with how many models are asked and the latest clock time the wait can end,
from `llm.recon.deadline_seconds`, then one line for each model renewed in
place: its name, elapsed time, step number and the last file or tool, for
example `m5/mistral5-nano  3 min 20 s  step 6  reading quality.py`. A model
that has ended shows `done` or `no answer` with its time. The lines fit the
terminal's height and width; file names and tool arguments appear on the screen
only and are never stored or sent. Without a terminal, for example in an automatic run, one
plain line is printed when each model starts and one when it ends. This
progress goes to stderr (it is off when `SNODO_NO_SPINNER=1`, and on a terminal
it also follows the wave's `CI`, `NO_COLOR` and `TERM=dumb` switches); the
report and `--json` output stay the same. The report is printed at the end;
`--output FILE` also writes the Markdown to a file and `--json` prints the
report data with schema `snodo.review.v1` (fields are listed in the
[machine interface](machine-interface.md#snodo-review-json)). Each model has at
most 12 steps, and the number of tokens stands at the end of the report.

A review needs no `.snodo` folder and leaves the repository as it was when
cloud sync is off: it reads the change, sends it to the chosen models, and
writes no audit event or cloud payload. It keeps one small, owner-only record
of the review in the `reviews` folder of the snodo home (`~/.snodo/reviews`,
or `$SNODO_HOME/reviews` when `SNODO_HOME` is set), named
`review_<id>.json`. The record starts with the repository folder, the short
base and head commits or the pull request number, the models asked, the
process id, the start time and whether the run is in CI. While a review runs
its status is `running`, and it is updated at most once every two seconds as
each model takes a step, answers or gives up. When it ends its status is
`complete` or `failed`, with the number of findings and each model's steps,
whether it answered, and its input and output tokens; a review stopped with
Ctrl+C or in which no model answered ends as `failed`, and a review that ends
before a model is asked (no change or no key) writes no record. The record
never holds the question, diff, file names, pull request title, findings,
error text or keys. Writing it is best effort, so an unwritable snodo home
does not stop or slow a review, and ended records older than seven days or
beyond the newest 200 are removed as new ones are written.

When `cloud.sync_enabled` is on, the repository is a snodo project, and the
cloud lease advertises interface 16 or later, the review is also reported to
snodo cloud like a recon. Under that gate it writes `recon_started` before the
first question and `recon_completed` at the end to the project audit log,
sends live reports while it runs (showing the review among the recons, with
its models and their progress), and sends one more live report after the end
without the review. The two events carry the review id, `kind` `"review"`, the
short base and head commits or the pull request number, `origin` (`local` or
`ci`), the model names, the finding count and one usage row for each asked
model with its input and output tokens and outcome. A stopped review or one in
which no model answered ends as `failed`; without a session the
`project:<project id>` key is used, as for recons. What never leaves is the
diff, file names, pull request title, findings, question and error texts. Under
a lease below 16, without cloud sync, or in a repository without a project id
nothing is written and nothing is sent. A cloud that does not answer never
slows the review by more than two seconds in all, and never changes its
result, output or exit code.

It is advice, not a check: exit code 0 means a review was made
(at least one model answered), whatever the findings say, and exit code 4 means
no review was made (no change, no key, not inside a repository, or no model
answered). The message names the missing variable or the next step. No other
exit code is used, so a review never looks like a blocking check; only
`snodo validate` blocks. See [ADR 082](decisions/082-a-review-advises-the-protocol-blocks.md).

## Jobs, status, and cleanup

| Command | Arguments and options |
|---|---|
| `snodo status` | `--json` |
| `snodo logs` | `<composite_id>` (job `j_...` or recon `rec_...` ID), `--watch`/`-w`, `--json` (recon/job records only; incompatible with `--watch`), `--token-stats` (print job usage table) |
| `snodo requests` | `--done <id>`, `--json` |
| `snodo meta` | `<composite_id>`, `--json` |
| `snodo job list` | — |
| `snodo job status` | `<job_id>` |
| `snodo job logs` | `<job_id>`, `--stream`/`-s`, `--tail`/`-n`, `--watch`/`-w` |
| `snodo job wait` | `<job_id>`, `--timeout`/`-t` |
| `snodo job cancel` | `<job_id>` |
| `snodo job archive` | `[<job_id>...]`, `--days`, `--yes`/`-y` (for example, `snodo job archive j_abc123`) |
| `snodo job prune` | `--days`, `--yes`/`-y` |
| `snodo job unarchive` | `[<job_id>...]`, `--days`, `--yes`/`-y` (for example, `snodo job unarchive j_abc123`) |
| `snodo job retry` | `<job_id>`, `[description]`, `--replace-spec` |
| `snodo task list` | — |
| `snodo task show` | `<task_id>`, `--diff`, `--max-diff-lines`, `--json` |
| `snodo task abandon` | `<task_id>` |
| `snodo task prune` | `--days`/`--stale-days` |
| `snodo task review` | `<task_id> <verdict>`, `--notes`, `--report`, `--pending`, `--days`, `--json` |
| `snodo task report` | `--days`, `--json` |
| `snodo task complete` | `<task_id>`, `--plan`/`-p`, `--who`/`--by`, `--notes`, `--json` |
| `snodo worktree list` | `--json` |
| `snodo worktree remove` | `<task_id>` |
| `snodo worktree prune` | `--days`, `--force`/`-f`, `--dry-run` |
| `snodo audit verify` | `--json` |
| `snodo cache clear` | `--json` |
| `snodo agent list` | — |
| `snodo agent memory` | `<agent_id>` |
| `snodo agent reset` | `<agent_id>` |
| `snodo agent rotate` | `<agent_id>` |
| `snodo dashboard` | `--web`/`--cli` (default `--cli`), `--port` (web only; default first free port from 44331), repeatable `--root PATH` (web only; project scan root), `--projects PATH,...` (explicit comma-separated project directories for web or CLI), `--json` (print a versioned snapshot; incompatible with web options and `--projects`) |

`snodo job archive` accepts zero or more job IDs. With job IDs it archives those jobs regardless of age; running or queued jobs are refused, and an unknown ID archives nothing in that call. Without job IDs it archives terminal jobs older than `--days`. `snodo job unarchive` also accepts job IDs; with them it restores those jobs regardless of the `--days` window, and without them it restores jobs archived within `--days`. An archived job leaves the dashboard and the usage views until it is restored.

`snodo requests` lists the open requests that orchestrators left for the person through ADR 083, oldest first: who asks, since when, the text, the plan and ticket when present, and the optional command on a line of its own so it can be copied. It states that these are texts of agents and that nothing has been run; the command never runs a request's command. `snodo requests --done <id>` ends a request; an unknown id is an error with exit code 1. With no open request it says so and exits with 0. `--json` emits the `snodo.requests.v1` object; likely credentials in displayed text and commands are redacted. Outside a Snodo project it reports the error like the other commands.

`snodo logs <id> --json` emits the `snodo.logs.v1` object for recon (`rec_...`) and job (`j_...`) IDs, including plan-run jobs resolved as jobs. It cannot be combined with `--watch`; task IDs and unresolved plan names do not have a JSON payload. See the [machine interface page](machine-interface.md#snodo-logs-id-json) for the exact fields.

`snodo dashboard` opens the terminal UI by default. Use `--web` to launch the local web dashboard; pass `--port` to select its port and repeat `--root PATH` to configure project scan roots. `--root` and `--port` are invalid with `--cli`. Use `--projects PATH1,PATH2` to select explicit project directories in either dashboard; paths may use `~`, each directory must contain a `.snodo/` directory, and this option takes the place of `--root` without saving the selection. `--json` instead prints one versioned snapshot; it cannot be combined with `--web`, `--port`, `--root`, or `--projects`.

For a live job, the cloud live view at the configured cloud liveness/app URL
with `?task_ref=<task_ref>` shows task status and progress when cloud sync is
configured and a task reference exists. Use `snodo logs <job_id> --watch` for
the live output stream; `snodo job logs <job_id> --watch` is also available.
`snodo logs <recon_id> --watch` follows a running recon until it is complete or
failed. It shows each agent's progress lines (reads and failovers) as they
happen, then prints each agent's answer once as it arrives. Press Ctrl-C to
detach without stopping the recon. `watch_job` is an optional MCP Apps enhancement and
returns a plain-text snapshot to hosts that do not render Apps. Job
notifications are configured in `~/.snodo/config.yml` and tested with `snodo config --notify-test`, which sends to every configured target regardless of the delivery strategy.
The hidden `snodo notify test` command is deprecated in v0.18.0 and prints a
migration notice; use `snodo config --notify-test` instead. `snodo readiness`
is likewise a deprecated alias for `snodo ready` in v0.18.0.

Use `snodo status` for protocol, active mode/session, and the most recent
session run. Use `snodo ready` for a deterministic, offline check of protocol
well-formedness, repository/worktree viability, required delivery remotes,
model/provider resolution and credential configuration, binaries, and method
scaffolding. Repository protocol/git/scaffolding findings are scored; workstation
credentials and binaries are reported unscored. All checks are offline: it does
not execute command credential references, make model calls, or contact remotes.
`--mode` filters findings, not the whole-protocol score. Use
`snodo task show <task_id> --json` for that task’s run list, or
`snodo task report --json` for aggregate run statistics.
`snodo task list` lists recorded tasks for inspection and management.

`snodo task report --days N` reports human-review acceptance, validator verdict
counts and block rates by phase, and run first-pass/outcome statistics for the
window. Run totals include cost, tokens, duration, and the count of runs without
measured cost. Add `--json` for the same report data in machine-readable form;
empty sections are reported as no data or null rates.
For interpreting these metrics, see [Reading overnight run results](reading-overnight-results.md).

`snodo meta <composite_id>` summarizes a job or task. Job IDs conventionally
start with `j_` and task IDs with `task_`; other values are resolved by checking
the project's job and task record directories. For a task, its Runs table lists
JOB (the job that ran it), PLAN/WAVE (the plan and wave, when present), TASK,
STARTED, ENDED, and OUTCOME. A task run inside a plan wave shows the plan's job
ID. A hand-run task has no job ID, so it does not appear in the table.

`snodo task show <task_id>` also includes a Runs section with the jobs that ran
the task. Its columns are JOB, PLAN/WAVE, TASK, STARTED, ENDED, and OUTCOME;
PLAN/WAVE identifies the plan and wave when available, and the remaining columns
show the run's task ID, start and end times, and outcome. Runs inside a plan wave
show the plan's job ID. A hand-run task has no job ID.

## MCP server

| Command | Arguments and options |
|---|---|
| `snodo serve` | `--protocol`, `--mode`, `--transport`, `--port`, `--tunnel`, `--tunnel-transport`, `--public-url`, `--verbose`, `--auth`, `--delete`, `--hostname`, `--mcp-install`, `--mcp-uninstall`, `--mcp-uninstall-all`, `--mcp-list`, `--purge`, `--orphans`, `--yes`/`-y`, deprecated `--install`, `--uninstall`, `--uninstall-all`, `--project-name` |

The legacy `snodo serve --install`, `--uninstall`, and `--uninstall-all`
options are deprecated in v0.18.0; use `--mcp-install`, `--mcp-uninstall`,
and `--mcp-uninstall-all`, respectively. `--project-name` is also deprecated
in v0.18.0.

`snodo serve --verbose` logs timestamped, redacted and bounded MCP request and
response summaries; authentication refusals identify the failed check. The
server defaults to stdio. `--transport` selects the local MCP server
transport: HTTP transports require `sse` or `streamable-http`.
`--tunnel-transport` selects how a managed tunnel reaches the cloud:
`cloudflare` (the default) uses `cloudflared`; `ws` uses an outbound WebSocket,
currently supports OAuth only, and needs no `cloudflared`. These options are
independent: `--transport` is the local MCP transport, not the tunnel transport.
`--public-url` requests an additional public alias for a WebSocket tunnel; it applies only with
`--tunnel --tunnel-transport ws`. `--tunnel` provisions and starts a managed tunnel. OAuth uses
`https://mcp-auth.snodo.dev`; service-token authentication uses Cloudflare Access
at the saved path, normally `/mcp-st`. `--delete` must
be used with `--tunnel`.
See `snodo serve --help` for tunnel deletion and
MCP client management options for installed Claude Desktop and Codex-family
clients (ChatGPT desktop, Codex CLI, and the IDE extension share
`~/.codex/config.toml`; `CODEX_HOME` can relocate it).

Without `--mode`, the server exposes the current mode from
`.snodo/state.json`, falling back to the protocol's `initial_mode`; `--mode`
pins it to a named mode. It does not combine grants from other modes. The
`--mcp-install` option registers one entry per mode, each started with its
matching `--mode` pin.
Each entry points to the Snodo installation that performed the registration,
using an absolute executable path. Re-run `snodo serve --mcp-install` after
moving or recreating that virtual environment so clients launch the current
installation.
Installation and cleanup update each supported client whose configuration
directory exists: Claude Desktop and the Codex family (ChatGPT desktop, Codex
CLI, and the IDE extension). Codex stores its shared configuration in
`~/.codex/config.toml`, or `$CODEX_HOME/config.toml` when `CODEX_HOME` is set.
Absent clients are skipped; restart each updated client after installing.


Managed tunnels configured with `--auth service-token` expose the saved Access path (normally `/mcp-st`). Clients send `CF-Access-Client-Id` and `CF-Access-Client-Secret`; the server verifies Cloudflare Access assertion `Cf-Access-Jwt-Assertion` before MCP requests reach the handler. Service-token-only tunnels appear offline to cloud dispatch, so connect directly to that URL. OAuth remains at `/mcp`.

### `snodo intent`

Record and inspect local operator intents: `snodo intent record <text> [--issue ISSUE] [--supersedes ID]`, `snodo intent show <id>` (which also lists the plans that name the intent), and `snodo intent list`. Each command accepts `--json`.

`snodo intent pull [--source SELECTOR] [--dry-run] [--limit N] [--json]` pulls open items from the intent sources configured for the project into local intent records. Every enabled `intent_sources` target runs unless a repeatable `--source` selects a plugin (all its targets) or `plugin:name` (one named target), like `--tracker` on `snodo tracker sync`. `--limit` is the maximum number of open items fetched per target, an integer from 1 to 100 (default 50).

Human-readable output reports one block per target with counts of recorded, superseded, unchanged, and failed items, followed by the ids recorded or superseded with their first line of text and any failures. `--dry-run` reports the counts and says that nothing was written: no intent records are created. The exit status is 0 on success and 1 when any target fails or no target can run, with an error that says to configure an intent_sources target in `integrations.yml` and install a plugin with `snodo plugin install`. `--json` emits `snodo.intent.pull.v1` with `schema`, `ok`, `dry_run`, and per-target `results` (or `schema`, `ok`, and `error` for a whole-command error); see [machine interface](machine-interface.md).

`snodo models shadow-report [--activity <name>]` summarizes Jev/scorer agreement. Omitting `--activity` reports all recorded activities; specifying it reports only that activity. Add `--json` for the `snodo.models.shadow-report.v1` report, whose top-level fields describe `recon` and whose `activities` array contains each recorded activity when no filter is supplied.


## Tracker commands

### `snodo tracker sync <plan> [--tracker NAME] [--dry-run] [--json]`

Synchronize a saved plan with tracker targets. The required `<plan>` argument is the plan name under the project's `.snodo/plans` directory, for example `snodo tracker sync example-plan`. By default, every enabled tracker target configured in the protocol runs (see [Integrations](protocol.md#integrations)); `--tracker` selects all enabled targets for a plugin, or `plugin:name` selects one named target. For a full setup and walk-through, see [Set up the Jira tracker](jira-tracker.md).

The command creates a plan Epic, wave issues, and task Sub-tasks and updates changed content and statuses. Human-readable output reports each target's counts, failures, and Epic URL when known. `--dry-run` previews the counts: `created`, `updated`, `unchanged`, and `failed` describe what a real run would do; nothing is written to the tracker or the local mapping file. The preview still reads the tracker and requires credentials. It does not read saved mappings, so existing items can count as updates even when a real repeat sync would leave them unchanged.

A real run records successfully synced items in the project's `.snodo/trackers.json` mapping file, which is local and ignored by git. If it is deleted, the next sync finds existing items again by their tracker labels rather than creating duplicates.

The exit status is 0 on success and 1 if any item or target fails, no target can run, or the command cannot run; invalid command usage, such as a missing plan argument, exits 2. `--json` emits `snodo.tracker_sync.v2` with `schema`, `ok`, `plan`, `dry_run`, and per-target `results` (or `schema`, `ok`, `error`, and `plan` for a whole-command error); see [machine interface](machine-interface.md).

Common refusals:

- **Missing plan argument or plan not found:** supply the name of a saved plan under `.snodo/plans`.
- **No configured or enabled tracker targets:** add an enabled tracker target to the protocol and install its plugin with `snodo plugin install <name>`.
- **Tracker plugin missing or target selector unknown:** install the plugin and check the enabled target name with `snodo integration list`.
- **Unable to resolve a token reference:** set the referenced environment variable or make the referenced command available to the process running sync.
