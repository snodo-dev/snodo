<!-- snodo-guide topic="queues" summary="Validate and run queues" section="# Keep queues moving" -->
# Keep queues moving

Snodo moves plans forward; the orchestrator supplies judgement. Snodo's queue
runner processes a queue FIFO and stops at its first plan that ends `blocked`,
`errored`, or `unmerged`. The orchestrator writes plans, unblocks stopped work,
reorders plans, and nudges queues by starting another run. A runner exits when
there is nothing runnable; it does not wait for a future fix or for more plans
after that point. While a queue run is active, it re-reads the queue after every
plan so newly added or moved plans start in their present order without retrying
an unfinished plan in the same run.

Group work into plans. A plan is one clear intention. Waves group its tasks: tasks in a wave run in parallel, and waves run in series. Queues group and schedule plans. Dispatch a single task only for a true one-off with no related work. A plan with one task in one wave adds nothing. See [the one modelling rule](authoring-a-plan.md#1-the-one-modelling-rule).
A queue is a scheduler for plans, not a wrapper for one task or one plan.

## Organise queues by release

Name each queue for its target release followed by a short hyphenated theme, such
as `1.2-auth` or `1.2-docs`. Keep plans for one release in that release’s queue,
and remove finished or no longer relevant plans with `queue_remove`. Run one
queue at a time: wait for it to stop before starting the next. Although one
`queue_run` can run several queues (starting one runner per queue), use that
capability only with care.

Starting a queue that is already running is refused with
`Queue is already running: <queue> (pid <pid>, running for <age>)`. The pid
and age identify the runner holding the lock. A lock left by a dead runner
never blocks, because the lock releases when its process exits.

While a job runs, you can keep working anywhere in the checkout: add, edit, and
commit files as you normally would. The workspace-escape check flags changes
only to the files the running task owns, which are the paths named on the task
spec’s leading “Files that may change” line together with the paths its worktree
changed. When your work overlaps one of those files, the run reports an overlap
and Git’s merge handling decides what happens to the changes. When the owned set
is unknown, the check watches everything as before. See [ADR 066]
(decisions/066-operator-owned-plan-files-are-not-workspace-escapes.md).

For `push_branch` and `change_request` delivery, one successful queue run is
delivered as a single unit. Snodo keeps a `queue/<name>/integration` branch,
merges each completed plan into it, and pushes or opens one request at the queue
boundary after all plans in the run succeed. An interrupted or partial run keeps
that branch for the next run to resume. `--non-blocking` runs that skip a failed
plan do not deliver; rerun after resolving or removing the failure. With
`local_merge`, each plan continues to merge directly into the base branch.

This queue boundary is different from an ordinary plan run, which delivers to
the base (or push destination) after each fully completed wave, even if a later
wave is blocked. Inside a queue, that per-wave delivery callback is disabled;
completed plan work stays on the queue integration branch until queue delivery.
For ordinary-run details, see [Following a plan run](following-a-plan-run.md#plan-integration-and-delivery).

If queue delivery fails, the queue run exits non-zero and keeps its integration
branch and worktree for resolution and a later run. A plan leaves its queue only
when all its tasks are completed and its work has been delivered or it has no
remaining integration branch; a completed plan whose integration branch still
holds undelivered work stays in its queue for the next run.

Each queue run uses one base for every plan in the queue. With `push_branch` or
`change_request` delivery, Snodo records that base in the queue integration
record; a resumed run reuses the recorded base, and a different base on resume
is refused. Use `--base-branch` to choose it. See
[choosing the base branch](configuration.md#choosing-the-base-branch).

`snodo queue run` prints two checkout warnings before the `Base branch:` line:
one when the main checkout has uncommitted changes to tracked files, and one
when the checked-out branch differs from the resolved base. The warnings do
not stop the run. Untracked files do not count, and a base of `current` gives
no branch warning.

For first-use cleanup of inherited plans, see the [queue triage guide](queue-triage.md).

Whenever you start a queue run or report its progress, give the operator the
copy-ready `snodo logs <job_id> --watch` command with its real job id; it runs
from the project folder (see [following a run](following-a-run.md)).

## Read validation and decide

Call `queue_validate` before starting and whenever a runner exits or a queue
changes. It is a read-only report; take the indicated action before starting
more work:

- **Front runnable:** `runnable` is true. If `runner_active` is false, start
  `queue_run`; if a runner is active, follow its existing job instead of
  starting a duplicate.
- **Front stopped:** `front.stopped_by` gives the task, status, and reason.
  Read the plan and job evidence, then use the matching recovery recipe below.
  Do not skip the front in strict mode.
- **Plan no longer verifies:** `verified` is false and
  `verification_errors` explains why. Repair the plan/spec with the plan tools,
  confirm it validates, and validate the queue again before running it.
- **Order problem within a queue:** `order_problems` can report
  `later_plan_creates_cited_path`. The earlier plan needs something a later
  plan creates. Put dependent plans in dependency order with `queue_move`, or
  rewrite the plan/spec if the dependency is not real.
- **Path only another queue creates:**
  `other_queue_creates_cited_path` means this plan cites a path produced only
  in a different queue. Keep the dependency in one queue and order its plans
  producer first; do not rely on two queues finishing in a particular order.
- **Cross-queue file overlap:** `cross_queue_warnings` names queues that cite
  the same path. Put plans touching the same files in one queue, in dependency
  order. Shared files such as the changelog can still conflict when plans merge;
  resolve that with a corrective plan. Run queues one at a time by default.
- **Runner active:** `runner_active` means that queue already has a runner.
  `snodo queue validate` shows a live runner with its pid and age. Follow its
  `job_id` with `watch_job`; do not start another run for that queue.
  A lock report is not a substitute for checking the job's terminal result.

## Keep the unattended loop alive

1. Use `queue_list` and `queue_validate` to see the order, readiness, and any
   active runner. Write and validate plans with the plan tools. Use `queue_create`
   for a separate lane and `queue_move` to put dependencies in order.
2. Start runnable queues with `queue_run`. It returns a `job_id`; remember the
   job and queues it covers. Call `watch_job(job_id)` and hand the operator its
   browser link when returned; otherwise use `snodo logs <job_id> --watch`.
3. Use `get_plan` for per-task outcomes. Use `get_job_status` and
   `get_job_logs` for specific follow-up or diagnosis, not scheduled polling.
4. When the runner job is terminal, validate the queues again. A finished job
   may have stopped at a blocked, errored, or unmerged front; act on the report
   and evidence. When the front is runnable and no runner is active, call
   `queue_run` again. Repeat for the whole unattended session.
5. Independently set a self-check for about every 10 minutes. On each tick,
   confirm that this orchestration loop is still alive, that its next watch or
   action is scheduled, and that no completed runner was left without
   validation. A live job does not
   prove the orchestrator itself will wake up to handle its exit.

There is no need to keep a runner alive after it exits. Revalidation and a new
`queue_run` are the nudge after adding a plan, fixing a stopped front, or seeing
that the runner has drained its current work. Plans that pass `validate_plan`
join the back of `default` unless already queued.
Use `queue_remove` to take a plan out of a queue without deleting its plan
records; use it only when the plan should no longer run in that lane.

## Unblock the front plan

- **Blocked:** Read `get_plan`, the task halt/reason, and relevant job logs.
  Correct a wrong spec with the plan tools, or use the evidence to write a
  focused corrective plan when the implementation is wrong. Validate the plan
  and queue, then call `queue_run` again. Never bypass a validator blocker or
  blindly repeat unchanged work.
- **Errored:** Inspect `get_job_status` and `get_job_logs` to distinguish a
  transient, repaired execution problem from a bad spec or persistent engine,
  provider, or environment fault. After fixing the cause, retry by calling
  `queue_run` again; otherwise stop and leave the fault for the human. Do not
  spin on repeated errors.
- **Unmerged:** Inspect the plan and job logs to understand the conflict and
  preserve the unmerged work. Resolve the conflict against the merged result,
  or write a corrective plan against that result, then validate and call
  `queue_run` again. Do not claim it landed or rerun unchanged work just to
  merge it.

Write a **corrective plan and move it to the front** when a focused, separately
judged change must happen before the stopped plan can safely continue, or when
the existing plan's completed/recorded work should be preserved rather than
rewritten. Use `queue_move` to place that correction before the plan it
unblocks. Repair the original plan in place only when its spec/structure is
wrong and changing it will not erase or misrepresent prior evidence.

## Choose safe lanes

Keep dependent plans in one queue, producer before consumer; plans touching the
same files also belong in one queue, in dependency order. Shared files such as a
changelog can still conflict when plans merge; resolve an unmerged result with
a corrective plan. Only tasks inside one wave always run in parallel. For plans
and queues, start one queue, wait for it to stop, then start the next.

While a job runs, you can keep working anywhere in the checkout: add, edit, and
commit files as you normally would. The workspace-escape check flags changes
only to the files the running task owns, which are the paths named on the task
spec’s leading “Files that may change” line together with the paths its worktree
changed. When your work overlaps one of those files, the run reports an overlap
and Git’s merge handling decides what happens to the changes. When the owned set
is unknown, the check watches everything as before. See [ADR 066]
(decisions/066-operator-owned-plan-files-are-not-workspace-escapes.md).

Running several queues in one `queue_run` is supported: it starts one runner
per queue, and cross-queue runners proceed independently rather than waiting for
one another. Parallel queues that collide at merge can surface as `unmerged`;
running one queue at a time remains the default.

`--non-blocking` leaves a blocked, errored, or unmerged plan in place and lets
later plans in that queue run. Use it only when every later plan is independent
of every plan it might pass: these must be independent plans, and leaving the
stopped change behind must be acceptable. `--parallel-run N` is safe only
together with `--non-blocking`, and only when up to N plans in that same queue
are mutually independent with no ordering or file conflict. These options relax
FIFO within one queue only. They are unsafe for producer/consumer work, shared
files, or any queue where later work assumes the front plan succeeded.
Strict FIFO, one plan at a time, is the default.

## Stop and leave a human a useful note

Stop nudging a queue when progress requires human judgement or access: an
`escalate` decision, credentials or environment repair, an unresolved merge
conflict, repeated unexplained errors, or a dependency/overlap you cannot make
safe. Also stop when the work is complete or no queue is runnable and there is
no justified next plan. Do not keep nudging or retrying forever. Leave a concise
note with the queue and plan, job IDs, last status/reason and relevant logs,
what landed or remains unmerged, what you tried, and the precise human decision or repair needed.
After a queue is parked, start the next queue only once its runner has stopped;
do not run other queues concurrently by default.

## Example: one overnight session

At 22:00, validate `default` and `docs`: `default` contains an API plan then a
dependent client plan, while `docs` has independent work. Keep the dependent
pair in `default`, check overlap warnings, and start only `default`. Watch its
job and keep the separate 10-minute self-check scheduled. At 23:10, the API
plan is `blocked`; read its halt and logs, prepare a focused corrective plan,
and `queue_move` it to the front of `default`. Re-run `default`; when it exits,
validate and nudge it again so the client plan can proceed after its dependency.
Once `default` has stopped, validate and start `docs`. If the correction needs
human authorization or a conflict cannot be safely resolved, leave `default`
parked with the note above, then run `docs` only after the first runner stops,
and report what the morning operator must decide.
