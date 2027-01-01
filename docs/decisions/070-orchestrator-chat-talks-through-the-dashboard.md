# ADR 070 — The orchestrator chat talks through the dashboard

## Status

Accepted (2026-12-23). The maintainer gave this direction.

## Context

ADR 068 proposes hosting an existing coding agent (opencode) as the
orchestrator in the web dashboard and lists ten open questions for the
maintainer. A spike against opencode 2.6.4 gives evidence for the answers.
The spike showed that the opencode HTTP server serves chat routes (sessions,
prompts, messages, an event stream and permission replies) on the same
listener as shell, terminal, file, credential, worktree and configuration
routes. Anything that holds its password can call all of them. The server
speaks HTTP and server-sent events with basic authentication, so a browser
page needs no websocket.

The dashboard application module (`snodo/web/app.py`) binds loopback, serves
local static assets and allows three POST routes. Its request guard covers
HTTP only and passes other connection types through. ADR 062 limits dashboard
writes to the protocol file.

The opencode coder adapter already confines task runs through
`OPENCODE_TASK_CONFINEMENT` in
`packages/snodo-engine/src/snodo/coders/opencode_cli_adapter.py`: edit
permission denied, session move and worktree creation off.

Related records: ADR 014 (trusted repository threat model), ADR 026
(governance state protected from agent mutation), ADR 034 (the opencode path
is experimental), ADR 038 (the orchestrator role and its audit contract),
ADR 047 (MCP tools governed by the protocol), ADR 051 (containment is
declared, not deployed), ADR 062 (the dashboard writes the protocol file),
ADR 068 (the dashboard hosts an existing agent as orchestrator).

## Decision

Each choice below answers the matching open question in ADR 068.

- **Channel and allow-list (ADR 068: browser channel, allow-lists).** The
  chat page talks only to the dashboard. The dashboard forwards a fixed
  allow-list of opencode routes: project and session listing, session create,
  archive and rename, message listing, prompt, interrupt, permission listing
  and reply, the event stream, and the server info route. Every other opencode
  route is refused. The conversation travels over guarded HTTP requests and
  server-sent events; no websocket is involved.
- **Listener (ADR 068: new listeners).** The dashboard adds no listener that a
  browser can reach. The opencode process listens on loopback on a random port,
  protected by a random password generated per launch and shared only between
  the dashboard and opencode. The password is passed off the command line and
  never appears in a page, a response, a log line or a file.
- **Launch (ADR 068: launch permission and scope, process lifetime).**
  Opencode starts only by an explicit operator action in the chat tab, scoped
  to one project, with at most one process per dashboard. It stops on an
  explicit stop or when the dashboard exits. The dashboard never starts it on
  its own.
- **Authority for the first slice (ADR 068: authority, allow-lists,
  governance state).** The orchestrator holds the snodo producer tool surface
  that the project's protocol grants, served over the MCP connection under the
  project's active protocol mode. Edit permission is denied, shell commands are
  asked for with the question shown to the operator in the page, and session
  move and worktree creation are off.
- **Governance state (ADR 026, ADR 068: governance state).** In this slice
  protection comes from edit permission denied and from the operator answering
  the shell questions in the page. The Consequences section states the limit
  of that protection.
- **Keys and model (ADR 068: provider keys).** Snodo handles no provider keys
  for the chat. Opencode's own configuration supplies the provider and default
  model; the start action may pass a model name for that launch only. No new
  configuration key is introduced.
- **Audit (ADR 068: audit identity).** No new audit event is added. Tool use
  is attributed through the producer MCP server as today (ADR 038). A named
  orchestrator identity is left for a later record.
- **Experimental status (ADR 068: ADR 034).** The opencode path stays
  experimental and the chat tab is labelled experimental.
- **Request guard (ADR 068: loopback binding and request guard).** The
  loopback Host requirement, the Origin match for state-changing requests and
  a per-process page token apply to every chat route including reads, with a
  request size limit and the allow-list above. This record also serves as the
  record for the loopback binding and request guard as applied to the chat
  routes.
- **Version (ADR 068: launch permission, allow-lists).** The chat requires
  opencode major version 2 or later. The task coder path is unchanged.
- **Packaging (ADR 068: browser channel).** The page is a prebuilt static
  bundle served from `snodo/web/static`, built from a separate source package.

## Consequences

Nothing changes in behaviour until this record is accepted. The first slice
limits the orchestrator's authority to the producer tool surface of the active
protocol mode, edit denied, shell asked, and session move and worktree creation
off.

Governance state protection rests on edit permission being denied and on the
operator answering each shell question in the page. A shell command the
operator approves can reach what the shell can reach, and the protection holds
only while opencode honours the denied edit permission and the operator reads
the question. No stronger host-level guarantee is claimed here (ADR 051).

The table lists the experimental status honestly, and the task coder path is
unaffected. No new state, status, severity, halt type or audit event is
introduced. A later accepted record or an amendment supersedes this record.

## Alternatives

- **The browser talking to opencode directly.** Rejected: opencode serves the
  full breadth of routes behind one password, including shell, terminal, file,
  credential, worktree and configuration routes, and the credential would
  reach the browser.
- **A custom chat agent inside snodo.** Would keep the surface under snodo's
  control, at the cost of building and maintaining an agent loop, tool use and
  model integration, and would duplicate what opencode already provides.
- **Keeping the terminal workflow.** Works today with no new surface, and
  leaves the orchestrator outside the dashboard's view and controls.

## Rules

- The chat page talks only to the dashboard, which forwards a fixed list of opencode routes. opencode starts only on a person's action, one per dashboard, and its password never appears anywhere.
- The chat adds no listener a browser can reach, no config key and no audit event. The agent's edit permission stays denied.
