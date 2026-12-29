"""Benchmark call and JSON payload helpers for ``snodo models``."""

import hashlib
import logging
import statistics
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from snodo.version import __version__

_logger = logging.getLogger(__name__)


def _run_benchmark_call(
    model: str,
    prompt: str,
    completion_fn: Optional[Any] = None,
    token_counter_fn: Optional[Any] = None,
    request: Optional[Any] = None,
) -> Dict[str, Any]:
    """Send the prompt once and measure what came back.

    Streaming is used so time to first token is observable. Two rates are
    returned on purpose: a model that streams fast after a slow start is a
    different proposition for a coder than for a validator, and a single figure
    would hide that. ``decode_tok_per_sec`` measures the stream after the first
    token; ``overall_tok_per_sec`` measures everything the caller waited for.

    Token counts prefer the provider's reported usage; when a provider reports
    none, a local tokenizer stands in and the basis says so, because dividing
    one provider's count by another's timing would be a comparison of
    accounting systems rather than of speed.
    """
    import litellm
    from snodo.config import ConfigManager

    if completion_fn is None:
        completion_fn = litellm.completion
    if token_counter_fn is None:
        token_counter_fn = litellm.token_counter

    litellm.drop_params = True
    litellm_model = ConfigManager.resolve_litellm_model(model)

    kwargs: Dict[str, Any] = {
        "model": litellm_model,
        "messages": request[0] if request is not None else [{"role": "user", "content": prompt}],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if request is not None and request[1]:
        kwargs["tools"] = request[1]
    api_key = ConfigManager().get_key_for_model(model)
    if api_key:
        kwargs["api_key"] = api_key
    api_base = ConfigManager.resolve_api_base(model)
    if api_base:
        kwargs["api_base"] = api_base
    extra_headers = ConfigManager.resolve_extra_headers(model)
    if extra_headers:
        kwargs["extra_headers"] = extra_headers

    start = time.perf_counter()
    ttft: Optional[float] = None
    answer_start: Optional[float] = None
    text_parts: list = []
    tool_calls: dict[int, dict[str, Any]] = {}
    usage: Any = None

    for chunk in completion_fn(**kwargs):
        content = None
        reasoning = None
        try:
            delta = chunk.choices[0].delta
            content = getattr(delta, "content", None)
            reasoning = getattr(delta, "reasoning_content", None)
            for call in getattr(delta, "tool_calls", None) or []:
                index = getattr(call, "index", 0)
                entry = tool_calls.setdefault(index, {"type": "function", "function": {"name": "", "arguments": ""}})
                function = getattr(call, "function", None)
                if function is not None:
                    entry["function"]["name"] += getattr(function, "name", None) or ""
                    entry["function"]["arguments"] += getattr(function, "arguments", None) or ""
        except (AttributeError, IndexError) as e:
            _logger.debug("Skipping chunk without a content delta: %s", e)
        if reasoning:
            if ttft is None:
                ttft = time.perf_counter() - start
        if content:
            if ttft is None:
                ttft = time.perf_counter() - start
            if answer_start is None:
                answer_start = time.perf_counter() - start
            text_parts.append(content)
        chunk_usage = getattr(chunk, "usage", None)
        if chunk_usage is not None:
            usage = chunk_usage
    wall = time.perf_counter() - start
    text = "".join(text_parts)

    output_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    reasoning_tokens: Optional[int] = None
    if usage is not None:
        ct = getattr(usage, "completion_tokens", None)
        if ct is None:
            ct = getattr(usage, "output_tokens", None)
        pt = getattr(usage, "prompt_tokens", None)
        if pt is None:
            pt = getattr(usage, "input_tokens", None)
        if isinstance(ct, int):
            output_tokens = ct
        if isinstance(pt, int):
            prompt_tokens = pt
        details = getattr(usage, "completion_tokens_details", None)
        rt = getattr(details, "reasoning_tokens", None)
        if isinstance(rt, int):
            reasoning_tokens = rt

    if output_tokens is not None:
        counts_basis = "provider-reported usage"
    else:
        output_tokens = int(token_counter_fn(model=litellm_model, text=text))
        counts_basis = "local tokenizer estimate (provider reported no usage)"
    if prompt_tokens is None:
        prompt_tokens = int(token_counter_fn(model=litellm_model, text=prompt))

    answer_tokens = (
        max(0, output_tokens - reasoning_tokens)
        if reasoning_tokens is not None
        else None
    )

    overall_rate = output_tokens / wall if wall > 0 and output_tokens else None
    decode_rate = None
    if ttft is not None and wall > ttft and output_tokens > 1:
        decode_rate = (output_tokens - 1) / (wall - ttft)

    result = {
        "output_tokens": output_tokens,
        "prompt_tokens": prompt_tokens,
        "counts_basis": counts_basis,
        "time_to_first_token": ttft,
        "time_to_first_answer_token": answer_start,
        "wall_seconds": wall,
        "reasoning_tokens": reasoning_tokens,
        "answer_tokens": answer_tokens,
        "decode_tok_per_sec": decode_rate,
        "overall_tok_per_sec": overall_rate,
    }
    if tool_calls:
        result["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]
    return result


def _benchmark_sessions_count(samples: list) -> Optional[int]:
    """Return the parallel session count carried by samples, if above one."""
    counts = [
        sample.get("sessions")
        for sample in samples
        if isinstance(sample.get("sessions"), int) and sample.get("sessions") > 1
    ]
    return max(counts) if counts else None


def _benchmark_json_payload(
    model: str,
    prompt: str,
    samples: list,
    attempted_runs: int,
    *,
    workload: str = "default",
    request: Optional[Any] = None,
) -> dict:
    """Build the stable machine payload without changing benchmark arithmetic."""
    from snodo.cli.commands.models_benchmark_workload import prompt_details

    details = prompt_details(workload, prompt, request)
    sent_prompt = details["text"] if details else prompt
    prompt_file = details["file"] if details else str(_BENCHMARK_PROMPT_PATH)
    successful = [sample for sample in samples if sample.get("ok")]

    def _distribution(key: str) -> Optional[dict]:
        values = [sample[key] for sample in successful if sample.get(key) is not None]
        if not values:
            return None
        return {"median": statistics.median(values), "mean": statistics.mean(values)}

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
            "time_to_first_token": _distribution("time_to_first_token"),
            "decode_tok_per_sec": _distribution("decode_tok_per_sec"),
            "overall_tok_per_sec": _distribution("overall_tok_per_sec"),
        },
    }
    sessions = _benchmark_sessions_count(samples)
    if sessions is not None:
        payload["sessions"] = sessions
    return payload


