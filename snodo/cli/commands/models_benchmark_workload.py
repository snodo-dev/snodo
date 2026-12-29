"""Workload selection helpers for model benchmarks."""

import hashlib
from pathlib import Path

from snodo.cli.commands.models_benchmark_adr_judge import (
    build_messages, load_fixture, score_answer, submit_verdict_tool,
)

WORKLOADS = ("default", "adr-judge")
_FIXTURE_PATH = Path(__file__).with_name("model_benchmark_adr_judge_fixture.txt")
_WORKLOAD_DESCRIPTIONS = {
    "adr-judge": "judge a ticket against decision records",
}


def prompt_details(workload: str, prompt: str, request=None) -> dict | None:
    """Describe the prompt actually sent for a scored workload."""
    if workload != "adr-judge":
        return None
    messages = request[0] if request is not None else workload_request(workload, prompt)[0]
    text = "\n\n".join(message["content"] for message in messages)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    description = _WORKLOAD_DESCRIPTIONS[workload]
    return {
        "workload": workload,
        "description": description,
        "file": str(_FIXTURE_PATH),
        "chars": len(text),
        "sha256": digest,
        "text": text,
        "identity": f"{description!r} ({len(text)} chars, sha256:{digest[:12]})",
    }


def workload_request(workload: str, prompt: str, context_tokens: int = 0) -> tuple[list[dict], list | None, dict | None]:
    """Return messages, optional tools, and scoring fixture for a workload."""
    if context_tokens < 0:
        raise ValueError("--context-tokens must be non-negative")
    filler = ("context " * context_tokens).strip()
    if workload == "default":
        return [{"role": "user", "content": (filler + "\n\n" if filler else "") + prompt}], None, None
    if workload != "adr-judge":
        raise ValueError(f"Unknown workload {workload!r}; allowed values: {', '.join(WORKLOADS)}")
    fixture = load_fixture()
    messages = build_messages(fixture)
    if filler:
        messages[-1]["content"] = filler + "\n\n" + messages[-1]["content"]
    return messages, [submit_verdict_tool()], fixture


def verdict(result: dict, fixture: dict | None) -> str | None:
    if fixture is None:
        return None
    if result.get("error"):
        return str(result["error"])
    return score_answer(result.get("tool_calls", []), fixture)


def workload_error(workload: str) -> str | None:
    return None if workload in WORKLOADS else f"Unknown workload {workload!r}; allowed values: {', '.join(WORKLOADS)}"


def prepare_benchmark(workload: str, prompt: str, context_tokens: int, runs: int):
    """Build the request and resolve actual calls, including cold/warm pairs."""
    return workload_request(workload, prompt, context_tokens), (2 if context_tokens else runs)


def print_verdicts(workload: str, results: list[dict], single: bool) -> None:
    """Print ADR-judge scores without changing the timing report format."""
    if workload != "adr-judge":
        return
    if single:
        print(f"  verdict      {results[0].get('verdict', 'n/a')}")
    else:
        for number, result in enumerate(results, 1):
            print(f"  verdict run {number} {result.get('verdict', 'n/a')}")
    print("  verdict match means: the model gave the expected verdict")


def reject_unknown_workload(workload: str) -> bool:
    """Report unsupported workload names; return whether the command should stop."""
    import sys
    error = workload_error(workload)
    if error:
        print(error, file=sys.stderr)
        return True
    return False
