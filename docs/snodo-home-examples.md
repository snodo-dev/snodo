# SNODO_HOME and SNODO_PROJECT_ROOT

Snodo keeps two kinds of state in two places. The **project** holds plans,
tasks, jobs and the audit log in its own `.snodo/` folder. The **home**
holds your user-level state: `config.yml`, cloud sign-in files and the
**sessions** that record decisions, halts and failure context. The home is
`~/.snodo` unless `SNODO_HOME` says otherwise.

Most people never touch this. It matters when a project has its own
configuration, when a tool such as an MCP server runs with a different
environment from your shell, or when a command reports a session it cannot
find. The examples below are copy-paste snippets for those cases. The folder
names are examples; use your own.

## Which home is in use

```bash
echo "${SNODO_HOME:-$HOME/.snodo}"
ls "${SNODO_HOME:-$HOME/.snodo}/sessions"
snodo session show sess_20261212_prod_3868dd
```

Sessions are files named after their id, such as
`sess_20261212_prod_3868dd.json`, directly under `<home>/sessions`.

## A project with its own home

Give the project a home of its own next to it, and point `SNODO_HOME` there for
every command that touches the project.

```bash
mkdir -p ~/.snodo-my-book
cd ~/Dev/my-book
export SNODO_HOME=~/.snodo-my-book
snodo config get model
snodo mode show
```

Run the shell, the dashboard and any MCP server for that project with the same
`SNODO_HOME`. Sessions created under one home are invisible under another.

## A home inside the project

If the project's own `.snodo` folder is also the home, set both variables.
Snodo never treats a configuration home as a project, so with only
`SNODO_HOME` set the project cannot be found:

```bash
cd ~/Dev/my-book
SNODO_HOME=$HOME/Dev/my-book/.snodo snodo run --retry 2.3_appendices
```

```text
Error: Not inside a Snodo project (no .snodo found in this or any parent directory)
```

`SNODO_PROJECT_ROOT` names the project, and the same command then works:

```bash
SNODO_HOME=$HOME/Dev/my-book/.snodo SNODO_PROJECT_ROOT=$HOME/Dev/my-book snodo run --retry 2.3_appendices
```

## A session pointer without a session file

The project remembers its active session by id in `.snodo/state.json`. When
that id has no file under the home you are using, because the session was
created under a different `SNODO_HOME`, you see:

```text
Active session pointer sess_20261212_prod_3868dd for mode=producer project=/Users/ada/Dev/my-book is cited by the audit log but has no file under /Users/ada/.snodo/sessions — it was created under a different SNODO_HOME. Continuing with auto-adoption, which may select a different session than the one that actually ran.
Error: No active session for mode=producer
```

Find the home that holds the session, then run the command again with it:

```bash
ls ~/Dev/my-book/.snodo/sessions
ls ~/.snodo-my-book/sessions
SNODO_HOME=$HOME/.snodo-my-book snodo run --retry 2.3_appendices
```

## Retrying a task that already completed

With the right home, a retry on a task that finished prints:

```text
No failure context for 2.3_appendices. Cannot retry.
```

The task has no recorded failure because a later run completed it. The runs
table in the task view shows this, so check it before retrying:

```bash
snodo task show 2.3_appendices
```

```text
JOB             TASK             OUTCOME
j_cd164628ff8f  2.3_appendices   failed
j_d6edb718dc89  2.3_appendices   completed
```

A `completed` run after the `failed` one means the work is done and there is
nothing to retry.

## Keep the setting with the project

A `.envrc` file in the project folder, loaded by `direnv`, sets the home
whenever you work in that folder:

```bash
echo 'export SNODO_HOME=$HOME/.snodo-my-book' > ~/Dev/my-book/.envrc
direnv allow ~/Dev/my-book
```

See [Quickstart](runbook.md) for the default home, [User
configuration](configuration.md) for what lives in `config.yml`, and the
[Command reference](command-reference.md) for `snodo session` and `snodo
task`.
