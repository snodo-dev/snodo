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

## Amendment — 2026-12-31

Accepted (2026-12-31). Fixes #2640. Adds a record, and no other behaviour.

1. **A running review is visible next to recons.** Each `snodo review` keeps one
   record in the `reviews` folder of the snodo home (`resolve_home()`). The
   record has its id starting with `review_`, the folder of the repository,
   the short base and head commits or the pull request number, the models with
   their step count, whether each answered and its input and output tokens when
   done, the process id, the start and end times, and whether it runs in CI or
   on a computer. While it runs its status is `running`; at the end its status
   is `complete` or `failed`, the words recons already use, with the number of
   findings. No new state, status value, severity, halt type or audit event
   type is added.
2. **The snodo home is the place because it is outside every repository.**
   Reviews work without a `.snodo` folder, and a record in the repository would
   add a file to the change being reviewed. The snodo home already holds the
   machine's other owner-only records and is where recons and the live view are
   read, so reviews of any repository can be listed beside them. Records of
   one repository are listed newest first; a record that says `running` whose
   process is gone is left out of the running ones. Ended records older than
   seven days and records beyond the newest 200 are removed when a new record
   is written.
3. **The record holds no content.** It never has the question, the diff, a file
   name, the title of a pull request, a finding, an error text or a key. Files
   and their folder are readable by their owner only. Writing a record is
   best effort, so an unwritable home never stops or slows a review.
4. **A review still leaves the repository as it was.** The record lives in the
   snodo home, never in the repository, so a review still needs no `.snodo`
   folder and changes no file of the change it reviews.

## Amendment — 2027-01-01

Accepted (2027-01-01). Relates to issue #2774. [ADR 086](086-a-review-checks-the-finished-ticket.md)
adds a protocol check of type `review` that judges a finished ticket after the
code and the tests. Because it belongs to the protocol, its missing part or
promised new file can block through `snodo validate` and go to a repair round;
the `snodo review` command still only advises and never blocks. A finding is
advice in the first round only. Nothing else in this record changes.

## Alternatives considered

A check that blocks on findings of a review was left out because only the
protocol blocks; models give advice, not authority. A verdict from the number
of findings was left out because a count says nothing about whether a finding
is right, and it would turn advice into a grade.

## Rules

- snodo review only advises: it may count and list findings, but gives no verdict word and no grade for the change, and its exit code says only whether a review was made. Only the protocol blocks a change, through snodo validate.
- A protocol check of type review is part of the protocol: a missing part of the ticket or a missing promised new file blocks in every round, and a first-round finding goes to the coder once as advice (ADR 086).
- A review leaves the repository unchanged and needs no .snodo folder. Its local record is kept in the snodo home without question, diff, file names, findings or error texts.
