"""Benchmark several models in one run, one model after another."""

import copy
import sys

from snodo.cli.commands.models_benchmark_multi_json import (
    multi_exit_code, multi_json_payload,
)
from snodo.cli.commands.models_benchmark_plain import collect_plain_sample
from snodo.cli.commands.models_benchmark_sizes import (
    collect_context_samples, normalize_context_sizes,
)
from snodo.cli.commands.models_benchmark_table import BenchmarkTable
from snodo.cli.commands.models_benchmark_wording import benchmark_cost_message

_FILTERS = ("id_contains", "max_output_cost", "min_output_cost",
            "max_input_cost", "min_context")


def select_benchmark_model(provider_name, args):
    """Resolve one model through the benchmark name helper."""
    from snodo.cli.commands import models_benchmark_name
    return models_benchmark_name.select_benchmark_model(provider_name, args)


def _fail(message, json_mode):
    if json_mode:
        from snodo.cli.json_output import emit_error
        return emit_error("models-benchmark", message, 1)
    print(message, file=sys.stderr)
    return 1


def _resolve(names, args):
    models = []
    for name in names:
        provider, _, model_id = name.partition("/")
        if not provider or not model_id:
            continue
        model_args = copy.copy(args)
        model_args.id = model_id
        for attr in _FILTERS:
            setattr(model_args, attr, None)
        try:
            model = select_benchmark_model(provider, model_args)
        except Exception as exc:
            print(f"Could not resolve {name}: {exc}", file=sys.stderr)
            continue
        if model:
            models.append(model)
    return models


def _announce(models, sizes, runs):
    count = len(models)
    if sizes:
        word = "size" if len(sizes) == 1 else "sizes"
        per_model = 2 * len(sizes)
        total = per_model * count
        print(f"About to benchmark {count} models across {len(sizes)} "
              f"context {word} ({total} calls).")
    else:
        per_model = total = count
        print(f"About to benchmark {count} models with one fixed prompt "
              f"({total} calls).")
    for model in models:
        print(f"  model:  {model}")
        print(f"  {benchmark_cost_message(model, per_model)}")
    if runs > 1:
        print("In a multi-model benchmark, --benchmark-runs is ignored.",
              file=sys.stderr)


def _emit(entries):
    from snodo.cli.json_output import emit_json, schema_name
    payload = {"schema": schema_name("models-benchmark"), **multi_json_payload(entries)}
    return emit_json(payload, exit_code=multi_exit_code(payload))


def run_multi_model_benchmark(args, names, prompt, call):
    """Benchmark named models in order and return the process exit code."""
    json_mode = bool(getattr(args, "json", False))
    if getattr(args, "benchmark_workload", "default") != "default":
        return _fail("--workload adr-judge supports one model.", json_mode)
    try:
        sizes = normalize_context_sizes(getattr(args, "context_tokens", None))
    except ValueError as exc:
        return _fail(str(exc), json_mode)
    resolved = _resolve(names, args)
    if not resolved:
        return _emit([]) if json_mode else 1
    runs = getattr(args, "benchmark_runs", 1) or 1
    table = None
    if not json_mode:
        _announce(resolved, sizes, runs)
        table = BenchmarkTable(models=resolved)
        table.print_header()
    entries, succeeded = [], False
    for model in resolved:
        on_row = table.print_row if table is not None else None
        try:
            if sizes:
                results, samples, used = collect_context_samples(
                    model, prompt, sizes, runs, "default", call, on_row=on_row
                )
                attempted, used = 2 * len(sizes), used or prompt
            else:
                results, samples = collect_plain_sample(
                    model, prompt, call, on_row=on_row
                )
                used, attempted = prompt, 1
        except Exception as exc:
            print(f"Benchmark failed for {model}: {exc}", file=sys.stderr)
            results, samples = [], [{"run": 1, "ok": False, "error": str(exc)}]
            used, attempted = prompt, 2 * len(sizes) if sizes else 1
        if results:
            succeeded = True
        entries.append((model, used, samples, attempted))
    return _emit(entries) if json_mode else (0 if succeeded else 1)
