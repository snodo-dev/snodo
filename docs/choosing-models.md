<!-- snodo-guide topic="models" aliases="model,choosing-models" summary="Discover, resolve, and propose model choices" section="# Choosing models from the orchestrator's side" -->

# Choosing models from the orchestrator's side

An orchestrator should discover and resolve a model before proposing a change.
The normal plan path uses the model configured for the project; choosing a
different model for one run is an explicit exception.

Run `snodo models --check` before a run to check configured role models and,
when Jev selection is enabled, Jev connectivity. Provider-backed models get a
small, billed canary using that role's request shape. Validator, recon, and
LiteLLM coder checks continue for a second turn when the model returns a tool
call; the canary feeds back a short tool result. A failure reports the turn that
failed, while a first turn without a tool call is reported as successful with the
second turn skipped. Classifier checks are single-turn. Subprocess coder models
are checked for their required executable; OpenCode CLI models get a short
prompt, while other subprocess coders are reported as not applicable for provider
canaries. The Jev check reports its configured activities and connectivity
result; if `coder` is an activity, it also lists the distinct configured coder
candidates and says whether coder selection can run (at least two are needed).
This is a smoke test, not a guarantee that a model will complete every task.

## Set reasoning effort by role

Use `reasoning_effort` to set how much a model thinks for the coder, checks, or
recon. The levels are `none`, `low`, `medium`, `high`, and `max`: `none` asks
for no reasoning and `max` asks for the highest available reasoning. Set
`llm.coder.reasoning_effort`, `llm.validator.reasoning_effort`, or
`llm.recon.reasoning_effort` in `~/.snodo/config.yml`. A check's own
`reasoning_effort` in `.snodo/protocol.yml` overrides the check role's setting.
With `opencode-cli`, a level after `#` in a model name belongs to that model and
wins over the coder setting.

For example, this configuration asks checks and recon to use a low level:

```yaml
# ~/.snodo/config.yml
llm:
  validator:
    reasoning_effort: low
  recon:
    reasoning_effort: low
```

Use this minimal `.snodo/protocol.yml` to ask one check for a higher level:

```yaml
protocol_id: example
name: Example
modes:
  - mode_id: producer
    name: Producer
    tools: [edit]
    validators: [security]
validators:
  - validator_id: security
    validator_type: security
    reasoning_effort: high
initial_mode: producer
```

## Benchmark one model

For models accessed through a ChatGPT subscription, configure `auth: chatgpt-oauth` and sign in with `snodo models --provider chatgpt --authenticate`; see the [ChatGPT provider guide](providers/chatgpt.md). A known model can be benchmarked by name even if that provider cannot list models.

Benchmark a specific model by name with `snodo models --benchmark <provider>/<model>`, for example `snodo models --benchmark openai/gpt-4o`. The equivalent longer form is `snodo models --provider <provider> --id <model> --benchmark`. The benchmark makes billed calls and reports timing and throughput measurements; use it when you want a like-for-like measurement rather than aggregate job statistics. Results appear in one compact table with Context, Cache, TTFT, Decode, and Overall columns. A plain benchmark prints one row with `-` in Cache. TTFT is time to first token in seconds; Decode is output tokens per second after the first token; Overall is output tokens per second including the first-token wait, shown as `t/s`. Context is shown in thousands, such as `112K`. There is no memory column because Snodo sees API responses, not the model server's RAM.

Add `--context-tokens N` (1,000–1,000,000) to prepend neutral filler of about N tokens and make two calls with the same prefix: a cold call followed by a cache-warm call. Repeat the option to measure several context sizes; sizes run in ascending order, cold then warm, with a blank line between sizes. The table header appears when the first call starts, and each row appears as its call finishes, so you can watch progress and partial results during a long run. Columns have fixed widths to keep rows aligned. A failed call prints its error to stderr and has no row. With `--json`, results print once at the end. For example:

```sh
snodo models --benchmark openai/gpt-4o --context-tokens 112000 --context-tokens 268000
snodo models --benchmark openai/gpt-4o --workload adr-judge
snodo models --benchmark m5/qwen4,m5/mistral5-nano --context-tokens 32000 --context-tokens 128000
```

The first command prints rows like these for its 112K context size; it also prints the 268K results below, with a blank line between sizes. A route that caches prompts often shows a shorter first-token time on the warm call. The second command scores the submitted verdict against a known expected one.

```text
Context  Cache  TTFT   Decode  Overall
112K     cold   2.41s  78.2    52.6 t/s
         warm   0.38s  80.1    74.3 t/s
```

