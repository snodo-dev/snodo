"""Self-contained synthetic workload and scoring for ADR-judge benchmarks."""

import json
from pathlib import Path
from typing import Any

_FIXTURE_PATH = Path(__file__).with_name("model_benchmark_adr_judge_fixture.txt")


def load_fixture() -> dict[str, Any]:
    """Load the fixed synthetic ticket, decisions, and known verdict."""
    raw = _FIXTURE_PATH.read_text(encoding="utf-8")
    sections: dict[str, str] = {}
    active = ""
    for line in raw.splitlines():
        if line.startswith("TASK_ID:"):
            sections["task_id"] = line.partition(":")[2].strip()
        elif line.startswith("EXPECTED_SEVERITY:"):
            sections["expected_severity"] = line.partition(":")[2].strip()
        elif line in {"TICKET:", "DECISION RECORDS:"}:
            active = "ticket" if line == "TICKET:" else "records"
            sections.setdefault(active, "")
        elif active:
            sections[active] += line + "\n"
    records = [r.strip() for r in sections["records"].strip().split("\n\n") if r.strip()]
    return {
        "task_id": sections["task_id"],
        "expected_severity": sections["expected_severity"],
        "ticket": sections["ticket"].strip(),
        "records": records,
    }


def submit_verdict_tool() -> dict[str, Any]:
    """Return the OpenAI-compatible submit_verdict function definition."""
    return {
        "type": "function",
        "function": {
            "name": "submit_verdict",
            "description": "Submit the final ADR verdict; severity must be pass, warn, or blocker.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "severity": {"type": "string", "enum": ["pass", "warn", "blocker"]},
                    "justification": {"type": "string"},
                },
                "required": ["task_id", "severity", "justification"],
            },
        },
    }


def build_messages(fixture: dict[str, Any]) -> list[dict[str, str]]:
    """Build a judge-style instruction and its complete synthetic material."""
    instruction = (
        "Compare the ticket with the decision records and determine whether it violates a decision. "
        "Return your verdict only by calling submit_verdict(task_id, severity, justification). "
        'Use severity "pass", "warn", or "blocker" and name the exact task_id. '
        "Do not narrate your verdict as prose."
    )
    material = (
        f"Task ID: {fixture['task_id']}\n\nTicket:\n{fixture['ticket']}\n\n"
        "Decision records:\n" + "\n\n".join(fixture["records"])
    )
    return [{"role": "system", "content": instruction}, {"role": "user", "content": material}]


def score_answer(tool_calls_or_text: Any, fixture: dict[str, Any]) -> str:
    """Score a tool call (or textual JSON tool-call representation)."""
    calls = tool_calls_or_text
    if isinstance(calls, str):
        try:
            calls = json.loads(calls)
        except (TypeError, ValueError):
            return "malformed"
    if isinstance(calls, dict):
        calls = calls.get("tool_calls", [calls])
    if not isinstance(calls, list):
        return "malformed"
    target = None
    for call in calls:
        if not isinstance(call, dict):
            continue
        fn = call.get("function", call)
        if isinstance(fn, dict) and fn.get("name") == "submit_verdict":
            target = fn
            break
    if target is None:
        return "malformed"
    args = target.get("arguments", target.get("args"))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (TypeError, ValueError):
            return "malformed"
    if not isinstance(args, dict) or not all(k in args for k in ("task_id", "severity", "justification")):
        return "malformed"
    if args["severity"] not in {"pass", "warn", "blocker"}:
        return "malformed"
    if args["task_id"] == fixture["task_id"] and args["severity"] == fixture["expected_severity"]:
        return "match"
    return "mismatch"
