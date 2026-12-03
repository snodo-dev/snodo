"""Keep Python policy behavior aligned with the generated guard fixture."""

import json
from pathlib import Path

from snodo.compiler.models import DisagreementPolicy
from snodo.core.interfaces import ValidatorResult
from snodo.engine.policy import PolicyEvaluator
from scripts.gen_guard_fixtures import build_cases


FIXTURE = Path(__file__).parents[1] / "fixtures/guard/policy_conformance.json"


def _replay(case: dict) -> dict:
    results = [
        ValidatorResult(
            validator_id=f"validator-{index + 1}",
            severity=item["severity"],
            error=item["error"],
            justification="fixture input",
        )
        for index, item in enumerate(case["results"])
    ]
    evaluator = PolicyEvaluator(quorum_threshold=case.get("quorum_threshold", 0.67))
    decision = evaluator.evaluate(
        results, DisagreementPolicy(case["policy"]), phase=case["phase"]
    )
    return {
        "action": decision.action.value,
        "consensus_achieved": decision.consensus_achieved,
        "pass_count": decision.pass_count,
        "warn_count": decision.warn_count,
        "blocker_count": decision.blocker_count,
        "total_count": decision.total_count,
    }


def test_policy_fixture_replays_against_evaluator() -> None:
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for case in cases:
        assert _replay(case) == case["expected"], case["name"]


def test_policy_fixture_has_no_generator_drift() -> None:
    committed = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert committed == build_cases()
