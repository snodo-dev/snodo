<!-- snodo-guide topic="discovery" aliases="breakdown,exploration" summary="Break work down and ask the codebase" section="# Break work down and ask the codebase" -->
# Break work down and ask the codebase

For an MCP orchestrator starting from a clear intent, use `propose_plan`. It
calls the same `planner.decompose(...)` implementation as the `decompose` tool,
so both create the plan directory, `plan.yml` with sequential empty wave slots,
and an empty `status.json`. `propose_plan` is the preferred entry point because
it also returns the proposal validation and the next-step instruction; use
`decompose` when you specifically need the lower-level planner tool. Both return
the plan's starting data (`name`, `intent`, and `waves`).
The default is one empty wave. It does **not** infer tasks, write task specs,
choose the correct wave boundaries, or execute anything. Fill the scaffold with
task specs, then validate and review the complete plan before running it.

Write waves and specs by hand instead when the graph is already known, when you
need exact control over dependencies and task wording, or when you are editing
an existing plan. Hand authoring is also the right choice when the structure
cannot be represented by an empty scaffold alone. In either case, dependencies
are between waves, and every task spec must stand on its own.

## Ask the code before the operator

Before asking the operator a question, decide whether the code can answer it.
If it can, run `recon` with three or more agents on the same question, compare
their answers, and bring the operator only what code and data cannot settle.
Use recon to recover context after losing it mid-run, too: read the repository
instead of asking the operator to repeat facts the code can establish.
Questions about ownership, similar implementations, affected files, and tests
are common examples. When the repository facts are already clear, move on to
planning without recon.

## CLI recon

The CLI form is `snodo recon <query> [paths...]`; omit paths to search from the
current directory. `--agents`/`-n` requests a count of agent lanes, otherwise
the configured recon count is used. Configured recon models provide agents in
order unless Jev selection applies: for a single lane Jev chooses the head of
the configured failover list; for multiple lanes, Jev ranks the whole configured
list except `luna` and assigns up to N models, one per agent. The selected
models are distinct underlying models: the same model configured under two
providers counts once, and the highest-ranked entry is kept. Jev prefers different
model families before selecting a second model from any family. If fewer distinct
models are available than requested, fewer agents run and Jev prints a warning.
This fan-out selection requires no explicit models or agents; explicit choices
use configured order, as does a Jev abstention, which prints one warning.
To choose models directly, pass repeatable `--model <provider/model>` values
(one per agent) or `--models <provider/model,...>` as a comma-separated list.
For example, `snodo recon "Find the cache implementation" --models
openai/gpt-4o,anthropic/claude-sonnet-4` runs two agents. The number of models
listed is the number of agents, and the same model may be listed more than
once. Explicit model lists always override configured recon models and cannot
be combined with `--agents`/`-n`. Failover chains are not available from the
command line. With neither model option, the configured count and models retain
the behavior described above, including the configured single-lane failover
order.

The command dispatches the question, waits up to 300 seconds, and prints each
agent's answer. Failed model attempts in a lane and agent errors are reported
on stderr. This is a synchronous CLI interaction; the asynchronous recon MCP
workflow is described below.

Recon is read-only. Agents can use only `read_file` and `list_files`; they do
not edit files, run commands, create commits, or write a plan. The answers are
raw text, so use them as evidence while you author the intent, waves, and
standalone specs rather than treating them as an automatically generated plan.

## Ask an answerable question

Ask one bounded question with a concrete subject, a desired conclusion, and a
search scope. Name the behavior or decision you need to make and include the
paths that contain the relevant code. Questions such as these are answerable:

```text
Which files implement session switching, and what state is persisted when a
session becomes active? Inspect snodo/session and the tests; cite the relevant
functions and identify tests a plan should preserve.
```

```text
Where is the existing request validation for card answers, and which tests
establish its error behavior? Inspect src/cards and tests/cards only.
```

Avoid a vague request such as “understand the repository” or a request for a
solution such as “design and implement the refactor.” Recon should establish
facts and uncertainties; planning decides the work and its acceptance checks.
If the question has unrelated parts, run separate recons so each answer can be
compared against the same clear criterion.

## Compare agents deliberately

Use `num_agents` alone for the normal call; the models come from
`llm.recon.models`. Set it to three or more to compare independent answers to
the same question. Supply an explicit `agents` list only to deliberately
override the configured models. Recon calls model providers directly with the
configured API keys; it never uses a coder CLI subscription.

With one lane, `llm.recon.models` is an ordered failover chain: Jev may choose
its head, and the next model is tried only when the previous one fails or
returns an empty answer. With `num_agents > 1`, Jev selection ranks the full
configured pool (except `luna`) and assigns up to N distinct underlying models
as separate single-model lanes when no explicit models or agents are given. The
same model under two providers counts once, retaining its highest-ranked entry;
selection prefers different model families before taking a second model from a
family. If fewer distinct models exist than requested, fewer agents run and a
warning is printed. Otherwise configured order is used. A poor but non-empty
answer is not retried.

Read the raw answers side by side. Convergence means independent agents point
to the same files, symbols, behavior, and tests; record those repeated facts in
the plan. Treat disagreements as questions to resolve by reading the cited
files yourself, narrowing the paths, or running another focused recon. Do not
turn a majority answer into an unverified requirement.

## Recon is asynchronous

`recon` returns immediately with a `recon_id` and `status: "running"`; that
response means the work was dispatched, not completed. Save the id, then poll
`get_recon_status` to inspect progress. Its `results` contains every agent
answer already persisted, even while the recon is running; `pending_agents`
names lanes that have not yet produced a result. Continue polling until its
status is `complete` or `failed`, then call `get_recon_results` with the same id
to retrieve the final raw result for each agent. From the CLI, use
`snodo logs <recon_id> --watch` to follow a running recon: it shows each agent's
progress while it works, then its answer once as it arrives; Ctrl-C detaches
without stopping the recon. The progress comes from `events.jsonl` in the recon
directory, whose format is described in `docs/specs/recon-agents-cli.md`.

```text
recon(query, paths, num_agents) -> recon_id
repeat:
  get_recon_status(recon_id) -> current results and pending_agents
get_recon_results(recon_id) -> one raw result per agent
```

A failed recon still reports its recorded failure reason through the terminal
status/results response. Do not start planning from the initial dispatch
response, and do not treat a successful dispatch as evidence that the question
was answered.

Recon completion is recorded in the project's local audit history. When cloud
sync is enabled, completion also starts a bounded best-effort sync; this works
even when no Snodo session is active. Cloud delivery does not change the raw
answers returned by `get_recon_results`.
