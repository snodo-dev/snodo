"""snodo models — live provider/model discovery with per-provider cache.

FILE: snodo/cli/commands/models_cmd.py
"""

import json
import logging
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple
import typer
from snodo.infrastructure.paths import resolve_home, resolve_project_root
from snodo.cli.commands.models_providers import (
    _configured_provider_names,
    _list_providers,
)
from snodo.cli.commands.models_support import (
    _run_benchmark_call,
    _benchmark_json_payload,
    _lookup_price,  # noqa: F401 - compatibility import path
    _format_context,  # noqa: F401 - compatibility import path
    _lookup_context,  # noqa: F401 - compatibility import path
    _apply_discrete_filters,
    _print_model_table,  # noqa: F401 - compatibility import path
    _SMALL_SAMPLE_THRESHOLD,
    _benchmark_prompt_identity,  # noqa: F401 - compatibility import path
    _print_benchmark_intent,
    _print_benchmark_report,
    _print_benchmark_distribution,
)

_logger = logging.getLogger(__name__)
_MAX_BENCHMARK_RUNS = 10
_MAX_PARALLEL_SESSIONS = 10


def register(app: typer.Typer) -> None:
    """Register top-level CLI commands onto app (called by discovery loop)."""

    @app.command()
    def models(
        provider: Optional[str] = typer.Option(
            None, "--provider", "-p", help="Provider to list models for"
        ),
        flush: bool = typer.Option(False, "--flush", help="Ignore cache and refetch"),
        stats: bool = typer.Option(
            False,
            "--stats",
            help="Report actual model and coder usage from project records",
        ),
        usage_stats: bool = typer.Option(
            False,
            "--usage-stats",
            help="Report validator usage, timing, and cache behaviour from project records",
        ),
        days: Optional[int] = typer.Option(
            None, "--days", min=1, help="Usage-statistics window in days (default: 14)"
        ),
        role: Optional[str] = typer.Option(
            None, "--role", help="Usage-statistics role (default: validator:adr)"
        ),
        provenance: bool = typer.Option(
            False,
            "--provenance",
            help="Show requested versus served models from recent runs",
        ),
        provenance_limit: int = typer.Option(
            20,
            "--provenance-limit",
            min=1,
            help="Maximum recent provenance records to show",
        ),
        check: bool = typer.Option(
            False,
            "--check",
            "--validate",
            help="Make one cheap live call against each configured model",
        ),
        benchmark: bool = typer.Option(
            False,
            "--benchmark",
            help="Time a fixed prompt against the selected model; use --benchmark <provider>/<model>. Calls may be billed or use a subscription. Several models may be given as a comma separated list.",
        ),
        benchmark_workload: str = typer.Option(
            "default", "--workload", help="Benchmark workload: default or adr-judge"
        ),
        context_tokens: Optional[list[int]] = typer.Option(
            None,
            "--context-tokens",
            help="Prepend a deterministic context of 1,000–1,000,000 estimated tokens; repeat to measure several sizes.",
        ),
        benchmark_runs: int = typer.Option(
            1,
            "--benchmark-runs",
            min=1,
            max=_MAX_BENCHMARK_RUNS,
            help=f"Number of sequential benchmark calls (1-{_MAX_BENCHMARK_RUNS}).",
        ),
        parallel_sessions: int = typer.Option(
            1,
            "--parallel-sessions",
            min=1,
            max=_MAX_PARALLEL_SESSIONS,
            help=f"Run this many simultaneous sessions for each model and context size row (1-{_MAX_PARALLEL_SESSIONS}).",
        ),
        mixed_sessions: bool = typer.Option(
            False,
            "--mixed-sessions",
            help="Run all listed models at the same time, with at most --parallel-sessions sessions in flight overall.",
        ),
        set_baseline: bool = typer.Option(
            False,
            "--set-baseline",
            help="Capture a completed task solution as its local plan/task baseline.",
        ),
        compare: bool = typer.Option(
            False,
            "--compare",
            help="Compare a candidate job with a stored task baseline",
        ),
        benchmark_run: bool = typer.Option(
            False,
            "--benchmark-run",
            help="Run a baselined task with a selected model, without merging",
        ),
        model: Optional[str] = typer.Option(
            None, "--model", help="Model for --benchmark-run"
        ),
        validator: Optional[str] = typer.Option(
            None, "--validator", help="Replay only this validator for --benchmark-run"
        ),
        plan: Optional[str] = typer.Option(
            None,
            "--plan",
            help="Plan owning the baseline task (--set-baseline / --compare)",
        ),
        task: Optional[str] = typer.Option(
            None,
            "--task",
            "--task-id",
            help="Plan task id (--set-baseline / --compare)",
        ),
        job: Optional[str] = typer.Option(
            None,
            "--job",
            help="Candidate job id for --compare (latest matching job by default)",
        ),
        authenticate: bool = typer.Option(
            False,
            "--authenticate",
            help="Sign in to an OAuth provider (OAuth providers only)",
        ),
        json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
        id: Optional[str] = typer.Option(None, "--id", help="Exact model id"),
        id_contains: Optional[str] = typer.Option(
            None,
            "--id-contains",
            help="Substring on id/display_name (case-insensitive)",
        ),
        max_output_cost: Optional[float] = typer.Option(
            None,
            "--max-output-cost",
            help="Output cost/1M <= value. Excludes unknown costs.",
        ),
        min_output_cost: Optional[float] = typer.Option(
            None,
            "--min-output-cost",
            help="Output cost/1M >= value. Excludes unknown costs.",
        ),
        max_input_cost: Optional[float] = typer.Option(
            None,
            "--max-input-cost",
            help="Input cost/1M <= value. Excludes unknown costs.",
        ),
        min_context: Optional[int] = typer.Option(
            None, "--min-context", help="Context window >= value. Excludes context==0."
        ),
        benchmark_model: Optional[str] = typer.Argument(
            None,
            help="Optional provider/model value for --benchmark (or shadow-report)",
        ),
        activity: Optional[str] = typer.Option(
            None,
            "--activity",
            help="Activity for shadow-report (defaults to all recorded activities)",
        ),
    ):
        """List configured providers and their models, or report local usage statistics."""
        if usage_stats:
            if benchmark or check or stats or provenance:
                print(
                    "Error: --usage-stats cannot be combined with --benchmark, --check, --stats, or --provenance",
                    file=sys.stderr,
                )
                raise typer.Exit(code=1)
            from snodo.cli.commands.models_usage_stats import build_usage_stats
            from snodo.cli.commands.models_usage_stats_table import render_usage_stats

            result = build_usage_stats(
                resolve_project_root(), days=days or 14, role=role or "validator:adr"
            )
            if json:
                from snodo.cli.json_output import emit_json

                return emit_json(result)
            print(render_usage_stats(result))
            return 0
        if days is not None or role is not None:
            print("Error: --days and --role require --usage-stats", file=sys.stderr)
            raise typer.Exit(code=1)
        if benchmark_model == "shadow-report":
            from snodo.cli.commands.models_shadow_report import (
                models_shadow_report_command,
            )

            return models_shadow_report_command(activity, json_output=json)
        args = SimpleNamespace(
            provider=provider,
            flush=flush,
            stats=stats,
            provenance=provenance,
            provenance_limit=provenance_limit,
            check=check,
            benchmark=benchmark,
            benchmark_model=benchmark_model,
            benchmark_runs=benchmark_runs,
            benchmark_workload=benchmark_workload,
            parallel_sessions=parallel_sessions,
            mixed_sessions=mixed_sessions,
            context_tokens=context_tokens,
            set_baseline=set_baseline,
            compare=compare,
            benchmark_run=benchmark_run,
            model=model,
            validator=validator,
            plan=plan,
            task=task,
            job=job,
            authenticate=authenticate,
            json=json,
            id=id,
            id_contains=id_contains,
            max_output_cost=max_output_cost,
            min_output_cost=min_output_cost,
            max_input_cost=max_input_cost,
            min_context=min_context,
        )
        result = models_command(args)
        if result and benchmark_model is not None:
            raise typer.Exit(code=result)
        return result


