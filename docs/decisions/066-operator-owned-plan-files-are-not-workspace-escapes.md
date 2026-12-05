# ADR 066 — Operator-owned plan files are not workspace escapes

## Status

Accepted. Amends [ADR 058](058-protected-path-advisory-guidance-and-merge-base-detection.md)'s clarification of 2026-10-30 on which files are watched.

## Context

The host-CLI workspace-escape check compares the primary checkout with a snapshot taken before the coder starts. The October 30 clarification in ADR 058 says plan definition files and `protocol.yml` are watched, and notes that operator edits cannot be distinguished from coder edits. As a result, adding, editing, or committing any plan while a job runs can fail that job, even when the change is ordinary operator work on another plan. This also forces queues to idle between plans.

## Decision

The workspace-escape check remains detection only. It does not prevent writes or distinguish who made a change. Authored files belonging to plans other than the one being worked on, and operator commits whose changes touch only those authored files or generated `.snodo` state, are operator-owned and are ignored by this comparison.

The running plan is identified by the name of its directory under `.snodo/plans`, not by the plan's declared name. A mismatch between the declared name and directory name therefore does not change which plan is watched. If the running plan cannot be determined, the check fails safe by continuing to watch every plan, as today.

The running plan's authored files, the protocol file, and every path outside `.snodo` remain watched. A coder that edits another plan's files inside its own task workspace is still caught by the existing protected `.snodo` path check ([ADRs 026](026-protocol-protected-from-agent-mutation.md) and [027](027-in-place-coder-snodo-mutation-halt.md)). No status, severity, halt type, or audit event is added.

## Accepted residual risk

A coder that has already escaped into the primary checkout and rewrites another plan's authored files there is no longer reported by this comparison. This is accepted because the check is detection only, containment is declared but not deployed ([ADR 051](051-coder-containment-is-declared-not-deployed.md)), and agents are treated as semi-untrusted ([ADR 014](014-trusted-repository-threat-model.md)). The in-workspace protected-path check remains unchanged. Operators review plan files and commit them before a queue runs them. Queue and unattended-running documentation updates are handled separately.

## Consequences

Operators can author or commit other plans while a job runs without those changes being attributed to the coder. The narrower comparison leaves the running plan, protocol, and non-`.snodo` checkout paths under observation, and retains the all-plans watch as a fail-safe when plan identity is unknown.

## Alternatives

Continue treating all plan-file changes as escapes was rejected: it attributes ordinary operator work to the coder and prevents useful queue operation. Ignoring plan files even when the running plan is unknown was rejected because it would widen the blind spot without a reliable plan identity.
