# Set up the Notion tracker

The Notion tracker mirrors a Snodo plan one way into an existing Notion
database. One data source holds the plan, each wave, and each task as a page,
linked by the `Parent` relation: a wave page relates to the plan page, and a
task page relates to its wave page. The `Type` column distinguishes the three
kinds with the default options `Plan`, `Wave`, and `Task`. The `Snodo ref`
column holds a digest that the plugin uses to find its own pages on later
syncs. Descriptions become the page body: the plan intent for the plan page,
the dependency and task list for a wave page, and the task specification for a
task page. When a wave or task reference is a GitHub issue or pull request URL,
the plugin also fills the `GitHub` column.

Sync runs when a person or an orchestrator requests it. Nothing syncs
automatically. Start with a checkout containing an initialized Snodo project,
a saved plan, and an existing Notion database with the columns below. See
[authoring a plan](authoring-a-plan.md) for creating a plan.

## First sync step by step

This walkthrough goes from a fresh checkout to a verified Notion sync, in the
order that worked on a real setup. Counts depend on the plan: one plan item
plus one item per wave plus one item per task.

1. Install the Notion plugin:

   ```sh
   snodo plugin install notion
   ```

   See [Install the plugin](#install-the-plugin).

2. Create an internal Notion integration and a database with these columns:
   `Name` (title), `Type` (select with `Plan`, `Wave`, and `Task`), `Status`
   (status with `Not started`, `In progress`, and `Done`), `Parent` (relation
   to the same database), `Snodo ref` (text), and `GitHub` (URL). Share the
   database with the integration. A reverse relation column such as `Children`
   next to `Parent` is allowed; the plugin ignores it. See
   [Create the integration and database](#create-the-integration-and-database).

3. Copy the integration secret to the clipboard, then store it without typing
   the secret into the shell. On macOS:

   ```sh
   snodo config add notion --credential "$(pbpaste)"
   snodo config --encrypt-provider-keys
   ```

   The first command prints a masked confirmation of the stored key, and the
   clipboard keeps the secret out of shell history. The encryption sweep lists
   `notion` among the encrypted credential keys. See
   [Set credentials](#set-credentials).

4. Add the target to `~/.snodo/integrations.yml` with `project_name`,
   `category: trackers`, `plugin: notion`, `name: product`, `enabled: true`,
   and `settings` with `data_source_id` and `credentials: notion`:

   ```yaml
   integrations:
     - project_name: github.com/example/repo
       category: trackers
       plugin: notion
       name: product
       enabled: true
       settings:
         data_source_id: 01234567-89ab-cdef-0123-456789abcdef
         credentials: notion
   ```

   When the file already holds an `integrations` list, for example a Jira
   entry, add the new item to that list and keep a single `integrations` key.
   See [Configure the target](#configure-the-target).

5. Check that the plugin and target appear:

   ```sh
   snodo integration list
   ```

   See [Check and preview](#check-and-preview).

6. Preview a saved plan against the configured target:

   ```sh
   snodo tracker sync example-plan --tracker notion:product --dry-run
   ```

   For a plan with 7 waves and 17 tasks, the output has this shape, with one
   item for the plan, one per wave, and one per task:

   ```text
   notion:product:
     25 created, 0 updated, 0 unchanged, 0 failed
   Tracker sync: ok
   ```

   See [Check and preview](#check-and-preview).

7. Run the same command without `--dry-run` to create the pages:

   ```sh
   snodo tracker sync example-plan --tracker notion:product
   ```

   The output has the same counts and an `Epic:` line with the plan page
   address:

   ```text
   notion:product:
     25 created, 0 updated, 0 unchanged, 0 failed
     Epic: <plan page address>
   Tracker sync: ok
   ```

   See [Sync the plan](#sync-the-plan).

8. Run the command again to verify the repeat sync:

   ```sh
   snodo tracker sync example-plan --tracker notion:product
   ```

   The second run finds the existing pages and reports:

   ```text
   notion:product:
     0 created, 0 updated, 25 unchanged, 0 failed
   Tracker sync: ok
   ```

   See [Sync the plan](#sync-the-plan).

## Install the plugin

Install the catalogue plugin into the environment that runs Snodo:

```sh
snodo plugin install notion
```

The plugin installer invokes `pip`. If a uv virtual environment has no `pip`,
install the package from the repository checkout into that environment instead:

```sh
uv pip install --python .venv/bin/python ./packages/snodo-tracker-notion
```

Run Snodo from that same environment, for example by activating `.venv` before
the commands below.

## Create the integration and database

Create an internal Notion integration in the Notion integrations settings and
copy its secret. The plugin sends this secret as the API token.

Create a database in Notion with these columns and property types:

| Column | Notion property type | Purpose |
|---|---|---|
| `Name` | Title | Page title |
| `Type` | Select with `Plan`, `Wave`, and `Task` options | Item kind |
| `Status` | Status | Snodo task status |
| `Parent` | Relation to the same database | Links a wave to its plan and a task to its wave |
| `Snodo ref` | Text | Plugin digest used to find existing pages |
| `GitHub` | URL | GitHub issue or pull request link when available |

Share the database with the integration from the database's connections menu
in Notion. The integration needs access to the database for sync and preview.

Find the data source id in the database's data source settings with
`Copy data source ID`. The value is 32 hexadecimal digits, with or without
dashes; the plugin normalizes it to a dashed lowercase form. The browser
address bar of the database holds the database id, which differs from the data
source id; the data source id is the value that goes into `data_source_id`.
Notion's developer documentation for API version 2025-09-03 notes in its
upgrade FAQ that the data source id is not embedded in the URL and that the
database object lists its data sources with an id and a name.

## Set credentials

Choose the setup that fits where the sync runs.

### Environment variable

Export the token in the shell or service that runs the sync, then add a
credential reference.

```sh
export NOTION_TOKEN='<NOTION_TOKEN>'
snodo config add notion --credential --ref 'env:NOTION_TOKEN'
```

### Token in the config file

Store the token as the credential argument, then run the encryption sweep; this
works the same on macOS, Linux, and WSL.

```sh
snodo config add notion --credential '<NOTION_TOKEN>'
snodo config --encrypt-provider-keys
snodo config show
```

### Token from the clipboard (macOS)

Copy the integration secret in Notion, then pass the clipboard contents to the
credential command so the secret stays out of shell history. On macOS:

```sh
snodo config add notion --credential "$(pbpaste)"
snodo config --encrypt-provider-keys
```

The first command prints a masked confirmation of the stored key. The
encryption sweep lists `notion` among the encrypted credential keys.

### macOS keychain

Store the token in the macOS keychain and reference it from the credential; the
reference belongs to the machine where it is set up.

```sh
security add-generic-password -s snodo-notion -a "$USER" -w
snodo config add notion --credential --ref 'command:security find-generic-password -s snodo-notion -w'
```

The keychain command prompts for the token without echoing it. On Linux, use
the same pattern with `command:secret-tool lookup service snodo-notion`.

The target can refer to the entry with `credentials: notion`, as shown below.
Without a named credential, the `token` setting defaults to
`env:NOTION_TOKEN`. The `token` setting accepts an `env:NAME` or
`command:COMMAND` reference; command output supplies the value, and actual
credentials should stay out of the protocol and repository. An explicit
`token` setting overrides a named `credentials` entry. Create the internal
Notion integration and share the database with it as described above.

The MCP server process needs the credential available in its own environment
or user configuration.

## Configure the target

To keep the data source id and other target settings in the per-person
integrations file in the snodo home (`~/.snodo/integrations.yml`, or
`$SNODO_HOME/integrations.yml`), add the required `project_name` field. Replace
the fictional project name and data source id with your own:

```yaml
integrations:
  - project_name: github.com/example/repo
    category: trackers
    plugin: notion
    name: product
    enabled: true
    settings:
      data_source_id: 01234567-89ab-cdef-0123-456789abcdef
      credentials: notion
```

`project_name` matches the project's canonical id. `snodo ready --json` reports
the id as `project_id`, and `snodo init` prints it as `Project ID`. For a
repository with an `origin` remote, the id is the normalized remote address,
such as `github.com/example/repo`; a project with no remote uses the local
`local:` id recorded in `.snodo/project.json`. The integrations file can hold
entries for several projects, and Snodo ignores entries whose `project_name`
belongs to another project.

The project protocol's `integrations` list in `.snodo/protocol.yml` can carry
the same entry without `project_name` as a shared default. Replace the
fictional data source id with the one copied from Notion. The example spells
out the default properties, type names, status property type, status mapping,
and title formats; the column names and select options must exist in your data
source.

```yaml
integrations:
  - category: trackers
    plugin: notion
    name: product
    settings:
      data_source_id: 01234567-89ab-cdef-0123-456789abcdef
      notion_version: "2026-03-11"
      credentials: notion
      properties:
        title: Name
        type: Type
        status: Status
        parent: Parent
        reference: Snodo ref
        github: GitHub
      type_names:
        plan: Plan
        wave: Wave
        task: Task
      status_property_type: status
      status_mapping:
        pending: Not started
        in_progress: In progress
        completed: Done
      title_formats:
        plan: "{title}"
        wave: "{title}"
        task: "{title}"
```

The settings are:

| Setting | Default | Description |
|---|---|---|
| `data_source_id` | required | Notion data source id, as 32 hexadecimal digits with or without dashes |
| `notion_version` | `2026-03-11` | Notion API version header, as a `YYYY-MM-DD` date |
| `properties` | `title: Name`, `type: Type`, `status: Status`, `parent: Parent`, `reference: Snodo ref`, `github: GitHub` | Column names in the data source; provided keys merge with the defaults |
| `type_names` | `plan: Plan`, `wave: Wave`, `task: Task` | Option names in the `Type` select column; provide all three |
| `status_property_type` | `status` | `status` or `select`, matching the `Status` column type |
| `status_mapping` | `pending: Not started`, `in_progress: In progress`, `completed: Done` | Maps Snodo task statuses to status option names; providing a mapping replaces the default |
| `title_formats` | `plan: {title}`, `wave: {title}`, `task: {title}` | Page title templates using `{title}` and `{reference}` |
| `token` | `env:NOTION_TOKEN` when no named credential is set | An `env:NAME` or `command:COMMAND` reference for the integration secret |
| `credentials` | unset | Named credential from `snodo config add notion --credential` |

A user entry with the same `category`, `plugin`, and `name` replaces the
protocol target as a whole. See [Integration targets](configuration.md#integration-targets)
for the merge rule and the `integrations_file` setting.

The target is enabled by default. To use an environment or command reference
directly, replace `credentials: notion` with the `token` setting, for example
`token: env:NOTION_TOKEN`.

## Check and preview

From the project root, check that the Notion plugin and configured target
appear:

```sh
snodo integration list
```

The list flags missing plugins and does not display settings values. Preview a
saved plan named `example-plan` against the configured target:

```sh
snodo tracker sync example-plan --tracker notion --dry-run
```

The preview reads Notion and reports per-target counts of items that would be
created, updated, unchanged, or failed, plus failures and the plan page URL
when found; the CLI prints that URL on an `Epic:` line. It writes nothing to
Notion or the local tracker mapping store. It does not read the stored
mappings, so existing items can be counted as updates even when a real repeat
sync would leave them unchanged. Credentials and Notion access are still
required.

## Sync the plan

```sh
snodo tracker sync example-plan --tracker notion
```

The positional argument is the saved plan name. `--tracker notion:product`
selects one named target; `--tracker notion` selects all enabled Notion
targets. Omit the option to sync all enabled tracker targets. The command exits
zero on success and non-zero if a target fails or no target can run. Inspect
the per-target results and failures.

A second run finds existing pages by `Snodo ref` and updates changed content
and statuses without creating duplicates. Titles and available descriptions are
refreshed from the plan, so manual edits to those fields in Notion are
overwritten on the next sync. An unavailable task specification leaves its
existing description untouched. Page bodies are rebuilt from the description,
and a description beyond Notion's 500-block limit is shortened with a notice
block.

## Statuses and workflows

Task pages follow their Snodo task statuses. Each wave follows its tasks and
the plan follows all tasks: all completed yields `completed`, all pending or no
tasks yields `pending`, and otherwise work generally yields `in_progress`. An
`errored`, `blocked`, or `unmerged` task takes precedence in that order after
the all-completed and all-pending cases.

The default mapping is `pending` → `Not started`, `in_progress` → `In progress`,
and `completed` → `Done`. Providing `status_mapping` replaces the entire
default, so include every mapping you need. Unmapped statuses leave pages where
they are. Status updates are best effort: a status option must exist in the
`Status` column, and a failed status update is skipped while the sync
continues. Set `status_property_type` to `select` when the `Status` column is a
select property; the default `status` uses a Notion status property. Sync
attempts a status change when the recorded Snodo status changes.

To rename columns, set the matching key under `properties`, for example:

```yaml
      properties:
        title: Title
        status: State
        reference: Snodo ID
```

The keys stay `title`, `type`, `status`, `parent`, `reference`, and `github`;
the values are the column names in your data source. To rename the `Type`
options, set all three entries under `type_names`.

## Use MCP

An MCP client can call `integration_list` with `{}` to inspect the targets. A
mode with `read`, `edit`, or `review` grants `integration_list`; a mode with
`plan` or `queue` grants `integration_run`. A mode needs the appropriate grants
for the tools it uses. See [protocol modes](protocol.md#mode-operational-stages).

Call `integration_run` with this JSON to preview the same target:

```json
{"category":"trackers","operation":"sync","targets":["notion:product"],"arguments":{"plan":"example-plan","dry_run":true}}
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
  project to `.snodo/protocol.yml` or `integrations.yml` in the snodo home and
  install the Notion plugin.
- **Unable to resolve token reference:** export `NOTION_TOKEN` in the shell
  starting sync, or provide the referenced variable or command in the MCP
  server's own environment.
- **Integration is not shared with the database:** open the database's
  connections menu in Notion and add the integration. A database without the
  connection returns an authorization or not-found error from the Notion API.
- **Wrong column names or types:** check `data_source_id` and that every
  `properties` value matches a column name and type in the data source. `Name`
  is a title property, `Type` is select, `Parent` is a relation to the same
  database, `Snodo ref` is text, and `GitHub` is URL. `Status` matches
  `status_property_type`. Update the `properties` or `type_names` mapping when
  your column names differ.
- **Unknown status option:** each mapped status name must exist as an option on
  the `Status` column, as a status option for `status` or a select option for
  `select`. A failed status update is skipped, so the page keeps its current
  status.
- **Notion rate limiting:** the plugin retries a rate-limited request (HTTP
  429) up to three times, using the `Retry-After` header when present with a
  one-second default and a 60-second cap. A request still rate limited after
  the retries fails that item; run the sync again later.
- **Invalid data source id:** use the value from `Copy data source ID` in the
  database's data source settings; it contains 32 hexadecimal digits, with or
  without dashes.