_CACHE_TTL = 24 * 3600
_CACHE_DIR = resolve_home() / "models"


def _cache_path(provider: str) -> Path:
    return _CACHE_DIR / f"{provider}.json"


def _read_cache(provider: str) -> Optional[list]:
    path = _cache_path(provider)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        fetched_at = data.get("fetched_at", 0)
        if time.time() - fetched_at < _CACHE_TTL:
            models = data.get("models", [])
            return models or None
    except Exception as e:
        _logger.debug("Could not read model cache %s: %s", path, e)
    return None


def _write_cache(provider: str, models: list) -> None:
    path = _cache_path(provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "fetched_at": time.time(),
        "provider": provider,
        "models": models,
    }
    path.write_text(json.dumps(data, indent=2))


def models_command(args) -> int:
    """List configured providers, their models, or project usage stats."""
    if not getattr(args, "benchmark", False) and (
        getattr(args, "parallel_sessions", 1) != 1
        or getattr(args, "mixed_sessions", False)
    ):
        message = "--parallel-sessions and --mixed-sessions apply only with --benchmark."
        if getattr(args, "json", False):
            from snodo.cli.json_output import emit_error

            return emit_error("models-benchmark", message, 1)
        print(message, file=sys.stderr)
        return 1
    if getattr(args, "validator", None) and not getattr(args, "benchmark_run", False):
        print("Error: --validator requires --benchmark-run", file=sys.stderr)
        return 1

    if getattr(args, "authenticate", False):
        from snodo.cli.commands.models_authenticate import models_authenticate_command

        return models_authenticate_command(args)
    if getattr(args, "set_baseline", False):
        return models_set_baseline_command(args)

    if getattr(args, "benchmark_run", False):
        from snodo.cli.commands.models_benchmark import models_benchmark_run_command

        return models_benchmark_run_command(args)

    if getattr(args, "stats", False):
        return models_stats_command(args)

    if getattr(args, "provenance", False):
        return models_provenance_command(args)

    if getattr(args, "check", False):
        return models_check_command(args)

    if getattr(args, "benchmark", False):
        return models_benchmark_command(args)

    if getattr(args, "compare", False):
        from snodo.cli.commands.plan_compare import compare_models_command

        return compare_models_command(args)

    provider_name = getattr(args, "provider", None)
    flush = getattr(args, "flush", False)

    # Discrete filter flags
    model_id = getattr(args, "id", None)
    id_contains = getattr(args, "id_contains", None)
    max_output_cost = getattr(args, "max_output_cost", None)
    min_output_cost = getattr(args, "min_output_cost", None)
    max_input_cost = getattr(args, "max_input_cost", None)
    min_context = getattr(args, "min_context", None)

    from snodo.config import ConfigManager

    mgr = ConfigManager()
    providers = mgr.get_providers()

    if not provider_name:
        if getattr(args, "json", False):
            from snodo.cli.json_output import emit_json, schema_name

            return emit_json(
                {
                    "schema": schema_name("models"),
                    "ok": True,
                    "provider": None,
                    "models": [],
                    "providers": _configured_provider_names(providers),
                }
            )
        return _list_providers(providers)

    pc = providers.get(provider_name)
    if not pc:
        if getattr(args, "json", False):
            from snodo.cli.json_output import emit_error

            return emit_error("models", f"Provider not configured: {provider_name}", 1)
        print(f"Provider not configured: {provider_name}", file=sys.stderr)
        print(f"  Configured: {', '.join(sorted(providers.keys()))}", file=sys.stderr)
        return 1

    models = _get_models(provider_name, pc, force_refresh=flush)
    if not models:
        if getattr(args, "json", False):
            from snodo.cli.json_output import emit_json, schema_name

            return emit_json(
                {
                    "schema": schema_name("models"),
                    "ok": True,
                    "provider": provider_name,
                    "models": [],
                }
            )
        print(f"No models discovered for {provider_name}")
        return 0

    # Apply filters
    if (
        model_id is not None
        or id_contains is not None
        or max_output_cost is not None
        or min_output_cost is not None
        or max_input_cost is not None
        or min_context is not None
    ):
        models = _apply_discrete_filters(
            models,
            model_id=model_id,
            id_contains=id_contains,
            max_output_cost=max_output_cost,
            min_output_cost=min_output_cost,
            max_input_cost=max_input_cost,
            min_context=min_context,
        )
        if not models:
            if getattr(args, "json", False):
                from snodo.cli.json_output import emit_json, schema_name

                return emit_json(
                    {
                        "schema": schema_name("models"),
                        "ok": True,
                        "provider": provider_name,
                        "models": [],
                    }
                )
            print("No models matched the specified filters.")
            return 0

    if getattr(args, "json", False):
        from snodo.cli.json_output import emit_json, schema_name

        return emit_json(
            {
                "schema": schema_name("models"),
                "ok": True,
                "provider": provider_name,
                "models": models,
            }
        )

    _print_model_table(provider_name, models)
    print()
    print(f"{len(models)} model(s) from {provider_name}")
    return 0


