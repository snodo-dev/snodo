"""Benchmark several models in one run, one model after another or together."""

import copy
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from snodo.cli.commands.models_benchmark_multi_json import (
    multi_exit_code, multi_json_payload,
)
from snodo.cli.commands.models_benchmark_plain import collect_plain_sample
from snodo.cli.commands.models_benchmark_sessions import SessionSlots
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


def _announce(models, sizes, runs, sessions=1, mixed=False):
    count = len(models)
    if sizes:
        word = "size" if len(sizes) == 1 else "sizes"
        per_model = 2 * len(sizes) * sessions
        total = per_model * count
        line = (f"About to benchmark {count} models across {len(sizes)} "
                f"context {word} ({total} calls)")
    else:
        if sessions == 1 and not mixed:
            per_model = total = count
        else:
            per_model = sessions
            total = per_model * count
        line = (f"About to benchmark {count} models with one fixed prompt "
                f"({total} calls)")
    if sessions > 1 or mixed:
        noun = "session" if sessions == 1 else "sessions"
        note = f" Running {sessions} {noun} per model"
        if mixed:
            note += (
                f"; all models run together under one shared limit of {sessions}"
            )
        line += "." + note + "."
    else:
        line += "."
    print(line)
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


class _SlotCoordinator:
    """Share slots fairly across models while they still have work left."""

    def __init__(self, slots, model_count):
        self.slots = slots
        self.remaining = model_count
        self.active = {}
        self.condition = threading.Condition()

    def _cap(self):
        return max(1, self.slots.limit - (self.remaining - 1))

    def acquire(self, key):
        with self.condition:
            while self.active.get(key, 0) >= self._cap():
                self.condition.wait()
            self.active[key] = self.active.get(key, 0) + 1

    def release(self, key):
        with self.condition:
            self.active[key] -= 1
            self.condition.notify_all()

    def model_done(self):
        with self.condition:
            self.remaining = max(1, self.remaining - 1)
            self.condition.notify_all()


class _ModelSlots:
    """A model's view of the shared slots, bounded so other models can run."""

    def __init__(self, coordinator, key):
        self._coordinator = coordinator
        self._key = key

    @property
    def limit(self):
        return self._coordinator.slots.limit

    @contextmanager
    def slot(self):
        self._coordinator.acquire(self._key)
        try:
            with self._coordinator.slots.slot():
                yield
        finally:
            self._coordinator.release(self._key)


class _WholeLineStderr:
    """Serialize writes to stderr so concurrent workers keep whole lines."""

    def __init__(self, stream):
        self._stream = stream
        self._lock = threading.Lock()
        self._pending = {}

    def write(self, text):
        key = threading.get_ident()
        buffer = self._pending.get(key, "") + text
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            with self._lock:
                self._stream.write(line + "\n")
                self._stream.flush()
        self._pending[key] = buffer
        return len(text)

    def flush(self):
        with self._lock:
            self._stream.flush()

    def drain(self):
        with self._lock:
            for buffer in self._pending.values():
                if buffer:
                    self._stream.write(buffer)
            self._pending.clear()
            self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _collect_model(model, prompt, sizes, runs, workload, call, on_row,
                   sessions, slots):
    try:
        if sizes:
            results, samples, used = collect_context_samples(
                model, prompt, sizes, runs, workload, call,
                on_row=on_row, sessions=sessions, slots=slots,
            )
            attempted, used = 2 * len(sizes) * sessions, used or prompt
        else:
            results, samples = collect_plain_sample(
                model, prompt, call, on_row=on_row, sessions=sessions, slots=slots,
            )
            used, attempted = prompt, sessions
    except Exception as exc:
        print(f"Benchmark failed for {model}: {exc}", file=sys.stderr)
        results, samples = [], [{"run": 1, "ok": False, "error": str(exc)}]
        used = prompt
        attempted = (2 * len(sizes) if sizes else 1) * sessions
    return results, (model, used, samples, attempted)


def _run_mixed(resolved, prompt, sizes, runs, workload, call, table, sessions,
               slots):
    entries = [None] * len(resolved)
    coordinator = _SlotCoordinator(slots, len(resolved))
    on_row = table.print_row if table is not None else None
    original_stderr = sys.stderr
    stderr = _WholeLineStderr(original_stderr)
    sys.stderr = stderr
    try:
        def work(index, model):
            view = _ModelSlots(coordinator, index)
            try:
                results, entry = _collect_model(
                    model, prompt, sizes, runs, workload, call, on_row,
                    sessions, view,
                )
            finally:
                coordinator.model_done()
            entries[index] = (bool(results), entry)

        with ThreadPoolExecutor(max_workers=len(resolved)) as executor:
            futures = [
                executor.submit(work, index, model)
                for index, model in enumerate(resolved)
            ]
            for future in futures:
                future.result()
    finally:
        stderr.drain()
        sys.stderr = original_stderr
    return entries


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
    sessions = getattr(args, "parallel_sessions", 1)
    mixed = bool(getattr(args, "mixed_sessions", False))
    slots = SessionSlots(sessions)
    table = None
    if not json_mode:
        _announce(resolved, sizes, runs, sessions=sessions, mixed=mixed)
        table = BenchmarkTable(models=resolved, sessions=sessions)
        table.print_header()
    if mixed:
        outcomes = _run_mixed(
            resolved, prompt, sizes, runs, "default", call, table, sessions, slots
        )
    else:
        outcome_list = []
        for model in resolved:
            on_row = table.print_row if table is not None else None
            results, entry = _collect_model(
                model, prompt, sizes, runs, "default", call, on_row,
                sessions, slots,
            )
            outcome_list.append((bool(results), entry))
        outcomes = outcome_list
    succeeded = any(ok for ok, _ in outcomes)
    entries = [entry for _, entry in outcomes]
    return _emit(entries) if json_mode else (0 if succeeded else 1)