_BENCHMARK_PROMPT_PATH = Path(__file__).parent / "model_benchmark_prompt.txt"
_BENCHMARK_PROMPT_MARKER = "#--- benchmark prompt below this line ---"


def _load_benchmark_prompt() -> str:
    """Read the fixed benchmark prompt from the repository.

    Deliberately a filesystem read and not a literal: the prompt's identity is
    the file's content, and a benchmark whose prompt is assembled at runtime
    cannot be compared across runs. The file carries a comment header that
    records why changing it invalidates past numbers; the marker line separates
    that header from the prompt text, which is the only part sent to the model.
    Raises ``FileNotFoundError`` if the file is missing, because a silent
    fallback would quietly change the measurement.
    """
    raw = _BENCHMARK_PROMPT_PATH.read_text(encoding="utf-8")
    if _BENCHMARK_PROMPT_MARKER in raw:
        raw = raw.split(_BENCHMARK_PROMPT_MARKER, 1)[1]
    return raw.lstrip("\n")


_PROMPT_PREVIEW_CHARS = 60
# Rough size for the long padded benchmark prompts only: the padding sentence
# measured about 6.1 characters per token (59,632 provider tokens for 364,735
# characters), so 6 gives an estimate within a few percent. The "~" says so.
_PROMPT_CHARS_PER_TOKEN = 6
_PROMPT_ESTIMATE_MIN_CHARS = 4000


def _benchmark_prompt_identity(prompt: str) -> str:
    """Return a short, stable identity for a prompt: length and content hash."""

    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:12]
    first_line = next(
        (line.strip() for line in prompt.splitlines() if line.strip()), ""
    )
    if len(first_line) > _PROMPT_PREVIEW_CHARS:
        first_line = first_line[:_PROMPT_PREVIEW_CHARS].rstrip() + "..."
    tokens = ""
    if len(prompt) >= _PROMPT_ESTIMATE_MIN_CHARS:
        tokens = f", ~{len(prompt) // _PROMPT_CHARS_PER_TOKEN} tokens"
    return f"{first_line!r} ({len(prompt)} chars{tokens}, sha256:{digest})"


