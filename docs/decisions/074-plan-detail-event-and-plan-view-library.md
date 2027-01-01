# ADR 074 — The plan detail event and the shared plan view library

## Status

Accepted (2026-12-25). Fixes #2254. Amends
[ADR 073](073-plan-graph-event-carries-the-intent-id.md).

## Context

The dashboard rendered the plan detail view from sources in
`snodo/web/static`, and snodo-cloud needs to show the same view from the audit
trail. Two copies of the view or of the detail builder would drift apart.
[ADR 073](073-plan-graph-event-carries-the-intent-id.md) added `plan_graph` at
cloud interface version 10 for the plan's graph, and restricted `intent_ref`
to that event. The graph omits the rest of the dashboard detail: the run
window, compact plan events, sibling plans, usage, validator models and
selection, intent text and delivery state. The detail builder also moved into
`snodo-foundation` so the web layer, the MCP server and the CLI share one
builder. The cloud side agreed to a second event, an interface version and an
envelope.

## Decision

1. **One view, one package.** `packages/snodo-plan-view` (`@snodo/plan-view`)
   is the source of truth for the plan view. `make plan-ui` copies its sources
   into `snodo/web/static`. Hosts import `mountDetail` or `mountPlanView` and
   the stylesheet, and pass the detail shape from `src/types.ts`.
2. **The builder lives in foundation.** `build_plan_detail` and the payload
   helpers (`build_plan_detail_payload`, `plan_detail_digest`) live in
   `snodo.infrastructure`. The web layer imports them; lower packages do not
   import `snodo.web`. The payload builder drops the dashboard-only `now`
   block, strips the project root from strings and bounds the envelope to
   256 KiB.
3. **A new audit event at interface 11.** `plan_detail` ships at cloud
   interface version 11. Its envelope is `detail_version` (1), `plan_name`,
   `intent_ref`, `truncated` when true, and `detail`. Clients hold the event
   and its hash-chain suffix until the lease advertises version 11, and the
   emitter skips while a cached lease advertises less. The event is emitted
   when `plan_graph` is emitted and at plan end, and the newest copy per
   project and plan name wins in the cloud.
4. **The intent id rides on `plan_detail` too.** ADR 073 said `intent_ref`
   rides on `plan_graph` "on this event only". This record extends that to
   `plan_detail` as the second event. `plan_proposed`, `plan_run` and
   `intent_recorded` keep their current shapes.
5. **The state machine is unchanged.** The decision records an unchanged
   state machine and adds no new state, status value, severity or halt type.
   The event is a read-only snapshot of existing plan state.

The event is described in the [plan detail specification](../specs/plan-detail.md).
The wire rules are in the [cloud sync specification](../specs/cloud-sync.md).

## Consequences

The cloud renders the same plan detail as the dashboard from the audit trail.
The dashboard and the cloud share one view implementation, one detail builder
and one detail shape. Task specs, diffs, log text, absolute paths, secrets and
the live `now` block stay off this wire. Plans recorded before interface
version 11 have no `plan_detail` event, and the cloud continues to work from
`plan_graph` and the plan history events it already has. Older receivers see
an unchanged chain because the event and its suffix wait for a lease that
advertises version 11. A detail that remains over the size cap after trimming
is not sent, and `truncated: true` marks a reduced copy as incomplete.

## Alternatives

Sending a bespoke cloud summary was rejected because it duplicates the detail
builder and drifts from the dashboard view. Keeping the view inside the
dashboard and copying it into each host was rejected because the copies drift
apart; one package keeps a single source of truth. Widening `plan_graph` was
rejected because it changes a pinned event shape and mixes the graph with the
detail. Shipping `plan_detail` without its own interface version was rejected
because older receivers cannot accept the new event.

## Rules

- The plan view has one source, packages/snodo-plan-view, copied by make plan-ui. Lower packages never import snodo.web.
- plan_detail is sent from interface 11 without the now block and without absolute paths, at most 256 KiB.