For context runs, `--json` samples also carry `context_tokens`; the benchmark JSON schema remains `snodo.models-benchmark.v1`. The machine-interface field list is documented separately in [machine interface](machine-interface.md).

Benchmark several models in one command by passing a comma-separated list of fully qualified names to `--benchmark`; the third example above runs two models at 32K and 128K context. Each model runs through all its context sizes (cold then cache-warm for each size) before the next model starts. This keeps a local server's model loaded, so the warm rows stay meaningful. The opening lines state the number of models, sizes, and total calls. With several models the table gains a leading Model column, and each row prints as its call finishes. A model that fails to resolve or to answer reports its error, and the run moves on to the next model. Without `--context-tokens`, each model gets one call and one table row. `--benchmark-runs` is ignored when several models are named, and `--workload adr-judge` supports one model. With `--json`, the result is an object with a `models` list holding one entry per model, each shaped like the single model result; the schema version and [machine interface](machine-interface.md) field list for multi-model output will be documented in a follow-up. A single model value works exactly as before.

Add `--parallel-sessions N` (1–10, default 1) to run N simultaneous sessions for each model and context size row. Cold text is new from the beginning for every session, size, and command run; each warm call reuses its session’s cold text. For a context size, the cold pass finishes completely before its warm pass starts. Each pass prints one row with the per-session averages for TTFT, Decode, and Overall, and the table gains two columns: `Sess`, the number of sessions that succeeded (shown as `2 of 3` when some fail), and `Total`, the combined tokens per second across sessions. For example:

```sh
snodo models --benchmark openai/gpt-4o --context-tokens 32000 --parallel-sessions 4
snodo models --benchmark m5/qwen4,m5/mistral5-nano --context-tokens 32000 --parallel-sessions 4 --mixed-sessions
```

Without `--mixed-sessions`, models run one after another, and each model uses N sessions. With `--mixed-sessions`, all listed models run at the same time under one shared limit of N sessions in flight overall. A plain benchmark with parallel sessions prints one aggregated row with `-` in Cache. `--benchmark-runs` is ignored when sessions or context sizes are used, and `--workload adr-judge` does not support parallel sessions. Results measure whatever sits behind the provider, so a provider that routes requests across several machines is measured as a whole.

## Compare a task benchmark

Each candidate starts from the baseline coder’s recorded base commit and receives the same ticket and checks. It is instructed not to merge its work, search other branches for a solution, open issues, or send anything outside the machine; these instructions are not a network sandbox.

Use `snodo models --set-baseline --plan <plan> --task <task>` to capture a
completed task's solution diff and recorded model/coder as its local baseline.
The baseline also keeps the available usage summary and coder-turn count in
`.snodo/baselines/<plan>/<task>/baseline.json`.

Run a candidate against the baseline's recorded base commit with
`snodo models --benchmark-run --plan <plan> --task <task> --model <provider/model>`.
Before dispatch, Snodo reports the baseline and candidate coder and model, and
flags when their coder harnesses differ. The candidate is run without merging.
The result includes its status, halt type, and reason when available; a
candidate that does not complete is still reported for comparison.

`snodo models --compare --plan <plan> --task <task>` compares a stored baseline
with a candidate job (the latest matching job by default); add `--job` to select
a job explicitly. The score covers patch content, validator outcome, and changed
files. Change-size, coder time, total elapsed time, coder turns, coder and
validator tokens, output-token rate, cost, and post-validation findings are
shown for context but are not scored. Missing measurements or findings appear
as `n/a`. Token counts may not be comparable when the coder harnesses differ;
the comparison reports this caveat. `--json` emits the comparison data as JSON.

For example, if a benchmark candidate did not complete, its comparison can
still show `candidate status: failed (halt: blocked)` alongside the reason and
baseline-to-candidate score and run metrics; a failed candidate does not imply
that those measurements were scored.

### End-to-end walkthrough

1. Choose a task with a completed recorded run. For example, use plan
   `coder-tool-surface-guardrails-956` and task `1.1_bounded_tool_results`.
   The plan may be archived; see the [command reference](command-reference.md)
   for the prerequisites and details.
2. Capture that run as the baseline:

   ```sh
   snodo models --set-baseline --plan coder-tool-surface-guardrails-956 --task 1.1_bounded_tool_results
   ```

