# ADR 085 — Agents read the rules of decisions

## Status

Accepted (2027-01-01). Fixes #2702. Amends
[ADR 021](021-recovery-builds-from-original-task.md) and
[ADR 059](059-verdict-names-its-task.md) in one point each: what a reusable
verdict was based on now includes the rules and the records the check was
given. [ADR 044](044-intake-proposes-criteria.md) stays as it is.

## Context

The 84 decision records hold about 84,000 tokens of text. People read them
rarely, but checks need them in every ticket. Today `.snodo/protocol.yml`
copies 36 rules from 24 records, none newer than record 054, and a copy gets old
when a new record arrives.

A check receives a short list of eight records chosen by words. On 361 past
tickets that list held 51% of the records the verdicts named; with embeddings
and the history of past tickets together it held 71%.

Two tests with the model qwen4 and about 100 short rules, about 3,700 tokens,
showed what works better. Looking once at all the rules caught 38 of 40 planted
faults. First naming the rules the ticket touches and then reading those
records in full caught 40 of 40 and passed 35 of 36 good tickets, in 5 to 15
seconds.

## Decision

1. **A record in force has a `## Rules` section.** It holds one to three short
   rules for agents. The text for people stays, and the record is the
   authority. A section without a list says that the record adds no rule of its
   own.
2. **A record that is superseded, proposed or rejected gives no rules.**
3. **A change to an older record changes its rules.** A record that changes
   what an older record allows also changes the rules of that older record, in
   the same commit.
4. **A command without a model collects the rules into one file.** It collects
   the rules of all records in force into `adr_protocol_rules.yml` in the
   folder of the records. Each group names its record and links to it. A test
   refuses a file that is not up to date.
5. **The protocol links to the file and does not copy rules.** It links to
   `adr_protocol_rules.yml` with one setting. Without that setting everything
   works as before.
6. **A check that judges decisions gets all the rules.** It first names the
   rules the ticket touches, then gets those records in full, at most five, and
   can read files to verify a claim. This replaces the short list when the
   setting is there.
7. **Coders do not get the rules with their task.** A coder works on its own,
   and the decision records are part of the source it can read.
8. **Checks read the rules when they need them.** They collect the rules from
   the records at that moment, so a file that is out of date never misleads
   them.
9. **A person accepts every drafted rule.** For another project, a model may
   draft rules. A person accepts each one, and the protocol changes only after
   a yes.
10. **What this amends.** This record amends
    [ADR 021](021-recovery-builds-from-original-task.md) and
    [ADR 059](059-verdict-names-its-task.md) in one point each: what a reusable
    verdict was based on now includes the rules and the records the check was
    given. [ADR 044](044-intake-proposes-criteria.md) stays as it is.
11. **No embeddings and no other new dependency.** No state, status value,
    severity, halt type or audit event type is added.

## Consequences

People read the records as before, and checks get short rules kept with them.
Checks see all the rules and can open the records their ticket touches. Coders
do not get the rules: a coder works on its own, and the decision records are
part of the source it can read. The generated file cannot drift unnoticed
because a test refuses it when it is out of date, and checks read the records
themselves so an old file never misleads them. Without the setting, a project
works as before. The records remain the authority, and a rule drafted by a
model counts only after a person accepted it.

## Alternatives

Copying rules into the protocol was rejected because the copy gets old when a
new record arrives. Embeddings or another dependency were rejected
because the records already hold the text, and on past tickets the short list
found only 51% of the named records, or 71% with embeddings and history, while
all the rules and the named records read in full caught more. Giving checks no
decisions, or only a short list, was rejected because checks could miss a
record that decides the ticket. Giving the rules to coders was not taken: a
coder works on its own, needs to know nothing about the checks, and has the
source with all decision records in front of it. Letting a model write rules
without a person was rejected because the protocol changes only after a yes.

## Rules

- Every record in force has a Rules section. A change of a decision changes the
  rules of every record it affects in the same commit.
- Decision rules are collected by a command without a model and linked from the
  protocol, never copied into it. A rule drafted by a model counts only after a
  person accepted it.
