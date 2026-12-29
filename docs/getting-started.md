# Getting started

No account is needed. Snodo runs on your computer with your own API key, with a model on your own computer or server that needs no key, or with a coder such as Claude Code, Codex or OpenCode that uses its own login.

## Install and start

Install Snodo:

```sh
curl -fsSL https://snodo.dev/install | bash
```

Alternatives are `uv tool install snodo` and `pip install snodo`. Python 3.12 or later is required.

Then type:

```sh
snodo start
```

It walks through six steps, one question at a time. You can stop at any step and run `snodo start` again later. It carries on from where you stopped.

## You do not need snodo cloud

Snodo runs on your computer with your own API key, with a model on your own computer or server that needs no key, or with a coder that signs in with its own login. Signing in to snodo cloud is a choice. Signing in brings a prefilled setup and a free allowance of model use, when the cloud offers one. Nothing else in the flow depends on it.

## The six steps

1. **Model access.** Choose your own API key, use a model on your own computer or server, use a coder with its own login, or sign in to snodo cloud. If you use your own key, choose the provider and enter the key.
2. **Models.** Snodo checks that the configured models answer: the one that writes code and the one that checks the work. It shows one line for each role.
3. **Project.** Choose the git repository you are in, one of the starter projects, or a folder of your own. A starter is copied into a new folder, made a git repository, and given a first commit. Nothing is downloaded.
4. **House rules.** Snodo shows what is checked before code, after code, and when the checks agree. It asks whether you trust the repository. If you answer yes, it writes `.snodo/protocol.yml` and commits it. If you say no, nothing is written.
5. **First task.** Snodo runs a real task through the normal job path using the project's protocol. A starter has a first task ready; for your own project, Snodo asks what the task should do. It shows progress as the task runs.
6. **What happened.** Snodo shows the outcome, any check that said no, whether the work was merged, and the change. It then shows the next command to look closer. If every check passed at once on a starter, it offers a second task that goes against one of the project's written decisions.

## Starter projects

Snodo ships with two starter projects. They are small open source tools, and they are yours to keep. Creating one copies it into a new folder and makes its first commit. Nothing is downloaded.

- **dotgap** reports what is missing from a `.env` file compared with `.env.example`.
- **mdtrail** finds dead links between Markdown files without using the network.

Each starter includes its own license and decision records.

## What leaves the computer

The files that the models read are sent to the model provider you chose. With cloud sync off, nothing goes to snodo cloud. Cloud sync is off by default. The small `start.json` file in the snodo home stays on this computer and holds no secret.

## When a check says no

Each check that says no prints what is missing and, where it can, the command that fixes it. Fix that, then run `snodo start` again. Snodo keeps what is already done and carries on from that step. The house rules trust question writes nothing until you answer yes. To choose a different project or first task, run `snodo start --again`.

## Use it on your own project

Go to a git repository that has at least one commit and a git name and email set, then run:

```sh
cd /path/to/your-project
snodo start
```

In the Project step, choose "A project of mine". Snodo checks the folder: git is installed, git knows your name and email, the folder is a git repository, it has a first commit, and it is on a branch. Then answer the house rules question and give the first task.

If Snodo already remembers a different project and you run `snodo start` inside another git repository, it asks which of the two to use before showing the steps. The default is the repository you are in. Choosing it replaces the remembered project, starter and job; the other project's files and jobs are left alone. Inside a folder of the remembered project, or outside any git repository, nothing is asked. Without a terminal, or with `snodo start --json`, nothing is asked or changed and the output is about the remembered project.

When the last task did not end with a merge, the last step asks whether to try again. Yes runs the same task again, you can type another task instead, and No ends the guide and names `snodo start --again` as the way to choose another project or task.

For the longer hand-driven path, see the [first-run quickstart](runbook.md#quickstart) in the [runbook](runbook.md). For settings, see the [configuration reference](configuration.md).
