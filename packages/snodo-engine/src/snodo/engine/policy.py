"""Disagreement Policy Evaluator for validator consensus.

FILE: snodo/engine/policy.py

Takes N validator results and applies disagreement policy to determine
the appropriate action. Pure logic - no LLM calls.

Section 4.1 DisagreementPolicy implementation:
- UNANIMOUS: All validators must pass
- MAJORITY: >50% must pass  
- QUORUM: Configurable threshold (default 2/3)
- ANY: At least one must pass

Thresh holds on pass_count (not pass+warn).  Warn withholds approval —
it represents a validator that didn't pass, so it does not count toward
the threshold.  Policies differ on how many pass votes they require;
warn affects only the PROCEED_WITH_LOG sub-classification, except that
unanimous treats cap-lowered warnings as advisory (ADR 002 amendment).

A validator always carries a verdict.  A judge that reached no verdict is
an operational error (``error=True``), and an error halts fail-closed —
there is no separate no-verdict state in the counts.

Blocker → HALT is a hard invariant across all policies (tested
before the policy dispatch).
"""

from enum import Enum
from typing import List, Optional, Any, Dict
from dataclasses import dataclass, asdict, is_dataclass

from snodo.core.interfaces import ValidatorResult
from snodo.compiler.models import DisagreementPolicy


class PolicyAction(str, Enum):
    """Action to take based on policy evaluation."""
    PROCEED = "proceed"              # All clear, continue
    PROCEED_WITH_LOG = "log"         # Continue but log warnings
    ESCALATE = "escalate"            # Require human decision
    HALT = "halt"                    # Hard stop, blockers present


# Register PolicyAction with LangGraph msgpack safe types to avoid
# deprecation warnings on checkpoint deserialization (Fixes #43).
try:
    import langgraph.checkpoint.serde._msgpack as _lg_msgpack
    _lg_msgpack.SAFE_MSGPACK_TYPES = _lg_msgpack.SAFE_MSGPACK_TYPES | {
        ("snodo.engine.policy", "PolicyAction")
    }
except ImportError:
    pass


@dataclass
class PolicyDecision:
    """Result of policy evaluation."""
    action: PolicyAction
    consensus_achieved: bool
    pass_count: int
    warn_count: int
    blocker_count: int
    total_count: int
    justification: str
    #: Post-coder coverage findings retained for display but excluded from the vote.
    advisory_count: int = 0


def policy_decision_to_dict(pd: Any) -> Optional[Dict[str, Any]]:
    """Serialize a PolicyDecision to a checkpoint-safe dict.

    Returns a dict with string keys or None.
    Handles None, already-dict, live dataclass, and fallback.
    """
    if pd is None:
        return None
    if isinstance(pd, dict):
        return pd
    if is_dataclass(pd) and not isinstance(pd, type):
        return asdict(pd)
    return {"value": str(pd)}


