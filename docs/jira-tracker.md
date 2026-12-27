# Set up the Jira tracker

The Jira tracker mirrors a Snodo plan one way into an existing Jira project.
It creates an Epic for the plan, an issue for each wave under the Epic, and a
sub-task for each task under its wave. The default Jira issue types are `Epic`,
`Task`, and `Sub-task`; configure them to match your project's hierarchy.
The Epic title is the plan name and its description is the plan intent. Wave
issues contain the plan name and wave number, dependencies, and a task list with
available intent summaries. Sub-tasks contain the task ID as a title and the task
specification as a description; long specifications are shortened.

Sync runs when a person or an orchestrator requests it. Nothing syncs
automatically. Start with a checkout containing an initialized Snodo project,
a saved plan, and an existing Jira project with suitable issue types and workflow.
See [authoring a plan](authoring-a-plan.md) for creating a plan.

## Install the plugin

Install the catalogue plugin into the environment that runs Snodo:

```sh
snodo plugin install jira
```

The plugin installer invokes `pip`. If a uv virtual environment has no `pip`,
install the package from the repository checkout into that environment instead:

```sh
uv pip install --python .venv/bin/python ./packages/snodo-tracker-jira
```

Run Snodo from that same environment, for example by activating `.venv` before
the commands below.

## Set credentials

Choose the setup that fits where the sync runs.

### Environment variable

Export the token in the shell or service that runs the sync, then add a credential reference.

```sh
export JIRA_API_TOKEN='<JIRA_API_TOKEN>'
snodo config add jira --credential --user 'you@example.com' --ref 'env:JIRA_API_TOKEN'
```

### Token in the config file

Store the token as the credential argument, then run the encryption sweep; this works the same on macOS, Linux, and WSL.

```sh
snodo config add jira --credential --user 'you@example.com' '<JIRA_API_TOKEN>'
snodo config --encrypt-provider-keys
snodo config show
```

### Token from the clipboard (macOS)

Copy the Atlassian API token to the clipboard, then add the credential with
the token supplied from the clipboard; the token stays out of the shell
history.

```sh
snodo config add jira --credential --user 'you@example.com' "$(pbpaste)"
snodo config --encrypt-provider-keys
snodo config show
```

### macOS keychain

Store the token in the macOS keychain and reference it from the credential; the reference belongs to the machine where it is set up.

```sh
security add-generic-password -s snodo-jira -a "$USER" -w
snodo config add jira --credential --user 'you@example.com' --ref 'command:security find-generic-password -s snodo-jira -w'
```

The keychain command prompts for the token without echoing it. On Linux, use the same pattern with `command:secret-tool lookup service snodo-jira`.

The target can refer to the entry with `credentials: jira`, as shown below. The
`user` field supplies the Jira Cloud email and the key supplies the API token.
The Jira settings also accept `email` and `token` as direct alternatives. The
email may be a literal address or an `env:NAME` or `command:COMMAND` reference;
the token uses an `env:NAME` or `command:COMMAND` reference. Command output
supplies the value, and actual credentials should stay out of the protocol and
repository. Create an Atlassian API token for the account with access to the
project.

To migrate an existing `providers.github` credential, add it under
`credentials.github` with `snodo config add github --credential` (use `--ref`
when it is already supplied by an environment variable or command), then remove
the old `providers.github` entry. The legacy provider entry continues to work
until you remove it.

The MCP server process needs the credential available in its own environment
or user configuration.

## Configure the target

Add this top-level entry to `integrations.yml` in the snodo home
(`~/.snodo/integrations.yml`, or `$SNODO_HOME/integrations.yml`). If
`config.yml` sets the optional top-level `integrations_file` key, use the file
that path names instead. Replace the fictional project name, site, and project
key with your own. The example spells out the default issue types and status
mapping; Jira issue types and workflow status names must exist in your project.

```yaml
integrations:
  - project_name: github.com/example/repo
    category: trackers
    plugin: jira
    name: product
    settings:
      site: https://example.atlassian.net
      project_key: DEMO
      credentials: jira
      issue_types:
        plan: Epic
        wave: Task
        task: Sub-task
      status_mapping:
        pending: To Do
        in_progress: In Progress
        completed: Done
```

