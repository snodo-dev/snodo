# Running Snodo in CI

The Snodo GitHub Action can review every pull request with several models,
without a protocol or a `.snodo` folder. When the repository has a protocol,
the same action also checks its rules for the pull request. A review gives
advice and never fails the step; only the protocol check can fail it. To try
this on a pull request from an empty folder, follow
[Try rules on a pull request](try-rules-on-a-pull-request.md). The rules need
at least one committed decision record: without one, a check that needs
recorded decisions cannot be used.

## Review pull requests on GitHub

Add your provider key as a repository secret under **Settings → Secrets and
variables → Actions**. The example uses `OPENAI_API_KEY`; with another provider,
set `provider-api-key-env` to the environment variable that provider expects.

Copy this workflow to `.github/workflows/snodo-review.yml`:

```yaml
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
```

`models` takes one or more models separated by commas. `provider-api-key`
passes the secret to the action, and `provider-api-key-env` names the
environment variable where it is placed. The action installs the Snodo version
that matches the action tag; `snodo-version` can name another version or
`latest`.

The action posts one comment on the pull request and updates it on later runs.
When the repository has a protocol, the comment first shows the protocol rules
and their result. Then it shows the review: each finding with its file, line,
what is wrong and its effect, and how many models whose answers could be read
found it. When no answer could be read, it says so. When some answers could be
read and none of them found anything, it says there are no findings from those
models. A model that could not answer gets one short sentence in plain words.
The review says that it is advice and does not block. The footer shows how long
the models took and the tokens they used. Each model has at most 12 steps, and
the number of tokens stands at the end of the report.

A review reads the diff and the files the models open, and sends them to the
model provider you chose. With cloud sync off (the default), nothing is sent
to snodo and no snodo account is needed. It keeps one owner-only record in the
`reviews` folder of the snodo home (`~/.snodo/reviews`, or
`$SNODO_HOME/reviews` when `SNODO_HOME` is set): the record has its `review_`
id, the repository folder, the short base and head commits or the pull request
number, each asked model with its step count, whether it answered and its
input and output tokens, the process id, start and end times, whether it runs
in CI, its status (`running`, then `complete` or `failed`, the recons words)
and the number of findings. The record never holds the question, diff, file
names, pull request title, findings, error text or keys, and a failure to
write it is silent so it never fails a review.

When `cloud.sync_enabled` is on, the repository is a snodo project, and the
cloud lease advertises interface 16 or later, the review is also reported to
snodo cloud like a recon: it writes `recon_started` and `recon_completed` to
the project audit log, sends live reports while it runs and one more after it
ends, and sends the two events with the review metadata, the finding count and
one usage row for each asked model (its input and output tokens and whether it
answered). When the models compare their findings, the comparison's tokens and
cost are added to the usage row of the model that made the comparison, so the
rows add up to the tokens in the report. A stopped review or one in which no
model answered ends as
`failed`. The report carries the review id, short base and head commits or the
pull request number, `origin`, model names, step counts and the finding count.
The diff, file names, pull request title, findings, question and error texts
are never sent or written. Under an older lease, without cloud sync, or
outside a snodo project nothing is written or sent. A cloud that does not
answer never slows the review by more than two seconds and never changes its
result, output or exit code.

Each push that starts the workflow runs every model in `models` once. The
comment shows the total tokens used.

Pull requests from forks do not receive repository secrets from GitHub, so they
get no review. The `if` line on the job skips them:
`github.event.pull_request.head.repo.full_name == github.repository`.

When the workflow has no `pull-requests: write` permission, the action cannot
write the comment. The run summary still has the text, and the log names the
missing permission. Set `review: false` to skip the review, or `comment: false`
to keep the text in the run summary without posting a comment.

## Check protocol rules next

When `.snodo/protocol.yml` exists in the repository, the same action also runs
`snodo validate` for the pull request. The rules and their result appear at the
top of the same comment, above the review, and in the run summary. When the
repository has no protocol, the rule check is skipped and the action only
reviews.

Only the protocol check can make the step fail, with the validation exit codes
below. A review that could not be made does not fail the step; the result says
why. Without a protocol, the `verdict` and `status` outputs are empty.

