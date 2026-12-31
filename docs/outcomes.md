<!-- snodo-guide topic="outcomes" aliases="halts" summary="What each outcome means and what an MCP orchestrator should do next" section="# Outcomes and recovery for MCP orchestrators" -->
# Outcomes and recovery for MCP orchestrators

An MCP orchestrator receives validator results and asynchronous job records; it
cannot use `snodo validate` or branch on that command's process exit-code table.
Use the outcome payload and job state as evidence, then choose the next action
below. A `dispatch_task` or `retry_job` acceptance is not a successful result:
follow it with [`watch_job`](following-a-run.md), and inspect `get_job_status`
or `get_job_logs` for a specific follow-up or diagnosis.

## Recon agent endings

Recon results explain how each agent ended. An answered result contains its
answer. A truncated result means an output limit cut the response short; when
usable partial text was recovered, it is retained and identified as truncated.
If a length cut-off leaves no usable text, the final answer is unavailable
because the model spent its output limit before producing an answer. That is
not, by itself, evidence of disengagement or an authentication problem. A
stalled result means repeated reads made no progress, while a tool-call result
means the agent kept requesting tools instead of answering. Reasoning-only
output is not treated as an answer.

For length truncation, consider increasing `llm.recon.max_tokens` (subject to
the model's own output limit), or ask a bounded question that does not need
exact counting. See the recon agent CLI spec
(`docs/specs/recon-agents-cli.md`) for the result behavior.

## The five canonical halts (ADR 015)

These are the engine's canonical halt names. `pass` is a successful validation
result, not a halt. A validation result does not itself mean the dispatched
task completed; confirm the terminal job status and exit code.

### `blocker`

**Means:** A validator judged the task or its work and rejected it. The concern
is a verdict, not an operational failure. In plan records the corresponding
task status is `blocked`. In a validator result, a criterion that does not
touch the change is reported as satisfied and marked "not applicable" with a
reason. A criterion that applies but cannot be checked, such as one whose file
is unreadable or whose required tool is missing, is not "not applicable" and
is still a blocker.

When a test command fails, the coder gets a shortened output that keeps the names of the failing tests, the first line saying why a test failed when it fits, and how many failing tests were left out when not all fit.

**Next:** Inspect the returned validator result and, when necessary,
`get_job_logs` and the current repository/worktree evidence. If the concern is
valid, diagnose whether the work or specification is wrong. A blocked plan is
unfinished work: fix it forward within that same plan.
For a blocked task, review `snodo task show <task_id> --diff` alongside the
grouped validator verdicts, then take the recommended action shown by the halt
or task status. The CLI and MCP status guidance use the same outcome mapping.
When its spec is wrong, replace that task's spec and rerun the wave; repeat
until every wave lands. Do not start another plan or dispatch a one-off task for
the remaining plan work. Healthy completed waves are already on `main`, so the
fix builds on them. Change the specification only when evidence shows the
specification itself is wrong. A reported stale premise can be false: check the
premise against the current source before changing either implementation or spec.
When replacing a blocked plan task's spec and rerunning its wave, the new attempt
starts fresh from the plan's current base branch; the earlier branch and worktree
are kept. Editing the spec file by hand, or retrying without replacing it, instead
continues from the earlier attempt's work.

**Never:** Override a blocker, including with `propose_adjudicate`; a blocker is
non-overridable (INV3). Do not rewrite a spec merely to silence an unverified
validator claim, or retry the same task blindly in a loop.

**Operator:** `snodo authorize` is not a blocker escape hatch. Use it only if a
separate `escalate` outcome asks for a human decision.

### `escalate`

**Means:** A validator concern requires a human adjudication. No authorization
has been granted yet; the task is parked (plan task status `blocked`).

**Next:** Surface the validator, concern, and task ID to the operator and wait
for the human to review it with `snodo authorize <task_id>`. The MCP tool
`propose_adjudicate` can record an unsigned proposal when a proposal is useful:
it writes an `adjudicate` entry to the active session's
`pending_decisions[task_id]`, containing the validator ID, `proceed` or `halt`,
justification, `proposed_by: "agent"`, and timestamp. It returns `status:
pending` and the instruction to run `snodo authorize <task_id>`; that is a
proposal, not an authorized decision. The human CLI reviews and signs it.

**Never:** Self-authorize, treat a pending proposal as a signed decision, route
around the gate, or retry blindly while authorization is unresolved. Do not use
`propose_adjudicate` to override a `blocker`.

**Operator:** Required. `snodo authorize <task_id>` is the human review and
signing step.

### `validator_error`

**Means:** A validator failed to produce a verdict. This says nothing adverse
about the task's correctness and is not a decision for a human to adjudicate.
When the gate itself cannot run (for example a failed connection to the gate
host, a full disk, a git lock, or a provider quota), the run stops with a
validator error whose message names the fault. No fix coder is started,
because there is no code verdict to fix. The operator repairs the environment
and reruns the task.

**Next:** Inspect `get_job_logs` and the error payload, resolve the validator or
provider problem, then retry the same task with `retry_job` when the job is a
task job and the issue is fixed. By default, `retry_job` uses the recorded spec
unchanged. It dispatches under the same task ID and reuses that task's existing
worktree, so prior attempt work remains available; inspect it rather than
reproducing it. `append_spec` adds guidance without replacing the spec. Use
`revised_spec` only when a diagnosed specification correction is actually
needed.

**Never:** Turn an operational failure into a spec critique, retry blindly in
a loop, or record a validator status yourself. `propose_adjudicate` and
`snodo authorize` do not repair a validator failure.

**Operator:** Involve the operator when the validator/provider issue needs
configuration, credentials, or runtime repair. `snodo authorize` is not needed
for this outcome.

### `internal_error`

**Means:** The engine encountered an internal fault; it is not a verdict on the
task.

**Next:** Inspect `get_job_logs` and the halt details, preserve the job ID and
evidence, and surface the fault for diagnosis. Once the cause is understood and
resolved, `retry_job` can retry a task job with its original spec by default;
the retry continues from the prior attempt's worktree, including uncommitted
changes. Pass `fresh_start: true` to `retry_job` when a clean start from main is
intentional. If the prior worktree and branch are unavailable, retry starts
from main. The spec remains rooted in the original task; use `append_spec` only
for additional guidance. The retry preserves the same task identity and
available worktree contents. Use a
follow-up task only for a deliberate code change, not to disguise the engine
fault.

**Never:** Treat it as a blocker, rewrite the spec to address an engine fault,
retry blindly in a loop, or record a validator status in the validators'
place.

**Operator:** Escalate the engine fault to the operator for diagnosis or repair.
`snodo authorize` is not an internal-error recovery action.

### `environment_error`

**Means:** The coder could not be invoked because the execution environment is
not ready (for example, a required executable or container runtime is missing).
It is the fifth canonical halt, but not one of the validation results returned
by `validate_task`, which does not invoke a coder.

**Next:** Inspect the error hint and `get_job_logs`; repair the environment
where the job runs. Then retry the task with `retry_job` and the unchanged
recorded spec. The task ID/worktree reuse keeps earlier work available for
inspection. If the fault is not repaired, stop and report it rather than
spawning more attempts.

**Never:** Classify it as a task blocker or validator failure, alter the spec
to mask a missing runtime, retry blindly in a loop, or record a verdict/status
for validators.

**Operator:** The operator is needed to install or configure the missing
runtime/credential or otherwise repair the execution environment. This does
not call for `snodo authorize`.

## Job outcomes beyond the five halts

## From a non-completed status to its cause

Start with the job ID and task ID shown by the run. The job record, task record,
session checkpoint, and audit log answer different questions; use the CLI views
below rather than treating the printed halt payload as the only copy.

| Status or signal | Where to look | What to do next |
| --- | --- | --- |
| Job is `failed`, or its exit code is non-zero | `snodo job status <job_id>` for status/exit code and `snodo job logs <job_id>` for stdout/stderr; then `snodo task show <task_id>` for the halt and failure context | Read `final_decision`, `halt_type`, `phase`, `reason`/`hint`, and each validator result's severity. Repair the cause before retrying. |
| A structured halt was printed | The job's `.snodo/jobs/<job_id>/state.json` stores it under `halt`; the task's `.snodo/tasks/<task_id>/state.json` also retains local halt details. `snodo task show <task_id>` presents the task halt and failure record | Use the halt type and phase to distinguish a validator decision from execution/environment or engine trouble. For `environment_error`, no synthetic failure context is created, so use the halt/error details and logs to diagnose the environment. |
| Task context or the session record is needed | `snodo task show <task_id>` reads the active session checkpoint, including `decisions.halt` and `decisions.task_failure`; session details are available through `snodo session show <session_id>` | Use the recorded spec, attempt, branch, and validator context to decide whether to retry, repair, adjudicate, or create a separate follow-up. |
| You need historical/audit evidence | `.snodo/audit.log` records append-only events such as `spec_replaced` and `task_unmerged`; `snodo meta <job_id>` shows the job's metadata | Correlate the task/job IDs and event history with the current job and task records. |
| Task is resolved but not on the base branch | `snodo job status <job_id>`, `snodo job logs <job_id>`, `snodo task show <task_id>`, and the `task_unmerged` audit event; the run reports the reason and branch/worktree | Preserve the work and merge the printed branch by hand when there is a branch (`git merge <branch>`); for degraded isolation, inspect and commit the changes in the working tree instead. Do not rerun the task just to merge it. |

A finished job with exit code 0 is a success, even if an earlier attempt of a task halted; when a retry resolves that halt and the job completes, the earlier halt does not change the result. A job that fails or ends unmerged keeps its halt as the reason.

The terminal CLI run exit codes are **0** for completed, **1** for failed (including
preflight or isolation failure), and **2** for completed but not merged. A job
wrapper reports code 2 as `unmerged`; use both the status and exit code when
diagnosing a record.

Job status and validator outcome are different fields. Check both
`get_job_status`'s `status` and `exit_code`; for plan jobs also inspect per-task
statuses (for example with `get_plan`). `get_job_logs` provides stdout/stderr
context. A job's terminal status alone does not prove that all work passed or
landed.

### `unmerged`

**Means:** The job wrapper assigns `unmerged` when the run exits with code 2:
the work finished, but did not land on the base branch. It is not a new halt or
a validator verdict. In a plan, `unmerged` can also be the task status when an
eligible auto-merge attempt failed. A plan task marked `completed` may also
have work that is not on the base branch when auto-merge was disabled; check
the plan/job detail rather than infer merge from that word alone.

Resolved work can remain unmerged when the configured delivery mode does not
use local auto-merge, the closure did not resolve, isolation degraded or no task
worktree was created, the task branch has no changes, or `SNODO_BENCHMARK=1`.
When a branch exists, the run prints its name and `git merge <branch>`; when
isolation degraded, it says the changes are in the working tree and to commit
them there. A plan task may also be `unmerged` after an eligible auto-merge
attempt fails.

**Next:** Inspect job status, logs, and the plan/task details. Keep the branch
and work available for review; arrange a corrective follow-up task if the
merge conflict or remaining work needs code changes. If the task branch itself
needs resolution, have the operator resolve it and then re-evaluate/merge the
work under the normal process.

**Never:** Claim the change landed, rerun the task just to merge it, discard
the unmerged work, or mark it completed in place of actual validator/merge
evidence. Do not retry blindly; a retry is for re-running a task, not merging
an existing branch.

**Operator:** The operator is needed when resolving a merge conflict or
deciding how to land the retained branch. `snodo authorize` applies only if a
separate validator `escalate` requires adjudication.

## Retrying a task

Retry only after inspecting the corresponding halt, logs, and task context and
addressing the diagnosed cause. For the CLI task retry (`snodo run --retry
<task_id>` or `snodo job retry <job_id> [description]`), the spec choices are:

| Retry form | Spec behavior |
| --- | --- |
| Bare `--retry <task_id>` | Keeps the recorded spec unchanged. |
| Positional description or `--append-spec <guidance>` on `snodo run --retry` | Adds guidance for this retry while retaining the existing spec. A positional description on `snodo job retry` has the same guidance behavior. |
| `--replace-spec <new_spec>` | Replaces the existing spec. The superseded spec is retained in failure context when present and recorded as a `spec_replaced` audit event. `snodo job retry` also supports this option. |

The CLI refuses `--append-spec` together with `--replace-spec`, and refuses a
positional description together with `--replace-spec`; append/replace flags
without a retry are also rejected on `snodo run`. A retry for a task that has no failure
context but has a verified unmerged branch attempts to merge that existing work
instead of rerunning the coder.

For MCP `retry_job`, the existing spec is used by default, and the retry
continues from the previous attempt's worktree so its changes remain available.
Pass `fresh_start: true` when a clean start is intended. `append_spec` adds
guidance; `revised_spec` is for an actual specification correction.

### Reused validator verdicts and judges that return no verdict

A retry can reuse a cached validator verdict when the task spec and the
repository tree it judged are unchanged. This applies to any verdict severity
(pass, warn, or blocker); retry evidence is not part of the cache key. If a
validator is called fresh, it still receives the retry evidence.

There is a narrower rule for a `pre_execute` judge whose declared tools are
only `read_file`, `list_files`, and `summarize_directory`, when a workspace and
completion function are available. Its verdict is tied to the spec and the
workspace reads and decision shortlist recorded with it, rather than to the
whole repository tree. On retry, those recorded reads are checked again. The
verdict is reused only if every file's returned content, every directory
listing, the missing-file results, and the shortlist are unchanged. If a file
read or listing changes, a file becomes present, or the shortlist changes, the
judge is called again. A verdict without a complete read record is not reused.
A change in a part of the workspace the judge never read does not by itself
require a new judgement. Other validators keep the spec-and-tree rule above.
See [ADR 021](decisions/021-recovery-builds-from-original-task.md) for the
retry verdict-reuse decision.

A judge that reaches a verdict-only turn but returns no usable verdict gets one
extra verdict-only attempt. If that attempt also returns no verdict, the task
fails closed as a validator error, not as a pass or an adjudication request. The
reported diagnostics include the provider finish reason, completion-token
count, and whether response text was returned; inspect them with the validator
error and job logs when deciding whether to repair the provider or retry.

### A `completed` job with a non-zero `exit_code`

**Means:** This is an inconsistent success signal. The job wrapper in the
current code writes `completed` for exit code 0, `unmerged` for exit code 2,
and `failed` for other non-zero exit codes. Therefore it does not normally
produce `completed` with a non-zero code. If an orchestrator sees that
combination (for example in a mixed or stale record), it must not infer
success from `completed` alone.

**Next:** Re-read `get_job_status` and inspect `get_job_logs`; for plan jobs,
inspect each task's recorded result too. Preserve and report the conflicting
signals. After identifying the actual failure and fixing its cause, use
`retry_job` for a retryable task failure, or create a focused follow-up task
when additional judged work is required.

**Never:** Declare success, set a status to completed on behalf of validators,
or repeatedly retry without understanding the non-zero exit. Do not use
`propose_adjudicate` to resolve a process exit code.

**Operator:** Ask the operator to investigate when the status and exit code
remain inconsistent or the cause requires environment/engine repair.
`snodo authorize` is needed only if independent validator output is
`escalate`, never just because the exit is non-zero.

## After an incomplete run: genuine catch, or room to improve the protocol?

When a job, plan, task or queue ends without completing, take a short look at why before the next attempt. Read the evidence first: the halt reason, the validator verdicts, the job log and the audit events. Then name the cause and place it in one of three groups.

A genuine catch is a validator or guard stopping work that needed stopping, for example a contradiction with an accepted decision record, an unverified merge, a dirty main, or a real workspace escape. This is the protocol doing its job. Fix the work (the spec, the code or the decision record) and rerun.

The protocol could improve when a validator misfires (a criterion it cannot verify, a rename read as a deletion), when an infrastructure fault is reported as a code failure (an unreachable gate host, a full disk, a stale lock, a provider usage limit), when a guard fires on a file the operator owns, when recovery starts although nothing can be fixed, or when the message does not say what to do next. For each of these, suggest one concrete improvement: the protocol field, validator criterion or code change that would have avoided the stop, with the evidence that supports it.

Anything else is an environment or operator matter (a killed process, a credential, a quota). Say so plainly and move on.

Record each finding in one line: task, reason, which group, suggested improvement. Suggest changes to the protocol and leave making them to the operator.

When a finding has a concrete protocol change behind it, offer it to the user in the conversation first. Say what you would change, the evidence that supports it, and what protection the change might remove. If the user agrees, call `propose_protocol_edit` with the edits, the etag you read from the current protocol, and the evidence references. That stores a proposal only; then give the user `snodo protocol apply` to run at a terminal, or point them to the Protocol view in the dashboard. The agent never applies the change itself: the operator reviews the diff and confirms it, and a backup file named after the time is written before the protocol is replaced. The protocol `version` field stays as it is.

To judge a change later, run `snodo protocol analyze` and compare the time-based cohorts split at saved protocol backups; a project with no saved backup has one cohort. First pass means the first coder attempt passed or warned. The text report has a summary table across cohorts, then a validator table per cohort sorted by blocker rate and a small usage table. Validators with fewer than five runs per cohort are folded into one `Other` row. Recoveries and escalations per task are shown as compact decimal values (up to four decimal places); cohorts with no finished tasks show dashes for unavailable measures. Its opening note gives the count and first few unassigned task IDs and the distinct unmatched review IDs; `--json` retains the complete lists. Read first-pass completion, recoveries, escalations and environment faults together with the review outcomes, and treat the numbers as an association with the change rather than proof of cause. Fewer blockers alone is not an improvement.

## Keep status and judgement separate

`record_task_status` records an operator's account outside the engine loop; it
does not create a validator verdict, prove that work ran, or prove that it
merged. Never use it to manufacture a pass or to replace the validators'
status. Use a focused, judged follow-up task for new corrective work, and do
not call `retry_job` repeatedly without first inspecting the outcome and
resolving its cause.
