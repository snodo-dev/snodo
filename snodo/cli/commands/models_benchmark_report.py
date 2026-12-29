"""Machine-readable model benchmark report assembly."""

import hashlib
import statistics
from pathlib import Path
from typing import Optional

from snodo.cli.commands.models_benchmark_table import print_benchmark_table
from snodo.cli.commands.models_support import _benchmark_sessions_count


def benchmark_json_payload(
    model: str,
    prompt: str,
    samples: list,
    attempted_runs: int,
    prompt_path: Path,
    *,
    workload: str = "default",
    request=None,
) -> dict:
    """Build the stable machine payload and aggregate successful measurements."""
    from snodo.cli.commands.models_benchmark_workload import prompt_details

    details = prompt_details(workload, prompt, request)
    sent_prompt = details["text"] if details else prompt
    prompt_file = details["file"] if details else str(prompt_path)
    successful = [sample for sample in samples if sample.get("ok")]

    def distribution(key: str) -> Optional[dict]:
        values = [sample[key] for sample in successful if sample.get(key) is not None]
        if not values:
            return None
        return {"median": statistics.median(values), "mean": statistics.mean(values)}

    from snodo.version import __version__

    payload = {
        "schema": "snodo.models-benchmark.v1",
        "ok": bool(successful),
        "model": model,
        "snodo_version": __version__,
        "prompt": {
            "file": prompt_file,
            "chars": len(sent_prompt),
            "sha256": hashlib.sha256(sent_prompt.encode("utf-8")).hexdigest(),
        },
        "attempted_runs": attempted_runs,
        "succeeded_runs": len(successful),
        "samples": samples,
        "statistics": {
            "time_to_first_token": distribution("time_to_first_token"),
            "decode_tok_per_sec": distribution("decode_tok_per_sec"),
            "overall_tok_per_sec": distribution("overall_tok_per_sec"),
        },
    }
    sessions = _benchmark_sessions_count(samples)
    if sessions is not None:
        payload["sessions"] = sessions
    return payload


def print_benchmark_report(
    model: str,
    prompt: str,
    result: dict,
    prompt_identity,
    prompt_path: Path,
    *,
    workload: str = "default",
    request=None,
) -> None:
    """Print one benchmark's counts, timing, and throughput."""
    from snodo.cli.commands.models_benchmark_workload import prompt_details

    details = prompt_details(workload, prompt, request)
    ttft = result["time_to_first_token"]
    print(f"Benchmark result: {model}")
    if details:
        print(f"  workload     {details['workload']} — {details['description']}")
        print(f"  prompt       {details['identity']}")
        print(f"  prompt file  {details['file']}")
    else:
        print(f"  prompt       {prompt_identity(prompt)}")
        print(f"  prompt file  {prompt_path}")
    print(f"  tokens       prompt {result['prompt_tokens']} / output {result['output_tokens']}  ({result['counts_basis']})")
    if result.get("reasoning_tokens") is not None:
        print(f"  output split reasoning {result['reasoning_tokens']} / answer {result['answer_tokens']} tokens")
    print_benchmark_table([{**result, "context_tokens": result["prompt_tokens"], "cache": None}])
    answer_ttft = result.get("time_to_first_answer_token")
    if answer_ttft is not None and answer_ttft != ttft:
        print(f"               visible answer began {answer_ttft:.2f}s")
