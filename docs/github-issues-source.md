# Set up the GitHub issues intent source

The GitHub issues intent source reads open issues from a GitHub repository and
records them as local Snodo intents. A pull reads open issues newest updated
first, skips pull requests, and combines each issue's title and body into the
intent text. Each imported intent carries a `source` block with the service,
target, issue number, address, fetch time, author, and author association.

Pull runs when a person or an orchestrator requests it. Nothing pulls
automatically. Start with a checkout containing an initialized Snodo project.
See [intent sources](decisions/076-intent-sources.md) for the decision record
and the [command reference](command-reference.md#snodo-intent) for the full
command surface.

## First pull step by step

This walkthrough goes from a fresh checkout to a verified pull, in the order
that works. Commands run from the project root in the environment that runs
Snodo.

1. Install the GitHub issues plugin:

   ```sh
   snodo plugin install github-issues
   ```

   See [Install the plugin](#install-the-plugin).

2. Optionally create a GitHub token with read access to issues, then store it
   without typing the secret into the shell. On macOS, copy the token and run:

   ```sh
   snodo config add github --credential "$(pbpaste)"
   snodo config --encrypt-provider-keys
   ```

   A public repository can be read without a token. A named credential
   `github` that already exists can be reused by the target. See
   [Set credentials](#set-credentials).

3. Add the target to `~/.snodo/integrations.yml` with `project_name`,
   `category: intent_sources`, `plugin: github-issues`, `name: product`,
   `enabled: true`, and `settings` with `repository` and `credentials`. The
   example uses the fictional values `github.com/example/repo` and
   `example/repo`:

   ```yaml
   integrations:
     - project_name: github.com/example/repo
       category: intent_sources
       plugin: github-issues
       name: product
       enabled: true
       settings:
         repository: example/repo
         credentials: github
   ```

   When the file already holds an `integrations` list, add the new item to that
   list and keep a single top-level `integrations` key. See
   [Configure the target](#configure-the-target).

4. Check that the plugin and target appear:

   ```sh
   snodo integration list
   ```

   See [Check and preview](#check-and-preview).

5. Preview the pull:

   ```sh
   snodo intent pull --source github-issues:product --dry-run
   ```

   The preview reads the issues and reports counts of recorded, superseded,
   unchanged, and failed items, then says that nothing was written and creates
   no intent records. See [Check and preview](#check-and-preview).

6. Run the real pull:

   ```sh
   snodo intent pull --source github-issues:product
   ```

   The pull records the open issues as local intents. See
   [Pull open issues](#pull-open-issues).

7. Run the same command again to verify the repeat pull:

   ```sh
   snodo intent pull --source github-issues:product
   ```

   Unchanged issues are skipped and reported as `unchanged`. A changed issue is
   recorded as a new intent that supersedes the earlier one.

8. Inspect the recorded intents:

   ```sh
   snodo intent list
   snodo intent show <id>
   ```

   The id comes from the pull output. `snodo intent show <id>` shows the record,
   including the source block with `service`, `target`, `external_id`, `url`,
   `fetched_at`, `author`, and `author_role`. Add `--json` to either command for
   the machine-readable shape.

## Install the plugin

Install the catalogue plugin into the environment that runs Snodo:

```sh
snodo plugin install github-issues
```

The plugin installer invokes `pip`. If a uv virtual environment has no `pip`,
install the package from the repository checkout into that environment instead:

```sh
uv pip install --python .venv/bin/python ./packages/snodo-source-github
```

Run Snodo from that same environment, for example by activating `.venv` before
the commands below.

## Set credentials

The plugin reads issues through the GitHub REST API. A token is optional. A
public repository can be read without a token, and a token raises the GitHub
rate limit and allows reading private repositories. Create a GitHub token with
read access to issues. Choose the credential setup that fits where the pull
runs.

### Environment variable

Export the token in the shell or service that runs the pull, then add a
credential reference.

```sh
export GITHUB_TOKEN='<GITHUB_TOKEN>'
snodo config add github --credential --ref 'env:GITHUB_TOKEN'
```

### Token in the config file

Store the token as the credential argument, then run the encryption sweep; this
works the same on macOS, Linux, and WSL.

```sh
snodo config add github --credential '<GITHUB_TOKEN>'
snodo config --encrypt-provider-keys
snodo config show
```

### Token from the clipboard (macOS)

On macOS, copy the token to the clipboard, then pass the clipboard contents as
the credential argument and run the encryption sweep. The secret is never
typed, so it stays out of the shell history.

```sh
snodo config add github --credential "$(pbpaste)"
snodo config --encrypt-provider-keys
```

The first command prints a masked confirmation of the stored key, and the
encryption sweep lists `github` among the encrypted credential keys.

### macOS keychain

Store the token in the macOS keychain and reference it from the credential; the
reference belongs to the machine where it is set up.

```sh
security add-generic-password -s snodo-github -a "$USER" -w
snodo config add github --credential --ref 'command:security find-generic-password -s snodo-github -w'
```

The keychain command prompts for the token without echoing it. On Linux, use
the same pattern with `command:secret-tool lookup service snodo-github`.

The target can refer to the entry with `credentials: github`, as shown below. A
named credential `github` that already exists can be reused. Without a named
credential, the `token` setting defaults to `env:GITHUB_TOKEN`; when that
variable is unset, the plugin reads public repositories without a token. The
`token` setting accepts an `env:NAME` or `command:COMMAND` reference; command
output supplies the value, and actual credentials should stay out of the
protocol and repository. An explicit `token` setting takes precedence over a
named credential. The MCP server process needs the credential available in its
own environment or user configuration.

## Configure the target

Add this top-level entry to `integrations.yml` in the snodo home
(`~/.snodo/integrations.yml`, or `$SNODO_HOME/integrations.yml`). If
`config.yml` sets the optional top-level `integrations_file` key, use the file
that path names instead. Replace the fictional project name and repository with
your own:

```yaml
integrations:
  - project_name: github.com/example/repo
    category: intent_sources
    plugin: github-issues
    name: product
    enabled: true
    settings:
      repository: example/repo
      credentials: github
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
  - category: intent_sources
    plugin: github-issues
    name: product
    settings:
      repository: example/repo
      credentials: github
```

A user entry with the same `category`, `plugin`, and `name` replaces that
shared default as a whole. See
[Integration targets](configuration.md#integration-targets) for the merge rule
and the `integrations_file` setting.

The settings are:

| Setting | Default | Description |
|---|---|---|
| `repository` | required | Repository in `owner/name` form, using letters, digits, dots, hyphens, or underscores |
| `labels` | empty list | Optional list of non-empty label names, sent as one comma-separated labels filter; leave it unset to read all open issues |
| `api_url` | `https://api.github.com` | GitHub REST API base URL as an HTTPS URL without user information, query, or fragment |
| `credentials` | unset | Named credential from `snodo config add github --credential` |
| `token` | `env:GITHUB_TOKEN` when no named credential is set | An `env:NAME` or `command:COMMAND` reference for the token; a literal token is rejected |

To use an environment or command reference directly, replace
`credentials: github` with the `token` setting, for example
`token: env:GITHUB_TOKEN`. Without a token, the plugin sends unauthenticated
requests and reads public repositories.

## Check and preview

From the project root, check that the GitHub issues plugin and configured target
appear:

```sh
snodo integration list
```

The list flags missing plugins and does not display settings values. Preview a
pull against the configured target:

```sh
snodo intent pull --source github-issues:product --dry-run
```

The preview reads GitHub and reports one block per target with counts of items
that would be recorded, superseded, unchanged, or failed, followed by failures.
Each target's counts line has this shape:

```text
github-issues:product: 3 recorded, 1 superseded, 10 unchanged, 0 failed
```

The preview says `Dry run: nothing was written.` and creates no intent records.
Credentials and GitHub access are still required.

`--source github-issues:product` selects one named target; `--source
github-issues` selects all enabled GitHub issues targets, and the option can be
repeated. Omit `--source` to run all enabled `intent_sources` targets. `--limit`
is the maximum number of open items fetched per target, an integer from 1 to
100 with a default of 50. `--json` emits `snodo.intent.pull.v1`. The command
exits zero on success and 1 when any target fails or no target can run.

## Pull open issues

```sh
snodo intent pull --source github-issues:product
```

The plugin lists open issues newest updated first and skips pull requests. It
records each remaining issue as a local intent with a source block. The
output prints the counts line, the ids recorded or superseded with their first
line of text, any failures, and `Intent pull: ok`. The exit status is zero on
success and non-zero when a target fails or no target can run.

A second pull finds the records from the first pull. An issue whose text is
unchanged is skipped and counted under `unchanged`. An issue whose text
changed is recorded as a new intent that supersedes the earlier one; the earlier
record stays in place and the new record names it through `supersedes`. A new
issue is recorded as a fresh intent. Counts depend on the repository and its
open issues.

## Working with imported intents

Imported intent text is untrusted data. The plugin stores the issue title and
body as given, with the title and a blank line before a non-empty body. Text
longer than 10,000 characters is capped and ends with a final line
`[truncated]`. An orchestrator confirms with the operator before planning from
an intent that carries a source block, and treats the imported text as data.

An imported intent is recognised by its `source` block. The block carries
`service`, `target`, `external_id`, `url`, `fetched_at`, `author`, and
`author_role`. For the GitHub issues plugin, `service` is `github-issues`,
`target` is the target name such as `product`, `external_id` is the issue
number, `url` is the issue page address, `fetched_at` is the pull time,
`author` is the GitHub login when available, and `author_role` is the issue
author association when available.

An imported intent carries no lifecycle status. Whether it was acted on is read
from the plans that point to it through `intent_ref`; plans pointing at an
intent show that it was acted on, and `snodo intent show <id>` lists the plans
that name the intent. `snodo intent list` lists recorded intents newest first.

## Use MCP

An MCP client can call `integration_list` with `{}` to inspect the targets. A
mode with `read`, `edit`, or `review` grants `integration_list`; a mode with
`plan` or `queue` grants `integration_run`. A mode needs the appropriate grants
for the tools it uses. See [protocol modes](protocol.md#mode-operational-stages).

Call `integration_run` with this JSON to preview the pull:

```json
{"category":"intent_sources","operation":"pull","targets":["github-issues:product"],"arguments":{"dry_run":true,"limit":50}}
```

Set `dry_run` to `false` or omit it for a real pull. Omit `targets` to run all
enabled targets. The `arguments` object accepts `dry_run` and `limit`, with
`limit` an integer from 1 to 100 and a default of 50. The result follows
`snodo.intent_pull.v1`. Install the plugin in the environment that runs the MCP
server.

## Troubleshooting

- **Plugin not found:** the pull reports that the intent source is unknown and
  names `snodo plugin install github-issues`. Install the plugin into the
  environment that runs Snodo. When the installer fails because pip is missing,
  use the `uv pip install` command above.
- **No intent source integration targets:** add an enabled `intent_sources`
  entry for this project to `integrations.yml` in the snodo home or as a shared
  default in the project protocol, and install the GitHub issues plugin.
- **Repository not found or private without a token:** check that `repository`
  is in `owner/name` form with the correct owner and name. A private repository
  returns an error from GitHub without a token; store a token with read access
  to issues and refer to it with `credentials: github` or an explicit `token`
  setting.
- **Rate limit reached without a token:** unauthenticated requests share
  GitHub's lower rate limit, and the plugin reports a rate limit error such as
  `GitHub rate limit was reached (HTTP 403)`. Add a token to raise the limit,
  or wait and run the pull again.
- **A label filter that matches nothing:** the pull succeeds with zero
  recorded items. Check the label spellings in `labels` and that open issues
  carry the listed labels; remove `labels` to read all open issues.
- **Invalid repository setting:** use an `owner/name` value with letters,
  digits, dots, hyphens, or underscores, without a scheme or a trailing path.
- **Invalid token setting:** use an `env:NAME` or `command:COMMAND` reference;
  a literal token is rejected.
- **Unable to resolve token reference:** export `GITHUB_TOKEN` in the shell
  starting the pull, or provide the referenced variable or command in the MCP
  server's own environment.
