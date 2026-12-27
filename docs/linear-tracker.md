# Set up the Linear tracker

The Linear tracker mirrors a Snodo plan one way into an existing Linear team.
It creates a parent issue for the plan in the team, a sub-issue for each wave
under the plan issue, and a sub-issue for each task under its wave issue. The
plan issue title is the plan name and its description is the plan intent. Wave
issues contain the plan name and wave number, dependencies, and a task list
with available intent summaries. Task issues use the task title and contain
the task specification as a description; long specifications are shortened.
Linear issue descriptions use Markdown, and the plugin sends the plan, wave,
and task descriptions in that form. Each created issue carries a generated
label whose name starts with `snodo-ref-`, and later syncs search by that label
to find their own issues; the plugin creates the label in the team when the
team does not have it yet. The default title formats are `{title}` for each
item type, and titles are cut to 255 characters.

Sync runs when a person or an orchestrator requests it. Nothing syncs
automatically. Start with a checkout containing an initialized Snodo project,
a saved plan, and an existing Linear team with suitable workflow states. See
[authoring a plan](authoring-a-plan.md) for creating a plan.

## First sync step by step

This walkthrough follows one real first sync on a fresh Linear workspace, from
signup to a verified sync. Commands run from the project root in the environment
that runs Snodo.

1. Sign up for Linear and let it create a workspace and team. In Linear, open
   Settings and then Teams. Each team's name appears with its identifier next
   to it, and issue ids carry the same prefix. Use that identifier, in capital
   letters exactly as shown, as `team_key`. The example target below uses
   `ENG`. See [Configure the target](#configure-the-target).

2. Create a personal API key in the Linear account settings and copy it to the
   clipboard. See [Set credentials](#set-credentials).

3. Install the Linear plugin:

   ```sh
   snodo plugin install linear
   ```

   See [Install the plugin](#install-the-plugin).

4. Store the key from the clipboard as the `linear` credential, then run the
   encryption sweep:

   ```sh
   snodo config add linear --credential "$(pbpaste)"
   snodo config --encrypt-provider-keys
   ```

   The secret is never typed, so it stays out of the shell history. See
   [Token from the clipboard (macOS)](#token-from-the-clipboard-macos).

5. Add the target to `~/.snodo/integrations.yml`:

   ```yaml
   integrations:
     - project_name: github.com/example/repo
       category: trackers
       plugin: linear
       name: product
       enabled: true
       settings:
         team_key: ENG
         credentials: linear
   ```

   When the file already holds an `integrations` list, add the new item to that
   list and keep a single top-level `integrations` key. See
   [Configure the target](#configure-the-target).

6. Check that the plugin and configured target appear:

   ```sh
   snodo integration list
   ```

   See [Check and preview](#check-and-preview).

7. Preview the sync against the target:

   ```sh
   snodo tracker sync example-plan --tracker linear:product --dry-run
   ```

   For a plan with 7 waves and 17 tasks, the output has this shape:

   ```text
   linear:product:
     25 created, 0 updated, 0 unchanged, 0 failed
   Tracker sync: ok
   ```

   Counts depend on the plan: one plan item, one item per wave, and one item
   per task. The preview does not check that the team exists. See
   [Check and preview](#check-and-preview).

8. Run the real sync:

   ```sh
   snodo tracker sync example-plan --tracker linear:product
   ```

   The same plan prints:

   ```text
   linear:product:
     25 created, 0 updated, 0 unchanged, 0 failed
     Epic: <plan issue URL>
   Tracker sync: ok
   ```

   The `Epic:` line carries the Linear issue address of the plan issue. See
   [Sync the plan](#sync-the-plan).

## Install the plugin

Install the catalogue plugin into the environment that runs Snodo:

```sh
snodo plugin install linear
```

The plugin installer invokes `pip`. If a uv virtual environment has no `pip`,
install the package from the repository checkout into that environment instead:

```sh
uv pip install --python .venv/bin/python ./packages/snodo-tracker-linear
```

Run Snodo from that same environment, for example by activating `.venv` before
the commands below.

## Set credentials

Create a personal API key in Linear under the account's API settings. With the
default `auth: api_key`, the plugin sends the key as it is in the
`Authorization` header, so the key needs no prefix. For a shared setup, an
OAuth token works with `auth: oauth`; the plugin sends that token with a
`Bearer` authorization header. Choose the credential setup that fits where the
sync runs.

### Environment variable

Export the token in the shell or service that runs the sync, then add a
credential reference.

```sh
export LINEAR_API_KEY='<LINEAR_API_KEY>'
snodo config add linear --credential --ref 'env:LINEAR_API_KEY'
```

### Token in the config file

Store the token as the credential argument, then run the encryption sweep;
this works the same on macOS, Linux, and WSL.

```sh
snodo config add linear --credential '<LINEAR_API_KEY>'
snodo config --encrypt-provider-keys
snodo config show
```

### Token from the clipboard (macOS)

On macOS, copy the token to the clipboard in Linear, then pass the clipboard
contents as the credential argument and run the encryption sweep. The secret is
never typed, so it stays out of the shell history.

```sh
snodo config add linear --credential "$(pbpaste)"
snodo config --encrypt-provider-keys
```

### macOS keychain

Store the token in the macOS keychain and reference it from the credential; the
reference belongs to the machine where it is set up.

```sh
security add-generic-password -s snodo-linear -a "$USER" -w
snodo config add linear --credential --ref 'command:security find-generic-password -s snodo-linear -w'
```

The keychain command prompts for the token without echoing it. On Linux, use
the same pattern with `command:secret-tool lookup service snodo-linear`.

The target can refer to the entry with `credentials: linear`, as shown below.
Without a named credential, the target defaults to
`token: env:LINEAR_API_KEY`. The `token` setting accepts an `env:NAME` or
`command:COMMAND` reference; command output supplies the value, and actual
credentials should stay out of the protocol and repository. An explicit
`token` setting takes precedence over a named credential. The MCP server
process needs the credential available in its own environment or user
configuration.

## Configure the target

Add this top-level entry to `integrations.yml` in the snodo home
(`~/.snodo/integrations.yml`, or `$SNODO_HOME/integrations.yml`). If
`config.yml` sets the optional top-level `integrations_file` key, use the file
that path names instead. Replace the fictional project name, team key, and
status names with your own. The example shows a custom status mapping; Linear
workflow state names must exist in your team.

```yaml
integrations:
  - project_name: github.com/example/repo
    category: trackers
    plugin: linear
    name: product
    settings:
      team_key: ENG
      auth: api_key
      credentials: linear
      status_mapping:
        pending: Todo
        in_progress: In Progress
        completed: Done
        blocked: Blocked
```

`project_name` is required and matches the project's canonical id. `snodo
ready --json` reports the id as `project_id`, and `snodo init` prints it as
`Project ID`. For a repository with an `origin` remote, the id is the
normalized remote address, such as `github.com/example/repo`; a project with no
remote uses the local `local:` id recorded in `.snodo/project.json`. The
integrations file can hold entries for several projects, and Snodo ignores
entries whose `project_name` belongs to another project.

If the team intends to share these settings, the protocol's top-level
`integrations` list in `.snodo/protocol.yml` can carry the same entry without
`project_name` as a shared default:

```yaml
integrations:
  - category: trackers
    plugin: linear
    name: product
    settings:
      team_key: ENG
      credentials: linear
      status_mapping:
        pending: Todo
        in_progress: In Progress
        completed: Done
        blocked: Blocked
```

A user entry with the same `category`, `plugin`, and `name` replaces that
shared default as a whole. See [Integration targets](configuration.md#integration-targets)
for the merge rule and the `integrations_file` setting.

`team_key` is required and uses uppercase letters and digits. `auth` defaults
to `api_key`; set `auth: oauth` when the token is an OAuth token. The
`status_mapping` default is `pending` → `Todo`, `in_progress` → `In Progress`,
and `completed` → `Done`; a mapping you provide replaces the whole default, so
include every status you need, such as `blocked`, `errored`, or `unmerged`.
`title_formats` accepts optional `plan`, `wave`, and `task` templates that may
use only `{title}` and `{reference}`; `{reference}` is the item's stable
reference. To use an environment or command reference directly, replace
`credentials: linear` with the `token` setting, for example
`token: env:LINEAR_API_KEY`. The target is enabled by default.

## Check and preview

From the project root, check that the Linear plugin and configured target
appear:

```sh
snodo integration list
```

The list flags missing plugins and does not display settings values. Preview a
saved plan named `example-plan` against the configured target:

```sh
snodo tracker sync example-plan --tracker linear:product --dry-run
```

The preview reads Linear and reports per-target counts of items that would be
created, updated, unchanged, or failed, plus failures and the plan issue URL
when found (labeled `Epic:` in the CLI output). It writes nothing to Linear or
the local tracker mapping store. It does not read the stored mappings, so
existing items can be counted as updates even when a real repeat sync would
leave them unchanged. Credentials and Linear access are still required.

## Sync the plan

```sh
snodo tracker sync example-plan --tracker linear:product
```

The positional argument is the saved plan name. `--tracker linear:product`
selects one named target; `--tracker linear` selects all enabled Linear
targets, as in `snodo tracker sync example-plan --tracker linear`. Omit the
option to sync all enabled tracker targets. The command exits zero on success
and non-zero if a target fails or no target can run. Inspect the per-target
results and failures.

A second run finds existing items by their `snodo-ref-` labels and updates
changed content and statuses without creating duplicates. Titles and available
descriptions are refreshed from the plan, so manual edits to those fields in
Linear are overwritten on the next sync. An unavailable task specification
leaves its existing description untouched.

## Statuses and workflows

Task items follow their Snodo task statuses. Each wave follows its tasks and the
plan follows all tasks: all completed yields `completed`, all pending or no tasks
yields `pending`, and otherwise work generally yields `in_progress`. An
`errored`, `blocked`, or `unmerged` task takes precedence in that order after
the all-completed and all-pending cases.

The default mapping is `pending` → `Todo`, `in_progress` → `In Progress`, and
`completed` → `Done`. Providing `status_mapping` replaces the entire default,
so include every mapping you need. The plugin matches each mapped name to the
team's workflow state names without regard to letter case. A status without a
mapping, or whose state name the team lacks, leaves the item where it is.
Linear state changes are best effort, and a failed status move is skipped. Sync
attempts a status change when the recorded Snodo status changes.

## Use MCP

An MCP client can call `integration_list` with `{}` to inspect the targets. A
mode with `read`, `edit`, or `review` grants `integration_list`; a mode with
`plan` or `queue` grants `integration_run`. A mode needs the appropriate grants
for the tools it uses. See [protocol modes](protocol.md#mode-operational-stages).

Call `integration_run` with this JSON to preview the same target:

```json
{"category":"trackers","operation":"sync","targets":["linear:product"],"arguments":{"plan":"example-plan","dry_run":true}}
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
  project to the integrations file in the snodo home (or as a shared default in
  the project protocol) and install the Linear plugin.
- **Invalid team_key:** use uppercase letters and digits only, matching the
  team key in Linear, such as `ENG`.
- **Unknown team key:** the plugin reports that the team was not found; check
  `team_key` against the key in Linear team settings, and check that the key
  has access to that team.
- **A status name the team does not have:** the item stays in its current
  state; copy the exact workflow state name from the Linear team settings into
  `status_mapping`. State names are compared without regard to letter case.
- **A key without access to the team:** Linear returns an authentication or
  access error, and the plugin removes the token from error text; create the
  key on an account that belongs to the team, or use an OAuth token for a
  workspace with access and set `auth: oauth` to match the token type.
- **Rate limiting:** the plugin retries HTTP 429 responses and GraphQL
  `RATELIMITED` errors up to three times, waiting for the `Retry-After` header
  (capped at 60 seconds, with a one-second default), then reports the error;
  wait and run the sync again.
- **Invalid token setting:** use an `env:NAME` or `command:COMMAND` reference;
  a literal token is rejected.
- **Unable to resolve token reference:** export `LINEAR_API_KEY` in the shell
  starting sync, or provide the referenced variable or command in the MCP
  server's own environment.

### Team not found

If `team_key` differs from the identifier shown in the Linear Teams list, a
real sync fails every item and creates nothing. For the plan in the walkthrough,
the output looks like this:

```text
linear:product:
  0 created, 0 updated, 0 unchanged, 25 failed
  plan:example-plan: Linear find team: team '[REDACTED]' not found
  wave:example-plan:<wave>: Linear parent item does not exist
  task:example-plan:<task>: Linear parent item does not exist
Tracker sync: failed
```

The plan item reports `Linear find team: team '[REDACTED]' not found`, and
each of the other items reports `Linear parent item does not exist` because the
plan issue is missing. The preview with the same wrong key still reports
`25 created` and `Tracker sync: ok`, because it does not check that the team
exists.

The cause is a `team_key` that differs from the team identifier in the Linear
Teams list. Set `team_key` to that identifier, in capital letters exactly as
shown, and run the sync again. Nothing was created, so a second run is safe.
