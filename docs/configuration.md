# User configuration reference

## Automated pull request reviews

This section describes the automated review of the snodo repository itself.
For a review of pull requests in your own repository, with or without a
protocol, see [Running Snodo in CI](running-in-ci.md).

GitHub Actions runs the released Snodo action to post an advisory review on
eligible pull requests when they are opened, reopened, or marked ready for
review. It does not run on every push. Drafts and fork pull requests are
skipped, and Dependabot pull requests are skipped automatically. A newer run
for the same pull request cancels the previous run.

The workflow uses one repository Actions secret, `OCGO_API_KEY`, for provider
`ocgo1`. The three review models are named in `.github/pr-review/config.yml`.
The key is passed in the environment, not written to the runner's config. Cloud
sync and the protocol check are not used for this review; the project's
protocol checks use models on a private server.

To start a review manually, choose **Actions → Snodo review → Run workflow**
and enter the pull request number. This also allows Dependabot pull requests,
but the pull request must still be non-draft and from this repository.

Snodo's user-level configuration lives at `~/.snodo/config.yml`. It is separate
from a project's `.snodo/protocol.yml`: user config holds machine-wide model
choices, credentials, cloud settings, and notification destinations; the
protocol declares project policy. Keep credentials in user config (or resolve
them from the environment), not in a protocol committed to a repository.

Snodo creates the config file only when a command writes it: `snodo config set`,
`snodo config add`, and the cloud `connect`, `login`, `disconnect`, and
`set-base-url` commands. `snodo init` does not create it. When the file is absent,
reading commands such as `snodo config show` show the effective defaults without
creating a file. The effective defaults below also apply when a section or key is
omitted. `snodo config show` redacts configured credentials and notification
destinations. The config file is saved with owner-only (`0600`) permissions.
Saving through Snodo rewrites YAML, so comments in the file are not preserved.

## Pulling a shared config

`snodo config pull` fetches the organisation's default shared config from the
snodo cloud and replaces `~/.snodo/config.yml` after keeping a backup. Use
`snodo config pull --named-config <name>` to fetch a named config instead. A
pull uses the cloud sign-in (`snodo cloud login`), not a cloud API key.

The pull replaces the whole config file, so local edits and comments live only
in the backup. The local `cloud` section and `integrations_file` are kept
because they belong to this computer and its sign-in; `integrations.yml` is not
touched. A key that is stored on this computer for a provider is kept by a
pull when the pulled config has the same provider name and the same `base_url`,
and the pulled provider has no other key source that works here. A different
`base_url` never keeps the key, because it would then be sent to another
server. Before replacing the file, Snodo saves the old bytes as
`~/.snodo/config.yml.before-pull-<UTC time>`. This kept backup is never pruned
by Snodo. An invalid pulled config or a failed backup leaves `config.yml`
unchanged.

A shared config is data from another person. When it adds or changes a
command, address or key source, Snodo lists those changes and asks once,
defaulting to No (`[y/N]`); anything other than yes writes nothing. If the
shared config drops providers or credentials that the current file has, Snodo
names the dropped providers and credentials on one line before it asks, and
prints the same line with `--yes`. Without a terminal the pull refuses unless
`--yes` is given. `snodo config pull --out <file>` writes the validated config
to a new file with mode `0600`, leaves `config.yml` alone, asks nothing, makes
no backup, and refuses to overwrite an existing file. A pull never reads,
moves or changes key files or the keychain, and it never runs a `command:`
reference; it lists missing key files and environment variables by name. When a
provider or credential takes its key from a `command:` reference, the pull
checks whether the named program exists on this computer without running the
command, and names how many keys use a missing program before it asks; for
`security` it names the macOS Keychain (`security`). It also says to store
those keys on this computer with `snodo config add` or take another config. If
no key in the shared config can be read on this computer, the default answer
stays No and the pull says that no model will answer. When there is no config
on this computer yet, or the current config names no provider and no model, the
changes are summarised as the model for each role and the provider names on
one line; `--out` still writes the whole config. An existing config keeps the
full list of changes. After a pull, the pull names providers and credentials
whose command keys were not checked and points to `snodo models --check`
instead of saying that nothing is missing.

## Reference configurations

These complete `~/.snodo/config.yml` examples start with a small setup and build toward more specific model, notification, and cloud choices. Provider credentials and destinations use environment-variable references or unmistakably fake example values; replace the variable names with your own environment setup.

### Minimal

