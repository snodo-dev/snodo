---
adr: 002
status: Accepted
---

## 002: Warn withholds approval in policy thresholds

- **Status**: Accepted
- **Context**: The original `PolicyEvaluator` treated `warn` as approval — all four policies thresholded on `pass_or_warn = pass + warn`. This meant policies collapsed to identical behaviour: on good tasks, `pass_or_warn` always equalled `total_count` (everything counted), so all policies PROCEED'd identically. The policy taxonomy was non-functional. The paper's design intent was that policies parametrise strictness: a front-end protocol should tolerate disagreement (majority/quorum), a core-system protocol should demand unanimity. Warn = approval eliminated that distinction.
- **Decision**: Threshold on `pass_count` only. Warn withholds approval (`policy.py:149,191,233,274`). `PROCEED_WITH_LOG` fires when the threshold is met AND `warn_count >= 1`. The four policies now produce distinct behaviour: unanimous strictest (needs all pass), any most permissive (needs ≥1 pass), majority/quorum in between. Blockers still override unconditionally (INV3).
- **Consequences**: The policy taxonomy is now functional. For N=3 validators with 2 pass + 1 warn: unanimous → ESCALATE, majority → PROCEED_WITH_LOG, quorum → ESCALATE (2 < 2.01), any → PROCEED_WITH_LOG. At N=3, quorum (≥ 3×0.67 = 2.01 → needs 3 passes) is functionally identical to unanimous — divergence would appear at N≥5. Existing tests that assumed warn-as-approval were updated (test_policy.py, test_loop.py, CLI tests). The 8.2 study was re-run and now shows separated curves.
- **Alternatives considered**: Keep warn-as-approval — rejected because the policy taxonomy was dead. Invent a fourth severity — rejected because the engine only accepts pass/warn/blocker.
- **Evidence**: Audit log entry 73 (2025-06-01, policy-warn-semantics-fix), commit `75136842`; `policy.py:149-277`.

---

## Amendment (2026-12-13)

This amends ADR 002 for unanimous policy: a warning lowered from a blocker by a severity cap is advisory and does not withhold approval; a genuine warning still does, and uncapped blockers still override. See ADR 006 and issue #1730. The existing `PROCEED_WITH_LOG` action records capped warnings.

The policy taxonomy remains unchanged for genuine warnings. Unanimous and majority may converge when protocols declare `severity_cap: warn`; this bounded convergence is intended, not a general collapse of the taxonomy. The separately maintained `@snodo/guard` policy implementation and generated fixtures are outside this change’s permitted scope and require a follow-up to prevent semantic drift.

## Amendment (2027-01-01)

This amends ADR 002 for `coverage_accountability`: its findings are advisory information and do not take part in a policy vote, so they neither approve nor withhold approval and do not start recovery or stop a ticket by themselves. They remain in results, run output, task records, and audit logs; when the voting checks pass, the decision is `PROCEED_WITH_LOG`, while genuine warnings from declared checks, blockers, and failed checks retain their existing behavior.

## Rules

- Among results that vote, only pass counts towards the policy threshold; a genuine warn from a declared check withholds approval. A blocker always overrides the policy.
- `coverage_accountability` findings are non-voting advice: they remain visible, make an otherwise passing vote `PROCEED_WITH_LOG`, and never supply a recovery or halt reason. If they are the only results, the existing no-results vote applies and they are not an approval.
- A warn that a severity cap lowered from blocker is advisory and does not withhold approval.
