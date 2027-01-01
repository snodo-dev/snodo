# ADR 073 — The plan graph event carries the intent id

## Status

Accepted (2026-12-24). Fixes #2220. Amends [ADR 060](060-intent-record.md).

## Context

The cloud sees plan names and statuses through the existing plan and task
events. It lacks wave dependencies, ticket titles, owned files, attempts,
validator models and the intent id. To connect a plan with the operator's
intent, the cloud currently guesses from plan names. [ADR 060](060-intent-record.md)
kept the intent id off the cloud wire and left the cloud interface unchanged.
[ADR 054](054-cloud-sees-recons-queues-and-delivered-commits.md) and the
[cloud sync specification](../specs/cloud-sync.md) describe the existing plan
history events and the wire contract.

The cloud side has agreed to an event name, an interface version and a shape.
It keeps the newest event per project and plan name and attaches the graph to
the plan row.

## Decision

1. **A new audit event type.** `plan_graph` ships at cloud interface version 10.
   Interface version 9 is a placeholder for a cloud-only change that needs
   nothing from this project.
2. **The intent id rides on this event.** `plan_graph` carries the intent id in
   `intent_ref` as a plain string, on this event only. `plan_proposed`,
   `plan_run` and `intent_recorded` keep their current shapes.
3. **When it is emitted.** The event is emitted on plan proposal, at run start
   and when a plan status write changes the graph. It is emitted only when
   cloud sync is on, and it is deduplicated by content digest.
4. **Holding for older leases.** Clients hold the event, with the rest of the
   chain, until the lease advertises interface version 10 or later. Older
   receivers are protected by that hold. The cloud advertises version 10 only
   after its ingest accepts `plan_graph`.

The event is described in the [plan graph specification](../specs/plan-graph.md).
This decision adds no state, status, severity or halt type.

## Consequences

The cloud can draw the plan graph from the audit trail, including wave
dependencies, ticket titles, owned files, attempts and validator models, and
can link plans to their intents directly. Plans recorded before interface
version 10 have no `plan_graph` event; the cloud continues to work from the
plan history events it already has. Older receivers see an unchanged chain
because the plan graph event and its suffix wait for a lease that advertises
version 10.

## Alternatives

Adding the intent id to `plan_run` was rejected because it changes a pinned
shape. Carrying the graph on liveness was rejected because liveness is a view
of now and keeps no plan history.

## Rules

- plan_graph is sent from interface 10 and carries intent_ref. plan_proposed, plan_run and intent_recorded keep their shapes.