class PolicyEvaluator:
    """Evaluates validator results against disagreement policies.

    Pure logic implementation - deterministic and testable.
    """

    _POLICY_DISPATCH = {
        DisagreementPolicy.UNANIMOUS: "_evaluate_unanimous",
        DisagreementPolicy.MAJORITY: "_evaluate_majority",
        DisagreementPolicy.QUORUM: "_evaluate_quorum",
        DisagreementPolicy.ANY: "_evaluate_any",
    }

    def __init__(
        self,
        quorum_threshold: float = 0.67,
        decision_issuer: Optional[Any] = None,
    ):
        """Initialize policy evaluator.

        Args:
            quorum_threshold: Fraction of validators required for QUORUM policy (0.0-1.0)
            decision_issuer: Optional DecisionRecordIssuer for verifying
                             DecisionRecords. Uses default issuer if None.
        """
        if not 0.0 <= quorum_threshold <= 1.0:
            raise ValueError("quorum_threshold must be between 0.0 and 1.0")

        self.quorum_threshold = quorum_threshold
        self._decision_issuer = decision_issuer
    
    def evaluate(
        self,
        results: List[ValidatorResult],
        policy: DisagreementPolicy,
        phase: str,
        decision_records: Optional[List[str]] = None,
        task_ref: str = "",
        is_recovery: bool = False,
    ) -> PolicyDecision:
        """Evaluate the vote while keeping coverage advice out of it.

        ``coverage_accountability`` appends one warning per lost test or
        explanation after the coder.  Those warnings are information for the
        operator, not validator verdicts: they do not change the denominator,
        the pass/warn counts, or the recovery decision.  They remain in the
        original result list, which the validation node records and passes to
        recovery when another check fails.
        """
        voting_results = []
        advisory_count = 0
        for result in results:
            if (
                phase == "post_execute"
                and result.validator_id == "coverage_accountability"
                and result.severity == "warn"
                and not getattr(result, "error", False)
                and getattr(result, "severity_original", None) != "blocker"
            ):
                advisory_count += 1
            else:
                voting_results.append(result)

        decision = self._evaluate_voting_results(
            voting_results,
            policy,
            phase,
            decision_records=decision_records,
            task_ref=task_ref,
            is_recovery=is_recovery,
        )
        if advisory_count:
            decision.advisory_count = advisory_count
            decision.justification += (
                f" [{advisory_count} non-voting coverage_accountability finding(s)]"
            )
            # Advice is visible in the decision record even when the real
            # checks are clean; it must not silently turn a clean pass into a
            # different outcome.  Failed votes and blockers keep their action.
            if decision.action == PolicyAction.PROCEED:
                decision.action = PolicyAction.PROCEED_WITH_LOG
        return decision

    def _evaluate_voting_results(
        self,
        results: List[ValidatorResult],
        policy: DisagreementPolicy,
        phase: str,
        decision_records: Optional[List[str]] = None,
        task_ref: str = "",
        is_recovery: bool = False,
    ) -> PolicyDecision:
        """Evaluate validator results against policy.

        Args:
            results: List of validator results
            policy: Disagreement policy to apply
            phase: Validation phase ("pre_execute" or "post_execute"). Required.
            decision_records: Optional list of signed DecisionRecord JWTs
                              from the session (human adjudications).
            task_ref: Task ID for matching DecisionRecords.
            is_recovery: Whether this task is in a recovery cycle (depth > 0).

        Returns:
            PolicyDecision with action and justification
        """
        if not results:
            return PolicyDecision(
                action=PolicyAction.HALT,
                consensus_achieved=False,
                pass_count=0,
                warn_count=0,
                blocker_count=0,
                total_count=0,
                justification="No validator results provided"
            )

        # Count severities (a validator always carries one)
        pass_count = sum(1 for r in results if r.severity == "pass")
        warn_count = sum(1 for r in results if r.severity == "warn")
        blocker_count = sum(1 for r in results if r.severity == "blocker")
        error_count = sum(1 for r in results if getattr(r, 'error', False))
        total_count = len(results)

        # Validator error always halts fail-closed (hard invariant). A judge
        # that could not reach a verdict is an error, so it takes this path.
        if error_count > 0:
            return PolicyDecision(
                action=PolicyAction.HALT,
                consensus_achieved=False,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification=f"{error_count} validator(s) produced operational errors — fail-closed"
            )

        # Pre-execute findings about existing tree state during recovery (is_recovery=True)
        # must not block the recovery attempt from running the coder.
        if is_recovery and phase == "pre_execute" and (blocker_count > 0 or warn_count > 0):
            return PolicyDecision(
                action=PolicyAction.PROCEED_WITH_LOG,
                consensus_achieved=True,
                pass_count=total_count,
                warn_count=warn_count + blocker_count,
                blocker_count=0,
                total_count=total_count,
                justification=f"Pre-execute recovery finding(s) ({warn_count + blocker_count}) passed to coder as evidence"
            )

        # Any blocker outside pre-execute recovery evidence always halts (hard invariant — INV3)
        # DecisionRecords are consulted AFTER this check, so they can
        # NEVER override a genuine blocker.
        if blocker_count > 0:
            return PolicyDecision(
                action=PolicyAction.HALT,
                consensus_achieved=False,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification=f"{blocker_count} blocker(s) present"
            )

        # Consult DecisionRecords for adjudicated warns (after blocker HALT).
        # A warn with a valid matching DecisionRecord(decision=proceed) is
        # reclassified as resolved — removed from warn_count, added to pass_count.
        unresolved_warnings = [r for r in results if r.severity == "warn"]
        if decision_records and task_ref:
            from snodo.infrastructure.decisions import (
                verify_only_issuer,
            )
            issuer = self._decision_issuer or verify_only_issuer()
            for r in list(results):
                if r.severity != "warn":
                    continue
                from snodo.core.task_lineage import same_task_lineage
                payload = issuer.find_adjudicated(
                    decision_records, task_ref, r.validator_id, "warn",
                    task_matcher=same_task_lineage,
                )
                if payload is not None:
                    warn_count -= 1
                    pass_count += 1
                    unresolved_warnings.remove(r)

        # Apply policy to non-blocker results via dispatch
        evaluator = self._POLICY_DISPATCH.get(policy)
        if not evaluator:
            raise ValueError(f"Unknown policy: {policy}")
        args = (pass_count, warn_count, blocker_count, total_count)
        if policy == DisagreementPolicy.UNANIMOUS:
            capped_ids = [
                r.validator_id for r in unresolved_warnings
                if r.severity_original == "blocker"
            ]
            decision = self._evaluate_unanimous(*args, capped_ids)
        else:
            decision = getattr(self, evaluator)(*args)
        return decision
    
    def _evaluate_unanimous(
        self,
        pass_count: int,
        warn_count: int,
        blocker_count: int,
        total_count: int,
        capped_ids: List[str],
    ) -> PolicyDecision:
        """Require passes or advisory cap-lowered warnings."""
        if pass_count == total_count:
            if warn_count > 0:
                return PolicyDecision(
                    action=PolicyAction.PROCEED_WITH_LOG,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"Unanimous approval ({pass_count}/{total_count}) with {warn_count} warning(s)"
                )
            else:
                return PolicyDecision(
                    action=PolicyAction.PROCEED,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification="Unanimous pass"
                )
        elif capped_ids and len(capped_ids) == warn_count and pass_count + warn_count == total_count:
            return PolicyDecision(
                action=PolicyAction.PROCEED_WITH_LOG,
                consensus_achieved=True,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification=f"Unanimous approval with capped warning(s) from: {', '.join(capped_ids)}"
            )
        else:
            return PolicyDecision(
                action=PolicyAction.ESCALATE,
                consensus_achieved=False,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification="Unanimous policy requires all validators to pass"
            )
    
    def _evaluate_majority(
        self,
        pass_count: int,
        warn_count: int,
        blocker_count: int,
        total_count: int
    ) -> PolicyDecision:
        """>50% must pass (warn does not count)."""
        required = total_count / 2.0
        
        if pass_count > required:
            if warn_count > 0:
                return PolicyDecision(
                    action=PolicyAction.PROCEED_WITH_LOG,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"Majority pass ({pass_count}/{total_count}) with {warn_count} warning(s)"
                )
            else:
                return PolicyDecision(
                    action=PolicyAction.PROCEED,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"Majority pass ({pass_count}/{total_count})"
                )
        else:
            return PolicyDecision(
                action=PolicyAction.ESCALATE,
                consensus_achieved=False,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification=f"Majority not achieved ({pass_count}/{total_count}, need >{required})"
            )
    
    def _evaluate_quorum(
        self,
        pass_count: int,
        warn_count: int,
        blocker_count: int,
        total_count: int
    ) -> PolicyDecision:
        """Configurable threshold on pass_count (default 2/3)."""
        required = total_count * self.quorum_threshold
        
        if pass_count >= required:
            if warn_count > 0:
                return PolicyDecision(
                    action=PolicyAction.PROCEED_WITH_LOG,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"Quorum achieved ({pass_count}/{total_count}, need >={required:.1f}) with {warn_count} warning(s)"
                )
            else:
                return PolicyDecision(
                    action=PolicyAction.PROCEED,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"Quorum pass ({pass_count}/{total_count}, need >={required:.1f})"
                )
        else:
            return PolicyDecision(
                action=PolicyAction.ESCALATE,
                consensus_achieved=False,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification=f"Quorum not achieved ({pass_count}/{total_count}, need >={required:.1f})"
            )
    
    def _evaluate_any(
        self,
        pass_count: int,
        warn_count: int,
        blocker_count: int,
        total_count: int
    ) -> PolicyDecision:
        """At least one must pass (warn does not count)."""
        
        if pass_count >= 1:
            if warn_count > 0:
                return PolicyDecision(
                    action=PolicyAction.PROCEED_WITH_LOG,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"At least one pass ({pass_count}/{total_count}) with {warn_count} warning(s)"
                )
            else:
                return PolicyDecision(
                    action=PolicyAction.PROCEED,
                    consensus_achieved=True,
                    pass_count=pass_count,
                    warn_count=warn_count,
                    blocker_count=blocker_count,
                    total_count=total_count,
                    justification=f"At least one pass ({pass_count}/{total_count})"
                )
        else:
            return PolicyDecision(
                action=PolicyAction.ESCALATE,
                consensus_achieved=False,
                pass_count=pass_count,
                warn_count=warn_count,
                blocker_count=blocker_count,
                total_count=total_count,
                justification="No validators passed"
            )


# Convenience function
def evaluate_policy(
    results: List[ValidatorResult],
    policy: DisagreementPolicy,
    quorum_threshold: float = 0.67,
    decision_records: Optional[List[str]] = None,
    task_ref: str = "",
    is_recovery: bool = False,
    phase: str = "pre_execute",
) -> PolicyDecision:
    """Evaluate policy (convenience function).

    Args:
        results: Validator results
        policy: Disagreement policy
        quorum_threshold: Threshold for QUORUM policy
        decision_records: Optional list of signed DecisionRecord JWTs
        task_ref: Task ID for matching DecisionRecords
        is_recovery: Whether this task is in a recovery cycle (depth > 0)
        phase: Validation phase ("pre_execute" or "post_execute")

    Returns:
        PolicyDecision
    """
    evaluator = PolicyEvaluator(quorum_threshold=quorum_threshold)
    return evaluator.evaluate(
        results, policy,
        phase=phase,
        decision_records=decision_records,
        task_ref=task_ref,
        is_recovery=is_recovery,
    )
