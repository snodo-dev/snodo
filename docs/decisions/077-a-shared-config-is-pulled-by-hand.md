# ADR 077 — A shared config is pulled by hand

## Status

Accepted (2026-12-28). Fixes #2394. Builds on
[ADR 069](069-dashboard-edits-the-user-config.md) and
[ADR 046](046-unknown-llm-config-key-fails-loud.md); changes neither.

## Context

The cloud holds an organisation's default config and named configs. Operators
want to bring a shared config onto a computer. Today the user config at
`~/.snodo/config.yml` is written by hand or by the dashboard's limited edit
path ([ADR 069](069-dashboard-edits-the-user-config.md)). Strict validation
rejects unknown keys ([ADR 046](046-unknown-llm-config-key-fails-loud.md)).

The local `cloud` section and `integrations_file` belong to this computer and
its sign-in. They are not shared settings. A shared config also carries
commands, addresses and key sources that come from another person.

## Decision

1. **`snodo config pull` fetches the organisation's default config from the
   cloud.** `--named-config <name>` fetches a named one. It uses the cloud
   sign-in.
2. **A pull replaces the whole `~/.snodo/config.yml`.** The previous file is
   first kept as a backup that snodo never cleans up. If the backup or the
   strict validation fails, nothing changes.
3. **`--out <file>` writes the config to another file.** It leaves
   `config.yml` alone.
4. **The local `cloud` section and `integrations_file` are kept.** They belong
   to this computer and its sign-in.
5. **The cloud holds references to keys and never a key.** A pull does not
   read, move or change key files or the keychain. It lists by name the key
   files and variables that are missing.
6. **The shared config is data from another person.** A new or changed
   command, address or key source is shown before anything is written, and the
   person agrees once. Without a terminal, the pull refuses unless `--yes` is
   given.
7. **An automatic pull is left for later.** It may never bring in a new
   command, address or key source by itself.

This decision adds no state, status, severity, halt type or audit event.

## Consequences

Comments in `config.yml` survive only in the backup. Local edits are replaced
by a pull. The trackers in `integrations.yml` are not part of it.

## Alternatives

Merging a second file under `config.yml` was declined because two layers make
it hard to see which value is active.

## Rules

- snodo config pull replaces the whole user config after a backup and keeps the local cloud section. A new command, address or key source is shown and agreed first. The cloud never holds a key.
