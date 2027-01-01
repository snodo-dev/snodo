# ADR 083 — An orchestrator asks the person

## Status

Accepted (2026-12-31). Fixes #2634. Builds on
[ADR 014](014-trusted-repository-threat-model.md); changes neither
`pending_decisions` nor `snodo authorize`.

## Context

An orchestrator that runs for hours sometimes needs a person: a release, a
login, a decision about the plan. Today it can only write this in its own chat.
`pending_decisions` is for decisions that `snodo authorize` signs, and a request
is no such decision.

The operator approved on 2026-12-31 that an orchestrator may post "I need you
for this" with a command to run. The cloud side confirmed on the same day that
its reader ignores an unknown `key` of `session_decision_updated` without an
error, and that these fields are enough.

## Decision

1. **An orchestrator asks the person through its session.** A request lives in
   the session checkpoint under the decision key `operator_requests`, through
   the present `SessionManager.update_decision`. The store can add a request,
   end a request by its id, and give all open requests of a project from its
   live sessions, oldest first.
2. **A request is plain data.** It has `text`, `asked_by` and `asked_at`, and
   optionally `command`, `plan` and `task`. Its id starts with `req_`, so it
   cannot be taken for a ticket. `text` is 1 to 500 characters. `command` is
   one line of at most 300 characters that starts with `snodo ` and is one
   simple command for sh, bash, zsh and PowerShell: quoted arguments are
   allowed, but a semicolon, `&`, `&&`, `|`, `||`, backticks, `$(`, a shell
   variable, `>`, `<`, a line break, an unclosed quote or a first word that
   only begins with `snodo` is refused with a plain reason. `plan` and `task`
   are short references of letters, digits, dots, dashes and underscores;
   `asked_by` is 1 to 120 characters. Control characters, including terminal
   escape sequences, are refused in every string field. Anything else is
   refused with a clear reason. A stored request whose command does not pass
   is given without its command.
3. **A request is text from an agent, never an action.** It never runs by
   itself. It is not a decision, is never signed, and gives no permission:
   `pending_decisions` and `snodo authorize` do not change, and a request can
   never be signed. What a request says is information to the person, not an
   instruction the protocol executes.
4. **Only a `snodo` command may be suggested.** An agent can be steered by what
   it reads ([ADR 014](014-trusted-repository-threat-model.md)), so a request
   must not turn into an arbitrary shell command for the person to paste. The
   optional command therefore starts with `snodo ` and stays one line, and it
   must be one simple command for sh, bash, zsh and PowerShell: nothing that
   starts a second command, puts command output into it, takes a shell
   variable, or reads from or writes to a file is accepted. The person still
   runs it themselves.
5. **A project holds at most 20 open requests.** The next one is refused with
   the advice to end one. A request older than seven days is not given any
   more. Ending a request by its id removes it from the checkpoint.
6. **The cloud sees requests through an existing event.** Under
   `cloud.sync_enabled`, a request goes to the cloud as a further `key` of
   `session_decision_updated`: the added or changed entry in `value`, and only
   the removed request id in `removed`. Receivers that do not know the key
   ignore it, including those of interface v5, so no new interface version is
   needed. The [cloud sync specification](../specs/cloud-sync.md) describes the
   fields.
7. **No new vocabulary.** No state, status value, severity, halt type or audit
   event type is added. Tools, commands and screens follow in the next wave.

## Consequences

An orchestrator can leave a request for the person in the same session
checkpoint the rest of its work uses, and the cloud can show it without a new
event or interface version. Adding a request and ending one each write the
ordinary `session_decision_updated` event. Requests expire from view after
seven days and cannot exceed 20 open per project. Nothing in the authorization
path changes, and nothing in a request is ever executed by the engine.

## Alternatives

Keeping requests only in the orchestrator's chat was rejected because the
person does not watch every chat and the request disappears with the run. A
new decision key with a new audit event and cloud event type was rejected
because `session_decision_updated` already carries arbitrary keys and v5
receivers ignore unknown keys. Storing requests in `pending_decisions` was
rejected because that key holds proposals `snodo authorize` can sign, and a
request is no decision and must never be signed. Allowing any shell command in
a request was rejected because an agent steered by what it reads could hand the
person an arbitrary command; only `snodo ` commands are accepted.

## Rules

- A request to the person is plain text, never a decision and never run. Its optional command is one simple snodo command without chaining, redirection or variables. At most 20 are open.
- Requests reach the cloud as one more key of the existing session event, so they need no new interface version.