def _get_models(provider_name: str, pc, force_refresh: bool = False) -> list:
    if not force_refresh:
        cached = _read_cache(provider_name)
        if cached is not None:
            return cached

    from snodo.infrastructure.model_discovery import (
        _DISCOVERY_DISPATCH,
        _discover_openai_compatible,
    )

    discover = _DISCOVERY_DISPATCH.get(provider_name)

    try:
        if discover is not None:
            results = discover(pc)
        else:
            results = _discover_openai_compatible(pc, provider_name=provider_name)
    except Exception as e:
        print(f"Discovery failed: {e}", file=sys.stderr)
        return _read_cache(provider_name) or []

    serialized = [m.model_dump() for m in results]
    if serialized:
        _write_cache(provider_name, serialized)
    return serialized


def _parse_timestamp(val: Any) -> Optional[float]:
    """Parse numeric epoch or ISO timestamp string into epoch float."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        val = val.strip()
        try:
            return float(val)
        except ValueError:
            pass
        try:
            from datetime import datetime

            return datetime.fromisoformat(val).timestamp()
        except Exception:
            return None
    return None


def _estimate_call_cost(
    model: str, prompt_tokens: Any, completion_tokens: Any
) -> Optional[float]:
    """Derive estimated cost from catalog for unpriced recorded calls without making network calls."""
    if prompt_tokens is None and completion_tokens is None:
        return None
    try:
        pt = int(prompt_tokens) if prompt_tokens is not None else 0
        ct = int(completion_tokens) if completion_tokens is not None else 0
    except (ValueError, TypeError):
        return None

    if pt + ct == 0:
        return None

    try:
        from snodo.infrastructure import model_catalog

        orig_fetch = getattr(model_catalog, "_fetch_catalog", None)
        try:
            if orig_fetch is not None:
                model_catalog._fetch_catalog = lambda: None
            meta = model_catalog.lookup(model)
        finally:
            if orig_fetch is not None:
                model_catalog._fetch_catalog = orig_fetch

        if not meta or not meta.get("found"):
            return None

        inp = meta.get("input_cost")
        outp = meta.get("output_cost")
        if not isinstance(inp, (int, float)) or not isinstance(outp, (int, float)):
            return None

        unit = meta.get("cost_unit", "per_1m")
        if unit == "per_1m":
            inp_rate = float(inp) / 1_000_000
            outp_rate = float(outp) / 1_000_000
        else:
            inp_rate = float(inp)
            outp_rate = float(outp)

        return (pt * inp_rate) + (ct * outp_rate)
    except Exception as e:
        _logger.debug("Catalog cost estimation failed for %s: %s", model, e)
        return None


def _model_matches_provider(model: str, provider: str) -> bool:
    """Check if model string matches requested provider."""
    if not provider:
        return True
    model_lower = model.lower()
    prov_lower = provider.lower()
    if model_lower.startswith(f"{prov_lower}/") or model_lower == prov_lower:
        return True
    try:
        from snodo.config import ConfigManager

        detected = ConfigManager._provider_for_model(model)
        if detected and detected.lower() == prov_lower:
            return True
    except Exception as e:
        _logger.debug("Provider detection failed for %s: %s", model, e)
    return False


def _collect_project_stats(
    project_root: Path, provider_filter: Optional[str] = None
) -> Tuple[Dict[str, Any], Dict[str, Any], int]:
    """Aggregate per-model and per-coder statistics from .snodo/jobs/ on disk."""
    jobs_dir = project_root / ".snodo" / "jobs"
    if not jobs_dir.is_dir():
        return {}, {}, 0

    model_stats: Dict[str, Any] = {}
    coder_stats: Dict[str, Any] = {}
    total_jobs = 0

    try:
        job_entries = [
            d
            for d in sorted(jobs_dir.iterdir())
            if d.is_dir() and (d.name.startswith("j_") or (d / "state.json").exists())
        ]
    except Exception as e:
        _logger.debug("Could not read jobs dir %s: %s", jobs_dir, e)
        return {}, {}, 0

    for job_dir in job_entries:
        state_path = job_dir / "state.json"
        task_path = job_dir / "task.json"

        state: dict = {}
        if state_path.exists():
            try:
                state = json.loads(state_path.read_text())
            except Exception:
                state = {}

        task: dict = {}
        if task_path.exists():
            try:
                task = json.loads(task_path.read_text())
            except Exception:
                task = {}

        total_jobs += 1

        coder = str(task.get("coder") or state.get("coder") or "").strip()
        usage = state.get("usage")
        if not isinstance(usage, list):
            usage = []

        if not coder:
            for r in usage:
                if isinstance(r, dict):
                    if r.get("coder"):
                        coder = str(r["coder"]).strip()
                        break
                    if r.get("role") == "coder" and r.get("model"):
                        coder = str(r["model"]).strip()
                        break
        if not coder:
            coder = str(task.get("model") or "unknown").strip()

        status = str(state.get("status") or "unknown").strip().lower()
        is_completed = status == "completed"

        started_at = _parse_timestamp(
            state.get("started_at") or state.get("created_at")
        )
        completed_at = _parse_timestamp(state.get("completed_at"))

        duration = None
        if (
            started_at is not None
            and completed_at is not None
            and completed_at >= started_at
        ):
            duration = completed_at - started_at
        elif state.get("duration_seconds") is not None:
            try:
                duration = float(state["duration_seconds"])
            except (ValueError, TypeError):
                duration = None

        c_entry = coder_stats.setdefault(
            coder,
            {
                "total_jobs": 0,
                "completed_jobs": 0,
                "durations": [],
            },
        )
        c_entry["total_jobs"] += 1
        if is_completed:
            c_entry["completed_jobs"] += 1
        if duration is not None and duration >= 0:
            c_entry["durations"].append(duration)

        for r in usage:
            if not isinstance(r, dict):
                continue
            model = str(r.get("model") or "").strip()
            if not model:
                model = str(r.get("coder") or "unknown").strip()

            if provider_filter and not _model_matches_provider(model, provider_filter):
                continue

            m_entry = model_stats.setdefault(
                model,
                {
                    "calls": 0,
                    "output_tokens": 0,
                    "rate_tokens": 0,
                    "rate_duration_ms": 0.0,
                    "durations_ms": [],
                    "roles": set(),
                    "measured_cost": 0.0,
                    "measured_calls": 0,
                    "estimated_cost": 0.0,
                    "estimated_calls": 0,
                    "unpriced_calls": 0,
                },
            )

            m_entry["calls"] += 1

            ct = r.get("completion_tokens")
            pt = r.get("prompt_tokens")
            ct_val = None
            if isinstance(ct, (int, float)):
                ct_val = int(ct)
                m_entry["output_tokens"] += ct_val

            dur = r.get("duration_ms")
            if isinstance(dur, (int, float)) and float(dur) >= 0:
                dur_val = float(dur)
                m_entry["durations_ms"].append(dur_val)
                if ct_val is not None and dur_val > 0:
                    m_entry["rate_tokens"] += ct_val
                    m_entry["rate_duration_ms"] += dur_val

            role = r.get("role")
            if role:
                m_entry["roles"].add(str(role).strip())

            cost = r.get("cost")
            if cost is not None and isinstance(cost, (int, float)) and float(cost) > 0:
                m_entry["measured_cost"] += float(cost)
                m_entry["measured_calls"] += 1
            else:
                est = _estimate_call_cost(model, pt, ct)
                if est is not None and est > 0:
                    m_entry["estimated_cost"] += est
                    m_entry["estimated_calls"] += 1
                else:
                    m_entry["unpriced_calls"] += 1

    return model_stats, coder_stats, total_jobs


def _print_model_stats_table(model_stats: dict) -> None:
    """Print the model usage table."""
    print("Model usage:")
    if not model_stats:
        print("  No model calls recorded.")
        return

    rows = []
    for model, m in model_stats.items():
        calls = m["calls"]
        out_tokens = f"{m['output_tokens']:,}"

        if m["rate_duration_ms"] > 0:
            rate_sec = m["rate_duration_ms"] / 1000.0
            tok_per_sec = m["rate_tokens"] / rate_sec
            rate_str = f"{tok_per_sec:.1f} tok/s"
        else:
            rate_str = "—"

        if m["durations_ms"]:
            mean_ms = sum(m["durations_ms"]) / len(m["durations_ms"])
            dur_str = f"{mean_ms / 1000.0:.2f}s"
        else:
            dur_str = "—"

        mc = m["measured_cost"]
        ec = m["estimated_cost"]
        up = m["unpriced_calls"]

        if mc > 0 and ec == 0 and up == 0:
            cost_str = f"${mc:.4f}"
        elif mc == 0 and ec > 0 and up == 0:
            cost_str = f"${ec:.4f} (est)"
        elif mc > 0 and ec > 0 and up == 0:
            cost_str = f"${mc:.4f} + ${ec:.4f} (est)"
        elif mc > 0 and up > 0:
            est_part = f" + ${ec:.4f} (est)" if ec > 0 else ""
            cost_str = f"${mc:.4f}{est_part} (+ {up} unpriced)"
        elif ec > 0 and up > 0:
            cost_str = f"${ec:.4f} (est, + {up} unpriced)"
        else:
            cost_str = "unpriced"

        roles_str = ", ".join(sorted(m["roles"])) if m["roles"] else "—"

        rows.append(
            (
                model,
                str(calls),
                out_tokens,
                rate_str,
                dur_str,
                cost_str,
                roles_str,
                calls,
            )
        )

    rows.sort(key=lambda r: -r[7])

    col_model = max(max(len(r[0]) for r in rows), len("MODEL"))
    col_calls = max(max(len(r[1]) for r in rows), len("CALLS"))
    col_tokens = max(max(len(r[2]) for r in rows), len("OUTPUT TOKENS"))
    col_rate = max(max(len(r[3]) for r in rows), len("RATE"))
    col_dur = max(max(len(r[4]) for r in rows), len("MEAN DURATION"))
    col_cost = max(max(len(r[5]) for r in rows), len("COST"))
    col_roles = max(max(len(r[6]) for r in rows), len("ROLES"))

    header = (
        f" {'MODEL':<{col_model}}  {'CALLS':>{col_calls}}  {'OUTPUT TOKENS':>{col_tokens}}  "
        f"{'RATE':>{col_rate}}  {'MEAN DURATION':>{col_dur}}  {'COST':<{col_cost}}  {'ROLES':<{col_roles}}"
    )
    print("-" * len(header))
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f" {r[0]:<{col_model}}  {r[1]:>{col_calls}}  {r[2]:>{col_tokens}}  "
            f"{r[3]:>{col_rate}}  {r[4]:>{col_dur}}  {r[5]:<{col_cost}}  {r[6]:<{col_roles}}"
        )


def _print_coder_stats_table(coder_stats: dict) -> None:
    """Print the coder outcomes table."""
    print("Coder outcomes:")
    if not coder_stats:
        print("  No coder jobs recorded.")
        return

    rows = []
    for coder, c in sorted(coder_stats.items()):
        total = c["total_jobs"]
        completed = c["completed_jobs"]
        pct = (completed / total) if total > 0 else 0.0

        if total < _SMALL_SAMPLE_THRESHOLD:
            completed_str = f"{completed}/{total} ({pct:.0%}) (small sample)"
        else:
            completed_str = f"{completed}/{total} ({pct:.0%})"

        if c["durations"]:
            med_sec = statistics.median(c["durations"])
            if med_sec >= 60:
                typ_dur = f"{med_sec / 60.0:.1f} min"
            else:
                typ_dur = f"{med_sec:.1f}s"
        else:
            typ_dur = "—"

        rows.append((coder, str(total), completed_str, typ_dur))

    col_coder = max(max(len(r[0]) for r in rows), len("CODER"))
    col_jobs = max(max(len(r[1]) for r in rows), len("JOBS"))
    col_comp = max(max(len(r[2]) for r in rows), len("COMPLETED"))
    col_dur = max(max(len(r[3]) for r in rows), len("TYPICAL DURATION"))

    header = f" {'CODER':<{col_coder}}  {'JOBS':>{col_jobs}}  {'COMPLETED':<{col_comp}}  {'TYPICAL DURATION':>{col_dur}}"
    print("-" * len(header))
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f" {r[0]:<{col_coder}}  {r[1]:>{col_jobs}}  {r[2]:<{col_comp}}  {r[3]:>{col_dur}}"
        )


def models_provenance_command(args) -> int:
    """Delegate provenance reporting while preserving the existing import path."""
    from snodo.cli.commands.models_provenance import (
        models_provenance_command as command,
    )

    return command(args)


def models_stats_command(args) -> int:
    """Report actual model and coder usage from project records."""
    root = resolve_project_root()
    if root is None:
        cwd = Path.cwd()
        if (cwd / ".snodo").is_dir():
            root = str(cwd)

    if root is None:
        if getattr(args, "json", False):
            return _emit_models_stats_json(args, None, None, 0, root)
        print("No jobs recorded for this project.")
        return 0

    jobs_dir = Path(root) / ".snodo" / "jobs"
    if not jobs_dir.is_dir():
        if getattr(args, "json", False):
            return _emit_models_stats_json(args, None, None, 0, root)
        print("No jobs recorded for this project.")
        return 0

    provider_filter = getattr(args, "provider", None)
    model_stats, coder_stats, total_jobs = _collect_project_stats(
        Path(root), provider_filter=provider_filter
    )
    if total_jobs == 0:
        if getattr(args, "json", False):
            return _emit_models_stats_json(
                args, model_stats, coder_stats, total_jobs, root
            )
        print("No jobs recorded for this project.")
        return 0

    if getattr(args, "json", False):
        return _emit_models_stats_json(args, model_stats, coder_stats, total_jobs, root)

    _print_model_stats_table(model_stats)
    print()
    _print_coder_stats_table(coder_stats)
    return 0


def _emit_models_stats_json(args, model_stats, coder_stats, total_jobs, root) -> int:
    """Emit the raw, re-aggregatable usage records for ``--stats --json``."""
    if not getattr(args, "json", False):
        return 0
    from snodo.cli.json_output import emit_json, schema_name

    models = {}
    for model, values in (model_stats or {}).items():
        models[model] = {
            **values,
            "roles": sorted(values.get("roles", set())),
        }
    return emit_json(
        {
            "schema": schema_name("models-stats"),
            "ok": True,
            "project_root": str(root) if root is not None else None,
            "provider": getattr(args, "provider", None),
            "total_jobs": total_jobs,
            "models": models,
            "coders": coder_stats or {},
        }
    )


def _configured_models() -> list[tuple[str, str]]:
    """Return the distinct models named by the project's LLM role config."""
    from snodo.config import ConfigManager

    config = ConfigManager().load()
    llm = config.get("llm", {})
    if not isinstance(llm, dict):
        llm = {}
    default_model = config.get("model") or ConfigManager().get_model()

    configured: list[tuple[str, str]] = []
    role_models = [
        ("coder", llm.get("coder", {})),
        ("validator", llm.get("validator") or llm.get("validator_llm") or {}),
        ("classifier", llm.get("classifier", {})),
    ]
    for role, section in role_models:
        model = section.get("model") if isinstance(section, dict) else None
        configured.append((role, model or default_model))
    recon = llm.get("recon", {})
    from snodo.infrastructure.config import ReconConfig

    recon_models = ReconConfig.model_validate(
        recon if isinstance(recon, dict) else {}
    ).model_names()
    if recon_models:
        configured.extend(("recon", model) for model in recon_models if model)
    else:
        configured.append(("recon", default_model))

    seen = set()
    return [
        (role, model)
        for role, model in configured
        if model and not ((role, model) in seen or seen.add((role, model)))
    ]


