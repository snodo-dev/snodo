# ADR 080 — Getting started is one list of steps

## Status

Accepted (2026-12-29). Fixes #2435. Builds on
[ADR 014](014-trusted-repository-threat-model.md),
[ADR 062](062-dashboard-writes-the-protocol-file.md) and
[ADR 069](069-dashboard-edits-the-user-config.md); changes none of them.

## Context

Today a new person follows a list in [docs/runbook.md](../runbook.md). Several
checks only fail later, in the middle of a run. Operators approved mockups for a
flow with six steps, in the terminal with `snodo start` and in the local
dashboard. This record states what that flow promises before it is built.

## Decision

1. **There is one list of six steps.** The steps are Model access, Models,
   Project, House rules, First task, What happened. The terminal and the
   dashboard show the same list. A person can stop in one and go on in the
   other.
2. **Whether a step is done is read from what is really there.** A step is done
   when the real thing is there: a sign-in or a key, a valid config, a git
   project with a first commit, a protocol, a run and its outcome. Only what
   cannot be read that way is kept in one small local file, `start.json` in the
   snodo home. It holds the chosen project, the job of the first task, and when
   the models last answered. The file holds no secret and is never sent
   anywhere.
3. **snodo works without snodo cloud.** A person can use their own API key, and
   every step then works the same. Signing in does two things only: it lets
   snodo pull a prefilled config, named `starter`, and it gives a free allowance
   of model use, when the cloud offers one. The flow says this where it offers
   the sign-in.
4. **Starter projects ship inside snodo.** They are small open source tools.
   Creating one copies it into a new folder, makes it a git repository and
   makes the first commit. Nothing is downloaded.
5. **The trusted-repository question is asked in House rules.** The question of
   [ADR 014](014-trusted-repository-threat-model.md) is asked there for a
   starter project and for a person's own project. It is never answered in
   advance.
6. **The first task is a real run.** It goes through the normal job path with
   the project's own protocol. Nothing about it is staged. When every check
   passes at once, the flow says so and offers a second task that goes against
   one of the project's written decisions.
7. **Dashboard actions are local writes with the same protection.** They are
   loopback only, same origin, with the page token, like the other dashboard
   writes ([ADR 062](062-dashboard-writes-the-protocol-file.md),
   [ADR 069](069-dashboard-edits-the-user-config.md)). A key is never typed
   into the dashboard; the page shows the command for the terminal.
8. **The words of the steps belong to this flow only.** Done or not done and
   what is missing belong to this flow. No task, plan or job status, severity,
   halt type or audit event type is added.

This decision adds no state, status value, severity, halt type or audit event.

## Consequences

People can leave the terminal and continue in the dashboard, or the other way
round. Most of what a step needs is checked against the real files, config and
records. Only `start.json` adds local data, and it is small, secret-free and
never sent. Existing commands, protocols, jobs and audit events keep their
meaning.

## Alternatives

A separate getting-started state store was declined because it would repeat
what can already be read and drift from the real files. Requiring snodo cloud
was declined because a person with their own API key must be able to finish
every step. An automatic answer to the trusted-repository question was declined
because [ADR 014](014-trusted-repository-threat-model.md) makes that question a
consent step.