def _print_benchmark_intent(
    model: str,
    prompt: str,
    runs: int,
    *,
    workload: str = "default",
    request: Optional[Any] = None,
) -> None:
    """Say what is about to be spent, before it is spent."""
    from snodo.cli.commands.models_benchmark_workload import prompt_details

    details = prompt_details(workload, prompt, request)
    print(f"About to benchmark one model with one fixed prompt ({runs} run(s)).")
    print(f"  model:  {model}")
    if details:
        print(f"  workload: {details['workload']} — {details['description']}")
        print(f"  prompt: {details['identity']}")
        print(f"  source: {details['file']}")
    else:
        print(f"  prompt: {_benchmark_prompt_identity(prompt)}")
        print(f"  source: {_BENCHMARK_PROMPT_PATH}")
    from snodo.cli.commands.models_benchmark_wording import benchmark_cost_message

    print(f"  {benchmark_cost_message(model, runs)}")
    print()


def _print_benchmark_report(
    model: str,
    prompt: str,
    result: Dict[str, Any],
    *,
    workload: str = "default",
    request: Optional[Any] = None,
) -> None:
    from .models_benchmark_report import print_benchmark_report

    print_benchmark_report(
        model,
        prompt,
        result,
        _benchmark_prompt_identity,
        _BENCHMARK_PROMPT_PATH,
        workload=workload,
        request=request,
    )


def _print_benchmark_distribution(
    model: str,
    prompt: str,
    results: list,
    attempted_runs: int,
    *,
    workload: str = "default",
    request: Optional[Any] = None,
) -> None:
    """Print statistics over successful runs without averaging output lengths."""
    from snodo.cli.commands.models_benchmark_workload import prompt_details

    details = prompt_details(workload, prompt, request)

    def _stats(key: str) -> Optional[Tuple[float, float]]:
        values = [r[key] for r in results if r.get(key) is not None]
        if not values:
            return None
        return statistics.median(values), statistics.mean(values)

    def _format_stats(stats: Optional[Tuple[float, float]], suffix: str) -> str:
        if stats is None:
            return "n/a"
        median, mean = stats
        return f"median {median:.2f}{suffix}, mean {mean:.2f}{suffix}"

    print(f"Benchmark result: {model}")
    print(f"  runs         {len(results)} succeeded / {attempted_runs} attempted")
    if details:
        print(f"  workload     {details['workload']} — {details['description']}")
        print(f"  prompt       {details['identity']}")
        print(f"  prompt file  {details['file']}")
    else:
        print(f"  prompt       {_benchmark_prompt_identity(prompt)}")
        print(f"  prompt file  {_BENCHMARK_PROMPT_PATH}")
    print("  statistics   successful runs only; output lengths are not averaged")
    print(
        f"  timing       first token {_format_stats(_stats('time_to_first_token'), 's')}"
    )
    print(
        f"  throughput   decode "
        f"{_format_stats(_stats('decode_tok_per_sec'), ' output tok/s')}"
    )
    print(
        f"               overall "
        f"{_format_stats(_stats('overall_tok_per_sec'), ' output tok/s')}"
    )


def _lookup_price(full_string: str) -> tuple:
    """Return (input_cost_per_1M, output_cost_per_1M) or ("unknown", "unknown").

    The catalog publishes dollars per million tokens; the litellm fallback
    publishes dollars per token.  ``cost_unit`` from the lookup tells the two
    apart, so a number is never scaled by the wrong factor.  A model that
    resolved but publishes no price prints "none published"; a model that did
    not resolve at all prints "unknown".
    """
    from snodo.infrastructure.model_catalog import lookup as catalog_lookup

    meta = catalog_lookup(full_string)
    inp = meta.get("input_cost")
    outp = meta.get("output_cost")
    unit = meta.get("cost_unit", "per_1m")
    found = meta.get("found", False)

    def _fmt(val) -> str:
        if not isinstance(val, (int, float)):
            return "none published" if found else "unknown"
        if unit == "per_token":
            return f"${float(val) * 1_000_000:.2f}"
        return f"${float(val):.2f}"

    return _fmt(inp), _fmt(outp)


