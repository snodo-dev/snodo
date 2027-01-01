---
adr: 006
status: Accepted
---

## 006: Severity cap for validators under evaluation

- **Status**: Accepted
- **Context**: When a new validator is deployed experimentally, a false-positive `blocker` can halt the entire pipeline. Operators need a way to deploy validators in "shadow mode" — they evaluate and report, but their maximum severity is capped at `warn` so they cannot block execution until proven reliable.
- **Decision**: Add `severity_cap: Optional[Severity]` to the `Validator` model (`models.py:89`). The engine applies the cap after dispatch: if `Severity(result.severity) > v.severity_cap`, the severity is lowered to the cap value (`loop.py:757-762`). A cap of `warn` means a validator can warn but never block. No cap (or `blocker`) means full power.
- **Consequences**: Validators can be graduated from shadow (capped at `warn`) to live (no cap) without protocol changes. The cap is applied post-validation, so the validator's original reasoning is preserved in the justification — only the severity is adjusted. The protocol-adherence validator in shipped templates uses `severity_cap: "warn"` as its default deployment posture.
- **Alternatives considered**: Separate shadow-mode flag — rejected; `severity_cap` generalises to any intermediate severity. Feature-flag toggles — rejected; the cap lives in the protocol YAML where it's visible and auditable.
- **Evidence**: Audit log entry 58 (2025-05-31, Task 7.17), commit `1f04b9fb`; `models.py:89-94`, `loop.py:757-762`.

---

## Amendment (2026-12-13)

A warning lowered from blocker by `severity_cap: "warn"` is advisory under every disagreement policy. Under unanimous, it does not break unanimity and is recorded in the proceed log; a genuine warning still withholds approval. Majority behavior is unchanged. A cap is intended to make a validator advisory under every policy, not only to prevent it from halting as a blocker. This aligns with the unanimous-policy clarification in ADR 002. The separately maintained `@snodo/guard` implementation does not yet implement this capped-warning path; ADR 002 records that parity follow-up, which remains outside this documentation change. See issue #1732.

## Amendment (2026-12-30)

The original decision treats no cap and `severity_cap: "blocker"` as the same
"full power", but after a post-execute blocker they differ. In `_is_recoverable`
in `packages/snodo-engine/src/snodo/engine/loop.py`, a non-error blocker from a
validator with no `severity_cap` ends the task at once with no recovery attempt.
A blocker from a validator with `severity_cap: "blocker"` still overrides the
disagreement policy (INV3), but it is recoverable: it gets recovery attempts
back to the coder up to `max_recovery_depth` (or the mode's override), within
the shared fix-attempt and stall limits, before the task ends with
`recovery_exhausted` if the work keeps failing. A validator capped at `"warn"`
never produces a blocker: its blocker is lowered to an advisory warning.

Shipped templates now set `severity_cap: "blocker"` on their `quality` check so
failed tests go back to the coder. Protocols created from older templates do
not have that line and keep the immediate-stop behavior until it is added.

## Rules

- severity_cap warn makes a validator advisory. severity_cap blocker lets a post-execute blocker go to recovery. No cap means a post-execute blocker ends the task at once.
