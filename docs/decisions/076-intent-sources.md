# ADR 076 — Intent sources

## Status

Accepted (2026-12-27). Fixes #2343. Amends
[ADR 060](060-intent-record.md).

## Context

[ADR 060](060-intent-record.md) records operator intent as a first-class
record that is written once and never edited. Whether an intent was acted on
is read from the plans that point to it through `intent_ref`. The record may
carry one optional GitHub issue reference, and `intent_recorded` is a
local-only audit event. Intents today come from the operator directly.

Operators also track work in external issue services, and want open items
there to become intents without re-typing them. The
[integration categories](../specs/integration-categories.md) note lists the
categories considered so far and has no category that reads external issues
inwards. Integration plugins register in entry-point groups; trackers use
`snodo.trackers`, and a category has named operations with argument and
result schemas in `packages/snodo-tools/src/snodo/integrations/contracts.py`.
The name `intake` is already taken: `snodo intake` and the MCP intake tool
propose validator criteria from ADR prose
([ADR 044](044-intake-proposes-criteria.md),
[ADR 064](064-intake-proposes-decision-records-from-code.md)).

Text from an external service is untrusted. The coder prompt in
`packages/snodo-engine/src/snodo/coders/litellm.py` interpolates a task
description raw, so text from outside that reaches a spec reaches a model as
instructions.

## Decision

1. **A new integration category `intent_sources`.** It uses the entry-point
   group `snodo.intent_sources` and defines one operation, `pull`, which reads
   open items from an external service and records them as intents.
2. **An optional `source` block on the intent record.** The record may carry
   `source` with `service`, `target`, `external_id`, `url`, `fetched_at`,
   `author` and `author_role`. The existing `issue` field keeps its meaning.
3. **The intent records are the ledger.** An item whose external id was
   already recorded is skipped when its text is unchanged. A changed item is
   recorded as a new intent that supersedes the earlier one, following the
   fix-forward rule of [ADR 060](060-intent-record.md).
4. **No intent lifecycle status.** An imported intent is recognised by its
   source block. Whether it was acted on is read from the plans that point to
   it through `intent_ref`.
5. **Imported text is untrusted data.** It is stored as given, capped to the
   intent text limit with a visible truncation marker, and an orchestrator
   confirms with the operator before planning from an intent that carries a
   source block.
6. **The audit and cloud contracts stay unchanged.** `intent_recorded` and
   the cloud contract remain as described in [ADR 060](060-intent-record.md)
   and [ADR 073](073-plan-graph-event-carries-the-intent-id.md).

This decision adds no state, status, severity, halt type or audit event.

## Consequences

Open items from an external service can be pulled in as durable intent
records with their provenance attached. Re-running a pull skips unchanged
items and records changed items as superseding intents, so the intent records
show what was imported without a separate store. An imported intent is
distinguishable by its source block without a lifecycle field, and the
operator confirms before an orchestrator plans from imported text.

## Alternatives

A separate import ledger was rejected because the intents already record what
was imported. A trust or accepted status on the intent was rejected because it
adds a lifecycle state to a record that is written once with no status.
Naming the category `intake` was rejected because `snodo intake` and the MCP
intake tool already use that name.

## Rules

- Text pulled from an outside tracker is untrusted: stored as given up to the limit, and a person confirms before it is planned. A changed item becomes a new intent.
