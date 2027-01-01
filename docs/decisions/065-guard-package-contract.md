# ADR 065 — TypeScript guard package contract

## Status

Accepted

## Context

Snodo needs a small TypeScript package that applies the existing protocol's
pre- and post-validation around an injected async call. It must work in both
Cloudflare Workers and Node without becoming a second source of protocol or
outcome semantics.

## Decision

The package is `@snodo/guard`, lives in this repository beside the Python
packages, and is versioned in step with them. Its core has no runtime
dependencies and uses no Node-only APIs, so it runs on Workers as well as Node.

It reads the same protocol config object as the Python engine and follows the
same disagreement-policy semantics. Both implementations replay a shared
fixture table generated from Python's `PolicyEvaluator`; this makes semantic
drift visible in tests rather than relying on parallel interpretations.

Only validators without tools are supported. Config loading rejects a
validator that declares tools and explains why: this package does not provide a
validator tool surface. The model call is an injected async function. The
package makes no network calls of its own and holds no keys.

The result reports Snodo's existing outcomes with their existing meanings: a
clean pass is `pass`; a pass with a warning is allowed and carries the warning
in its reasons (`warn`); a blocker remains final (`blocker`); and an escalation
blocks and is reported as `escalate`, leaving the caller to decide what to do
next. The guard has no authorize path. A judge error or unreadable answer
produces `validator_error`, blocks, and fails closed rather than being
downgraded to a warning. This applies ADRs 003, 015 and 018 as written and
amends none of them.

The guard adds no state, status, severity, halt type, or audit event to Snodo.

## Consequences

- TypeScript consumers can use the same protocol and outcome contract without
  coupling the core to a runtime or model provider.
- Shared Python-generated fixtures keep disagreement behavior aligned.
- Callers must provide the model function and handle escalation; tool-using
  validators are rejected at configuration load.
- No new Snodo state-machine or audit vocabulary is introduced.

## Alternatives considered

- **Map escalation to blocker.** Rejected: escalation is its own outcome under
  ADRs 003 and 015, while blocker is final and never overridable.
- **Give the package its own protocol or policy semantics.** Rejected: this
  would create a second source of truth and allow implementations to drift.
- **Allow validator tools or package-owned network access.** Rejected: the
  package remains tool-free and provider-neutral, with model execution injected.


## Amendment — Guard events and optional HTTP sink (2026-12-15)

The guard may report optional model, usage, and duration details on results and
emit one structured event per guarded phase through an optional `onEvent`
callback. Events include the call id, phase, policy decision, existing verdicts,
validator details, and caller-supplied metadata labels. They contain metadata
only by default; request and response content is included only by explicit
opt-in. The package also offers an opt-in generic batched HTTP sink; it does not
assume a receiving service.

Event delivery and the sink are fail-open observability: they never change a
verdict, block, or fail a guarded call. The sink does not throw or log its URL or
token, and drops events it cannot deliver. This adds no protocol or outcome
vocabulary, and changes no Python engine verdict, severity, outcome, state, or
event vocabulary.

## Rules

- @snodo/guard follows the Python policy, proven by the shared fixtures. It has no runtime dependencies, makes no network calls of its own, holds no keys and fails closed.