`project_name` is required and matches the project's canonical id. `snodo
ready --json` reports the id as `project_id`, and `snodo init` prints it as
`Project ID`. For a repository with an `origin` remote, the id is the
normalized remote address, such as `github.com/example/repo`; a project with no
remote uses the local `local:` id recorded in `.snodo/project.json`. The
integrations file can hold entries for several projects, and Snodo ignores
entries whose `project_name` belongs to another project.

If the team intends to share these settings, the protocol's top-level
`integrations` list can carry the same entry without `project_name` as a shared
default. A user entry with the same `category`, `plugin`, and `name` replaces
that shared default as a whole. See [Integration targets](configuration.md#integration-targets)
for the merge rule and the `integrations_file` setting.

The `.atlassian.net` hostname selects Cloud automatically. `site` must be HTTPS;
`project_key` uses uppercase letters and digits. The target is enabled by
default. To use an environment or command reference directly, replace
`credentials: jira` with the `email` and `token` settings, for example
`email: env:JIRA_EMAIL` and `token: env:JIRA_API_TOKEN`.

## Check and preview

From the project root, check that the Jira plugin and configured target appear:

```sh
snodo integration list
```

The list flags missing plugins and does not display settings values. Preview a
saved plan named `example-plan` against the configured target:

```sh
snodo tracker sync example-plan --tracker jira:product --dry-run
```

The preview reads Jira and reports per-target counts of items that would be
created, updated, unchanged, or failed, plus failures and an Epic URL when found.
It writes nothing to Jira or the local tracker mapping store. It does not read
the stored mappings, so existing items can be counted as updates even when a
real repeat sync would leave them unchanged. Credentials and Jira access are
still required.

## Sync the plan

```sh
snodo tracker sync example-plan --tracker jira:product
```

The positional argument is the saved plan name. `--tracker jira:product` selects
one named target; `--tracker jira` selects all enabled Jira targets. Omit the
option to sync all enabled tracker targets. The command exits zero on success
and non-zero if a target fails or no target can run. Inspect the per-target
results and failures.

A second run finds existing items and updates changed content and statuses
without creating duplicates. Running the same sync again reports the existing
items as unchanged. Titles and available descriptions are refreshed from the
plan, so manual edits to those fields in Jira are overwritten on the next sync.
An unavailable task specification leaves its existing description untouched.

## Statuses and workflows

Task items follow their Snodo task statuses. Each wave follows its tasks and the
plan follows all tasks: all completed yields `completed`, all pending or no tasks
yields `pending`, and otherwise work generally yields `in_progress`. An
`errored`, `blocked`, or `unmerged` task takes precedence in that order after
the all-completed and all-pending cases.

The default mapping is `pending` → `To Do`, `in_progress` → `In Progress`,
and `completed` → `Done`. Providing `status_mapping` replaces the entire
default, so include every mapping you need. Unmapped statuses leave items where
they are. Jira transitions are best effort: a transition must be available in
the project's workflow, and a failed or unavailable transition can leave the
item in its current status. Sync attempts a status change when the recorded
Snodo status changes.

## Use MCP

An MCP client can call `integration_list` with `{}` to inspect the targets. A
mode with `read`, `edit`, or `review` grants `integration_list`; a mode with
`plan` or `queue` grants `integration_run`. A mode needs the appropriate grants
for the tools it uses. See [protocol modes](protocol.md#mode-operational-stages).

Call `integration_run` with this JSON to preview the same target:

```json
{"category":"trackers","operation":"sync","targets":["jira:product"],"arguments":{"plan":"example-plan","dry_run":true}}
```

Set `dry_run` to `false` or omit it for a real sync. Omit `targets` to run all
enabled targets. Install the plugin in the environment that runs the MCP
server.

## Troubleshooting

- **Plugin installation fails because pip is missing:** install the repository
  package into the uv environment with the `uv pip install` command above.
- **Sync requires a plan:** supply the saved plan name as the positional
  argument, as in `snodo tracker sync example-plan`.
- **No tracker integration targets:** add an enabled `trackers` entry for this
  project to `integrations.yml` in the snodo home (or as a shared default in
  the project protocol) and install the Jira plugin.
- **Unable to resolve token reference:** export `JIRA_API_TOKEN` in the shell
  starting sync, or provide the referenced variable or command in the MCP
  server's own environment.
- **Jira Cloud returns HTTP 410 on search:** update the Jira plugin to a version
  using `/rest/api/3/search/jql`; install the current repository package using
  the uv command above when working from a checkout.
