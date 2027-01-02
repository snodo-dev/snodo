# snodo

[![CI](https://github.com/snodo-dev/snodo/actions/workflows/ci.yml/badge.svg)](https://github.com/snodo-dev/snodo/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/snodo)](https://pypi.org/project/snodo/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue)](LICENSE)
[![OpenSSF Scorecard](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.scorecard.dev%2Fprojects%2Fgithub.com%2Fsnodo-dev%2Fsnodo&query=%24.score&label=openssf%20scorecard&suffix=%2F10&color=brightgreen)](https://scorecard.dev/viewer/?uri=github.com/snodo-dev/snodo)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/14420/badge)](https://www.bestpractices.dev/projects/14420)
[![arXiv](https://img.shields.io/badge/arXiv-2606.20615-b31b1b)](https://arxiv.org/abs/2606.20615)

**Get evidence that an agent's work is done before it merges.**

You write down how your team works: which checks run, and who decides when they
disagree. Snodo runs every task of your coding agents through those checks and
your tests, and merges only what passes.

![Many agents at work across an organisation, then one team, then two projects with their tasks, coders and checks. Red marks the work that needs a person.](https://raw.githubusercontent.com/snodo-dev/snodo/main/docs/assets/snodo-overview.webp)

<sub>A preview of the overview in snodo cloud, in development, with example data. Snodo itself runs on your computer and comes with its own [dashboard](docs/web-dashboard.md).</sub>

## Start

```sh
curl -fsSL https://snodo.dev/install | bash
snodo start
```

`snodo start` sets up a project in six steps and connects the agent you already
use, such as Claude Code, Codex, Cursor or Copilot. You need Python 3.12 and a
model: your own API key, a free one from NVIDIA or OpenRouter, a local model, or
a coder with its own login. No account is needed.

[Getting started](docs/getting-started.md) explains each step. To set up a
project by hand, follow the [quickstart](docs/runbook.md#quickstart) for Python,
Node, Go or Rust. You can also install with `uv tool install snodo` or
`pip install snodo`.

## How it works

1. **Before the code**, checks read the task: is it clear, safe, and in line with
   the decisions your team wrote down?
2. **The coder** of your choice writes the change in its own copy of the
   repository.
3. **After the code**, your tests run, and a check compares the result with the
   task. What does not hold goes back to the coder.
4. **Clean work merges.** When a check blocks, the task stops until a person
   decides, and no vote can overrule it. Every step goes into a log in which a
   later change shows.

The rules are one file in your repository, `.snodo/protocol.yml`. Larger work is
a [plan](docs/authoring-a-plan.md) with tasks that run side by side, and
[queues](docs/queues.md) run plans one after another, also overnight.

## Does it help?

Snodo is built with Snodo, under [its own protocol](.snodo/protocol.yml). In 515
test runs on finished work, 102 did not pass, although an agent had called the
work ready. In 15 tasks the failing tests went back to the coder, and the next
attempt passed. [The counts and an example](docs/what-the-gate-caught.md) are
from this one project, as of October 2026.

## Reviews on GitHub

The Snodo action reviews each pull request with several models and writes one
comment. With a protocol in the repository it checks your rules too, and a broken
rule fails the run. See [Running Snodo in CI](docs/running-in-ci.md).

## Good to know

- Snodo is in beta and under active development.
- It runs your tests and build commands on your computer, so use it with code you
  trust. [ADR 014](docs/decisions/014-trusted-repository-threat-model.md) has the
  details.
- The files that models read go to the model provider you choose. Nothing goes to
  snodo cloud unless you turn it on.

## Read on

| | |
|---|---|
| [Documentation](https://docs.snodo.dev) | Everything in one place |
| [Protocol](docs/protocol.md) | Write your own rules |
| [Coders](docs/coders.md) and [model providers](docs/providers/index.md) | Choose who writes and who checks |
| [Runbook](docs/runbook.md) | Commands, configuration and troubleshooting |
| [Architecture](docs/architecture.md) and [decisions](docs/decisions/README.md) | How it is built, and why |
| [`@snodo/guard`](docs/guard.md) | The same checks around model calls in a Node or Worker app |

## Research

Snodo implements the ideas of [*Specifying AI-SDLC Processes: A Protocol Language
for Human-Agent Boundaries*](https://arxiv.org/abs/2606.20615) (Prifti, De Meo and
Provetti, 2026), a preprint under review. The
[research pages](docs/research/README.md) connect its claims to code and tests.

<details>
<summary>Cite the paper</summary>

```bibtex
@misc{prifti2026snodo,
  title         = {Specifying AI-SDLC Processes: A Protocol Language for Human-Agent Boundaries},
  author        = {Prifti and {De Meo} and Provetti},
  year          = {2026},
  eprint        = {2606.20615},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2606.20615},
  url           = {https://arxiv.org/abs/2606.20615}
}
```

</details>

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [security policy](SECURITY.md).

Copyright (C) 2026 The snodo Authors. Licensed under the
[Apache License 2.0](LICENSE).
