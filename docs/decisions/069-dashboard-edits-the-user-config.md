# ADR 069 — The dashboard edits the user config

## Status

Proposed (2026-12-18), not scheduled.

## Context

ADR 062 allows exactly one dashboard write: the project protocol file, through
preview, save and restore routes protected by a loopback Host check, an Origin
check, JSON bodies and a per-process page token, with an etag check and an
atomic replace. That record states that the dashboard never commits, pushes or
runs git.

The dashboard now has a read-only config view backed by an allowlisted
projection of the user config in the module `snodo.config_view`. It shows the
model selection policy and the coder and validator tool-turn and timeout
limits. It has no write route. It shows no credentials, key references,
account identifiers, endpoint addresses or notification addresses.

The user config is written today by the config manager in
`packages/snodo-core/src/snodo/config.py` with an atomic write and file mode
0600. Its validation model rejects unknown keys (ADR 046). The config command
line accepts only a few sections for `set` and `get`.

The user config file also holds provider credentials and key references, so a
write path to it carries a different risk from the protocol file.

Related records: ADR 014 (trusted repository), ADR 046 (unknown config keys
fail loudly), ADR 062 (the dashboard writes the protocol file).

## Decision

Direction only: any dashboard edit of the user config would be limited to a
positive allowlist of non-secret keys, the same keys the config view shows. It
would reuse the preview, etag, token and atomic-replace pattern of ADR 062,
would validate with the existing config validation, and would never read,
return or write credentials or key references.

The boundary questions below remain open for the maintainer; this record
chooses none of them.

## Open questions for the maintainer

- **Browser writes to a file that holds credentials.** Is any browser write to
  the user config acceptable given that the same file holds provider
  credentials and key references? Options: allow writes only to the allowlisted
  projection, forbid browser writes to this file entirely, or move the
  non-secret settings to a separate file first. Allowing writes keeps one file
  and one config path, at the cost of a browser-reachable write into a
  credential-bearing file. Forbidding them keeps the config command line as the
  only writer. Splitting the file narrows the blast radius and adds a migration.
- **Which keys qualify.** Which keys are eligible for editing? Options: exactly
  the keys the config view shows, a smaller set of model selection keys, or a
  curated subset that excludes limits an operator may want to set
  deliberately. The answer fixes the write surface and how the allowlist stays
  in step with the view.
- **Editing without touching other sections or echoing secrets.** How would a
  write update only the chosen keys while leaving other sections of the file
  intact, and without echoing secrets in diffs or errors? Options: line-level
  text edits like the protocol preview, a parse and re-serialise that preserves
  the rest of the document, or a targeted loader that reads only the
  allowlisted keys and never materialises credential fields. Each trades
  fidelity of comments and formatting against how much of the file a write
  touches, and each needs a rule for error text that stays free of secret
  values.
- **Backup and restore.** Are backup and restore needed as for the protocol?
  Options: no backup, a one-step previous-version restore as ADR 062 provides,
  or a timestamped backup beside the config file. A backup adds a recovery path
  and also leaves a copy of a credential-bearing file on disk.
- **Project config first.** Is the project config a safer first target than the
  user config? Options: start with a project-scoped config edited through the
  protocol editor pattern, start with the user config, or do both together. A
  project file does not carry user-wide credentials, while it adds a second
  config location and its own precedence rules.
- **Interaction with a running plan.** How does an edit interact with a running
  plan? Options: edits apply to new runs only, take effect at the next task or
  recon boundary, or are refused while a plan runs. Each changes what an
  operator expects after a save.
- **Vehicle for acceptance.** Once accepted, is a new decision record or an
  amendment of ADR 062 the right vehicle? Options: a new accepted record that
  builds on ADR 062, or an amendment that widens ADR 062's single write scope.
  A new record keeps the protocol write record stable; an amendment keeps the
  dashboard write rules in one place.

## Consequences

Nothing changes in behaviour until these questions are decided. The config view
remains read-only and the config command line remains the only writer. A later
accepted record or an amendment supersedes the Proposed status. No new state,
status, severity, halt type or audit event is introduced here.

## Alternatives

- **Keep the config view read-only and use the config command line for edits.**
  Works today with no new write route, and leaves edits outside the browser.
- **A project-scoped config file edited through the protocol editor.** Reuses
  the accepted protocol write path and keeps credentials out of the editable
  file, at the cost of a new project config location and its precedence rules.