`model` is used for the protocol's model-backed validators, and also for the
review when `models` is empty. Use `protocol` and `mode` to name another
protocol file or mode. The repository's
[action README](https://github.com/snodo-dev/snodo/blob/main/action/README.md)
lists the inputs and examples.

## GitLab CI

The `snodo review` command makes the same review on your own computer. Run it
from a checkout to compare your branch with the repository's default branch, or
pass `--base` or `--head` alone to replace one side (a missing `--base` uses
the default branch and a missing `--head` uses the current HEAD). With
`--output FILE` it writes the Markdown report to a file. Each run also keeps
its record in the snodo home's `reviews` folder, outside the repository and
outside `$CI_PROJECT_DIR`, with the same fields and guarantees described
above.

`docker/Dockerfile` defines the Snodo image; it installs `snodo` and uses
`snodo` as its entrypoint. Build it from the repository root with
`docker build -f docker/Dockerfile -t snodo .`, and run it against a mounted Git
repository with `docker run --rm -v "$PWD:/workspace" -w /workspace snodo ready`.
It holds no credentials; pass them in when you run it. Build and publish that image for your runner, then
make the GitLab provider plugin available in the same Python environment as
Snodo (`snodo-provider-gitlab`). For a derived image, install Snodo and then run
`snodo plugin install gitlab` in the image build so the plugin is added to
Snodo’s environment. The plugin resolves the project from the `origin` Git
remote and reads its token from `GITLAB_TOKEN`.

Configure `GITLAB_TOKEN` as a masked CI/CD variable. It must be able to read the
project and merge-request data and post notes. Keep model-provider keys in
masked CI/CD variables too.

For example, after publishing the image (here shown as
`registry.example.com/team/snodo:ci`), a job can review each merge request and
post the report as a note:

```yaml
stages:
  - review

snodo-review:
  stage: review
  image:
    name: registry.example.com/team/snodo:ci
    entrypoint: [""]
  variables:
    GIT_DEPTH: "0"
  script:
    - snodo review --pr "$CI_MERGE_REQUEST_IID" --model openai/gpt-4o-mini --model openai/gpt-4.1 --output review.md || true
    - |
      if [ -s review.md ]; then
        python - <<'PY'
      import os, pathlib, urllib.parse, urllib.request
      body = pathlib.Path("review.md").read_text(encoding="utf-8")
      url = (
          f"{os.environ['CI_API_V4_URL']}/projects/{os.environ['CI_PROJECT_ID']}"
          f"/merge_requests/{os.environ['CI_MERGE_REQUEST_IID']}/notes"
      )
      data = urllib.parse.urlencode({"body": body}).encode("utf-8")
      request = urllib.request.Request(
          url,
          data=data,
          method="POST",
          headers={"PRIVATE-TOKEN": os.environ["GITLAB_TOKEN"]},
      )
      with urllib.request.urlopen(request) as response:
          response.read()
      PY
      fi
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
```

The example uses `entrypoint: [""]` so GitLab Runner can execute its script
instead of passing it to the image's `snodo` entrypoint. Full-depth checkout
lets Git resolve the target and source refs required for the diff. The
`|| true` keeps a review that could not be made from failing the job; the note
is posted only when a report was written.

### Check protocol rules in GitLab

The same image can validate merge requests against the repository's protocol:

```yaml
stages:
  - validate

snodo-validate:
  stage: validate
  image:
    name: registry.example.com/team/snodo:ci
    entrypoint: [""]
  variables:
    GIT_DEPTH: "0"
  script:
    - snodo validate --pr "$CI_MERGE_REQUEST_IID" --json
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
```

For self-hosted GitLab, set the provider's host configuration as described in
the [GitLab provider package](https://github.com/snodo-dev/snodo/tree/main/packages/snodo-provider-gitlab).

## Pipeline exit codes

`snodo validate` returns a stable outcome code. A zero exit passes the pipeline;
non-zero outcomes fail the job unless the CI configuration explicitly changes
that behavior.

| Exit code | Outcome | Pipeline meaning |
|---:|---|---|
| 0 | `pass` | Validators passed. |
| 1 | `blocker` | A blocking finding; fail the pipeline. |
| 2 | `escalate` | Human judgement is needed; fail the pipeline pending review. |
| 3 | `validator_error` | Validation could not produce a valid judgement; fail the pipeline. |
| 4 | `internal_error` | Snodo could not perform validation (for example, a missing or unresolvable change request). |

The codes are part of the [machine interface](machine-interface.md#exit-codes).
