# Integration categories

Status: proposed. This is a seed for discussion and does not record a decision.
It becomes an ADR when a category is approved for implementation.

## Implementation status

Part of this proposal is now implemented: core operation contracts, protocol
integration targets, the shared dispatcher, tracker `sync`, the intent sources
`pull` operation, and the generic `integration_list` and `integration_run`
tools. Publishers, credential resolvers, and automatic triggering remain open;
the proposed status still applies to categories that have not yet been built.

## Intent

Snodo already accepts plugins through entry-point groups: `snodo.providers`,
`snodo.validators`, `snodo.validator_tools`, `snodo.predicates`, `snodo.coders`
and `snodo.trackers`. This note lists the integration categories worth adding
next and the order in which they build on one another. None of them adds a
state, status, severity, halt type or audit event to the protocol.

## Configuration split

Every integration follows the same split. Settings that belong to one project
(site or workspace address, project key, status mapping, extra metadata) live in
the committed `.snodo/protocol.yml`. Credentials live in the user config or the
environment and are referenced with the existing `env:` and `command:` pattern.
A credential never appears in a committed file.

## Categories, in suggested order

1. **Issue trackers.** Mirror plans, waves and tasks to an external tracker.
   Order: Jira (API token for Cloud, personal access token for Data Center),
   then Linear, then Notion used as a database. The `snodo.trackers` group and
   `snodo tracker sync <plan>` exist; the plugins do not.
2. **Intent sources.** Read open items from an external service inwards and
   record them as intents. The `snodo.intent_sources` group and the `pull`
   operation exist; the first plugin is GitHub issues (`github-issues`,
   `snodo-source-github`). `pull` takes optional `dry_run` and `limit` arguments
   and returns the `snodo.intent_pull.v1` result envelope. Imported intents
   carry a `source` block with provenance, and the intent records are the
   ledger: unchanged items are skipped and changed items are recorded as new
   intents that supersede the earlier one. Imported text is untrusted data: it
   is stored as given, capped to the intent text limit with a visible truncation
   marker, and an orchestrator confirms with the operator before planning from
   an imported intent. See [ADR 076](../decisions/076-intent-sources.md).
3. **Credential resolvers.** Resolve references from password managers and cloud
   secret stores (1Password, Vault, cloud secret managers) behind the existing
   reference pattern. Tracker and provider tokens benefit first.
4. **Approvals and change management.** Let a plan wait for an external approval,
   such as a ServiceNow change request or a Jira approval, before it runs. It
   builds on the existing `authorization_needed` event.
5. **Publishers.** Push ADRs, plan summaries and run reports as pages to
   Confluence, Notion or a documentation site. Publishing documents is a
   different job from mirroring work items, so it gets its own contract and
   entry-point group, kept apart from `snodo.trackers`.
6. **Scanner ingestion.** Feed existing scanners (Semgrep, CodeQL, dependency
   scanners) into the gate as validator tools, using SARIF as the exchange format.
7. **Chat-ops.** Two-way Slack or Teams: approve a halted task, ask for status.
   Notifications to Slack and ntfy already exist.
8. **Observability export.** Send audit events and usage records to
   OpenTelemetry or a monitoring service.
9. **CI and release hooks.** Create a release from the changelog and similar
   small steps.

## Operation contracts and MCP exposure

Plugins do not add MCP tools. Core defines, for each integration category, a
fixed set of named operations with their intended use, argument schema and result
schema (for trackers: sync, status; for intent sources: pull; for publishers:
publish; for credential resolvers: resolve). A plugin declares which of those
operations it implements and core dispatches to it. The MCP tool list stays small and static: one tool to
list installed integrations with the operations each supports, and one tool to
run an operation by category, plugin name and operation name. The CLI mirrors
them. Every category reuses the same verbs and the same result envelope, so a
new plugin needs no change to the tool surface, the golden tool set or the
docs coverage check.

### Which plugins an operation runs against

An installed plugin is not the same as a plugin a project uses, and one plugin can
be configured more than once (the tracker mapping store already keys on an
identity such as `jira:default`). The unit an operation runs against is therefore
a configured target: a plugin name plus an instance name plus its project
settings, declared in the project's committed protocol. With no target named,
an operation runs against every enabled target of that category, and naming a
target (`--tracker jira`, or `jira:default` for one instance) narrows it. Results
are reported per target. A failing target does not stop the others, and the
command exits non-zero if any target failed. Installed plugins that the project
does not configure are left alone. The same rule applies to every category and to
the MCP run tool, which takes an optional list of targets.

Automatic triggering (for example syncing when a plan is created) is a separate
question. It needs a lifecycle event that does not exist today, and adding one
means a new audit event, so it is deferred until the explicit operations work.

## Open questions

- Automatic triggering: plan and wave creation emit no event today, and plugins
  cannot contribute MCP tools, so any automatic sync needs new core wiring.
- Whether publishers share a base contract with trackers or stand alone.
- Whether approvals are a validator, a predicate or a new extension point.

## Out of scope for this note

Per-integration design, API details and rollout plans. Each category gets its own
spec when it is taken up.
