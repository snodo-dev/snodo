# ADR 080 — Getting started is one list of steps

## Status

Accepted (2026-12-29), amended 2026-12-29, second amendment 2026-12-30: the
operator wants the first run to be possible in the browser too. Fixes #2435.
Builds on
[ADR 014](014-trusted-repository-threat-model.md),
[ADR 062](062-dashboard-writes-the-protocol-file.md) and
[ADR 069](069-dashboard-edits-the-user-config.md); changes none of them.

Amended before release: the guide does not run tasks itself. A person works with
their own agent, such as Claude Code or Codex, which talks to snodo over MCP and
dispatches the work, and the person watches the work in the dashboard.

## Context

Today a new person follows a list in [docs/runbook.md](../runbook.md). Several
checks only fail later, in the middle of a run. Operators approved mockups for a
flow with six steps in the terminal with `snodo start`. On 2026-12-30 operators
approved a design for the same six steps in the local dashboard. This record
states what that flow promises before it is built. The flow prepares the
project and hands the work to the person's own agent; the dashboard is where
the person sees the work.

## Decision

1. **There is one list of six steps.** The steps are Model access, Models,
   Project, House rules, Your agent, Watch it work. The list is shown in two
   places: the terminal, in `snodo start`, and a page of the local dashboard.
   Both read the same facts, so a person can stop in one and go on in the other.
2. **Whether a step is done is read from what is really there.** A step is done
   when the real thing is there: a sign-in or a key, a valid config, a git
   project with a first commit, a protocol, an entry for this project in an
   agent's own config, and a job or a task in the project. Only what cannot be
   read that way is kept in one small local file, `start.json` in the snodo
   home. It holds the chosen project and when the models last answered. The
   file holds no secret and is never sent anywhere.
3. **Every step works without an account at snodo.** A person can use free
   models from a provider, with their own key, or their own API key, and every
   step then works the same. snodo cloud is offered once, as an optional step
   near the end, to follow runs there.
4. **Starter projects ship inside snodo.** They are small open source tools.
   Creating one copies it into a new folder, makes it a git repository and
   makes the first commit. Nothing is downloaded.
5. **The trusted-repository question is asked in House rules.** The question of
   [ADR 014](014-trusted-repository-threat-model.md) is asked there for a
   starter project and for a person's own project. It is never answered in
   advance.
6. **Your agent is connected, and the guide runs no task.** This step finds the
   agents installed on the computer and connects them with the existing
   installer, only after the person says yes. It then gives the words to say to
   the agent: read the snodo guide, then dispatch a task. The guide itself runs
   no task. A starter project has two tasks to suggest: a normal one, and one
   that goes against one of the project's written decisions, so that a person
   can see a check say no. A task dispatched through the agent is a real run
   through the normal job path with the project's own protocol; nothing about
   it is staged.
7. **The dashboard page shows the same list, and its actions are local writes
   with the same protection.** The Watch it work step starts the local dashboard
   for this project and names two places in it: the work, and the house rules on
   the Protocol page. The getting-started page reads the steps, stores no key,
   checks the models, creates or chooses a project, writes its house rules after
   the trust question, connects an agent after a yes, and starts the sign-in for
   snodo cloud when the person asks for it. The page starts no task. Dashboard
   actions are loopback only, same origin, with the page token, like the other
   dashboard writes
   ([ADR 062](062-dashboard-writes-the-protocol-file.md),
   [ADR 069](069-dashboard-edits-the-user-config.md)). A key is never typed
   into the dashboard; the page shows the command for the terminal.
8. **The words of the steps belong to this flow only.** Done or not done and
   what is missing belong to this flow. No task, plan or job status, severity,
   halt type or audit event type is added.

This decision adds no state, status value, severity, halt type or audit event.

## Consequences

People follow the list in the terminal or in the local dashboard, hand the work
to their own agent, and see it in the dashboard. Most of what a step needs is
checked against the real files, config and records. Only `start.json` adds local
data, and it is small, secret-free and never sent. Existing commands, protocols, jobs and audit events
keep their meaning. Free models from a provider, starter projects and the
trusted-repository question work as recorded above.

## Alternatives

A separate getting-started state store was declined because it would repeat
what can already be read and drift from the real files. Requiring snodo cloud
was declined because a person with their own API key must be able to finish
every step. An automatic answer to the trusted-repository question was declined
because [ADR 014](014-trusted-repository-threat-model.md) makes that question a
consent step. A task that the guide runs by itself was declined because snodo is
used with a person's own agent, which dispatches the work over MCP while the
person watches it in the dashboard.

## Rules

- Getting started is one list of six steps, shared by terminal and dashboard, read from what is really there, usable without a snodo account. It runs no task, and a key is never typed into the dashboard.
