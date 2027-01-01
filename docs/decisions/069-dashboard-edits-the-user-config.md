# ADR 069 — The dashboard edits the user config

## Status

Accepted (2026-12-19). Fixes #1846.

## Context

ADR 062 allows exactly one dashboard write: the project protocol file, through
preview, save and restore routes protected by a loopback Host check, an Origin
check, JSON bodies and a per-process page token, with an etag check and an
atomic replace. That record states that the dashboard never commits, pushes or
runs git.

The dashboard had a read-only config view backed by an allowlisted projection
of the user config in the module `snodo.config_view`. It showed the model
selection policy and the coder and validator tool-turn and timeout limits. It
had no write route. It shows no credentials, key references, account
identifiers, endpoint addresses or notification addresses.

The user config is written today by the config manager in
`packages/snodo-core/src/snodo/config.py` with an atomic write and file mode
0600. Its validation model rejects unknown keys (ADR 046). The config command
line accepts only a few sections for `set` and `get`.

The user config file also holds provider credentials and key references, so a
write path to it carries a different risk from the protocol file.

Related records: ADR 014 (trusted repository), ADR 046 (unknown config keys
fail loudly), ADR 062 (the dashboard writes the protocol file).

## Decision

Accepted. This record builds on ADR 062's preview, etag, token, validation and
atomic-replace pattern without changing the protocol write record.

The dashboard's Config view may edit only four low-risk numeric LLM limits in
the user config: `llm.coder.max_tool_turns` (1 to 200),
`llm.coder.timeout_seconds` (at least 1),
`llm.coder.silence_timeout_seconds` (at least 1), and
`llm.validator.max_tool_turns` (1 to 200). The allowlist is closed and lives on
the server. Model selection, provider configuration, credentials, key
references, endpoints, notification targets, integrations and every other key
stay read-only and are never shown, returned, diffed or written through this
path.

Resolved boundary decisions:

- **Browser writes to a credential-bearing file.** The dashboard writes the
  user config only through the closed allowlist above. The write path reads and
  returns only the allowlisted projection and the edited lines; credentials
  and other settings are never read into responses, diffs, findings or errors.
  The file is not split and no project-scoped config is added.
- **Which keys qualify.** Only the four numeric LLM limits above. Model
  selection and every other setting shown in the view remain read-only and are
  edited in the file or with the config command line.
- **Editing without touching other sections or echoing secrets.** Edits are
  comment-preserving text edits to the chosen scalar lines, leaving comments,
  formatting and unrelated bytes intact. A preview returns a context-free
  unified diff naming only `config.yml` and containing only the changed
  allowlisted lines, never surrounding context. The server validates the
  candidate with the existing strict config validation. Findings and errors use
  fixed safe messages or paths and never echo secret values or config lines.
- **Backup and restore.** A save backs up an existing config file to a
  timestamped sibling beside `config.yml` with mode `0600` and reports the
  backup name. No restore route is exposed for the user config; backups are
  owner-only copies kept beside the config.
- **Project versus user config.** This decision covers the user config only.
  Project configuration and the protocol file remain on the ADR 062 path.
- **Guards and atomic write.** Preview and save use the loopback Host,
  Origin-equals-Host, JSON content-type and per-process page-token protections.
  Both check the on-disk etag and validate the whole candidate, and save
  atomically replaces the file with mode `0600`. A stale etag, refused edit or
  invalid config writes nothing.
- **Interaction with a running plan.** Saved edits affect later runs and config
  reads; running jobs are not interrupted.
- **Vehicle for acceptance.** This record is accepted as the new decision;
  ADR 062 and its protocol write record are unchanged.
- **Version control.** The dashboard does not commit, push or run git for
  config edits.

## Consequences

The dashboard can now persist intentional edits to the credential-bearing user
config, but only inside the four-limit allowlisted surface. A replaced file is
backed up as an owner-only copy beside the config, and no restore route is
exposed. The config command line and hand edits remain available. The config
view's other settings, including model selection and secrets, stay read-only
and unreadable through the write path. Saved edits affect later runs and
config reads; running jobs are not interrupted. No new state, status, severity,
halt type or audit event is introduced here.

## Alternatives

- **Keep the config view read-only and use the config command line for edits.**
  Works today with no new write route, and leaves edits outside the browser.
- **A project-scoped config file edited through the protocol editor.** Reuses
  the accepted protocol write path and keeps credentials out of the editable
  file, at the cost of a new project config location and its precedence rules.

## Rules

- The dashboard edits only four numeric llm limits in the user config. Every other key is read-only there, and secrets or other lines are never shown, returned or logged.
