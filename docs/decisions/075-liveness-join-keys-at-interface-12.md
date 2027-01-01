# ADR 075 — Liveness join keys at cloud interface 12

## Status

Accepted (2026-12-25). Fixes #2267. Amends
[ADR 054](054-cloud-sees-recons-queues-and-delivered-commits.md) and
[ADR 074](074-plan-detail-event-and-plan-view-library.md), and builds on
[ADR 012](012-project-identity-from-git-remote.md).

## Context

The cloud renders a plan detail view from the `plan_detail` event and the plan
history events, but its live view cannot place a currently running plan, task,
job or model call on that detail view. The liveness snapshot carries a plan's
`name`, task `id` and job `id`, none of which is guaranteed to be the plan
detail's join keys: the plan folder name differs from display names, task and
job ids can carry retry and recovery suffixes, and in-flight model calls are
not represented at all.

Earlier wire additions each took their own cloud interface number. These join
keys are another snapshot-only addition; they change no audit event type and no
ingest batch.

## Decision

1. **The join keys ship as interface 12.** `CLOUD_INTERFACE_V12` is 12 and is
   the current interface version. The snapshot gains optional `plan_name` on
   plan nodes (`plan_name` in `plan_detail`), optional `task_ref` on task nodes
   and every job row (the `plan_detail` task id with retry and recovery
   suffixes stripped), and an optional top-level `calls` list of in-flight
   model calls `{id, role, model, task_ref, started_at}`. `role` is `coder`,
   `classifier` or `validator:<id>`; `started_at` is ISO UTC; only running
   calls are listed, newest first, at most 50 entries. All new keys are
   optional, so a body without them remains valid. A call never carries a
   prompt, log text or path.
2. **The join identity is the snapshot's `project_id` plus `plan_name` plus
   `task_ref`.** The snapshot already carries `project_id`, `scope` and
   `display_name` at its top level. The cloud joins on `project_id`, not on a
   name: no project name or basename key is added, and a name is never used to
   reconcile projects
   ([ADR 012](012-project-identity-from-git-remote.md), point 2).
3. **One interface bump, advertised after acceptance.** snodo-cloud advertises
   interface 12 only after its liveness ingest accepts the join keys. The
   interface 11 ingest batch remains the current ingest batch; interface 12
   adds only optional liveness keys.
4. **An older lease receives today's body.** A lease below 12 receives the same
   liveness snapshot as before, with no join keys and no `calls` list. The
   audit event types and ingest batch remain those of interface 11.
5. **No new state.** No plan, task, job or recon status value, severity or halt
   type is added.

The wire details are in the [cloud sync specification](../specs/cloud-sync.md).

## Consequences

The cloud can place a live plan, task, job and model call on its plan detail
view using stable identity rather than matching display names. Consumers on
interface 11 and earlier see an unchanged liveness body. The never-sent list is
unchanged: prompts, log text, absolute paths and secrets stay off the wire.

## Alternatives

Adding a project name or basename key was rejected because names are not
identity and cannot reconcile projects (ADR 012). Folding these keys into the
interface 11 plan detail event was rejected because they are liveness state,
not append-only history. Introducing a new audit event type or ingest batch was
rejected because the added data is part of the existing full snapshot.

## Rules

- The cloud joins on project_id, plan_name and task_ref, never on a name. A reported model call never carries a prompt, log text or path.
