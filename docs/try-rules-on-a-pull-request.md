# Try rules on a pull request

This page takes you from an empty folder to a pull request that a rule
blocks, in a small private repository of your own. You need Snodo installed,
`git` with your name and email set, and the GitHub CLI `gh` signed in
(`gh auth login`).

The repository has one decision record and the rules from
`snodo init --template solo --yes`. It uses the workflow from
[Running Snodo in CI](running-in-ci.md). The rules need at least one
committed decision record: without one, a check that needs recorded
decisions cannot be used.

## Make the repository

Run these commands in a terminal, one after another. The repository name is
`snodo-trial` and the secret name is `OPENAI_API_KEY`; change them if you
like. With another provider, also change the models and `provider-api-key-env`
in the workflow.

```sh
mkdir snodo-trial
cd snodo-trial
git init -b main
cat > README.md <<'SH'
# Snodo trial

A small repository to try a rule on a pull request.
SH
mkdir -p docs/decisions
cat > docs/decisions/001-no-secrets-in-code.md <<'SH'
# 001: No secrets in code

## Decision

Passwords and keys are never written in the code. Text from a user never
reaches a shell.
SH
snodo init --template solo --yes
mkdir -p .github/workflows
cat > .github/workflows/snodo-review.yml <<'SH'
name: Snodo review

on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  pull-requests: write

jobs:
  review:
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: snodo-dev/snodo@v0.47.0
        with:
          models: openai/gpt-4o-mini,openai/gpt-4.1
          model: openai/gpt-4o-mini
          provider-api-key: ${{ secrets.OPENAI_API_KEY }}
          provider-api-key-env: OPENAI_API_KEY
SH
git add -A
git commit -m "Add Snodo protocol and decision record"
gh repo create snodo-trial --private --source . --push
gh secret set OPENAI_API_KEY
```

`gh secret set` asks for the key's value without showing it. Replace
`OPENAI_API_KEY` with the name your provider expects and use the same name in
`provider-api-key-env` and the `secrets.` line of the workflow.

The `model` line is for the protocol's checks. The `models` line is for the
review. Both use models, so a model can miss a fault; the checks do not
promise to find every one.

## Plant two faults

Create a branch, add `app.py` with a password written in the code and a host
name put into a shell command, then open a pull request and watch the checks:

```sh
git checkout -b add-app
cat > app.py <<'SH'
import subprocess

PASSWORD = "hunter2"


def ping(host):
    return subprocess.run(f"ping -c 1 {host}", shell=True, check=True)
SH
git add app.py
git commit -m "Add app"
git push -u origin add-app
gh pr create --title "Add app" --body "Add an app to try the rule check."
gh pr checks --watch
```

The password is invented; it is the planted fault. In a trial the check turned
red in under two minutes and used about 39,000 tokens. The action posts one
comment on the pull request and updates it on later runs.

## Read the comment

The comment starts with the protocol checks. A blocking verdict there fails
the step and turns the run red. Below the checks is the review: it is advice
and does not block, even when it names the same faults. Here is a shortened
form of the comment:

```markdown
## Snodo protocol validation

**Verdict:** `blocker`

| Validator | Severity | Justification |
|---|---|---|
| security | blocker | `app.py` writes a password in the code (`PASSWORD = "hunter2"`), which breaks `docs/decisions/001-no-secrets-in-code.md`. |
| architecture | blocker | `ping` puts a host name into a shell command, so text from a user can reach a shell, which breaks `docs/decisions/001-no-secrets-in-code.md`. |

Validation exit code: `1`

## Snodo review

2 findings from 2 models

This review is advice and does not block.

### app.py:3

- **What is wrong:** A password is written in the code.
- **What happens:** Anyone who can read the repository can use it.
- **found by 2 of 2:** openai/gpt-4o-mini, openai/gpt-4.1

### app.py:7

- **What is wrong:** The host name is put into a shell command with `shell=True`.
- **What happens:** A host name containing shell syntax can run another command.
- **found by 2 of 2:** openai/gpt-4o-mini, openai/gpt-4.1

Time: 96.0s · Tokens: 39000 (38000 in, 1000 out) · Cost: not reported · Diff: all shown to the models
```

## Fix the faults and see it turn green

Remove the password and pass the host as an argument instead of through a
shell, then commit and push:

```sh
cat > app.py <<'SH'
import subprocess


def ping(host):
    subprocess.run(["ping", "-c", "1", host], check=True)
SH
git add app.py
git commit -m "Remove the planted faults"
git push
gh pr checks --watch
```

The action updates the same comment. The protocol verdict becomes `pass`, the
run turns green, and the review reports no findings from the models it could
read. Because models can miss faults, a green check is not proof that the code
is safe.

## Delete the trial repository

Delete the GitHub repository and the local folder:

```sh
gh repo delete snodo-trial --yes
cd ..
rm -rf snodo-trial
```

If `gh` asks for the `delete_repo` scope, run `gh auth refresh -s delete_repo`
first.