def _format_context(ctx: int) -> str:
    """Render a token count in K/M, keeping the exact value available.

    ``1048576`` -> ``1M``, ``262144`` -> ``256K``, ``8192`` -> ``8K``.
    """
    if ctx >= 1024 * 1024:
        return f"{ctx / (1024 * 1024):.0f}M"
    if ctx >= 1024:
        return f"{ctx / 1024:.0f}K"
    return str(ctx)


def _lookup_context(full_string: str) -> str:
    """Return context window as a K/M string, or '—' if unknown."""
    from snodo.infrastructure.model_catalog import lookup as catalog_lookup

    meta = catalog_lookup(full_string)
    ctx = meta.get("context", 0)
    return _format_context(int(ctx)) if ctx else "—"


def _apply_discrete_filters(
    models: list,
    model_id: Optional[str] = None,
    id_contains: Optional[str] = None,
    max_output_cost: Optional[float] = None,
    min_output_cost: Optional[float] = None,
    max_input_cost: Optional[float] = None,
    min_context: Optional[int] = None,
) -> list:
    """Filter models using discrete shell-safe criteria combined with AND."""
    filtered = []
    for m in models:
        # 1. Exact ID and ID / display name substring checks
        if model_id is not None and m.get("id") != model_id:
            continue
        if id_contains:
            mid = str(m.get("id", "")).lower()
            disp = str(m.get("display_name", "")).lower()
            query = id_contains.lower()
            if query not in mid and query not in disp:
                continue

        # Helper to get cost per 1M tokens
        def get_cost_per_1m(cost_type: str) -> Optional[float]:
            try:
                import litellm

                # litellm prints a 'Provider List' banner to stdout whenever it cannot
                # name a provider. Snodo asks it about models it deliberately routes
                # itself, so that is the normal case, not an error worth printing.
                litellm.suppress_debug_info = True
                info = litellm.model_cost.get(m.get("full_string", ""))
                if info:
                    val = info.get(f"{cost_type}_cost_per_token")
                    if val is not None:
                        return float(val) * 1_000_000
            except Exception as e:
                _logger.debug(
                    "Could not look up cost for %s: %s", m.get("full_string", ""), e
                )
            return None

        # 2. Max output cost (excludes unknown output cost)
        if max_output_cost is not None:
            out_cost = get_cost_per_1m("output")
            if out_cost is None or out_cost > max_output_cost:
                continue

        # 3. Min output cost (excludes unknown output cost)
        if min_output_cost is not None:
            out_cost = get_cost_per_1m("output")
            if out_cost is None or out_cost < min_output_cost:
                continue

        # 4. Max input cost (excludes unknown input cost)
        if max_input_cost is not None:
            in_cost = get_cost_per_1m("input")
            if in_cost is None or in_cost > max_input_cost:
                continue

        # 5. Min context (excludes context_window == 0)
        if min_context is not None:
            ctx = m.get("context_window", 0)
            try:
                ctx_val = int(ctx) if ctx is not None else 0
            except (ValueError, TypeError):
                ctx_val = 0
            if ctx_val == 0 or ctx_val < min_context:
                continue

        filtered.append(m)
    return filtered


def _print_model_table(provider: str, models: list) -> None:
    """Print a formatted table of models with cost."""
    # Compute column widths
    col_model = max(max(len(m.get("id", "")) for m in models) + len(provider) + 1, 40)
    col_ctx = 10
    col_cost = 22

    header = f" {'MODEL':<{col_model}}  {'CONTEXT':>{col_ctx}}  {'COST in/out (per 1M)':<{col_cost}}"
    print()
    print(f"Provider: {provider}")
    print("-" * len(header))
    print(header)
    print("-" * len(header))

    for m in models:
        mid = m.get("full_string", m.get("id", ""))
        ctx_str = _lookup_context(mid)
        inp, outp = _lookup_price(m.get("full_string", ""))
        cost_str = f"{inp} / {outp}"
        print(f" {mid:<{col_model}}  {ctx_str:>{col_ctx}}  {cost_str:<{col_cost}}")


_SMALL_SAMPLE_THRESHOLD = 10
