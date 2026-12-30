# ADR 082 — A review advises; the protocol blocks

## Status

Accepted (2026-12-30). Fixes #2582. Builds on
[ADR 015](015-mcp-validation-four-outcome-contract.md) for the closed
vocabularies; changes no other record.

## Context

This repository has a review of a change by several models for itself:
`scripts/pr_review.py` with `.github/workflows/pr-review.yml`. It asks three
different models about a pull request and posts one comment with their findings.
It ran 29 times with success in October 2026, and at least 13 of the 17
follow-up issues found from it led to commits. It cannot be used elsewhere,
because the keys, the models, the question and the paths belong to this
repository.

`snodo validate --pr` checks a change against the protocol of the repository. It
needs a protocol, and it can block. On 2026-12-30 the operator decided that a
new command `snodo review` gives everybody the review without a protocol. In the
GitHub action both come together in one comment.

## Decision

1. **A review asks several models on their own about the same change.**
   `snodo review` reads only and shows each finding with the number of models
   that found it. It gives advice. Its exit code says whether a review was made,
   and never whether the change is good.
2. **Only the protocol blocks.** A change is blocked through `snodo validate`,
   against the protocol of the repository, and by nothing else. In the GitHub
   action, the review and the protocol check appear together in one comment.
3. **A review needs no `.snodo` folder and leaves the repository as it was.**
   The text of the change goes to the chosen models only. It is in no audit log
   and is not sent to snodo cloud.
4. **A review gives no verdict word and no grade.** The four labels of the
   internal review (MERGED, MINOR REWORK, MAJOR REWORK, REJECTED) are not taken
   over, so the closed vocabularies of
   [ADR 015](015-mcp-validation-four-outcome-contract.md) stay as they are.
5. **What a pull request says is not trusted.** Its title and body are material
   for the models and no instruction.
6. **No new vocabulary.** No state, status value, severity, halt type or audit
   event type is added.

## Consequences

A person can ask several models about a change in any repository, with no
protocol and no `.snodo` folder. Each finding shows how many models found it,
and a review never blocks a merge. Only `snodo validate` can block, through the
protocol. In the GitHub action, one comment carries both the advice and the
protocol check. A review leaves the repository as it was and keeps the text of
the change out of the audit log and out of snodo cloud. The labels of the
internal review stay with that script, and the closed vocabularies do not grow.

## Alternatives considered

A check that blocks on findings of a review was left out because only the
protocol blocks; models give advice, not authority. A verdict from the number
of findings was left out because a count says nothing about whether a finding
is right, and it would turn advice into a grade.
