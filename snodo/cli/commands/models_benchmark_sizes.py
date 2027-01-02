"""Run cold and cache-warm benchmarks for one or more context sizes."""

import sys

from snodo.cli.commands import models_benchmark_context
from snodo.cli.commands.models_benchmark_aggregate import aggregate_sessions
from snodo.cli.commands.models_benchmark_sessions import SessionSlots, run_sessions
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


def _call_once(model, prompt, workload, request, call):
    if workload != "default":
        return call(model, prompt, request=request)
    return call(model, prompt)


def _aggregated_row(model, aggregated):
    return {
        **models_benchmark_context.context_result_row(aggregated),
        "model": model,
        "sessions": aggregated["sessions"],
        "sessions_ok": aggregated["sessions_ok"],
        "total_tok_per_sec": aggregated["total_tok_per_sec"],
    }


def _record_result(result, number, session, sessions, tags, request, results, samples):
    outcome = verdict(result, request[2])
    if outcome is not None:
        result["verdict"] = outcome
    result.update(tags)
    results.append(result)
    sample = {"run": number, "ok": True, **result}
    if sessions > 1:
        sample["session"] = session
        sample["sessions"] = sessions
    samples.append(sample)


def _record_failure(exc_message, number, total, size, session, sessions, samples):
    sample = {
        "run": number,
        "ok": False,
        "error": exc_message,
        "context_tokens": size,
    }
    if sessions > 1:
        sample["session"] = session
        sample["sessions"] = sessions
        print(
            f"Benchmark run {number}/{total} failed for session {session}: {exc_message}",
            file=sys.stderr,
        )
    else:
        print(f"Benchmark run {number}/{total} failed: {exc_message}", file=sys.stderr)
    samples.append(sample)


def collect_context_samples(
    model,
    prompt,
    sizes,
    runs,
    workload,
    call,
    on_row=None,
    sessions=1,
    slots=None,
):
    """Run each size in order, continuing after individual call failures."""
    if not isinstance(sessions, int) or isinstance(sessions, bool) or sessions < 1:
        raise ValueError(f"sessions must be at least 1, got {sessions!r}")
    ordered_sizes = sorted(set(sizes))
    total = 2 * len(ordered_sizes) * sessions
    results, samples = [], []
    first_prompt = None
    if sessions > 1 and slots is None:
        slots = SessionSlots(sessions)
    for size in ordered_sizes:
        prefixes = [
            models_benchmark_context.make_cold_prefix(model, size)
            for _ in range(sessions)
        ]
        sized_prompts = [prefix + prompt for prefix in prefixes]
        sized_prompt = sized_prompts[0]
        request, count = prepare_benchmark(workload, sized_prompt, size, runs)
        if workload != "default":
            messages, tools, fixture = request
            filler = ("context " * size).strip() + "\n\n"
            requests = []
            # Replace a short span of the original filler with the marker,
            # rather than changing the scored task or adding a second prefix.
            for prefix in prefixes:
                marker = prefix.split(". ", 1)[0]
                content = marker + " " + ("context " * (size - 16))
                content += "\n\n" + messages[-1]["content"].removeprefix(filler)
                requests.append(
                    (
                        [*messages[:-1], {**messages[-1], "content": content}],
                        tools,
                        fixture,
                    )
                )
        else:
            requests = [request] * sessions
        request = requests[0]
        if first_prompt is None:
            first_prompt = sized_prompt
        for index in range(count):
            phase = "cold" if index == 0 else "cache-warm"
            tags = {"context_tokens": size, "context_pass": phase}
            if sessions == 1:
                number = len(samples) + 1
                try:
                    if slots is not None:
                        with slots.slot():
                            result = _call_once(
                                model, sized_prompt, workload, request, call
                            )
                    else:
                        result = _call_once(
                            model, sized_prompt, workload, request, call
                        )
                except Exception as exc:
                    _record_failure(
                        str(exc), number, total, size, None, sessions, samples
                    )
                else:
                    _record_result(
                        result, number, None, sessions, tags, request, results, samples
                    )
                    if on_row is not None:
                        on_row(
                            {
                                **models_benchmark_context.context_result_row(result),
                                "model": model,
                            }
                        )
                continue

            def invoke(session):
                return _call_once(
                    model, sized_prompts[session - 1], workload,
                    requests[session - 1], call,
                )

            pass_results = []
            outcomes = run_sessions(slots, sessions, invoke)
            for session, outcome in enumerate(outcomes, start=1):
                number = len(samples) + 1
                if outcome.ok:
                    result = outcome.value
                    _record_result(
                        result,
                        number,
                        session,
                        sessions,
                        tags,
                        request,
                        results,
                        samples,
                    )
                    pass_results.append(result)
                else:
                    message = outcome.error if outcome.error is not None else ""
                    _record_failure(
                        message, number, total, size, session, sessions, samples
                    )
            aggregated = aggregate_sessions(pass_results, sessions)
            if aggregated is not None and on_row is not None:
                on_row(_aggregated_row(model, aggregated))
    return results, samples, first_prompt


def run_context_sizes(
    model,
    prompt,
    sizes,
    runs,
    workload,
    json_mode,
    call,
    sessions=1,
    slots=None,
):
    """Run each size in order, continuing after individual call failures."""
    ordered_sizes = sorted(set(sizes))
    total = 2 * len(ordered_sizes) * sessions
    if runs > 1 and not json_mode:
        print(
            "Long-context benchmark makes two calls (one cold and one cache-warm); "
            "--benchmark-runs is ignored.",
            file=sys.stderr,
        )
    table = None if json_mode else BenchmarkTable(sessions=sessions)
    if not json_mode and ordered_sizes:
        sized_prompt = (
            models_benchmark_context.make_context_prefix(model, ordered_sizes[0])
            + prompt
        )
        if len(ordered_sizes) == 1:
            _print_benchmark_intent(model, sized_prompt, total)
            print(
                f"  context: approximately {ordered_sizes[0]:,} tokens; each route runs cold then cache-warm"
            )
        else:
            from snodo.cli.commands.models_benchmark_wording import (
                benchmark_cost_message,
            )

            print(
                f"About to benchmark one model across {len(ordered_sizes)} context sizes ({total} calls)."
            )
            print(f"  model:  {model}")
            print(f"  {benchmark_cost_message(model, total)}")
            print(
                f"  context: {len(ordered_sizes)} sizes; each route runs cold then cache-warm ({total} calls)"
            )
        print(f"Benchmark result: {model}")
        table.print_header()

    def on_row(row):
        if table is not None:
            table.print_row(row)

    results, samples, first_prompt = collect_context_samples(
        model,
        prompt,
        ordered_sizes,
        runs,
        workload,
        call,
        on_row=on_row,
        sessions=sessions,
        slots=slots,
    )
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
                model,
                first_prompt,
                samples,
                runs * sessions if len(ordered_sizes) == 1 else total,
            )
        )
    print_verdicts(workload, results, False)
    return 0
