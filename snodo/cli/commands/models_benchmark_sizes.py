"""Run cold and cache-warm benchmarks for one or more context sizes."""

import sys

from snodo.cli.commands import models_benchmark_context
from snodo.cli.commands.models_benchmark_table import BenchmarkTable
from snodo.cli.commands.models_benchmark_workload import (
    prepare_benchmark,
    print_verdicts,
    verdict,
)
from snodo.cli.commands.models_support import (
    _benchmark_json_payload,
    _print_benchmark_intent,
)


def normalize_context_sizes(value):
    """Validate all sizes before making calls and return them in run order."""
    sizes = [] if value is None else [value] if isinstance(value, int) else value
    if any(not 1000 <= size <= 1000000 for size in sizes):
        raise ValueError("--context-tokens must be between 1,000 and 1,000,000.")
    return sorted(set(sizes))


def run_context_sizes(model, prompt, sizes, runs, workload, json_mode, call):
    """Run each size in order, continuing after individual call failures."""
    total = 2 * len(sizes)
    if runs > 1 and not json_mode:
        print(
            "Long-context benchmark makes two calls (one cold and one cache-warm); "
            "--benchmark-runs is ignored.",
            file=sys.stderr,
        )
    results, samples = [], []
    first_prompt = None
    table = None if json_mode else BenchmarkTable()
    for size in sizes:
        sized_prompt = (
            models_benchmark_context.make_context_prefix(model, size) + prompt
        )
        request, count = prepare_benchmark(workload, sized_prompt, size, runs)
        if first_prompt is None:
            first_prompt = sized_prompt
            if not json_mode:
                if len(sizes) == 1:
                    _print_benchmark_intent(model, sized_prompt, total)
                    print(
                        f"  context: approximately {size:,} tokens; each route runs cold then cache-warm"
                    )
                else:
                    from snodo.cli.commands.models_benchmark_wording import (
                        benchmark_cost_message,
                    )

                    print(
                        f"About to benchmark one model across {len(sizes)} context sizes ({total} calls)."
                    )
                    print(f"  model:  {model}")
                    print(f"  {benchmark_cost_message(model, total)}")
                    print(
                        f"  context: {len(sizes)} sizes; each route runs cold then cache-warm ({total} calls)"
                    )
                print(f"Benchmark result: {model}")
                table.print_header()
        for index in range(count):
            number = len(samples) + 1
            tags = {
                "context_tokens": size,
                "context_pass": "cold" if index == 0 else "cache-warm",
            }
            try:
                result = (
                    call(model, sized_prompt, request=request)
                    if workload != "default"
                    else call(model, sized_prompt)
                )
                outcome = verdict(result, request[2])
                if outcome is not None:
                    result["verdict"] = outcome
                result.update(tags)
                results.append(result)
                samples.append({"run": number, "ok": True, **result})
            except Exception as exc:
                samples.append(
                    {
                        "run": number,
                        "ok": False,
                        "error": str(exc),
                        "context_tokens": size,
                    }
                )
                print(f"Benchmark run {number}/{total} failed: {exc}", file=sys.stderr)
            else:
                if table is not None:
                    table.print_row(models_benchmark_context.context_result_row(result))
    if not results:
        if json_mode:
            from snodo.cli.json_output import emit_json

            emit_json(
                _benchmark_json_payload(model, first_prompt, samples, total),
                exit_code=1,
            )
        print(f"All {total} benchmark run(s) failed.", file=sys.stderr)
        return 1
    if json_mode:
        from snodo.cli.json_output import emit_json

        return emit_json(
            _benchmark_json_payload(
                model, first_prompt, samples, runs if len(sizes) == 1 else total
            )
        )
    print_verdicts(workload, results, False)
    return 0
