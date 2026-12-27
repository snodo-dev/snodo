# What is new

## 0.38

### Protocol proposals and outcome analysis

Agents can propose protocol edits through MCP; review the diff and apply it with `snodo protocol apply` or from the dashboard. `snodo protocol analyze` compares outcomes around protocol backups, including first-pass results. See [outcomes and recovery](outcomes.md), [the web dashboard](web-dashboard.md), and [evolving the protocol](evolving-the-protocol.md).

### First-pass statistics

First-pass rates now count a successful or warning first attempt correctly in `snodo models --stats`, the dashboards, and `snodo protocol analyze`. See [reading overnight results](reading-overnight-results.md) and [evolving the protocol](evolving-the-protocol.md).

## 0.37

### OpenTelemetry

Opt in to export OpenTelemetry metrics and structured logs over OTLP from Snodo, including queue and job activity. Telemetry remains off by default. See the [observability guide](observability.md).

### Queue and gate feedback

Gate infrastructure faults now stop as validator errors that name the fault; validators can mark criteria that do not apply as not applicable. Busy queue messages identify the lock holder and run time, and queue runs warn before starting from a dirty or unexpected branch. See [validator outcomes](outcomes.md) and [queues](queues.md).

## 0.36

### Dispatch chat

The web dashboard adds an experimental Dispatch chat for talking with an opencode orchestrator, including tool calls and operator questions. You can choose its model and rename sessions. See [Dispatch in the web dashboard](web-dashboard.md#dispatch-experimental).

### Dashboard configuration

The dashboard can edit a bounded set of low-risk numeric LLM limits in user configuration, with a preview before saving. The terminal dashboard also has read-only Config and Protocol tabs. See the [web dashboard](web-dashboard.md) and [terminal dashboard](terminal-dashboard.md).

## 0.35

### Choosing a base branch

Choose a branch or commit for work with `--base-branch` on `snodo run`, `snodo plan run`, or `snodo queue run`; a plan keeps using its pinned base when resumed. See [choosing the base branch](configuration.md#choosing-the-base-branch).

### Dashboard configuration and protocol

The web and terminal dashboards now include read-only Config views, and the terminal dashboard adds a read-only Protocol tab. See the [web dashboard](web-dashboard.md) and [terminal dashboard](terminal-dashboard.md).

## 0.34

### Working in the checkout during a job

You can keep editing and committing anywhere in the checkout while a job runs. The workspace-escape check flags only changes that overlap the files the running task owns: the paths named on the task spec’s leading “Files that may change” line together with the paths its worktree changed. See [running unattended](running-unattended.md) and [what goes in a task spec](authoring-a-plan.md#3-what-goes-in-a-task-spec).

## 0.33

### @snodo/guard events

Use `onEvent` to observe guard phase results, and `createHttpSink` to send batches to your HTTP endpoint. Events omit request and response text and validator justifications by default; set `includeContent: true` to include them. See the [guard guide](guard.md) for more about guard calls.

### Dashboard

The terminal dashboard now includes Plans, Delivery, Gate, and Stats views, with expandable plan waves and tasks, plan intent, and task logs that follow their owning jobs. The web dashboard also includes model usage and performance statistics. See the [terminal dashboard guide](terminal-dashboard.md) and [web dashboard guide](web-dashboard.md).

The terminal dashboard tiles show in-flight tasks, landed tasks and hourly counts for the last 24 hours, first-try rate, and recorded cost. Plan bars use colored task-status segments, and `o` or `Enter` opens a selected task's details and live log in Now. See the [terminal dashboard guide](terminal-dashboard.md).

### Self-hosted cloud URLs

Configure a deployment with `snodo cloud set-base-url`, inspect per-service URLs and their source with `snodo cloud status`, and see which services need explicit URLs on a custom deployment. Changing the ingest server clears stored sign-in and sync refusals while preserving cursors by default. See [self-hosted cloud configuration](configuration.md#self-hosted-cloud) and the [command reference](command-reference.md#project-configuration-and-services).

### Cloud URL resolution and sign-in

`cloud.base_url` supplies the shared base for services without their own URL. On a custom deployment, models, tunnel and OAuth metadata need explicit URLs, and sign-in still uses the fixed `mcp-auth.snodo.dev` redirect. `snodo cloud status` shows each service URL and source; changing ingest clears saved sign-in and refusals while keeping sync cursors. See [self-hosted cloud configuration](configuration.md#self-hosted-cloud) and [cloud URL commands](command-reference.md#project-configuration-and-services).

### OpenRouter

OpenRouter provider settings now inherit built-in catalog values field by field, so an explicit provider block can stay small. Discovered models use names in the form `openrouter/<vendor>/<model>`, including variant suffixes. The MCP `list_models` and `resolve_model` tools use these merged providers and names. See the [OpenRouter guide](providers/openrouter.md).

### Notification delivery

Choose whether job notifications go to every configured destination, stop after the first successful destination, retry before falling back, or remain disabled. See [running unattended](running-unattended.md#notify-the-operator) and the [configuration reference](configuration.md#notifications).

### Plugin management

`snodo plugin list` shows loaded, failed, and catalogue plugins; install and remove optional catalogue plugins with `snodo plugin install` and `snodo plugin uninstall`. See the [command reference](command-reference.md) and [plugin catalogue](extending.md#plugin-package-naming-and-catalogue).

### Tracker plugins

Tracker plugins use the `snodo.trackers` entry-point group to mirror plans to issue trackers. `snodo tracker sync <plan>` creates and updates tracker items, and repeated syncs avoid duplicates. Setup guides cover the [Jira](jira-tracker.md), [Notion](notion-tracker.md), and [Linear](linear-tracker.md) tracker plugins. See [issue-tracker plugins](extending.md#6-issue-tracker-plugins) and the [tracker command reference](command-reference.md#tracker-commands).

### Intent sources

Snodo can pull open GitHub issues into local intents with `snodo intent pull`. Each pulled intent records its source details. See the [GitHub issues source setup](github-issues-source.md) guide.

### Empty validator replies

An empty validator reply now tries configured fallback models first; if no model returns text, Snodo reports a named fault with the model and finish reason. See [validator model fallbacks](configuration.md#validator-model-fallbacks) and [validator outcomes](outcomes.md#reused-validator-verdicts-and-judges-that-return-no-verdict).

## 0.32

### Comparing model routes

`snodo models --usage-stats` reports how each recorded route performed (calls, turns per validation, time, cache hits); add `--json` for a stable document. `snodo models --benchmark` takes `--context-tokens N` to measure long prompts cold and cache-warm, and `--workload adr-judge` to score a route on a realistic ADR validation. `llm.validator.reasoning_effort` sets a lower reasoning effort for validators when you choose to; it stays unset by default.

## 0.30

### Model selection

Jev can choose models for eligible validators, coders, and recon runs. Configure model selection in user configuration, with a project's protocol taking precedence; `snodo models --check` checks Jev when enabled. The `snodo models shadow-report` command summarizes Jev and scorer comparisons, and validator progress output names the selected model and includes Jev's probability when available. See the [model selection guide](choosing-models.md), [configuration reference](configuration.md#model-selection), [command reference](command-reference.md#work-and-planning), and [Jev guide](typesafe-decide.md).

For recon fan-out, Jev ranks the candidate pool and chooses models for the agents. The diverse fan-out rule—never running the same underlying model twice and preferring different model families—is arriving in **0.30.1**. See [select recon models with Jev](choosing-models.md#select-recon-models-with-jev).

## 0.29

### The web dashboard

The web dashboard brings together **Now**, **Plans**, **Delivery**, and **Gates** views for activity, plan progress, delivery metrics, and validator outcomes. The **Protocol** view lets you edit supported validator settings, review a diff, and explicitly save the protocol. See the [web dashboard guide](web-dashboard.md) for the views and their limits.

### Models and validators

Configure ordered validator fallback models with `llm.validator.fallback`; operational failures can switch to alternatives without changing verdict behavior. `snodo validate --validator <id> --model <model>` runs a fresh judgement for one validator, while `snodo models --benchmark-run --validator <id> --model <model>` replays and compares a recorded validator. Unchanged validator subjects can reuse verdicts on retries. See the [configuration reference](configuration.md#validator-model-fallbacks), [command reference](command-reference.md#work-and-planning), and [outcomes and recovery guide](outcomes.md#reused-validator-verdicts-and-judges-that-return-no-verdict).

### Usage and logs

Task and plan runs end with a per-role usage table, and `snodo logs <job_id>` appends the same table after text output. `snodo logs --json` provides versioned machine-readable log records, including usage totals grouped by role. See the [run usage summary](following-a-run.md#end-of-run-usage-summary) and [machine interface](machine-interface.md#snodo-logs-id-json).

### Intake

Run `snodo intake --generate-adr` to propose decision records from repository patterns, then accept or reject proposals individually. Accepted records are written with **Proposed** status for review. See [Propose decision records from code](evolving-the-protocol.md#propose-decision-records-from-code).

### Notifications and job outcomes

Job notifications identify success, recovered warnings, human decisions, blocked work, and engine faults; messages include relevant validator context and the authorization command when a human decision is needed. A finished job with exit code 0 is a success even if an earlier attempt halted and a retry resolved it. See [running unattended](running-unattended.md) and [job outcomes](outcomes.md#job-outcomes-beyond-the-five-halts).

### The scikit-learn demo

The `scikit-learn-26194` demo runs governed and bare arms from the same recorded base commit and writes a report and JSON record for each. Run it with `python demo/run_demo.py --model <provider/model>`; see the [demo guide](demo.md) for model setup, arm details, outputs, and verification caveats.