3. Run a candidate coder model against the baseline's recorded base commit. Use
   the `opencode-cli/<provider>/<model>` form, for example
   `opencode-cli/anthropic/claude-sonnet-4-5`; a bare provider string makes
   direct paid API calls. The `--model` option selects the coder model.

   ```sh
   snodo models --benchmark-run --plan coder-tool-surface-guardrails-956 --task 1.1_bounded_tool_results --model opencode-cli/anthropic/claude-sonnet-4-5
   ```

   The command prints the baseline and candidate coder/model, and prints
   `Harness differs: baseline ran in <coder>; candidate runs in <coder>.` when
   the coder harness changes. It then prints the comparison.
4. Read the comparison score and its direction (`better`, `worse`, or `same`).
   Its three scored signals are content, validator outcome, and changed surface.
   Change size, coder time, elapsed time, turns, token counts, output-token rate,
   cost, and post-validation findings are display-only; missing values appear
   as `n/a`. For field definitions, see the [comparison JSON reference](machine-interface.md).
5. To compare another model, repeat the benchmark command with its model string.
   The run compares automatically; to select a particular candidate job, add
   `--job` followed by that job’s recorded ID to this command:

   ```sh
   snodo models --compare --plan coder-tool-surface-guardrails-956 --task 1.1_bounded_tool_results
   ```

A different coder harness makes token counts not comparable. A candidate that
does not complete is still shown in the comparison.

## Reading validator usage

Run the report for the last two weeks with:

```sh
snodo models --usage-stats --days 14 --json
```

The default role is `validator:adr`; add `--role <role>` to inspect another
recorded role. In the route table, calls counts recorded model calls and
validations counts completed validation groups. Turns is the median number of
calls in a validation, and seconds per validation is the median elapsed time.
Output tokens per second describes the route's generation speed. Share of total
model time shows how much recorded model time belongs to that route. Cache hit
rate is the percentage of input tokens served from cache. The long-validation
share is the percentage of model time spent in validations longer than 30 turns.

Compare the same served model across routes to see how its observed use varies.
Watch the long-validation time share before and after a change to see whether
those lengthy validations are taking more or less of the model-time budget.

JSON output has these top-level keys: `schema`, `generated_at`, `window_days`,
`role`, `empty`, `overall`, `validations`, and `routes`.

## Benchmark one validator

1. Choose a task with a recorded baseline. For this walkthrough, use plan
   `coder-tool-surface-guardrails-956` and task `1.1_bounded_tool_results`.
   Open `.snodo/baselines/coder-tool-surface-guardrails-956/1.1_bounded_tool_results/baseline.json`
   and find the `validator_id` values in its `validator_results` array. Copy the
   ID you want to replay; the baseline is the source of the recorded IDs.
2. Replay that validator with an explicit candidate model. For example, replace
   `<recorded-validator-id>` with one of the IDs from the baseline:

   ```sh
   snodo models --benchmark-run \
     --plan coder-tool-surface-guardrails-956 \
     --task 1.1_bounded_tool_results \
     --validator <recorded-validator-id> \
     --model opencode-cli/<provider>/<model>
   ```

   A bare `<provider>/<model>` string makes direct paid API calls; use the
   `opencode-cli/` prefix for the OpenCode CLI model form. The replay notice is
   printed to stderr and identifies the validator, phase, judged commit, and
   candidate model; it also says, `This validator call is billed or uses your subscription.`
3. Read the comparison: `Validator verdict: <recorded severity> -> <new
   severity> (<direction>)`, followed by whether the justification differs.
   Elapsed time, input and output tokens, and cost are shown for recorded and
   replayed results; each metric says `not scored`. Direction is based on
   severity, and justification, time, tokens, and cost do not affect it. See the
   [models command reference](command-reference.md) for the command details.

The replay judges the recorded commit in a temporary worktree, leaving your
checkout untouched. It uses no verdict cache and never merges.

## Discover configured models

Call `list_models` to inspect the models discovered from Snodo's configured
providers. For setup instructions, see the guides for [Cloudflare](providers/cloudflare.md),
[Ollama](providers/ollama.md), [OpenCode Go](providers/opencode-go.md),
[Anthropic](providers/anthropic.md), [OpenAI](providers/openai.md), [ChatGPT subscription](providers/chatgpt.md),
[Google](providers/google.md), [OpenRouter](providers/openrouter.md), and
[DeepSeek](providers/deepseek.md). It returns an object with a `models` array.
Each item contains:

- `provider`: the provider that supplied the model;
- `id`: the provider-normalized model id;
- `full_string`: the string to pass to a coder or adapter;
- `display_name`: a display label, when the provider supplied one; and
- `context_window`: the reported input context size, or `0` when unavailable.