def _run_canary_call(
    model: str, completion_fn: Optional[Any] = None, role: str = "validator"
) -> None:
    from snodo.cli.commands.models_check import run_canary_call

    return run_canary_call(model, completion_fn, role=role)


def _subprocess_coder_for_model(model: str) -> Optional[tuple[str, Any]]:
    from snodo.cli.commands.models_check import _subprocess_coder_for_model

    coder_name = _subprocess_coder_for_model(model)
    return (coder_name, None) if coder_name is not None else None


def models_check_command(args) -> int:
    from snodo.cli.commands.models_check import check_configured_models

    return check_configured_models(_configured_models, _run_canary_call)


def models_set_baseline_command(args) -> int:
    from snodo.cli.commands.models_baseline import (
        models_set_baseline_command as command,
    )

    return command(args)


# ============================================================================
# --benchmark: time one fixed prompt against one model
# ============================================================================
#
# Why this exists next to --stats: --stats aggregates job telemetry, so its
# tokens-per-second figure moves with prompt size, tool-call count and how much
# the judge read. Two models are never compared there on the same work. A
# benchmark sends ONE prompt — the same one every run — and times the result,
# so two providers produce two numbers worth comparing.
#
# The prompt is part of the measurement, not an argument to it. It lives in
# this directory as ``model_benchmark_prompt.txt`` and is read from disk, never
# constructed from a string in this module: a prompt that varies between runs
# measures nothing across them. Changing that file makes past numbers
# incomparable, which is why the file itself says so.
#
# This makes a real, billed API call. It is reachable only through the explicit
# ``--benchmark`` flag and is never touched by listing, ``--stats`` or any
# other path — the gate and the test suite never issue it.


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


