"""Generate the shared @snodo/guard policy conformance fixture."""

import json
from pathlib import Path

from snodo.compiler.models import DisagreementPolicy
from snodo.core.interfaces import ValidatorResult
from snodo.engine.policy import PolicyEvaluator


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "tests/fixtures/guard/policy_conformance.json"


def _results(severities: list[str], *, error_at: int | None = None) -> list[dict]:
    return [
        {"severity": severity, "error": index == error_at}
        for index, severity in enumerate(severities)
    ]


def build_cases() -> list[dict]:
    cases = []
    standard = {
        "all_pass": _results(["pass", "pass", "pass"]),
        "mixed_pass_warn": _results(["pass", "warn", "pass"]),
        "blocker": _results(["pass", "blocker", "pass"]),
        "errored_validator": _results(["pass", "blocker"], error_at=1),
        "single_pass": _results(["pass"]),
        "single_warn": _results(["warn"]),
        "empty": [],
    }
    for policy in DisagreementPolicy:
        for name, results in standard.items():
            cases.append(_case(policy, name, results))
    cases.extend([
        _case(DisagreementPolicy.QUORUM, "quorum_at_threshold", _results(["pass", "pass", "warn"]), 2 / 3),
        _case(DisagreementPolicy.QUORUM, "quorum_below_threshold", _results(["pass", "warn", "warn"]), 2 / 3),
    ])
    return cases


def _case(policy: DisagreementPolicy, name: str, inputs: list[dict], threshold: float | None = None) -> dict:
    policy_value = policy.value
    evaluator = PolicyEvaluator(quorum_threshold=threshold if threshold is not None else 0.67)
    results = [
        ValidatorResult(
            validator_id=f"validator-{index + 1}", severity=item["severity"],
            error=item["error"], justification="fixture input",
        )
        for index, item in enumerate(inputs)
    ]
    decision = evaluator.evaluate(results, policy, phase="post_execute")
    case = {
        "name": f"{policy_value}_{name}",
        "policy": policy_value,
        "phase": "post_execute",
        "results": inputs,
        "expected": {
            "action": decision.action.value,
            "consensus_achieved": decision.consensus_achieved,
            "pass_count": decision.pass_count,
            "warn_count": decision.warn_count,
            "blocker_count": decision.blocker_count,
            "total_count": decision.total_count,
        },
    }
    if threshold is not None:
        case["quorum_threshold"] = threshold
    return case


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(build_cases(), indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
