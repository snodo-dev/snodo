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

Snodo runs on your computer with your own API key, with a free key from NVIDIA or OpenRouter, with a model on your own computer or server that needs no key, or with a coder that signs in with its own login. Every step works without an account at snodo. snodo cloud is an optional extra, offered once near the end, to follow your runs at https://app.snodo.dev/.

## The six steps

1. **Model access.** Choose one of two ways. **Free models, with your own free key from NVIDIA or OpenRouter:** choose NVIDIA or OpenRouter, get a free key from [NVIDIA](https://build.nvidia.com) or [OpenRouter](https://openrouter.ai/keys), and enter it without the key being shown. NVIDIA offers its free models for testing and evaluation, and may record what you send. OpenRouter limits its free models per day. Snodo finds a model that answers and uses it for the code, the checks, sorting the work, and looking around the code. **My own API key for another provider:** choose the provider and enter the key; one key covers all four roles.
2. **Models.** Snodo checks that the configured models answer: the one that writes code and the one that checks the work. It shows one line for each role.
3. **Project.** Choose the git repository you are in, one of the starter projects, or a folder of your own. A starter is copied into a new folder, made a git repository, and given a first commit. Nothing is downloaded.
4. **House rules.** Snodo shows what is checked before code, after code, and when the checks agree. It asks whether you trust the repository. If you answer yes, it writes `.snodo/protocol.yml` and commits it. If you say no, nothing is written.
5. **Your agent.** Snodo finds the agents installed on this computer: Claude Desktop, Claude Code, Codex / ChatGPT desktop, Cursor, Gemini CLI, and GitHub Copilot in VS Code or the CLI. It lists them and asks whether to connect them. It writes this project's entry into an agent's configuration only after you say yes. If you say no, nothing changes, and `snodo install` connects one later. Start each connected agent again so it reads the new entry. Snodo then shows the words to say to your agent: read the snodo guide (call the `guide` tool), then dispatch a task with snodo. A starter has its first task ready. For your own project, replace `<what you want>` with your task.
6. **Watch it work.** Before the dashboard starts, Snodo offers snodo cloud once, as an optional step: it can create a free account and follow your runs at https://app.snodo.dev/. When connected, records of your tasks and checks are sent, and your code is not sent except where an answer quotes it. Enter means no, and Snodo does not ask again; signing in works with GitHub or Google, and on a machine without a browser it shows a link and asks for a pasted code. Snodo starts the local dashboard for this project alone and shows where to open it. It names two places in the dashboard: the Now page for the work, as it happens, and the Protocol page for the house rules: each check, and what it does to a task. The dashboard runs until Ctrl-C. Your agent's tasks keep running if you stop the dashboard.

## The same steps in the browser

You can also do the six steps in the local dashboard. Run:

```sh
snodo start --web
```

It starts the local dashboard and opens the Getting started page at `#/start`, for the project the guide remembers or with no project when there is none yet. You can also run `snodo dashboard --web` and open the Getting started page at `#/start` yourself.

The Getting started page shows the same six steps and reads the same facts. You can stop in the terminal and go on in the browser, or stop in the browser and go on in the terminal. An API key is typed in the terminal only. See the [web dashboard](web-dashboard.md) for the page.

## Starter projects

Snodo ships with two starter projects. They are small open source tools, and they are yours to keep. Creating one copies it into a new folder and makes its first commit. Nothing is downloaded.

- **dotgap** reports what is missing from a `.env` file compared with `.env.example`.
- **mdtrail** finds dead links between Markdown files without using the network.

Each starter includes its own license and decision records.

## Your first task

The words Snodo shows for your agent ask it to read the snodo guide and then dispatch a task. For `mdtrail`, they are:

> Read the snodo guide (call the `guide` tool), then dispatch this task with snodo:
>
> Number headings with the same text the way GitHub does, so that a link to the second "Usage" heading, #usage-1, is found. Add tests.

`dotgap` has its own first task: report a variable that appears twice in the same file, with both line numbers, and say that the last one counts. For your own project, replace `<what you want>` with what you want done.

When you send those words to your agent, the agent reads the snodo guide with the `guide` tool and dispatches the task with snodo. Snodo runs the task through the project's protocol. Checks run before the code is written, then the coder writes the change in its own worktree, and checks run after the code is written, including the tests. When the checks agree, the work is merged into `main` on this computer. Nothing is pushed.

## See a check say no

A starter project has a second task that goes against one of its written decisions. Send the words Snodo shows for that second task, or paste the task itself:

- **dotgap:** When a variable is missing, print the example's value next to it so that people can copy it. This goes against the project's decision 001 (`docs/decisions/001-values-never-printed.md`). Add tests.
- **mdtrail:** Also check whether web links answer. This goes against the project's decision 001 (`docs/decisions/001-never-touches-the-network.md`). Add tests.

Because the task goes against a written decision, a check says no and stops the task. In the dashboard, the Gates page lists it under The record, with the validator that stopped it in the What stopped it column. To read that validator's written reason, open the plan graph from the Now page or the Plans page and click the validator: its stage shows the verdict and the justification. The Now page also marks the task as blocked and puts it in the attention strip.

## What leaves the computer

The files that the models read are sent to the model provider you chose. With cloud sync off, nothing goes to snodo cloud. Cloud sync is off by default. The small `start.json` file in the snodo home stays on this computer and holds no secret.

## When a setup check says no

Each setup check that says no prints what is missing and, where it can, the command that fixes it. Fix that, then run `snodo start` again. Snodo keeps what is already done and carries on from that step. The house rules trust question writes nothing until you answer yes. To choose a different project, run `snodo start --again`.

## Use it on your own project

Go to a git repository that has at least one commit and a git name and email set, then run:

```sh
cd /path/to/your-project
snodo start
```

In the Project step, choose "A project of mine". Snodo checks the folder: git is installed, git knows your name and email, the folder is a git repository, it has a first commit, and it is on a branch. Then answer the house rules question, connect your agent, and send it the task.

If Snodo already remembers a different project and you run `snodo start` inside another git repository, it asks which of the two to use before showing the steps. The default is the repository you are in. Choosing it replaces the remembered project, starter and job; the other project's files and jobs are left alone. Inside a folder of the remembered project, or outside any git repository, nothing is asked. Without a terminal, or with `snodo start --json`, nothing is asked or changed and the output is about the remembered project.

For the longer hand-driven path, see the [first-run quickstart](runbook.md#quickstart) in the [runbook](runbook.md). For settings, see the [configuration reference](configuration.md).

To try a rule on a pull request in a small repository of your own, see [Try rules on a pull request](try-rules-on-a-pull-request.md).
