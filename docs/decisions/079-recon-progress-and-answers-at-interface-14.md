# ADR 079 — Recon progress and answers at cloud interface 14

## Status

Accepted (2026-12-29). Fixes #2422. Amends
[ADR 054](054-cloud-sees-recons-queues-and-delivered-commits.md) and builds
on [ADR 056](056-full-task-spec-by-hash.md).

## Context

[ADR 054](054-cloud-sees-recons-queues-and-delivered-commits.md) lets the
cloud see running recons and a summary of about 2,000 characters for the
whole recon. In this project the median answer of a single agent is about
12,500 characters, so nearly all output is cut. Nothing says how far each
agent is. The operator asked to see both. The cloud side has agreed to the
contract below.

## Decision

1. **Each live recon carries per-agent progress.** Under a lease advertising
   interface 14 or later, each item of `recons` in the live snapshot carries
   `agents`, one entry per agent: `lane` (integer), `model`, `turns` (tool
   turns so far), `last_event` (a kind snodo already records in the recon's
   event log: `start`, `tool_turn`, `failover`, `finish`, `failure`),
   `last_tool` (the tool's name only), `last_activity_at`, and `answer_hash`
   once that agent has answered.
2. **Each full answer travels once by content hash.** Under the same lease,
   an agent's full answer is uploaded once to
   `PUT /v1/live/answers/{sha256}`, with the same credentials and rules as
   task specs under [ADR 056](056-full-task-spec-by-hash.md). The hash is the
   SHA-256 digest of the uploaded answer. An answer is at most 64,000
   characters, including the truncation marker. The hash may arrive before
   the body.
3. **`recon_completed` names each agent's answer.** Under the same lease, the
   event carries `answers`, one entry per agent with `lane`, `model` and
   `answer_hash`, which is null when the agent failed. `summary` stays as it
   is.
4. **An older lease gets no part of this.** None of these fields or uploads is
   written or sent unless the current lease advertises interface 14 or later.
   Nothing is held back under an older lease; such a recon keeps its summary
   only and its `recon_completed` event is sent as before.
5. **The snapshot shows progress, not payloads.** Tool arguments, file paths
   and error texts of a running recon are not part of the snapshot. A full
   answer can quote code, because agents quote it. That goes beyond what the
   summary did, and this record says so plainly.
6. **The switch and the question stay as they are.** `cloud.sync_enabled`
   stays the single switch. The full question is not sent again:
   `recon_started` already carries it.
7. **No new vocabulary.** No new state, status value, severity, halt type or
   audit event type is introduced.

The wire details are in the [cloud sync specification](../specs/cloud-sync.md).

## Consequences

The operator can see each agent's progress while a recon runs and read each
full answer after it finishes, up to the 64,000 character bound. A lease on
interface 13 or earlier sees the same snapshot and `recon_completed` event as
before. With `cloud.sync_enabled` off, nothing for this path is recorded or
uploaded. Recon answers become the one place where quoted code can leave the
machine; running progress still carries no tool arguments, file paths or error
texts.

## Alternatives

Sending tool arguments or error texts in the snapshot was rejected because
they can carry file paths and code beyond the answer contract. Sending only a
larger summary on `recon_completed` was rejected because it still cuts a
median answer and cannot show progress. Holding the event under an older lease
was rejected because the summary remains valid and nothing should stall for an
older cloud.

## Rules

- Recon progress and full answers go to the cloud from interface 14 only. Tool arguments, paths and error texts of a running recon are never sent.
