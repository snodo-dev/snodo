# ADR 071 — Operator questions reach the dashboard chat

## Status

Accepted (2026-12-23). Fixes #1894.

## Context

ADR 070 proposes that the dashboard host opencode as the orchestrator chat
behind a fixed allow-list of opencode routes and the dashboard's request
guard. ADR 062 accepts only the Protocol view's preview and save routes for
POST. The Dispatch tab needs two additions to that chat: the agent asks the
operator a question and waits for an answer in the page, and the operator
chooses the model for the conversation.

A headless spike on 2026-12-19 ran opencode 2.5.1 and 2.6.4 against a
scripted model:

- opencode 2.x offers the dashboard page no route to answer its built-in
  question tool, so a call to it stays running. Setting that tool's
  permission to deny removes it from the model's tool list; a control run
  without the setting offered it.
- A tool served by snodo over MCP can block for more than 30 seconds and then
  return the user's answer to the model. opencode shows it as an ordinary
  tool part when the server entry turns code mode off; with code mode on the
  call hides inside opencode's execute tool.
- opencode switches a session's model through its session model route (a
  provider id and a model id) and lists configured models through its model
  route.
- MCP Apps are a display and app-initiated-call mechanism with no blocking
  ask, and opencode 2.x supports them only behind an experimental flag.

Related records: ADR 026 (governance state protected from agent mutation),
ADR 027 (in-place coder `.snodo/` mutations halt as a blocker), ADR 046
(unknown config keys fail loudly), ADR 047 (MCP tools governed by the
protocol), ADR 062 (the dashboard writes the protocol file), ADR 068 (the
dashboard hosts an existing agent as orchestrator), ADR 070 (the orchestrator
chat talks through the dashboard).

## Decision

This record cites ADR 062 and ADR 070 and amends neither.

1. **One `ask` tool.** The snodo MCP server offers one tool named `ask`, only
   when the dashboard started the chat; the dashboard tells the server so
   through its environment. The tool takes a list of questions, each with a
   question text, an optional short header, optional options (label and
   description) and an optional multiple-choice flag, and blocks until the
   user answers or a timeout passes. The `ask` tool belongs to the `plan`
   capability grant in `MODE_TOOL_MAP`, so the environment signal narrows that
   grant and a mode without `plan` does not receive the tool.
2. **Transient question files.** The tool and the dashboard meet through
   small transient files under the project's `.snodo/questions` directory: a
   question record and an answer record per question, both named after a
   question id. These files are not protocol state and the directory is
   already ignored by git. The dashboard and the snodo server write them as
   internal system writes (ADR 026 point 3), and the orchestrator's edit
   permission stays denied (ADR 070).
3. **Dashboard question routes.** The dashboard serves a read route for
   pending questions and a write route for answers, both under `/api/chat/`,
   both behind the same loopback, origin, JSON and page-token checks as the
   other chat routes. The Dispatch page draws a form for pending questions.
4. **Ordinary tool display.** opencode's built-in question tool stays denied
   for the orchestrator chat, and the snodo server entry turns code mode off
   so the agent sees snodo tools as ordinary tools.
5. **Chat model choice.** The chat model choices are the `opencode-cli`
   entries of `llm.coder.model` and `llm.coder.models` in the user config,
   listed by a read route under `/api/chat/` and switched per session through
   opencode's session model route, which joins the chat allow-list. No new
   configuration key is introduced.
6. **No MCP Apps host.** This repository adds no MCP Apps host. A richer
   rendered view is not part of this decision.

## Consequences

Nothing changes in behaviour until this record is accepted. Accepting it adds
two route groups under `/api/chat/` (questions and model choice), one MCP
tool (`ask`), and one directory of transient files (`.snodo/questions`). No
state, status, severity, halt type or audit event is added.

The answer write route is a second dashboard write scope beyond the Protocol
view. Accepting this record widens ADR 062's single write scope, so ADR 062
needs an amendment; this record amends neither ADR 062 nor ADR 070.

ADR 027 snapshots `.snodo/` around an in-place coder call. A pending question
or an answer written by the server or dashboard during that window would
change the snapshot, so the implementation keeps these transient files from
overlapping an in-place coder run and a system write is not mistaken for a
coder mutation.

A later accepted record or an amendment supersedes this record.

## Alternatives

- **opencode's built-in question tool.** opencode 2.x gives the dashboard no
  route to answer it, so a call stays running and the page cannot complete
  the question.
- **MCP elicitation.** opencode 2.x does not surface it, so the question
  would never reach the operator in the page.
- **MCP Apps.** They provide display and app-initiated calls with no blocking
  ask, and opencode 2.x supports them only behind an experimental flag.

## Rules

- The ask tool exists only when the dashboard started the chat and the mode grants plan. Its question files are temporary and no protocol state.
