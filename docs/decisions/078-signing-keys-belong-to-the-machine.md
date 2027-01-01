# ADR 078 — Signing keys belong to the machine

## Status

Accepted (2026-12-29). Fixes #2420. Builds on
[ADR 014](014-trusted-repository-threat-model.md); changes nothing in it.

## Context

The signing keys in `~/.ssh/NO-AGENT/` sign and check approvals. Until now
only `snodo init` created them. A project set up on one machine and cloned on
another has the protocol but no keys there.

[ADR 014](014-trusted-repository-threat-model.md) makes `snodo init` the
consent step for a repository. A missing key never recorded that consent. The
keys belong to the user account, and a second cloned project already ran
without that question. `docs/runbook.md` already describes a second keypair,
for provider keys, that is created on first use.

## Decision

1. **The keys in `~/.ssh/NO-AGENT/` belong to one user account on one
   machine.** They are used only by snodo. They are never copied, shared or
   sent anywhere.
2. **`snodo run`, `snodo plan run`, `snodo queue run` and `snodo serve` create
   them without asking when both files are missing.** `snodo init` still
   creates them too.
3. **An existing file is never overwritten without `--force-keygen`.** A
   public key on its own is a valid state: that machine can check approvals
   and cannot sign them. A private key on its own is an error.
4. **The engine and the MCP server never create keys and never load the
   private key.**
5. **An approval signed on another machine is not accepted.** The warning stays
   open and is asked again.
6. **Each machine keeps its own audit log.** Work that moves to another
   machine continues in a new log there. This is visible on purpose. Plans
   travel with the repository, and tasks recorded as completed there are not
   run again.
7. **ADR 014 stands.** `snodo init` remains the consent step for setting up a
   repository. A missing key never recorded consent, because the keys belong
   to the user account and a second cloned project already ran without that
   question.

This decision adds no state, status value, severity, halt type or audit event.

## Consequences

A cloned project needs no `snodo init` on a new machine. Its first command
creates this machine's keys. Approvals and audit history do not move between
machines. Plans and completed task records do travel with the repository.

## Alternatives

Storing the keys in the repository was declined because keys would be copied
and shared. Keeping key creation tied to `snodo init` was declined because a
cloned project would then need `snodo init` on every machine, and a missing key
is not a consent record.

## Rules

- Signing keys belong to one account on one machine and are never copied or sent. An existing file is never overwritten without --force-keygen. The engine and the MCP server never create or load the private key.
- An approval signed on another machine is not accepted. Each machine has its own audit log.
