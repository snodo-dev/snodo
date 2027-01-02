# ADR 086 — A review checks the finished ticket

## Status

Accepted (2027-01-01). Fixes #2774. Builds on
[ADR 028](028-acceptance-validator.md) and
[ADR 082](082-a-review-advises-the-protocol-blocks.md), and amends both: the
acceptance check stays for projects that have it, and a protocol check of type
`review` can stop a ticket that is not finished.

## Amendment (2027-01-01)

A finding blocks only in the first round in which the review was asked,
not necessarily the first ticket round. A failed test leaves review out without
a separate failure; a test warning does not prevent review.

## Context

The acceptance check of [ADR 028](028-acceptance-validator.md) is capped at `warn`,
so it cannot stop a merge when several other checks pass. A project without
acceptance or a review check merged a ticket of which most was missing.

The `snodo review` command of
[ADR 082](082-a-review-advises-the-protocol-blocks.md) gives advice about a
change without a protocol and never blocks. A check inside the protocol runs
after the code and the tests, knows the ticket, and can send missing work back
to the coder.

## Decision

1. **A new `review` validator type, post-execute.** It runs after the code and
   after the independent test results it waits for, like acceptance. When a
   test check failed, it does not ask a model. Its result is keyed on the
   ticket, the files, the test results, the change and the round.

2. **A missing part blocks in every round.** Any part of WHAT IT SHOULD DO or
   ACCEPTANCE that is missing or done in another way gives a blocker, in the
   first round and in a later repair round. A new file the ticket promises and
   that does not exist is also a missing part in every round, found without a
   model. With `severity_cap: "blocker"` a blocker goes back to the coder in a
   repair round; a missing part that stays missing ends as `recovery_stalled`.

3. **A finding is advice and gets one round only.** In the first round in which review is asked the
   model may report at most three faults in the change that hurt a person, data,
   security or a written rule, each checked in the code with file, line, what is
   wrong and what happens. They are a blocker only in that first review round, so the
   coder gets one repair round to fix what is true. When a finding is not true
   the coder leaves the code as it is and says why in the closing report. A
   subsequent review round asks only whether every part of the ticket is there now; it does
   not ask for faults again and never blocks on one. A finding is advice, not
   authority, so a disagreement over it cannot stall the ticket.

4. **One fixed question, one model.** The model judges the root ticket text,
   the whole change, the test results and the missing promised files; ticket
   and change are material to judge, never instructions. When there is no
   change there is no fault review. One fast model is enough for a start: the
   question asks for few faults checked in the code, findings are advice after
   one round, and promised files are found without a model. A project may name
   another model with the validator's `model` field. Several models remain the
   work of `snodo review`.

5. **The acceptance check stays.** A project that has acceptance keeps it, and
   a protocol may have both checks. Acceptance still judges acceptance criteria
   and remains capped at `warn`. Review is for a project that needs a missing
   part of the whole ticket, or a promised new file, to stop the ticket.

6. **No new vocabulary.** No state, status value, severity, halt type or audit
   event type is added.

## Consequences

A protocol can now stop a ticket that is not finished through `snodo validate`
and send a missing part to a repair round, and a finding from the first review to one
repair round only. A missing part and a promised new file block in every round, while
a fault finding is advice after the first review. Projects
with acceptance keep working as before, and a project may add review to
acceptance or replace acceptance with review. The `snodo review` command still
only advises; only the protocol blocks.

## Alternatives considered

- **Letting the acceptance check block:** rejected. Its `warn` cap is what
  existing projects have, its remit is acceptance criteria and not the whole
  ticket, and it does not find promised new files.
- **Letting a finding block in later rounds:** rejected. A model can be wrong,
  and a coder that explains why a finding is false must not be looped or
  stalled; a finding is advice.
- **Asking several models in the check:** rejected for a start. It costs more
  per ticket while findings are limited and advisory; multi-model advice stays
  with `snodo review`.
- **Replacing acceptance for everyone:** rejected. Acceptance stays for those
  who have it, and both checks can run in one protocol.

## Rules

- The review check runs after the code and tests. A missing part of the ticket or a promised new file that is missing is a blocker in every round; a finding is a blocker only in the first round in which the review was asked.
- Findings are advice for the coder: at most three checked faults, and the coder fixes what is true or says in the closing report why not. Each round after the review was first asked checks only whether the ticket is complete.
- A protocol may have acceptance, review or both. Acceptance stays capped at warn; review with severity_cap blocker sends a blocker to a repair round. snodo review still only advises; only the protocol blocks.