Pass the optional `provider` argument to filter the result to one configured
provider. Discovery is cached for 24 hours, and a provider that cannot be
queried is skipped or served from cache; an empty result is therefore not proof
that no provider exists.

## Use snodo cloud models

Sign in with `snodo cloud login`, or connect with an API key using
`snodo cloud connect <api_key>`. Name a model `snodo-cloud/<id>`, such as
`snodo-cloud/gpt-6-luna` or `snodo-cloud/@cf/qwen/qwen3.8-27b`. To see the
models enabled for your organisation, run `snodo models --provider snodo-cloud`.
For the coder, use the `opencode-cli/snodo-cloud/<id>` prefix. Billing follows
your organisation's setting in Snodo Cloud under **Models → Billing**, including
one monthly limit. The gateway defaults to `https://models.snodo.dev/v1`; set
`cloud.models_url` to use another URL.

For example, this user configuration selects a cloud model for the coder:

```yaml
model: snodo-cloud/gpt-6-luna
llm:
  coder:
    model: opencode-cli/snodo-cloud/gpt-6-luna
cloud:
  models_url: https://models.snodo.dev/v1
```

## Resolve a model query

Call `resolve_model` with a required `query`. Matching is case-insensitive and
ignores hyphens, underscores, dots, and slashes; the query is matched as a
substring against both the bare model name and its `full_string`.

- One match returns `{"status": "exact", "model": <model-info>}`.
- Multiple matches return `{"status": "ambiguous", "candidates": [...], "hint": ...}`.
  Re-call with the candidate's zero-based `index`, or make the query more
  specific. A valid index returns the selected model with `status: "exact"`.
- No match returns `{"status": "not_found", "query": <query>}`.

An omitted query is an MCP error. An index that is not an integer or is outside
the candidate range is also an MCP error. Resolve first, then use the returned
`full_string`, rather than guessing a provider prefix.

## The normal plan model

A plan normally runs with the configured coder model. `run_plan` accepts an
optional `model`, but omitting it lets the run path select the configured coder
model. This is the default because the project configuration is the operator's
stable policy for the plan, while a per-run override makes the run harder to
compare, reproduce, and audit.

Pin a model for a particular run only for a deliberate reason, such as testing
a migration or isolating a provider-specific failure. A pin is a coder-model
override for that run; it is not a change to project configuration and does not
silently change the validator or classifier configuration.

## Select a coder model with Jev

Add candidate models under `llm.coder.models` in the project's configuration.
Entries can be model names or mappings with `model` and an optional `note`.
Set `model_selection.applied_to` to include `coder` to enable Jev selection.
The choice is made once for each task and stays in effect across that task's
retries.

The coder model precedence is `--model`, the mode's `coder_config.model`, Jev
selection, `llm.coder.model`, then the default model. When Jev cannot decide,
Snodo uses `llm.coder.model` or the default model and prints a yellow warning.

Jev is not given resting coder models as candidates. If no candidate is available, Snodo uses the configured default instead.

Coder and recon candidates accept notes just like validator candidates. Jev
receives the note as the candidate description when one is set; otherwise it
receives the model's models.dev description line.

With `scorer: shadow`, `snodo models shadow-report` includes a coder activity
after coder records exist. The scorer abstains until every candidate has at
least 10 recorded calls. Selection audit records are not available yet.

## Select validator models with Jev

Set `model_selection.applied_to` to include `validators` and configure at least
two distinct entries in `llm.validator.models`; otherwise Jev selection is
skipped. Jev chooses separately for each eligible validator and task from that
candidate list. Candidate entries may be model names or mappings with `model`
and an optional `note`. For each candidate, Jev receives a description that
starts with one measured sentence for the recent evidence window: check count,
average summed call time, calls and output tokens per check, and call error
share for the selected check. With fewer than three checks for a model, the
numbers cover all checks and are marked `all checks`, even when there are no
calls. If check measurements are unavailable, call-level counts and averages
are shown instead. Warn and block shares remain specific to the selected check
and model when it has at least 10 verdicts.
The note follows the evidence sentence, or the model's models.dev description
line when no note is set.
The measured numbers cover the whole project, tasks in worktrees included.
Coder and recon selection do not show this evidence yet.

