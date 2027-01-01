# ADR 072 — Telemetry is opt-in OpenTelemetry

## Status

Accepted (2026-12-23). Fixes #1919.

## Context

Operators want live logs, liveness and metrics from snodo's own processes.
The dashboard observes its own view of a run and cannot supply process-level
evidence when the dashboard is closed or the process is short-lived.

Several existing contracts constrain where this telemetry can live:

- The audit chain is hash-linked and its recorded bytes cannot change.
- ADR 034 keeps cost and token usage in operational telemetry and out of the
  audit trail.
- The cloud wire is versioned and additive-only
  (`docs/specs/cloud-sync.md`).
- Foundation cannot import higher layers, so a telemetry module placed there
  has to stand on the Python standard library and its own optional dependency.
- A plan run spans several short-lived processes, so metrics need to leave
  each process before it exits.

Adding an optional dependency is a project decision in its own right.

Related records: ADR 034 (cost attribution is operational telemetry).

## Decision

This record cites ADR 034 and the cloud-sync contract and amends neither.

1. **Opt-in OpenTelemetry export.** A module in the foundation package emits
   metrics and structured logs over OTLP when
   `OTEL_EXPORTER_OTLP_ENDPOINT` is set and the optional `telemetry` extra is
   installed. With the variable unset, or with the extra absent, the module
   does nothing and opens no exporter.
2. **Existing records are unchanged.** The audit log, its hash chain, and the
   cloud wire keep their current shape and contents. Telemetry adds no audit
   event, field, status, severity or halt type.
3. **Bounded metric attributes.** Metric attributes use a closed, low
   cardinality set such as mode, outcome, surface or version. Task ids, job
   ids, paths and other identifiers stay in structured log fields only.
4. **One source of truth per fact.** A fact already held by the audit trail,
   job state or the cloud wire is read from that source or correlated to it
   through trace and log fields. Telemetry stores a second copy only where
   the original is process-local and short-lived.

## Consequences

Accepting this record adds one optional dependency group and one foundation
module. Default installs and default runs make no telemetry network call.

Because a plan run spans several processes, push export carries each
process's measurements to a collector without a scrape endpoint or
per-process files. Foundation stays free of imports from higher layers.

Operators who set the endpoint and install the extra get live logs and
metrics for every snodo process. Everyone else sees no behavioural change.

The dashboard stays a view of snodo state and does not become the telemetry
collector.

A later accepted record or an amendment supersedes this record.

## Alternatives

- **A `/metrics` route on the dashboard.** The dashboard can be closed, and a
  short-lived CLI process has no dashboard in which to expose a route.
- **Per-process Prometheus text files.** A plan run leaves one file per
  process, collection requires a reader for each file, and short-lived
  processes need cleanup rules that add a new state surface.
- **Rewriting job output as structured text.** Job logs are operator-facing
  output with a documented format; changing it breaks readers and still gives
  no metrics or cross-process correlation.
- **Adding a log-level field to audit events.** This changes the hash-linked
  audit bytes and mixes presentation concerns into the attestation.

## Rules

- Telemetry is opt-in through OTEL_EXPORTER_OTLP_ENDPOINT. Metric attributes never hold ids or paths. Audit log and cloud contract do not change for it.
