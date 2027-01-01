# ADR 067 — Optional plugin packages come from a catalogue

## Status

Accepted

## Context

Snodo discovers optional plugins through six Python entry-point groups. ADR 007 establishes vendor integrations as plugins, but only provider distributions have a naming convention. There is no decision governing names for the other plugin kinds or how optional packages are installed into the environment that runs Snodo. A `plugins` command needs predictable discovery and installation behavior without turning ordinary Snodo execution into package management.

## Decision

Optional plugin distributions are named `snodo-<kind>-<name>`. The `<kind>` is the kind identified by the plugin's entry-point group; `<name>` identifies the plugin. This extends the established `snodo-provider-<name>` pattern to every plugin group.

Snodo maintains an in-repository catalogue of the optional plugins it knows. `snodo plugins list` shows installed plugins from all entry-point groups and catalogue entries that are not installed.

`snodo plugins install <name>` installs a catalogued plugin by its short catalogue name into the same Python environment that runs Snodo. The installation pins the plugin distribution to the running Snodo version because workspace plugins pin Snodo exactly.

A package not in the catalogue is installable only when the caller supplies it with an explicit `--package` option. Before installing it, Snodo asks for confirmation and displays the exact command it will run, stating that the command runs third-party code. Installation is invoked with an argument list, never through a shell. Snodo does not install plugins on its own at run time.

The plugins command adds no new state, status, severity, halt type, or audit event. It does not alter the machine interface governed by ADR 022 or the protocol-governed MCP tool model in ADR 047.

## Consequences

- Plugin distribution names are consistent across all entry-point groups, and the catalogue provides a curated short-name interface.
- Operators can see both installed plugins and known optional plugins available to install.
- Catalogue installation targets the active Snodo environment and keeps workspace plugin compatibility aligned with the running Snodo version.
- Installing an uncatalogued package requires an explicit package specification and informed confirmation; command arguments cannot be interpreted by a shell.
- Runtime use of Snodo never triggers package installation, and no new governance or audit vocabulary is introduced.

## Alternatives

- **Keep the naming convention specific to providers.** Rejected: other plugin groups would remain inconsistent and harder to identify.
- **Install plugins automatically when discovered or needed.** Rejected: normal Snodo execution must not mutate its Python environment or run package installation implicitly.
- **Allow arbitrary package names through the catalogue-name argument.** Rejected: uncatalogued third-party code requires an explicit `--package` opt-in and confirmation of the exact command and its code-execution consequence.
- **Run the installer through a shell.** Rejected: an argument list avoids shell interpretation of package input.

## Amendment

2026-12-13: The command group is now `snodo plugin` (`list`, `install`, `uninstall`), with the same behaviour described above. This replaces the plural name before any release carried it as a stable surface. Fixes #1685

## Rules

- Optional plugins are named snodo-<kind>-<name>, are pinned to snodo's version, and are installed only on request. A package outside the catalogue needs --package and a confirmation that shows the command.