Selection applies only when the validator has no model pinned on its protocol
entry and no authorized `set_model` override for that validator. Precedence is:
authorized `set_model` override, validator-pinned model, Jev selection,
`llm.validator.model`, then the usual top-level model default. If Jev cannot
decide, Snodo uses the configured validator model (or top-level default) and
prints one warning per validation pass. This selector fallback is distinct from
operational model fallback: `llm.validator.fallback` switches to ordered
alternatives only after an operational call failure exhausts retries, not when a
validator returns an unfavorable verdict. See [validator model fallbacks in the
configuration reference](configuration.md#validator-model-fallbacks) for that
runtime behavior.

### Calls in flight now

Validator, coder, and recon selection each start a candidate's description with
one sentence about how many of that model's calls are in flight now, such as
"Now: 2 calls in flight." or "Now: no calls in flight." The count covers this
project's jobs that started within the last 30 minutes. The load sentence leads
the description, before the measured evidence sentence where one is shown and
before the note or model description. It appears even when
`evidence_window_hours` is `0`. The measured evidence sentence above remains
specific to validator selection. Every candidate stays eligible, and no
candidate is excluded based on its load. When the count cannot be read, the
load sentence is left out. The count covers this project only, so work on other
machines or in other projects does not show.

### Spread validator calls across models

By default, `model_selection.temperature` is `0`, and each validator uses Jev's
top pick. Setting `temperature` above `0` (up to `2`) spreads calls across the
candidate models by sampling from Jev's probabilities. Temperature `1` samples
each candidate at the probability Jev gave it. Values below `1` concentrate
calls on the higher-probability candidates, and values above `1` flatten the
probabilities so calls spread more evenly. Sampling applies when Jev makes an
actual decision; a default or fallback choice keeps its usual behavior.

`min_share` (from `0` to `0.5`, default `0`) gives a candidate with fewer than
10 recent calls in the evidence window a floor on its share of the draw. Use a
small value such as `0.1` to keep thin candidates in rotation while recent
history is short. The floor counts calls across all checks, and `evidence_window_hours: 0` turns both the evidence sentence and the floors
off.

`evidence_window_hours` (from `0` to `168`, default `3`) sets the recent hours
of measured evidence Jev sees. Set it to `0` to omit the evidence sentence.
The sampling and floor keys currently apply to validator selection, and coder
and recon selection do not show the evidence yet.

A sampled pick becomes the model for that validator call. Verdict reuse
behaves as it does for any model change: the cached verdict question includes
the model, so a sampled model that differs from an earlier attempt's model is
judged fresh. With `scorer: shadow`, the shadow record stores `sampled`,
`temperature`, and `jev_argmax`, Jev's top candidate, so you can compare the
sampled pick with Jev's top pick.

## Select recon models with Jev

Set `model_selection.applied_to` to include `recon` to enable Jev selection.
For a single agent, Jev chooses the head of `llm.recon.models`; the configured
list remains that agent's ordered failover chain. For a fan-out of more than one
agent, when no explicit models or agents are supplied, Jev ranks the whole
`llm.recon.models` pool except `luna` and assigns up to N distinct underlying
models, one per agent. For this selection, the family and underlying model are
read from the configured name's last path segment: the family is its leading
letters, and the segment identifies the model. Thus, one model configured under
two providers counts only once in a fan-out; its highest-ranked entry is kept.
Jev prefers different families before selecting a second model from one family.
If fewer distinct models are available than requested, fewer agents run and a
warning is printed. Explicit models or agents keep the configured order instead.
If Jev cannot decide, Snodo also uses the configured order and prints one warning.

## Propose a model change

Use `propose_set_model` when the scope should change beyond an individual run.
It requires `task_id`, `proposed_model`, `scope`, and `justification`. The tool
records a proposal under the session's `pending_decisions` with:

- `type: "set_model"`;
- the proposed model and scope;
- the justification;
- `proposed_by: "agent"`; and
- a UTC timestamp.

It returns `status: "pending"`, the task id, the proposal, and an instruction
to run `snodo authorize <task_id>`. The orchestrator does not decide or apply
the change: a human reviews the pending proposal and authorization signs it.
Only a verified coder-scope authorization is consumed to respawn the coder;
the existing decision and audit paths remain in control of the change.

## When resolution fails

If a provider or model name was renamed, such as `opencode` becoming
`opencode-go`, resolving the old query returns `status: "not_found"` with the
original query. `resolve_model` does not migrate names or invent a replacement.
Call `list_models`, identify the current `full_string`, and resolve that exact
or more specific name. Then use the configured/current identifier, or propose a
scoped change with `propose_set_model` for human authorization. Do not keep
retrying the obsolete name or pin an unverified string.