def _select_benchmark_model(provider_name: str, args) -> Optional[str]:
    """Compatibility wrapper for benchmark model selection."""
    from snodo.cli.commands.models_benchmark_name import select_benchmark_model

    return select_benchmark_model(
        provider_name, args, _get_models, _apply_discrete_filters
    )


def run_multi_model_benchmark(args, names, prompt, call):
    """Delegate a multi-model benchmark run to its runner module."""
    from snodo.cli.commands.models_benchmark_multi import (
        run_multi_model_benchmark as run,
    )

    return run(args, names, prompt, call)


def models_benchmark_command(args) -> int:
    """Benchmark one fixed prompt against one model selected by the model flags."""
    from snodo.cli.commands.models_benchmark_multi import _fail
    from snodo.cli.commands.models_benchmark_name import (
        is_model_list,
        resolve_benchmark_name,
        split_benchmark_models,
    )

    json_mode = bool(getattr(args, "json", False))
    parallel_sessions = getattr(args, "parallel_sessions", 1)
    mixed_sessions = getattr(args, "mixed_sessions", False)
    if parallel_sessions < 1 or parallel_sessions > _MAX_PARALLEL_SESSIONS:
        return _fail(
            f"--parallel-sessions must be between 1 and {_MAX_PARALLEL_SESSIONS}.",
            json_mode,
        )
    if getattr(args, "benchmark_workload", "default") == "adr-judge" and (
        parallel_sessions > 1 or mixed_sessions
    ):
        return _fail(
            "--workload adr-judge does not support --parallel-sessions.", json_mode
        )
    named_model = getattr(args, "benchmark_model", None)
    if is_model_list(named_model):
        if getattr(args, "provider", None) is not None or getattr(args, "id", None) is not None:
            return _fail(
                "Use --benchmark with a comma separated <provider>/<model> list, "
                "or --provider and --id, not both.",
                json_mode,
            )
        try:
            names = split_benchmark_models(named_model)
        except ValueError as exc:
            return _fail(str(exc), json_mode)
        if len(names) > 1:
            return run_multi_model_benchmark(
                args, names, _load_benchmark_prompt(), _run_benchmark_call
            )
        args.benchmark_model = names[0]

    try:
        provider_name, _ = resolve_benchmark_name(args)
    except ValueError as exc:
        return _fail(str(exc), json_mode)
    if not provider_name:
        if json_mode:
            return _fail("--benchmark requires --provider=<name>", True)
        return _fail(
            "--benchmark requires --provider=<name> (and, when a provider has "
            "more than one model, --id=<exact-id> or --id-contains=<substring>).",
            False,
        )

    from snodo.cli.commands.models_benchmark_name import select_benchmark_model

    model = select_benchmark_model(
        provider_name, args, _get_models, _apply_discrete_filters
    )
    if model is None:
        if json_mode:
            return _fail("Could not select exactly one benchmark model", True)
        return 1

    prompt = _load_benchmark_prompt()
    from snodo.cli.commands.models_benchmark_workload import (
        prepare_benchmark, print_verdicts, reject_unknown_workload, verdict,
    )
    selected_workload = getattr(args, "benchmark_workload", "default")
    if reject_unknown_workload(selected_workload):
        return 1
    from snodo.cli.commands.models_benchmark_sizes import (
        normalize_context_sizes, run_context_sizes,
    )

    try:
        context_sizes = normalize_context_sizes(getattr(args, "context_tokens", None))
    except ValueError as exc:
        return _fail(str(exc), json_mode)
    runs = getattr(args, "benchmark_runs", 1)
    if runs < 1 or runs > _MAX_BENCHMARK_RUNS:
        return _fail(
            f"--benchmark-runs must be between 1 and {_MAX_BENCHMARK_RUNS}.",
            json_mode,
        )

    if context_sizes:
        return run_context_sizes(
            model, prompt, context_sizes, runs, selected_workload,
            getattr(args, "json", False), _run_benchmark_call,
            sessions=parallel_sessions,
        )
    if parallel_sessions > 1:
        from snodo.cli.commands.models_benchmark_plain import collect_plain_sample
        from snodo.cli.commands.models_benchmark_table import BenchmarkTable
        from snodo.cli.json_output import emit_json

        table = None
        if not json_mode:
            _print_benchmark_intent(model, prompt, parallel_sessions)
            print(f"Benchmark result: {model}")
            table = BenchmarkTable(sessions=parallel_sessions)
            table.print_header()
        on_row = table.print_row if table is not None else None
        results, samples = collect_plain_sample(
            model, prompt, _run_benchmark_call,
            on_row=on_row, sessions=parallel_sessions,
        )
        if not results:
            if json_mode:
                emit_json(
                    _benchmark_json_payload(model, prompt, samples, parallel_sessions),
                    exit_code=1,
                )
            print(
                f"All {parallel_sessions} benchmark run(s) failed.", file=sys.stderr
            )
            return 1
        if json_mode:
            return emit_json(
                _benchmark_json_payload(model, prompt, samples, parallel_sessions)
            )
        return 0
    request, attempted_runs = prepare_benchmark(selected_workload, prompt, 0, runs)
    if not json_mode:
        _print_benchmark_intent(model, prompt, attempted_runs)
    results = []
    samples = []
    call_count = attempted_runs
    for run_number in range(1, call_count + 1):
        try:
            result = (
                _run_benchmark_call(model, prompt, request=request)
                if selected_workload != "default"
                else _run_benchmark_call(model, prompt)
            )
            outcome = verdict(result, request[2])
            if outcome is not None:
                result["verdict"] = outcome
            results.append(result)
            samples.append({"run": run_number, "ok": True, **result})
        except Exception as e:
            samples.append({"run": run_number, "ok": False, "error": str(e)})
            if attempted_runs == 1:
                print(f"Benchmark call failed: {e}", file=sys.stderr)
            else:
                print(f"Benchmark run {run_number}/{attempted_runs} failed: {e}", file=sys.stderr)

    if not results:
        if json_mode:
            from snodo.cli.json_output import emit_json

            emit_json(
                _benchmark_json_payload(model, prompt, samples, attempted_runs), exit_code=1
            )
        print(f"All {attempted_runs} benchmark run(s) failed.", file=sys.stderr)
        return 1

    if json_mode:
        from snodo.cli.json_output import emit_json

        return emit_json(_benchmark_json_payload(model, prompt, samples, runs))

    if attempted_runs == 1:
        _print_benchmark_report(model, prompt, results[0])
    else:
        _print_benchmark_distribution(model, prompt, results, attempted_runs)
    print_verdicts(selected_workload, results, attempted_runs == 1)
    return 0
