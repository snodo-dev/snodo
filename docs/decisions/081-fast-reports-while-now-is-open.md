# ADR 081 — Fast reports while Now is open

## Status

Accepted (2026-12-29). Fixes #2506. Builds on
[ADR 054](054-cloud-sees-recons-queues-and-delivered-commits.md) and
[ADR 079](079-recon-progress-and-answers-at-interface-14.md); changes neither.

## Context

A run reports to the cloud at most once per interval, 60 seconds by default
([cloud sync specification](../specs/cloud-sync.md), "At most one push per
interval per session"). An agent that works for 20 seconds is often never seen
on the page Now. snodo has no open port and the cloud cannot reach it, and this
stays so. The operator chose the design below on 2026-12-29, and the cloud side
has agreed to it.

## Decision

1. **The ordinary snapshot stays as it is.** Under a lease advertising
   interface 15 or later, the cloud's answer to a snapshot is JSON and may
   carry `now` (true while somebody has Now open for this session) and
   `every_seconds`.
2. **An answer with `now: true` adds a fast report.** snodo also sends a fast
   report to the same address as the snapshot, with the same token. Its body
   has `"report": "now"` at the top level. A body without `report` is an
   ordinary snapshot.
3. **The fast report carries only what is running.** Its body holds `report`,
   `session_id`, `snapshot_at`, `calls` and `recons`. A call has `id`, `role`,
   `model`, `task_ref` and `started_at`, at most 50 calls. A recon has `id`,
   `started_at` and `agents`, with `lane` and `model` for each agent that has
   not answered yet. Empty lists are sent too: they say that nothing runs. The
   question of a recon, tool names, paths, prompts and error texts are not in
   it. The cloud refuses a body over 16 KB.
4. **Fast reports run every 10 seconds by default.** `every_seconds` in an
   answer changes the interval between 10 and 60 seconds; a value outside that
   range is taken as the nearest of the two. The setting
   `cloud.liveness_interval_seconds` holds for ordinary snapshots only.
5. **Three answers without the flag stop them.** The answers to both kinds of
   report carry the flag and are counted together. After three answers in a row
   without `now: true`, the fast reports stop. A fast report that fails counts
   as an answer without the flag. The next answer to a snapshot with
   `now: true` starts them again.
6. **A fast report never changes the ordinary path.** A 429 answer to a fast
   report skips that one report and is not counted. A 400 or 404 answer stops
   the fast reports for this session until the process ends, without a message
   to the person. No answer to a fast report changes the ordinary snapshots or
   refuses the session.
7. **One process sends them for a session, while work runs.** For one session,
   one process at a time sends fast reports. They end when nothing runs any
   more.
8. **The existing switch and gates stand.** `cloud.sync_enabled` stays the
   single switch. Under a lease advertising interface 14 or lower, nothing of
   this happens.
9. **The cloud decides how long they last.** There is no client-side longest
   time for fast reports. It is the cloud's matter: it stops sending the flag.
10. **No new vocabulary.** No new state, status value, severity, halt type or
    audit event type is introduced.

The wire details are in the [cloud sync specification](../specs/cloud-sync.md).

## Consequences

The page Now sees a short run while it happens, a few seconds after it starts,
without shortening the ordinary snapshot interval for everyone. The extra
traffic exists only for sessions with Now open and stops soon after the cloud
stops sending the flag. A fast report carries no recon question, tool name,
path, prompt or error text. With `cloud.sync_enabled` off, or on a lease of
interface 14 or lower, nothing changes.

## Alternatives

A shorter interval for everybody was turned down because of cost and traffic.
A connection from the cloud to the machine, or a stream, was turned down because
snodo keeps no open ports.

## Rules

- Fast reports are sent only from interface 15 while the cloud asks for them, by one process per session, and carry only what is running. They never change the ordinary reports.