For a first run with one API-backed provider and one default model. See [Providers](#providers) and [Top-level settings](#top-level-settings).

```yaml
model: openai/gpt-4.1
providers:
  openai:
    api_key_env: OPENAI_API_KEY
```

### ChatGPT subscription

For ChatGPT subscription sign-in with ChatGPT models for validation and recon, plus an opencode-cli coder. `opencode-cli` is experimental and not supported; use it only with that limitation in mind. See [ChatGPT subscription](providers/chatgpt.md), [Providers](#providers), and [LLM tuning](#llm-tuning).

```yaml
providers:
  chatgpt:
    auth: chatgpt-oauth
model: chatgpt/gpt-4.1
llm:
  coder:
    model: opencode-cli/anthropic/claude-sonnet-4
  validator:
    model: chatgpt/gpt-4.1
  recon:
    models:
      - chatgpt/gpt-4.1
```

Sign in with `snodo models --provider chatgpt --authenticate`.

### Models per role

For setups that choose different models for coding, validation, and recon, with ordered validator failover and bounded recon fan-out. See [LLM tuning](#llm-tuning), [Validator model fallbacks](#validator-model-fallbacks), and [Model selection](#model-selection). The optional `model_selection` block is documented there and shown with its evidence and sampling keys in [Jev model selection](#jev-model-selection).

```yaml
model: anthropic/claude-sonnet-4-20250514
llm:
  coder:
    model: anthropic/claude-sonnet-4-20250514 # Keep coding on the chosen default.
  validator:
    model: openai/gpt-4.1 # Use a separate model for review.
    fallback:
      - anthropic/claude-sonnet-4-20250514 # Try this next after an operational failure.
  recon:
    models:
      - openai/gpt-4.1 # Use this model for reconnaissance.
    num_agents: 2 # Run two recon agents.
    deadline_seconds: 300 # Bound each agent's runtime.
```

### Jev model selection

For setups where Jev chooses validator models from measured recent evidence, with a shadow comparison record and modest sampling across candidates. See [Model selection](#model-selection) and [TypeSafe Jev](typesafe-decide.md).

```yaml
model_selection:
  selector: jev
  objective: balanced
  applied_to: [validators]
  scorer: shadow
  temperature: 0.3
  min_share: 0.2
  evidence_window_hours: 6

llm:
  validator:
    model: claude-sonnet-4-20250514
    models:
      - gpt-4.1
      - model: claude-sonnet-4-20250514
        note: Strong at careful code review
```

### Local models

For an OpenAI-compatible model server on this machine or a private LAN; the address below is a documentation-only example. See [Providers](#providers) and [LLM tuning](#llm-tuning).

```yaml
providers:
  local:
    base_url: http://192.0.2.10:8000/v1
    litellm_provider: openai
    models_endpoint: http://192.0.2.10:8000/v1/models
model: local/example-model
llm:
  validator:
    model: local/example-model
  recon:
    models:
      - local/example-model
```

### Notifications and cloud sync

For a setup that sends completion and halt updates to a fake webhook and push topic, and enables cloud audit sync with an environment-provided credential. See [Notifications](#notifications) and [Cloud](#cloud).

```yaml
notifications:
  targets:
    - type: webhook
      name: example-hook
      url: https://example.com/fake-webhook
    - type: ntfy
      name: example-topic
      url: https://example.com/fake-topic
  events:
    - job_finished
    - task_halted
    - authorization_needed
    - job_silent
  silence_threshold_seconds: 900
cloud:
  api_key: env:SNODO_CLOUD_API_KEY
  sync_enabled: true
```

## Top-level settings

| Key | Default | Description |
|---|---|---|
| `model` | `claude-sonnet-4-20250514` | Default model for coder and other LLM roles that do not specify a role-specific model. |
| `default_model` | unset | Legacy fallback read after `model`; if set, it takes precedence over `model` in the model getter. Prefer `model`. |
| `providers` | Built-in provider catalog; no user overrides | Provider-specific credentials, model discovery endpoints, routing and headers. See [Providers](#providers). |
| `model_selection` | Unset | Optional model selector configuration. See [Model selection](#model-selection). |
| `engine` | `max_subtask_depth: 3`, `max_session_age_days: 30`, `token_ttl_seconds: 600` | Engine-wide limits. See [Engine](#engine). |
| `llm` | See [LLM tuning](#llm-tuning) | Model roles, request budgets, retries and recon fan-out. |
| `cloud` | See [Cloud](#cloud) | Cloud sync credentials and service endpoints. |
| `notifications` | No targets; all supported event types; silence threshold `900` seconds | Optional background-job notifications. See [Notifications](#notifications). |
| `api_keys` | Unsupported legacy format | A non-empty `api_keys` section without `providers` is rejected. Migrate credentials to `providers`. |

The `mcp` and `opencode` objects emitted by older/default config generation
(`mcp.port: 55441`, `opencode.session_token_warning: 150000`, and
`opencode.session_reset_on_model_change: false`) are retained data, not active
Snodo user-config settings; current callers do not read them.

## Model selection

Set `model_selection` once at the top level of `~/.snodo/config.yml`, alongside
`llm` and `model`. The selector accepts `jev`; objectives are `quality`,
`success_rate`, `cost`, `speed`, or `balanced`; `applied_to` accepts `recon`,
`adr`, `acceptance`, `coder`, and `validators`; and scorers are `off` or
`shadow`. Selection currently takes effect for `recon`, `coder`, and
`validators`; `adr` and `acceptance` are accepted but not wired.

| Key | Default | Range | Description |
|---|---:|---|---|
| `model` | unset | `<provider>/<model id>` | Provider and model that answer the Jev selection questions. When unset, the selector asks the `typesafe` or `jev` provider for `jev-latest`. The provider is the part before the first slash; the rest is the model id and may contain slashes. |
| `temperature` | `0` | 0–2 | Sampling temperature for candidate selection. At `0`, Jev's top pick is used; above `0`, the validator pick is sampled from Jev's probabilities. |
| `min_share` | `0` | 0–0.5 | Minimum share a candidate with fewer than 10 recent calls keeps when `temperature` is above `0`. |
| `evidence_window_hours` | `3` | 0–168 | Hours of measured model evidence shown to Jev for each validator candidate; `0` turns the evidence off. |

The evidence and sampling keys currently take effect for validator selection;
coder and recon selection do not show the evidence yet.

To choose the provider and model that answer the Jev selection questions without
editing the file:

```bash
snodo config set model_selection.model example/jev-1
```

```yaml
model_selection:
  selector: jev
  objective: balanced
  applied_to: [coder, validators]
  scorer: off
  model: ocgo/jev-1.16
  temperature: 0.2
  min_share: 0.1
  evidence_window_hours: 6

llm:
  validator:
    model: claude-sonnet-4-20250514
    models:
      - gpt-4.1
      - model: claude-sonnet-4-20250514
        note: Strong at careful code review
```

When `model_selection.model` is set, the selector asks that provider's Jev
address with the provider's own key, extra headers, and model id. The address
comes from the provider's `decision_url` when set, otherwise from its `base_url`.
When the named provider is unknown, has no key, or has no usable address, the
selector falls back to the first configured model and prints a warning naming
the provider; it does not silently switch to the `typesafe` provider. When
`model_selection.model` is unset, the selector keeps asking the `typesafe`
(preferred) or `jev` provider for `jev-latest`, with the `TYPESAFE_API_KEY`
environment fallback.

For validators, Jev chooses separately for each eligible validator and task from
`llm.validator.models`. For the coder, Jev chooses from `llm.coder.models` once
per task, using the task text; in plan and queue runs this applies to each task,
including sequential and parallel plan tasks. The choice stays in effect across
retries. Coder selection is skipped when `--model` or the active mode pins a
coder model. Candidate entries for coder, recon, and validators may be model
names or mappings with `model` and an optional `note`. Jev receives the note
when present; otherwise it receives the model's models.dev description line.
For validator selection, that description starts with one measured sentence
covering the last `evidence_window_hours` hours: the selected check's count,
average summed call time, calls and output tokens per check, and call error
share. With fewer than three checks for a model, the numbers cover all checks
and are marked `all checks` (including when there are no calls). If check
measurements are unavailable, call-level counts and averages are shown instead.
Warn and block shares remain specific to the selected check and model, once it
has at least 10 verdicts. The sentence comes before the note or catalog description.
Verdict records name the model that produced them, which supplies the
per-model shares.

With `temperature` above `0`, the pick for each validator is sampled from
Jev's probabilities. Values below `1` concentrate draws on the
higher-probability candidates, `1` uses Jev's probabilities as given, and
values above `1` up to `2` flatten them. When `min_share` is above `0`, a
candidate with fewer than 10 recent calls in the evidence window is raised to
at least that share of the draw. The floor counts calls across all checks, so `evidence_window_hours: 0` turns both off.

The effective model precedence is: an authorized `set_model` override, a model
pinned on the validator, Jev selection, then `llm.validator.model` (or the
usual top-level model default). Validators with their own model or a `set_model`
override are not selected. If Jev cannot decide, Snodo uses
`llm.validator.model` and prints one warning per validation pass. The coder
precedence is `--model`, the mode's `coder_config.model`, Jev selection,
`llm.coder.model`, then the default model. If Jev cannot decide, Snodo uses
`llm.coder.model` or the default model and prints a yellow warning. With
`scorer: shadow`, eligible Jev decisions are compared locally with a history-based
scorer and appended to `.snodo/model_selection_shadow.jsonl` by activity. A
coder activity appears in `snodo models shadow-report` once coder records exist.
With `temperature` above `0`, the validator shadow record also stores
`sampled`, `temperature`, and `jev_argmax` (Jev's top candidate).
Selection audit records are not available yet. For recon, a single agent still
uses Jev's choice as the head of the ordered failover list. With more than one
agent and no explicit models or agents, Jev ranks the full `llm.recon.models`
pool except `luna` and assigns up to N distinct underlying models, one per agent.
The same model configured under two providers counts once, keeping its
highest-ranked entry; different model families are preferred before a second
model from one family. If fewer distinct models are available than requested,
fewer agents run and Jev prints a warning. Explicit models or agents, or a Jev
abstention, use configured order; an abstention prints one warning. The scorer uses job usage records for configured candidate models: call count, successful
call outcomes, median duration, tokens, and catalog-priced cost. “Success” means
the model call completed; it does not mean the validator judged correctly. The
scorer abstains until each candidate has at least 10 recorded calls; it also
abstains when a candidate has no statistics or lacks a metric required by the
objective. Shadow scoring does
not change the model Jev selected.

A project's `.snodo/protocol.yml` may also include `model_selection`. When it
does, that project's block applies as a whole in place of the user-config block;
the fields are not merged individually.

## Providers

For step-by-step setup, see the guides for [Cloudflare](providers/cloudflare.md),
[Ollama](providers/ollama.md), [OpenCode Go](providers/opencode-go.md),
[Anthropic](providers/anthropic.md), [OpenAI](providers/openai.md),
[ChatGPT subscription](providers/chatgpt.md), [Google](providers/google.md), [OpenRouter](providers/openrouter.md), and
[DeepSeek](providers/deepseek.md).

Each entry under `providers` is keyed by a provider name. Built-in entries are
`anthropic`, `openai`, `openrouter`, `google`, `cloudflare`, and `deepseek`;
unlisted entries can configure custom/OpenAI-compatible providers. For a
built-in provider, omitted settings inherit the catalog values. Each field you
write replaces that field’s built-in value, while fields you leave out keep their
catalog values. For a custom provider, the defaults are empty strings and an
empty `extra_headers` map.

| Provider key | Default | Description |
|---|---|---|
| `auth` | `""` | Authentication mode. Set to `chatgpt-oauth` for a ChatGPT subscription; then sign in with `snodo models --provider chatgpt --authenticate` (see the [ChatGPT guide](providers/chatgpt.md)). This is separate from API-key credentials. |
| `api_key` | `""` | Literal API key, encrypted reference `@keys/<provider>.key`, or empty to use another source. Prefer an environment reference for portable setups. |
| `api_key_env` | `""` | Name of an environment variable containing the key. Built-in provider defaults set this (for example `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `CLOUDFLARE_API_KEY`, or `DEEPSEEK_API_KEY`). |
| `api_key_ref` | `""` | Named credential reference: `env:VARIABLE_NAME` or `command:COMMAND`. A command is split into arguments, has a 10-second timeout and uses trimmed stdout. |
| `models_endpoint` | `""` | Provider model-catalog endpoint; built-ins supply their own endpoint. |
| `account_id` | `""` | Provider account identifier, used by Cloudflare. |
| `account_id_env` | `""` | Environment-variable name for the account identifier; Cloudflare defaults to `CLOUDFLARE_ACCOUNT_ID`. |
| `base_url` | `""` | Custom API base URL for LiteLLM requests. |
| `decision_url` | `""` | Full Jev decision endpoint address for this provider, used when `model_selection.model` names it. When unset, Jev uses `base_url` with `/systemone` or `/v1/systemone`. |
| `litellm_provider` | `""` | LiteLLM provider route name, useful for custom-compatible providers. |
| `model_routes` | `[]` | Ordered rules with `match` (model-ID prefix or simple glob) and `litellm_provider`; the first matching rule overrides the default route. |
| `extra_headers` | `{}` | Extra HTTP headers; `{task_id}` in a value is substituted with the current task ID (`unknown` when absent). |
| `probe_model` | `""` | Model used by provider key checks. Built-ins supply a probe model. |
| `catalog_provider` | `""` | Provider name used for model catalog lookup when it differs from the config entry name. |

Example:

```yaml
providers:
  openai:
    api_key_env: OPENAI_API_KEY
  local:
    base_url: http://localhost:11434/v1
    litellm_provider: openai
    api_key: local
    extra_headers:
      x-task: "{task_id}"
```

Gateways can expose different model families using different API formats on
the same host and credential. OpenCode Go, for example, can route Claude models
to Anthropic Messages while other model IDs keep the OpenAI-compatible default:

```yaml
providers:
  ocgo:
    api_key_env: OCGO_API_KEY
    base_url: https://opencode.ai/zen/go/v1
    litellm_provider: openai
    model_routes:
      - match: claude-*
        litellm_provider: anthropic
      - match: minimax-*
        litellm_provider: anthropic
```

Rules match the model ID after the local provider prefix is removed. `match`
without glob metacharacters matches an ID prefix; `*`, `?`, and `[` use simple
glob matching. Rules are checked in order and the first match wins. Routed
models reuse the provider block's API key and base URL; an Anthropic route has a
trailing `/v1` removed from its base URL when present.

Credential selection prefers a configured `api_key`, then `api_key_ref`, then
`api_key_env`. `env:` and `command:` references are resolved only when the
credential is used. Register one without copying its value into the config, for
example `snodo config add github --ref 'command:gh auth token'`; `snodo config
show` displays the reference without executing it. A `command:` reference is
stored in the config file as written, so do not include secret arguments in it.
Provider keys can also be
moved to local encrypted files with `snodo config --encrypt-provider-keys`.
Before a non-mock task run creates session or worktree state, Snodo checks that
the selected model's provider has a credential. If it does not, the run exits
with status 1 and suggests the provider environment variable or
`snodo config add`. Providers that declare no `api_key_env` (such as a local
endpoint) are exempt; mock runs skip this check.

User configuration is edited in `~/.snodo/config.yml` (or
`$SNODO_HOME/config.yml`). `snodo config set/get` supports `model`, `engine.*`,
`llm.*`, and typed dotted keys under `providers.*`, `credentials.*`, `cloud.*`,
`notifications.*`, and `model_selection.*`. For example, configure a local
Ollama endpoint with:

```bash
snodo config set providers.ollama.base_url http://localhost:11434/v1
snodo config set providers.ollama.litellm_provider openai
snodo config get providers.ollama.base_url
```

`snodo config unset <key>` removes one setting or a whole section, such as
`snodo config unset cloud.api_key` or `snodo config unset oauth`. It removes any
path present in the file, including unknown keys, while keeping comments,
order and line endings. It writes a timestamped backup beside the config file
first and prints the backup name; a path that is not present reports
`Not set: <key>` and exits with status 1. If the remaining file still has
validation problems, it prints them like `snodo config validate` does.

Secret fields are redacted by `config get`; use `snodo config add/remove` for
provider API-key management.

The local web dashboard (`snodo dashboard --web`) can also edit four low-risk
numeric LLM limits in its Config view: `llm.coder.max_tool_turns` (1–200),
`llm.coder.timeout_seconds` (at least 1),
`llm.coder.silence_timeout_seconds` (at least 1), and
`llm.validator.max_tool_turns` (1–200). All other settings remain in the file or
the `snodo config` command line. See [Web dashboard](web-dashboard.md).

## Integration credentials

The top-level `credentials` mapping in `~/.snodo/config.yml` stores credentials
for integrations such as trackers and code hosts. Targets name an entry, so
target settings can live in the integrations file while user configuration
holds private credential material. These credentials are separate from
`providers`, which configures model-provider access.

Each credential entry accepts these fields:

| Field | Description |
|---|---|
| `user` | Optional account name or email, used by integrations that need one. |
| `api_key` | The key itself, or an encrypted-key reference such as `@keys/jira.key`. |
| `api_key_env` | Environment-variable name containing the key. |
| `api_key_ref` | A deferred `env:NAME` or `command:COMMAND` reference. Commands are split into arguments, have a 10-second timeout, and use trimmed stdout. |

When several sources are configured, credential resolution checks `api_key` first (including an encrypted key), then `api_key_ref`, then the environment variable named by `api_key_env`.

### Environment variable

Use this when the shell or service that runs Snodo already manages secrets; set the variable in that runtime environment before adding its reference.

```sh
export JIRA_API_TOKEN='your-api-token'
snodo config add jira --credential --user 'you@example.com' --ref 'env:JIRA_API_TOKEN'
export NOTION_TOKEN='your-notion-token'
snodo config add notion --credential --ref 'env:NOTION_TOKEN'
export LINEAR_API_KEY='your-linear-api-key'
snodo config add linear --credential --ref 'env:LINEAR_API_KEY'
export GITHUB_TOKEN='your-github-token'
snodo config add github --credential --ref 'env:GITHUB_TOKEN'
```

You can also set `credentials.jira.api_key_env` to `JIRA_API_TOKEN` with `snodo config set`. Notion and Linear use the same pattern with `credentials.notion.api_key_env` set to `NOTION_TOKEN` and `credentials.linear.api_key_env` set to `LINEAR_API_KEY`; the GitHub issues source uses `credentials.github.api_key_env` set to `GITHUB_TOKEN`. See the [Jira tracker](jira-tracker.md), [Notion tracker](notion-tracker.md), and [Linear tracker](linear-tracker.md) setup guides and the [GitHub issues intent source](github-issues-source.md) setup guide.

### Key in the configuration file

Use this when you want Snodo to keep the credential in a private local key file beside the user configuration; the encryption sweep works the same on macOS, Linux, and WSL.

```sh
snodo config add jira --credential --user 'you@example.com' 'the-api-token'
snodo config add notion --credential 'the-notion-token'
snodo config add linear --credential 'the-linear-api-key'
snodo config add github --credential 'the-github-token'
snodo config --encrypt-provider-keys
snodo config show
```

In `snodo config show`, the key source changes from `literal` to `encrypted` after the sweep. The key files stay private beside the configuration. A key passed on the command line can remain in shell history, so clearing that history line is worth doing.

### macOS keychain

Use this when the Mac running Snodo should retrieve the credential from its login keychain; enter the secret at the prompt, where it is not echoed.

```sh
security add-generic-password -s snodo-jira -a "$USER" -w
snodo config add jira --credential --user 'you@example.com' --ref 'command:security find-generic-password -s snodo-jira -w'
security add-generic-password -s snodo-notion -a "$USER" -w
snodo config add notion --credential --ref 'command:security find-generic-password -s snodo-notion -w'
security add-generic-password -s snodo-linear -a "$USER" -w
snodo config add linear --credential --ref 'command:security find-generic-password -s snodo-linear -w'
security add-generic-password -s snodo-github -a "$USER" -w
snodo config add github --credential --ref 'command:security find-generic-password -s snodo-github -w'
```

To remove the secret from the keychain later:

```sh
security delete-generic-password -s snodo-jira
security delete-generic-password -s snodo-notion
security delete-generic-password -s snodo-linear
security delete-generic-password -s snodo-github
```

On Linux, a corresponding reference can use `command:secret-tool lookup service snodo-jira`, `command:secret-tool lookup service snodo-notion`, `command:secret-tool lookup service snodo-linear`, or `command:secret-tool lookup service snodo-github`. A command reference lives in that machine's user configuration, so each machine sets it up itself.

Use `snodo config remove jira --credential` to remove an entry. `snodo config get` and `snodo config set` use dotted paths for individual fields. See [Integration targets](#integration-targets) and [Integrations in the protocol reference](protocol.md#integrations).

## Integration targets

Integration target settings live per person in `integrations.yml` in the snodo
home (`~/.snodo/integrations.yml`, or `$SNODO_HOME/integrations.yml`). The file
holds a top-level `integrations` list. Each entry uses the same fields as a
[protocol integration target](protocol.md#integrations) and adds a required
`project_name` that matches the project's canonical id. Entries for other
projects are ignored. `snodo ready --json` reports the current project id as
`project_id`, and `snodo init` prints it as `Project ID`; a repository with an
`origin` remote uses the normalized remote address, such as
`github.com/example/repo`, and a project without a remote uses the local
`local:` id recorded in `.snodo/project.json`.

To keep the file somewhere else, set the optional top-level `integrations_file`
key in `config.yml`. A leading `~` is expanded and a relative path resolves
against the snodo home. A missing default `integrations.yml` is fine; a
configured path that does not exist is reported as an error.

The project protocol's `integrations` list supplies optional shared defaults
for settings the team intends to share. A user entry with the same `category`,
`plugin`, and `name` replaces the protocol target as a whole; other user
entries are appended after the protocol targets. Setting `enabled: false` in a
user entry turns off a shared default for that person. For a public repository,
keep a tracker's site address and project key in this user file. Targets can
belong to the `trackers` or `intent_sources` category; see the
[GitHub issues intent source](github-issues-source.md) setup guide for an
`intent_sources` example with `plugin: github-issues`.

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
  - project_name: github.com/example/repo
    category: trackers
    plugin: notion
    name: product
    settings:
      data_source_id: 01234567-89ab-cdef-0123-456789abcdef
      credentials: notion
  - project_name: github.com/example/repo
    category: trackers
    plugin: linear
    name: product
    settings:
      team_key: ENG
      credentials: linear
  - project_name: github.com/example/repo
    category: intent_sources
    plugin: github-issues
    name: product
    settings:
      repository: example/repo
      credentials: github
```

Keep credentials in named entries under [Integration credentials](#integration-credentials)
or resolve them from the environment; the `settings` block names a credential
with `credentials: jira` or uses `env:` or `command:` references. Notion and
Linear use the same form with `credentials: notion` and `credentials: linear`,
and the GitHub issues source uses `credentials: github`. Without a named
credential, the Notion `token` setting defaults to `env:NOTION_TOKEN`, the
Linear `token` setting defaults to `env:LINEAR_API_KEY`, and the GitHub issues
`token` setting defaults to `env:GITHUB_TOKEN`; without a token the GitHub
issues source reads public repositories without authentication. See the
[GitHub issues intent source](github-issues-source.md) setup guide.

## Engine

| Key | Default | Description |
|---|---:|---|
| `engine.max_subtask_depth` | `3` | Engine-level subtask depth bound; setter accepts integers 1–10. Protocol recovery is separately bounded by `execution.max_recovery_depth` and its mode override, described below. |
| `engine.max_session_age_days` | `30` | Maximum session age in days; setter accepts integers 1–365. |
| `engine.token_ttl_seconds` | `600` | Validation-token lifetime in seconds; setter accepts integers 60–86400. |

```yaml
engine:
  max_subtask_depth: 3
  max_session_age_days: 30
  token_ttl_seconds: 600
```

The protocol in `.snodo/protocol.yml` supplies additional execution budgets;
these are not user-config `engine.*` settings. `execution.max_recovery_depth`
(default `3`) bounds recursive recovery and a mode's `max_recovery_depth`
overrides it when set. `execution.max_total_fix_attempts` (default `10`) caps
fix attempts for a run. `execution.max_retries` (default `3`) limits later
retries of failed tasks, including tasks resumed from a plan. These protocol
limits act alongside `engine.max_subtask_depth`, which limits engine subtask
depth; `llm.num_retries` instead controls LiteLLM retries for transient request
errors and does not set task recovery or task retry limits. See the
[protocol reference](protocol.md#execution-configuration).

## Choosing the base branch

Snodo resolves the base once when the run starts. The base can be a branch
name, the word `current`, or a commit sha. A branch name uses that branch.
`current` selects the branch checked out when the run starts, so later branch
switches do not change it.

The base is resolved in this order: the `--base-branch` launch option on
`snodo run`, `snodo plan run`, and `snodo queue run` (the `base_branch`
argument on the MCP launch tools), then `execution.base_branch` in
`.snodo/protocol.yml`, then the remote default branch (`origin/HEAD`), then
`main`.

With a commit sha as the base, the work starts from that commit and stays on
the plan's integration branch for a manual merge. For a plan named `example`,
merge the work by hand with `git merge plan/example/integration`.

## LLM tuning

The `llm` section is optional and validated against a strict schema: unknown
keys are errors. Role models fall back to top-level `model`. A protocol
validator's own `model` setting takes precedence over the configured role model.
Each role has an optional `reasoning_effort` setting. The supported levels are
`none`, `low`, `medium`, `high`, and `max`; all three settings are unset by
default. A protocol check's own `reasoning_effort` overrides
`llm.validator.reasoning_effort` when both are set, and an omitted check value
inherits the role setting. Per-validator reasoning effort is passed to the
provider only when set; providers which do not support it may ignore it.

A model takes the nearest reasoning level it knows, or refuses the setting if
it cannot use that level. An unset value leaves the decision to the model's
server. `none` asks for no reasoning and `max` asks for the highest available
reasoning; the other levels request intermediate effort.

| Key | Default | Description |
|---|---:|---|
| `llm.num_retries` | `3` | LiteLLM retry count for transient errors (0–10). |
| `llm.coder.model` | unset | Coder model; falls back to `model`. |
| `llm.coder.reasoning_effort` | unset | Optional reasoning effort (`none`, `low`, `medium`, `high`, or `max`). Clear it with `snodo config set llm.coder.reasoning_effort ""`. |
| `llm.coder.models` | `[]` | Candidate models for Jev selection when `model_selection.applied_to` includes `coder`; entries may be model names or mappings with `model` and an optional `note`. |
| `llm.coder.fallback` | `[]` | These coders are asked in order when a coder could not work, and never because of what it wrote. |
| `llm.coder.sandboxed` | `false` | Run coder against a discarded copy of the task workspace. |
| `llm.coder.max_tokens` | `16000` | Coder completion token budget; minimum 1. |
| `llm.coder.max_tool_turns` | `6` | Coder tool-turn limit (1–200). |
| `llm.coder.timeout_seconds` | `1800` | Coder wall-clock timeout; minimum 1. |
| `llm.coder.silence_timeout_seconds` | `600` | Stop a subprocess coder after this many seconds without output; minimum 1. After OpenCode reports a transport (lost-connection) error, the wait shortens to 60 seconds, or this configured value when lower, until further output arrives. |
| `llm.coder.concurrency` | `1` | Maximum concurrent coders for this operator; minimum 1. |
| `llm.validator.model` | unset | Validator model; falls back to `model`. |
| `llm.validator.models` | `[]` | Candidate models for Jev selection when `model_selection.applied_to` includes `validators`. Entries may be model names or mappings with `model` and an optional `note`. |
| `llm.validator.fallback` | `[]` | Ordered fallback models for validator and classifier calls. |
| `llm.validator.max_tokens` | `1500` | Validator completion token budget; minimum 1. |
| `llm.validator.max_tool_turns` | `6` | Validator read-tool turn limit (1–200). |
| `llm.validator.timeout_seconds` | `300` | Time limit in seconds for one validator model call; must be a positive number. When a call reaches the limit the next fallback model is asked at once; a model with no other model to ask may take twice as long, and the timed-out call is not repeated. The limit applies per call, so a check with many tool turns can take longer in total. |
| `llm.validator.reasoning_effort` | unset | Optional reasoning effort (`none`, `low`, `medium`, `high`, or `max`); passed to the provider only when set, and providers that do not support it may ignore it. A check's protocol-level value wins over this setting. Set it with `snodo config set llm.validator.reasoning_effort low`; clear it with `snodo config set llm.validator.reasoning_effort ""`. |
| `llm.validator_llm.model` | unset | Legacy-compatible validator role model; falls back to `model`. |
| `llm.classifier.model` | unset | Classifier model; falls back to `model`. |
| `llm.classifier.max_tokens` | `500` | Classifier completion token budget; minimum 1. |
| `llm.classifier.temperature` | `0.0` | Classifier temperature (0–2). |
| `llm.recon.num_agents` | `1` | Default number of recon agents; minimum 1. When recon selection is enabled and this is greater than one, Jev selects up to N distinct underlying models from the whole model list, preferring different families; duplicate models under different providers count once. Fewer agents run with a warning if fewer distinct models are available. Explicit models or agents use configured order. |
| `llm.recon.models` | `[]` | Ordered model list for recon; entries may be model names or mappings with `model` and an optional `note`. Jev ranks this whole pool for eligible fan-out, excluding `luna`; otherwise configured order is used. Empty uses the configured default model. |
| `llm.recon.reasoning_effort` | unset | Optional reasoning effort (`none`, `low`, `medium`, `high`, or `max`). Clear it with `snodo config set llm.recon.reasoning_effort ""`. |
| `llm.recon.max_tokens` | `16000` | Maximum completion tokens per recon model call; minimum 1. The model's own output limit may be lower. |
| `llm.recon.max_tool_turns` | `40` | Recon read-tool turn limit (1–200). |
| `llm.recon.deadline_seconds` | `300` | Wall-clock limit per recon agent, including provider calls and retries; applies to `snodo recon` on the CLI and through MCP; minimum 1. |
| `llm.wave.max_age_days` | `14` | Hard expiry age for a wave; minimum 1. |
| `llm.wave.max_idle_days` | `5` | Idle timeout before a wave closes; minimum 1. |

### Coder model fallbacks

`llm.coder.fallback` lists alternatives in order after the selected coder; a model named by the operator or fixed by the active protocol mode stays fixed. Legacy jobs without recorded model provenance are treated as Snodo-chosen, because their original choice cannot be recovered. For
example, this configuration starts with one coder and offers two alternatives:

```yaml
llm:
  coder:
    model: provider-a/model-one
    fallback:
      - provider-b/model-two
      - provider-c/model-three
```

When the provider cannot work, for example because it is unavailable or its
allowance is exhausted, the next untried coder takes over the same dispatch and
may find unfinished changes. What a coder wrote does not cause a switch; nor do
coder timeouts, exhausted tool turns, or parsing failures. A model fixed with
`--model` or the current mode's `coder_config.model` is not replaced by this
fallback. If every model tried fails because its provider cannot work, the
error names the models tried.

When an exhausted allowance causes a takeover, Snodo remembers that model as
resting across tasks, on this machine, until the provider's stated reset time
(with a timezone), or for one hour if none is recognized. Selection leaves it
out when an alternative is available; if none is available, the configured
default can still be used. A successful call clears its rest. This rest is
best-effort, and does not prevent a fixed model or an in-progress fallback from
being used.

### Validator model fallbacks

`llm.validator.fallback` is an ordered list tried after the configured model.
Snodo switches when a call fails for an operational reason (rate limit, timeout,
connection fault, or provider server error) and that model's retries are spent,
or when the model returns no text after its retries. Snodo also asks the next
model when the server refuses a call and no verdict was given, such as when
memory is full, a prompt is too long for that model, the model name is unknown,
or the key is not accepted. Any answer is final, whatever it says; an unfavorable
verdict never triggers a switch. The classifier uses the same fallback list.
Each switch writes one line to the job log. If every model refuses or returns no
text without a verdict, or no model is configured, the validator reports a named
fault naming each model with its reason (the model and finish reason for an
empty reply), and the run halts as `validator_error`, as before.

Each validator model call is also bounded by `llm.validator.timeout_seconds`
(default `300`). A call that reaches this limit ends there and the next model
in the fallback list is asked at once; the timed-out call is not retried on the
same model. When there is no other model to ask, the call may take up to twice
as long (twice `timeout_seconds`), and it is not repeated after that. The limit
is for one model call, so a check with many tool turns can take longer in all.
If no model answers, the check ends with the operational error for a model that
cannot be reached, and its message says how long it waited. Other provider
faults, such as a `503` response, are still retried as before.

Set the list with one command:

```bash
snodo config set llm.validator.fallback model-a,model-b
```

For a slower local model, raise the per-agent deadline; for example, to allow
15 minutes per agent:

```yaml
llm:
  recon:
    deadline_seconds: 900
```

Example:

```yaml
llm:
  num_retries: 3
  coder:
    model: claude-sonnet-4-20250514
    max_tokens: 16000
    max_tool_turns: 6
    timeout_seconds: 1800
    silence_timeout_seconds: 600
    concurrency: 1
  validator:
    model: claude-sonnet-4-20250514
    max_tokens: 16000
    max_tool_turns: 40
  classifier:
    max_tokens: 500
    temperature: 0.0
  recon:
    num_agents: 1
    models: []
    max_tokens: 1500
    max_tool_turns: 6
  wave:
    max_age_days: 14
    max_idle_days: 5
```

### Coder workspace and `sandboxed`

`sandboxed: true` has different support by coder family. A contained `opencode`
coder (and other adapters that implement containment) runs on a discarded copy
of the task workspace; in-process coders already work against the task workspace
and do not use this setting. Host CLI coders cannot provide containment: an
explicit `sandboxed: true` is refused with an `environment_error` halt. Remove
the setting or use a contained adapter to proceed.

For host CLI coders, the engine checks after every coder exit whether the
operator's checkout content changed from the pre-dispatch baseline. The check
flags changes only to the files the running task owns: the paths named on the
task spec's leading "Files that may change" line together with the paths its
worktree changed. When the owned set is unknown, the check watches everything as
before. Overlapping changes block acceptance and the changed paths are listed as
an overlap. `.snodo/` runtime state is excluded. This detects changes after the
fact: it neither prevents writes nor undoes damage, and cannot see writes to
arbitrary host paths outside the repository. It does not apply to in-place work
or in-process coders. True write prevention remains the contained adapter
described in [ADR 051](decisions/051-coder-containment-is-declared-not-deployed.md).

Older `llm.wave.max_tokens` and `llm.wave.temperature` keys are migrated to
`llm.classifier` with a deprecation warning. Remove them after migration.

## Cloud

| Key | Default | Description |
|---|---|---|
| `cloud.api_key` | `""` | Optional API-key credential for cloud admission, audit sync and liveness. A usable OAuth login takes precedence; sync falls back to this key if OAuth refresh fails. |
| `cloud.base_url` | unset | Base URL for a cloud deployment. Each service uses its own configured key first, then this base where applicable, then its default. |
| `cloud.api_url` | `https://api.snodo.dev` | Audit ingest URL; takes precedence over `cloud.base_url`. |
| `cloud.tunnel_api_url` | `https://app.snodo.dev` | Cloud app base for tunnel provisioning; independent of `api_url`. |
| `cloud.config_api_url` | `https://app.snodo.dev/v1/config` | Shared config API URL, including its path; independent of `api_url`. |
| `cloud.oauth_metadata_url` | `https://mcp-auth.snodo.dev/.well-known/oauth-authorization-server` | HTTPS OAuth authorization-server metadata URL; HTTP is accepted for loopback addresses. |
| `cloud.sync_enabled` | `false` | Enable cloud audit sync when an API key or OAuth login is available. |
| `cloud.liveness_interval_seconds` | `60` | Cadence/throttle in seconds for ordinary liveness snapshots; non-positive or unreadable values use 60. Holds for ordinary snapshots only — while somebody has Now open, the cloud can ask for faster reports. |
| `cloud.liveness_url` / `cloud.liveness_api_url` | Derived from `api_url` | Optional equivalent override for the liveness app base. A trailing `/v1` is removed. |
| `cloud.lease_url` / `cloud.lease_api_url` | Derived from `api_url` | Optional equivalent override for the session-admission app base. |

```yaml
cloud:
  api_key: env:SNODO_CLOUD_API_KEY
  api_url: https://api.snodo.dev
  tunnel_api_url: https://app.snodo.dev
  config_api_url: https://app.snodo.dev/v1/config
  sync_enabled: false
  liveness_interval_seconds: 60
```

Connect with either `snodo cloud connect <api_key>` or `snodo cloud login`. The
API key is stored in `~/.snodo/config.yml` (or `$SNODO_HOME/config.yml`); a
literal key in that file must be kept private. OAuth login uses the cloud's
public-client authorization-code flow with PKCE and a temporary localhost
callback. It stores the registered client ID, access token, refresh token,
expiry and scope in `~/.snodo/cloud_oauth.json` (or `$SNODO_HOME/cloud_oauth.json`), outside
the project directory. The OAuth state file and lock are owner-only (`0600`);
the parent directory is created with owner-only (`0700`) permissions, and the
state file is replaced atomically. Tokens are not encrypted by Snodo, so protect
the user home directory.

Usable OAuth credentials take precedence over a configured API key. If an OAuth
credential cannot be refreshed during sync, Snodo warns that `snodo cloud login`
is needed and uses the configured API key instead. Without an API key, sync
continues to require a working OAuth login. Run
`snodo cloud connect <api_key>` to store or replace the API key and switch to
API-key authentication. If an OAuth login exists, connect clears it and
best-effort revokes its refresh token when the authorization server advertises
a revocation endpoint; failed or unavailable revocation does not block the
switch. `snodo cloud logout` performs the same best-effort OAuth sign-out while
retaining the configured API key. `snodo cloud disconnect` clears both
credentials and disables sync. Access tokens are refreshed when near expiry; when refresh cannot
provide a usable credential, cloud requests cannot proceed until sign-in is
completed again unless an API key is configured for sync fallback. The URL overrides are optional on the public deployment. See [Self-hosted cloud](#self-hosted-cloud) for service URL requirements.

OAuth discovery, registration, authorization, code exchange, refresh, and (when
advertised) revocation use HTTPS endpoints provided by the authorization-server
metadata at `cloud.oauth_metadata_url` (default
`https://mcp-auth.snodo.dev/.well-known/oauth-authorization-server`). Cloud
admission sends the selected access token or API key as bearer authorization to
the configured lease mint endpoint (`{lease_url}/m`); subsequent audit and
liveness requests use the returned short-lived lease token at their respective
cloud endpoints. OAuth requests and lease requests include `User-Agent:
snodo/<version>` and `X-Snodo-Device: <hostname>`. Access tokens, refresh
tokens, authorization codes and PKCE verifiers are never printed, logged, or
recorded in audit events.

When `cloud.sync_enabled` is true and a usable API key or OAuth login is
available, each run with a
session attempts audit sync automatically at the end; the hook runs in the
background and does not block run completion. Liveness heartbeats are sent only
while a run is executing. `snodo cloud status` reports per-session pending
counts and the last sync error. If a session is marked as refused/blocked,
`snodo cloud status` directs you to retry with `snodo cloud sync --all --force`;
the force option explicitly retries refused sessions.
`snodo cloud sync` works with either an API key or OAuth login. Sessions that
used the mock coder are left out unless `--include-mock` is given.

### Self-hosted cloud

Start with `snodo cloud discover <url>`. Without an address, the command offers
https://app.snodo.dev/ for discovery. Give the address of a self-hosted
deployment to discover it. A cloud running on this machine, such as one started
for local testing at `http://localhost`, can be signed in to over HTTP. Clouds on
other hosts need HTTPS. It fetches the deployment's
`/.well-known/snodo-configuration` discovery document, previews the service
settings and configuration changes, and asks `Apply these settings? [y/N]`.
Services the deployment does not offer are left unset. The community edition
offers no tunnel service, so `snodo serve --tunnel` reports that it is not
available. After applying the settings it signs you in; `--no-browser` uses the
pasted-code flow. If sign-in fails, the settings stay in place and
`snodo cloud login` can be run again. The failure message includes a `Reason:`
line with the cause.
Use `--yes` to apply without the confirmation question, or `--dry-run` to
preview without writing settings.

To configure services by hand, set the deployment URLs with `snodo cloud set-base-url <url>`; see the [command reference](command-reference.md#project-configuration-and-services). Ingest resolves from `cloud.api_url`, then `cloud.base_url`, then the public default. Lease and liveness use their own configured URL first, then derive from resolved ingest. Models, tunnel, config, and OAuth metadata resolve from their own keys and use public defaults only when ingest resolves to the default deployment. A deployment is custom when its resolved ingest URL differs from `https://api.snodo.dev`; configure `cloud.models_url`, `cloud.tunnel_api_url`, `cloud.config_api_url`, and `cloud.oauth_metadata_url` for that deployment to use those services.

`snodo cloud status` shows each service URL and its source, and gives the option to set for any unset service. The setter validates absolute HTTPS URLs (HTTP is accepted for loopback only), rejects credentials, query strings, and fragments, and supports `--lease-url`, `--liveness-url`, `--models-url`, `--tunnel-api-url`, `--oauth-metadata-url`, `--config-api-url`, and `--dry-run`. A dry run reports what would change without writing configuration. When the resolved ingest URL changes, stored sign-in (including its registered client id) and recorded sync refusals are cleared; sync cursors remain, so history is not resent. The command has no option to retain OAuth or resend history; after the change, sign in again or run `snodo cloud connect <key>` for the new deployment. Restart any running `snodo serve` process: it keeps serving links for the old URLs until restarted.

Audit events are posted to `{ingest URL}/i/{lease id}` using a short-lived lease token as bearer authorization. The API key is sent only to the lease mint endpoint. Sign-in registers a localhost loopback redirect and normally uses `http://localhost:<port>/callback`. The pasted-code flow returns to `/cli/code` on the same server that handles sign-in: `https://mcp-auth.snodo.dev/cli/code` for the public cloud, or `http://localhost:44551/cli/code` for a local cloud at `http://localhost:44551`. Without `cloud.oauth_metadata_url`, login stops with: “Cloud sign-in is not configured: set `cloud.oauth_metadata_url` with `snodo cloud set-base-url --oauth-metadata-url <url>`.”

## Notifications

Notifications are per-user settings in `~/.snodo/config.yml` (or
`$SNODO_HOME/config.yml`), not project protocol settings. They are opt-in: with
no valid targets, no delivery occurs. Delivery is detached and best-effort, so
notification failures do not fail a job. Messages identify the project by its
configured display name when available, otherwise its canonical project ID or
checkout folder, and include the runner hostname.

| Key | Default | Description |
|---|---|---|
| `notifications.targets` | `[]` | Destinations. Supported `type` values are `ntfy`, `webhook`, `slack`, `discord`, and `teams`. |
| `notifications.delivery_strategy` | `all` | Choose whether delivery goes to every target, stops at the first target that accepts the message, retries a target before falling back, or is disabled. |
| `notifications.events` | `job_finished`, `task_halted`, `authorization_needed`, `job_silent` | Event names to deliver; set a subset to filter. |
| `notifications.silence_threshold_seconds` | `900` | Log-silence interval before a `job_silent` notification; invalid values use 900 and values are clamped to at least 1 second. |

`notifications.delivery_strategy` accepts `all`, `first`, `backoff`, or `none`.
`all` sends to every target; `first` tries targets in order until one accepts the
message; `backoff` does the same, retrying each failing target twice after waits
of 1 and 2 seconds before moving on; `none` disables delivery. An unknown value
behaves as `all`.

Each completion message uses an icon to summarize the situation. When validator
findings are present, a Blocked message lists the most severe findings, each
with its validator id, severity and justification shortened to a fixed length.
A Waiting for a human message shows the same findings and the command to
authorize the task, `snodo authorize <task id>`. With no validator findings, the
message keeps its plain form.

| Situation | Icon | Operator action |
|---|---|---|
| Success | ✅ | Nothing; the job completed. |
| Warning with recovery | ⚠️ | Nothing yet; a recovery task was spawned. |
| Waiting for a human | ✋ | Run the command included in the message to review the decision. |
| Blocked | ⛔ | Start a new dispatch after addressing the blocking issue. |
| Engine fault | ❌ | Check the engine and environment. |

These icons describe existing outcomes; no event names or notification settings
were added.

Each target needs a supported `type` and an HTTP(S) `url`; `name` is an optional
display label. `token` is optional and sent as a bearer token. `headers` is an
optional extra-header map for generic `webhook` targets. `ntfy` sends plain text
and puts the project and runner in its title. Slack, Discord and Teams format
the project-named message for their respective incoming-webhook interfaces;
Slack uses its native single-asterisk bold syntax, and Discord disables
mentions. Teams sends an Adaptive Card envelope to a Workflows/Power Automate
webhook. Generic `webhook` receives Snodo's JSON event. URLs and credentials
are redacted by `snodo config show`. `snodo config --notify-test` sends one test
message to every valid configured target and reports per-target delivery results.

```yaml
notifications:
  targets:
    - type: ntfy
      name: phone
      url: env:SNODO_NTFY_URL
      token: env:SNODO_NTFY_TOKEN
    - type: slack
      name: slack
      url: env:SNODO_SLACK_WEBHOOK_URL
    - type: discord
      name: discord
      url: env:SNODO_DISCORD_WEBHOOK_URL
    - type: teams
      name: teams
      url: env:SNODO_TEAMS_WORKFLOW_WEBHOOK_URL
      token: env:SNODO_TEAMS_TOKEN
    - type: webhook
      name: generic-hook
      url: env:SNODO_WEBHOOK_URL
      token: env:SNODO_WEBHOOK_TOKEN
      headers:
        X-Source: snodo
  events:
    - job_finished
    - task_halted
    - authorization_needed
    - job_silent
  silence_threshold_seconds: 900
```

For any target `url` or optional `token`, an `env:VARIABLE_NAME` or
`command:COMMAND` reference is resolved at delivery time. In particular,
`url: env:SNODO_WEBHOOK_URL` reads the webhook endpoint from that environment
variable, keeping it out of the YAML. Supply only the token when the endpoint
requires bearer authentication.

The default event set is `job_finished`, `task_halted`, `authorization_needed`,
and `job_silent`. `job_silent` is sent once when a running job has had no log
activity for `silence_threshold_seconds` (default 900 seconds; invalid values
fall back to 900 and valid values are clamped to at least one second). Terminal
`cancelled` and `unmerged` jobs do not generate a `job_finished` notification.

## Environment variables

For an ordinary plan run, Snodo delivers the plan integration branch after
each fully completed wave, not just once after the whole plan succeeds. Passing
tasks merge into that branch; after delivery, the branch and linked worktree
remain in place, and the current base branch is merged into the integration
branch before the next wave. This lets a later wave build on both the plan's
earlier work and intervening base-branch changes. If a wave is blocked or
unfinished, it is not delivered; earlier completed waves remain delivered and
the integration branch keeps the plan work for a later run to resume. A rerun
continues on that branch and does not repeat a delivery already reflected in
the base (or, for `push_branch`, already pushed at the same revision).

Delivery follows `execution.delivery` for the active mode: `local_merge` merges
the completed wave's integration head into the base branch; `push_branch` pushes
the integration branch; and `change_request` pushes it and opens a change
request titled for the plan. The
two push-based modes retain the branch and worktree. A delivery failure makes
the run exit non-zero and leaves the integration branch and worktree in place.

Queue runs using `push_branch` or `change_request` do not deliver at each plan
wave. They merge completed plans into a persistent
`queue/<name>/integration` branch and deliver that branch at the queue boundary,
once the queue run's plans have succeeded. An interrupted, partial, or
non-blocking run that skips a failed plan leaves it for a later run to resume;
queue runs using `local_merge` retain per-plan merges to the base. See
[Keep queues moving](queues.md#organise-queues-by-release) for the queue delivery
boundary alongside ordinary per-wave delivery.

These variables affect run behavior or identify the context of a run. The
`SNODO_*` variables below are read by Snodo; variables such as `ANTHROPIC_API_KEY`
are provider credentials documented under [Providers](#providers).

| Variable | Use |
|---|---|
| `SNODO_BENCHMARK=1` | Disables task auto-merge, even when protocol policy enables it. |
| `SNODO_WORKTREE_PATH` | Internal: points a run at an already-created task worktree. |
| `SNODO_TASK_PLAN` | Internal: supplies the plan name associated with the current task/run. |
| `SNODO_TASK_PLAN_WAVE` | Internal: supplies the plan wave associated with the current task. |
| `SNODO_PROJECT_ROOT` | Internal: overrides the project root used by Snodo; run commands set it while executing. |
| `SNODO_JOB_ID` | Internal: identifies the background job associated with a run. |
| `SNODO_PLAN_JOB` | Internal: marks plan-run job context so the plan job ID is not treated as a child task job ID. |
| `SNODO_PLAN_TRIGGER` | Internal: supplies the trigger associated with the current plan run. |
| `SNODO_PLAN_QUEUE` | Internal: supplies the queue associated with the current plan run. |

The internal variables are primarily set by Snodo's job and plan runners; they
are not ordinary configuration knobs to set for a normal run.

## Related guides

- [Choosing models](choosing-models.md)
- [Running Snodo unattended](running-unattended.md)
- [Protocol reference](protocol.md)
