# ADR 084 — A running review is reported like a recon

## Status

Accepted (2026-12-31). Fixes #2658. Builds on
[ADR 054](054-cloud-sees-recons-queues-and-delivered-commits.md),
[ADR 079](079-recon-progress-and-answers-at-interface-14.md) and
[ADR 081](081-fast-reports-while-now-is-open.md). Amends
[ADR 082](082-a-review-advises-the-protocol-blocks.md) in its point "It is in
no audit log and is not sent to snodo cloud": the metadata and progress of a
running review may now be sent, but the text of the change stays out of both.

## Context

`snodo review` already keeps a record in the snodo home and the local
dashboards show it. On 2026-12-31 the operator decided that running reviews
should also be shown in the cloud, including those that automation started.
The cloud side agreed on that shape the same day, and asked for the two recon
events as well, so that the tokens of a review are counted.

A review is ongoing work like a recon: it has an id, a start time, models
working in lanes, a change reference and an end with a finding count. It is
not new engine vocabulary. The cloud also drops keys it does not know, so
without a new interface version a review would arrive as a recon without a
question.

## Decision

1. **A running review is reported in `recons` like a recon.** Under a lease
   advertising interface 16 or later, an entry for a review in the ordinary
   snapshot has `id` starting with `review_`, `kind` `"review"`, `started_at`,
   `agent_count`, `base` and `head` as short commit ids or `pull_request` as a
   number, `origin` `"local"` or `"ci"`, and `agents` with `lane`, `model`,
   `turns`, `last_event`, `last_tool` and `last_activity_at`. In the fast
   report the entry has `id`, `kind`, `started_at` and `agents` with `lane`
   and `model`. An entry of a recon has no `kind`.
2. **The two recon events carry the review fields.** `recon_started` may
   carry `kind`, `base`, `head`, `pull_request` and `origin`;
   `recon_completed` may carry `kind` and `finding_count`. For a review,
   `query` and `summary` are empty strings, `paths` is an empty list, and
   there is no `answers`. A recon has none of these new fields, and its events
   are the same as today.
3. **The diff and the findings never leave.** The diff, file names, the title
   of a pull request, findings and error texts are never sent. A review is
   sent only with `cloud.sync_enabled`, in a repository that is a snodo
   project, and under a lease that advertises interface 16 or later. A review
   that was stopped ends as failed.
4. **An older lease sees none of it.** Under a lease below 16, nothing of a
   review is sent and nothing is held back for later. Receivers of interface
   v5 and later get what they get today.
5. **The version is 16 because old receivers drop unknown keys.** Without a
   version boundary the new review fields would be dropped and a review would
   look like a recon without a question. Interface 16 keeps the ingest batch at
   interface 11 and adds no state, status value, severity, halt type or audit
   event type. The operator approved the change of the cloud contract.

The wire details are in the [cloud sync specification](../specs/cloud-sync.md).

## Consequences

The operator can see a running review in the cloud beside the recons,
including one started by automation, and the tokens of a review are counted
through its two events. Only metadata, progress and the finding count leave
the machine; the diff, file names, the pull request title, findings and error
texts stay out of the audit log and the cloud. A lease below interface 16 sees
the same snapshots and recon events as before, and no review is held back for
it. With `cloud.sync_enabled` off, or outside a snodo project, nothing of a
review is sent.

## Alternatives

A separate event type or a new state for reviews was rejected because no new
vocabulary is needed and a review is shaped like a recon. Sending the review
fields under interface 15 was rejected because the cloud drops unknown keys and
would show every review as a recon without a question. Sending the diff, file
names, pull request title, findings or error texts was rejected because the
record holds no content and the review leaves the text of the change out.
Holding a review back under an older lease was rejected because the older cloud
can show the recon events it already understands, and nothing should stall for
an older cloud.

## Rules

- A review is reported to the cloud from interface 16 only. The diff, file names, titles, findings and error texts are never sent.
