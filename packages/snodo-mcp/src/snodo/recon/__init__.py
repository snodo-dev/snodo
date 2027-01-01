"""Recon manager for read-only multi-agent codebase exploration.

FILE: snodo/recon/__init__.py

Mirrors snodo/jobs/__init__.py (JobManager pattern).  Each recon gets
a directory: .snodo/recons/<recon_id>/ containing state.json and
results.json.  The background process fans out N agents in parallel
using litellm.completion with a read-only tool surface.
"""

from difflib import SequenceMatcher
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread
from typing import Optional


from pydantic import BaseModel
from snodo.coders.tool_result_text import model_tool_result_text
from snodo.infrastructure.reasoning_request import request_parameters
from snodo.recon.announcement import is_answer_announcement
from snodo.recon_settings import call_with_reasoning_effort, recon_call_kwargs, recon_run_kwargs

RECON_DEFAULT_MAX_TOOL_TURNS = 40
RECON_DEFAULT_MAX_TOKENS = 16000
RECON_DEFAULT_DEADLINE_SECONDS = 300

_logger = logging.getLogger(__name__)


class ReconState(BaseModel):
    recon_id: str
    query: str
    paths: list[str]
    agents: list  # one failover chain per agent; flat names may still be read
    status: str  # "running" | "complete" | "failed"
    created_at: float
    completed_at: Optional[float] = None


class ReconAttempt(BaseModel):
    """One model asked during a call, and how it ended.

    A failover chain appends one of these per model it asks, in order.  The
    ``error`` is why the model did not win: a raised call, or the empty result
    that reads as disengagement.  ``None`` marks the model that answered.
    """

    model: str
    error: Optional[str] = None


class ReconResult(BaseModel):
    agent: str
    lane: Optional[int] = None
    model: str
    result: str
    error: Optional[str] = None
    attempts: list[ReconAttempt] = []
    #: The model the provider said it served, beside the one asked for
    #: (Fixes #381). None means the provider reported nothing usable —
    #: absence recorded as absence, never an assumed match. Provenance only:
    #: it does not feed failover, selection or routing.
    served_model: Optional[str] = None
    usage: list[dict] = []
    trace: dict = {}


class ReconError(Exception):
    """Recon system error."""


# A recon that has stopped, whether or not it succeeded. Its results file
# holds what it recorded — the answers, or the reason it failed.
_TERMINAL_STATUSES = frozenset({"complete", "failed"})

_RECON_SUMMARY_LIMIT = 2_000
_RECON_SUMMARY_MARKER = "… [truncated]"


def _audit_log_for_project(project_root: str):
    """Return the project's normal hash-chained audit log."""
    from snodo.infrastructure.audit import get_audit_log
    from snodo.project import get_project_id

    project_id, _ = get_project_id(project_root)
    return get_audit_log(
        str(Path(project_root) / ".snodo" / "audit.log"),
        project_id=project_id,
    )


def _active_session_id(project_root: str) -> str:
    """Resolve the active session for this project's current mode, if any."""
    try:
        from snodo.infrastructure.state import read_state

        state = read_state(project_root)
        mode = state.current_mode
        return (state.active_session or {}).get(mode, "") if mode else ""
    except Exception:  # noqa: BLE001 — recon logging can proceed without a session
        return ""


def _recon_answer_summary(results: list) -> str:
    """Build a bounded summary directly from the answers recon already has."""
    answer_parts = []
    for result in results:
        if isinstance(result, dict):
            answer = result.get("result", "")
        else:
            answer = getattr(result, "result", "")
        if answer:
            answer_parts.append(str(answer))
    summary = "\n\n".join(answer_parts)
    if len(summary) <= _RECON_SUMMARY_LIMIT:
        return summary
    return summary[:_RECON_SUMMARY_LIMIT - len(_RECON_SUMMARY_MARKER)] + _RECON_SUMMARY_MARKER


def _reported_cost_usd(item: dict):
    """Return only provider-reported cost from a recon usage entry.

    New entries save the provider's figure under ``cost_usd``. Older entries
    saved it under ``cost`` with ``cost_source`` set to ``provider``. Any
    estimated figure is withheld, and a missing cost stays None.
    """
    source = item.get("cost_source")
    if source not in (None, "provider"):
        return None
    if "cost_usd" in item:
        return item["cost_usd"]
    if source == "provider":
        return item.get("cost")
    return None


# Module-level thread registry so shutdown() can join threads from any
# ReconManager instance (needed for test teardown where handler creates
# its own manager internally).
_threads: list[Thread] = []


# Read-only tool definitions for the recon agent surface.
_RECON_READ_TOOLS = frozenset({
    "read_files", "read_file", "read_file_lines", "list_files",
    "search_string", "search_symbol",
})
_MAX_STALL_TURNS = 3


def _read_only_tools() -> list[dict]:
    """Return shared coder schemas filtered to recon's read-only surface."""
    from snodo.coders.litellm import LiteLLMAdapter

    return [tool for tool in LiteLLMAdapter._build_tool_definitions()
            if tool["function"]["name"] in _RECON_READ_TOOLS]


def _legacy_tool(name: str) -> dict:
    return next(tool for tool in _read_only_tools() if tool["function"]["name"] == name)


_READ_FILE_TOOL = _legacy_tool("read_file")
_LIST_FILES_TOOL = _legacy_tool("list_files")
_READ_ONLY_TOOLS = _read_only_tools()


def _execute_recon_read(name: str, args: dict, workspace) -> str:
    """Execute a shared read tool, adding explicit file:line evidence."""
    from snodo.coders.litellm import LiteLLMAdapter

    result = LiteLLMAdapter._execute_tool(name, args, workspace)
    if result.startswith("Tool error:"):
        return result
    if name == "read_file_lines":
        return _number_lines(result, int(args["start"]))
    if name == "read_file":
        return _number_lines(result)
    if name == "read_files":
        return _number_batch_files(result)
    return result


def _number_lines(content: str, start: int = 1) -> str:
    """Prefix each source line with its 1-based file line number."""
    return "\n".join(
        f"{line}: {text}"
        for line, text in enumerate(content.splitlines(), start=start)
    )


def _number_batch_files(output: str) -> str:
    """Number each read_files section independently, leaving notices intact."""
    import re

    sections = re.split(r"(?m)(^=== .*? ===\n)", output)
    for index in range(2, len(sections), 2):
        lines = sections[index].splitlines()
        numbered = []
        source_line = 1
        for line in lines:
            if line.startswith(("[TRUNCATED:", "[OMITTED:")):
                numbered.append(line)
            else:
                numbered.append(f"{source_line}: {line}")
                source_line += 1
        sections[index] = "\n".join(numbered)
    return "".join(sections)

# The instruction that closes the reading window — the recon analogue of the
# validator's _VERDICT_ONLY_INSTRUCTION (snodo/validators/llm_validator.py).
# The reading budget is spent, the read tools are withdrawn, and the agent is
# asked for the answer from what it has gathered. An answer reached on
# incomplete reading is a real answer. Unlike the validator, whose decision is
# a submit_verdict tool call that tool_choice can require, a recon answer is
# prose: with the tools withdrawn there is no call to force, so the ask rides
# on the instruction itself (Fixes #299).
_ANSWER_ONLY_INSTRUCTION = (
    "The read tools are no longer available. Answer the query now from what "
    "you have already gathered — do not narrate intentions or describe what "
    "you would read next. An answer reached on incomplete reading is a real "
    "answer: state what you found and note what remains unverified. Submit "
    "your answer using the submit_answer tool; a partial answer is still useful."
)

_SUBMIT_ANSWER_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_answer",
        "description": "Submit the answer to the recon query, including a partial answer if needed.",
        "parameters": {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
        },
    },
}


def _adapter_model_prefixes() -> tuple[str, ...]:
    """Namespace prefixes the coder adapters declare (``agy/``, ...).

    A subprocess CLI adapter owns its model catalog; a model in its namespace
    is meaningful to that binary and stripped before it is invoked. The
    prefix is what distinguishes such a string from one litellm can route.
    """
    try:
        from snodo.coders import CODER_REGISTRY
    except Exception:
        return ()
    prefixes: list[str] = []
    for cls in CODER_REGISTRY.values():
        prefix = getattr(cls, "model_prefix", "") or ""
        if prefix and prefix not in prefixes:
            prefixes.append(prefix)
    return tuple(prefixes)


#: Extra adapter namespaces a coder strips but that its ``model_prefix`` does
#: not declare: ``opencode-cli`` accepts the legacy ``opencode/`` form too
#: (SubprocessCoderAdapter._bare_model).
_ADAPTER_MODEL_PREFIX_ALIASES = ("opencode/",)


def _bare_agent_model(model: str) -> str:
    """Strip a coder adapter's namespace from *model*, or return ""."""
    prefixes = _adapter_model_prefixes() + _ADAPTER_MODEL_PREFIX_ALIASES
    for prefix in prefixes:
        if model.startswith(prefix):
            return model[len(prefix):]
    return ""


def _callable_default_model(configured: str) -> str:
    """Return a model this path can actually call for ``"default"``.

    ``"default"`` is the configured default model, but that model is not
    always one the provider call can route: a project whose coder is a
    subprocess CLI can carry that adapter's namespace (``opencode-cli/...``,
    ``agy/...``), which the adapter strips before invoking its binary and
    which litellm rejects outright. When the configured default is such a
    string, the adapter's own namespace is stripped — the bare model is the
    provider model the CLI would have used — and when nothing callable
    remains the built-in default is used. Either substitution is named on
    stderr so an operator can see which model recon actually called.
    """
    from snodo.config import DEFAULT_MODEL, ConfigManager

    if configured and ConfigManager._provider_for_model(configured) is not None:
        return configured

    bare = _bare_agent_model(configured) if configured else ""
    if bare and ConfigManager._provider_for_model(bare) is not None:
        _warn(
            f"configured default model {configured!r} names a coder adapter, "
            f"not a provider model; using {bare!r} for recon instead."
        )
        return bare

    _warn(
        f"configured default model {configured!r} is not a model this path "
        f"can call; using {DEFAULT_MODEL!r} for recon instead."
    )
    return DEFAULT_MODEL


def resolve_agent_model(agent: str) -> str:
    """Resolve 'default' to a callable configured model; pass-through otherwise.

    A named agent is returned unchanged — naming one is a deliberate override.
    ``"default"`` resolves to the configured default model, guarded so a
    coder-adapter namespaced string never reaches the provider call
    (:func:`_callable_default_model`).
    """
    if agent == "default":
        from snodo.config import ConfigManager
        return _callable_default_model(ConfigManager().get_model())
    return agent


def _warn(message: str) -> None:
    """Write a resolution warning to stderr. Primary output stays on stdout."""
    import sys
    print(f"Warning: {message}", file=sys.stderr)


def resolve_recon_agents(
    requested_n: int | None = None,
    recon_models: list[str] | None = None,
    recon_default_n: int = 1,
    explicit_agents: list[str] | None = None,
) -> list[list[str]]:
    """Resolve recon agents, retaining the legacy lanes-only return value."""
    lanes, _ = resolve_recon_agents_with_notice(
        requested_n=requested_n,
        recon_models=recon_models,
        recon_default_n=recon_default_n,
        explicit_agents=explicit_agents,
    )
    return lanes


def resolve_recon_agents_with_notice(
    requested_n: int | None = None,
    recon_models: list[str] | None = None,
    recon_default_n: int = 1,
    explicit_agents: list[str] | None = None,
    warn_unused: bool = True,
) -> tuple[list[list[str]], str | None]:
    """Resolve recon agents from config + CLI/MCP request into failover chains.

    Returns one *lane* per agent to run, in order. Each lane is an ordered
    chain of models: the lane calls its models in turn and the first that
    answers wins, so ``llm.recon.models`` is a priority list in behaviour and
    not only in name. A model that answers is never retried. The second return
    value explains any difference between the requested and actual agent count.

    Precedence (most specific wins):
      1. explicit_agents non-empty → one single-model lane per name. This is
         the deliberate fan-out: every requested agent is asked, in parallel,
         to compare answers.
      2. n = requested_n or recon_default_n or 1
      3. resolve n against recon_models:
         - models empty: one lane ``["default"]``; n>1 warns that duplicates
           add no value
         - n≤1: one lane holding the whole ordered list — every entry is
           reachable as a fallback, and the first that answers wins
         - n>1: n single-model lanes (deliberate fan-out). Fewer models than n
           runs what is configured and says so once; more models than n warns
           that the tail is unused, so an operator can tell which models run
           and why.
    """
    if explicit_agents:
        if requested_n is not None:
            _warn("explicit agents given; ignoring num_agents.")
        lanes = [[agent] for agent in explicit_agents]
        notice = None
        if requested_n is not None and requested_n != len(lanes):
            notice = (
                f"Requested {requested_n} agents, but {len(lanes)} ran because "
                "the explicit agents list determines the agent count."
            )
        return lanes, notice

    n = requested_n or recon_default_n or 1
    models = [m for m in (recon_models or []) if m]

    if not models:
        if n > 1:
            notice = (
                f"Requested {n} agents, but 1 ran because no recon models are "
                "configured. Set llm.recon.models to enable fan-out."
            )
            _warn(notice)
            return [["default"]], notice
        return [["default"]], None

    if n <= 1:
        return [list(models)], None

    lanes = [[model] for model in models[:n]]
    if len(models) < n:
        notice = (
            f"Requested {n} agents, but {len(models)} ran because only "
            f"{len(models)} recon model(s) are configured."
        )
        _warn(notice)
        return lanes, notice
    elif len(models) > n and warn_unused:
        unused = ", ".join(models[n:])
        _warn(
            f"num_agents={n} uses the first {n} recon model(s); unused: "
            f"{unused}. Use num_agents=1 to try the whole list in order."
        )
    return lanes, None


def normalize_recon_agents(agents: list) -> list[list[str]]:
    """Coerce an agent list into lanes.

    Accepts the flat ``["m1", "m2"]`` form (each a single-model lane) and the
    lane form ``[["m1"], ["m2", "m3"]]``, so callers written before failover
    keep working and a stored state file from before it still loads.
    """
    lanes: list[list[str]] = []
    for agent in agents:
        if isinstance(agent, str):
            lanes.append([agent])
        else:
            lanes.append(list(agent))
    return lanes or [["default"]]


def _notify_recon_observer(observer, model: str, agent: str, kind: str, detail: dict) -> None:
    if observer is None:
        return
    from datetime import datetime, timezone
    from snodo.recon.event_log import ReconEvent
    try:
        observer(ReconEvent(datetime.now(timezone.utc).isoformat(), -1, agent, model, kind, detail))
    except Exception:
        _logger.debug("Recon progress observer failed", exc_info=True)


def call_agent_chain(
    project_root: str,
    models: list[str],
    query: str,
    paths: list[str],
    agent_label: str,
    max_turns: int = RECON_DEFAULT_MAX_TOOL_TURNS,
    max_tokens: int = RECON_DEFAULT_MAX_TOKENS,
    observer=None,
    reasoning_effort: Optional[str] = None,
) -> ReconResult:
    """Ask *models* in order and return the first answer.

    Failover is for silence and faults: a model that raises, or that returns
    an empty result, hands off to the next. A model that answers is not
    retried — a poor answer is an answer. Each model is called at most once,
    so the number of calls is bounded by ``len(models)``; every attempt is
    recorded on the result so a caller can see which models were tried and
    why each one was passed over.
    """
    attempts: list[ReconAttempt] = []
    usage: list[dict] = []
    failed_results: list[ReconResult] = []
    for model_index, model in enumerate(models):
        if model_index:
            _notify_recon_observer(observer, model, agent_label, "failover", {"model": model})
        from snodo.infrastructure.provider_errors import (
            is_transient_provider_error, provider_retry_delay,
        )

        call_args = (project_root, model, query, paths, agent_label, max_turns, max_tokens)
        result = call_with_reasoning_effort(call_agent, reasoning_effort, *call_args, observer=observer)
        if result.error and is_transient_provider_error(result.error):
            attempts.append(ReconAttempt(model=model, error=result.error))
            usage.extend(result.usage)
            delay = provider_retry_delay(result.error)
            _notify_recon_observer(observer, model, agent_label, "failover", {"model": model, "retry": True})
            time.sleep(delay if delay is not None else 1.0)
            result = call_with_reasoning_effort(call_agent, reasoning_effort, *call_args, observer=observer)
        if not result.error and result.result.strip():
            result.attempts = attempts + [ReconAttempt(model=model)]
            result.usage = usage + result.usage
            return result
        failed_results.append(result)
        usage.extend(result.usage)
        attempts.append(
            ReconAttempt(model=model, error=result.error or "empty result")
        )

    tried = "; ".join(
        f"{a.model} ({a.error})" for a in attempts
    ) if attempts else "(none)"
    return ReconResult(
        agent=agent_label,
        model=models[-1] if models else "",
        result=next((r.result for r in reversed(failed_results) if r.result.strip()), ""),
        error=f"all models failed; tried {tried}",
        attempts=attempts,
        usage=usage,
        trace=max(
            (r.trace for r in failed_results if r.trace),
            key=lambda trace: trace.get("turns_used", 0),
            default={},
        ),
    )


def call_agent(
    project_root: str,
    model: str,
    query: str,
    paths: list[str],
    agent_label: str,
    max_turns: int = RECON_DEFAULT_MAX_TOOL_TURNS,
    max_tokens: int = RECON_DEFAULT_MAX_TOKENS,
    observer=None,
    reasoning_effort: Optional[str] = None,
) -> ReconResult:
    """Run a single recon agent: LLM with read-only tools, returning raw text.

    Public entry into the recon dispatch path for callers that need one
    synchronous agent call (e.g. survey judgements) without the background
    ReconManager state directories.
    """
    _notify_recon_observer(observer, model, agent_label, "start", {})
    import litellm
    from snodo.infrastructure.model_provenance import served_model_of
    litellm.suppress_debug_info = True
    path_context = ", ".join(paths) if paths else "./"
    system_msg = (
        f"You are a codebase exploration agent. Your task is to understand "
        f"the codebase and answer a query. You may only READ files — you "
        f"cannot write, edit, delete, or run commands.\n\n"
        f"Project root: {project_root}\n"
        f"Search paths: {path_context}\n"
    )
    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": f"Query: {query}"},
    ]
    final_answer = ""
    served_model: Optional[str] = None
    usage_records: list[dict] = []
    started = time.monotonic()
    def _usage_record(outcome: str) -> dict:
        return {
            "agent": agent_label,
            "model": model,
            "served_model": served_model,
            "provider": ConfigManager._provider_for_model(model),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_write_tokens": cache_write_tokens,
            "cost_usd": reported_cost,
            "duration_ms": round((time.monotonic() - started) * 1000, 2),
            "outcome": outcome,
        }
    input_tokens = output_tokens = cache_read_tokens = cache_write_tokens = None
    reported_cost = None
    def _record_response(response) -> None:
        nonlocal served_model, input_tokens, output_tokens
        nonlocal cache_read_tokens, cache_write_tokens, reported_cost
        served_model = served_model_of(response)
        response_usage = getattr(response, "usage", None)
        if response_usage is not None:
            def add(current, value):
                if value is None:
                    return current
                try:
                    return (current or 0) + int(value)
                except (TypeError, ValueError):
                    return current

            input_tokens = add(input_tokens, getattr(response_usage, "prompt_tokens", None))
            output_tokens = add(output_tokens, getattr(response_usage, "completion_tokens", None))
            details = getattr(response_usage, "prompt_tokens_details", None)
            cache_read = getattr(response_usage, "cache_read_input_tokens", None)
            if cache_read is None:
                cache_read = getattr(details, "cached_tokens", None)
            cache_read_tokens = add(cache_read_tokens, cache_read)
            cache_write_tokens = add(cache_write_tokens, getattr(response_usage, "cache_creation_input_tokens", None))
        hidden = getattr(response, "_hidden_params", None)
        cost = getattr(response, "response_cost", None)
        if cost is None and isinstance(hidden, dict):
            cost = hidden.get("response_cost")
        if cost is not None:
            try:
                reported_cost = (reported_cost or 0.0) + float(cost)
            except (TypeError, ValueError):
                pass

    from snodo.config import ConfigManager
    from snodo.tools.workspace import WorkspaceMCP
    from snodo.coders.litellm import ReadMemoryTracker, format_repeat_read_response
    workspace = WorkspaceMCP(project_root)
    read_tracker = ReadMemoryTracker(project_root)
    _logger.debug("recon: resolving API key for model=%s", model)
    api_base = ConfigManager.resolve_api_base(model)
    model_param = ConfigManager.resolve_litellm_model(model)
    extra_headers = ConfigManager.resolve_extra_headers(model, task_id="recon")
    api_key = ConfigManager().get_key_for_model(model)
    attempted_shape_models: set[str] = set()

    def _complete(with_read_tools: bool, force_answer: bool = False):
        kwargs = {
            "model": model_param,
            "messages": messages,
            "max_tokens": max_tokens,
        }
        kwargs.update(request_parameters(model_param, reasoning_effort))
        if api_key:
            kwargs["api_key"] = api_key
        if with_read_tools:
            kwargs["tools"] = _read_only_tools()
        if force_answer:
            kwargs["tools"] = [_SUBMIT_ANSWER_TOOL]
            kwargs["tool_choice"] = {"type": "function", "function": {"name": "submit_answer"}}
        if api_base:
            kwargs["api_base"] = api_base
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        from snodo.recon.provider_adaptation import complete_with_adaptation

        return complete_with_adaptation(litellm.completion, kwargs, model, attempted_shape_models)

    def _forced_answer(response):
        """Extract an answer from a forced-submit response, including providers
        that ignore tool_choice and return plain content instead.
        """
        choice = response.choices[0]
        msg = choice.message
        finish = getattr(choice, "finish_reason", None)
        answer = ""
        for tc in getattr(msg, "tool_calls", None) or []:
            if tc.function.name == "submit_answer":
                trace["tools_called"].append("submit_answer")
                try:
                    value = json.loads(tc.function.arguments)
                    answer = value.get("answer", "") if isinstance(value, dict) else ""
                except (json.JSONDecodeError, TypeError, AttributeError):
                    # A length-limited tool call can contain a useful prefix
                    # of the answer string despite incomplete JSON arguments.
                    import re
                    raw = str(tc.function.arguments or "")
                    match = re.search(r'"answer"\s*:\s*"', raw)
                    if match:
                        fragment = raw[match.end():]
                        try:
                            answer, _ = json.JSONDecoder().raw_decode('"' + fragment)
                        except json.JSONDecodeError:
                            for end in range(len(fragment), 0, -1):
                                try:
                                    answer = json.loads('"' + fragment[:end] + '"')
                                    break
                                except json.JSONDecodeError:
                                    continue
                if answer:
                    if trace["ended"] != "stalled":
                        trace["ended"] = "submitted_answer"
                    break
        if (
            not str(answer or "").strip()
            and (msg.content or "").strip()
            and _without_tool_output_echo(msg.content).strip()
        ):
            answer = _without_tool_output_echo(msg.content).strip()
        if finish in {"length", "max_tokens", "content_filter"}:
            nonlocal truncated
            truncated = True
            if trace["ended"] != "stalled":
                trace["ended"] = f"truncated:{finish}"
        return str(answer or ""), finish

    def _retry_forced_answer(response, retry: bool = True):
        answer, finish = _forced_answer(response)
        if answer.strip() or not retry:
            return answer, finish
        messages.append({"role": "user", "content": (
            "Your previous final response did not contain a usable answer. "
            "Please provide whatever partial answer you can; a partial answer is still useful."
        )})
        retry = _complete(with_read_tools=False, force_answer=True)
        _record_response(retry)
        retry_answer, retry_finish = _forced_answer(retry)
        if not retry_answer.strip():
            if getattr(retry.choices[0].message, "tool_calls", None):
                nonlocal truncated
                truncated = True
                if not str(trace["ended"]).startswith("truncated:"):
                    trace["ended"] = "truncated:tool_calls"
            if truncated:
                retry_answer = "\n\n".join(
                    prose for item in earlier_prose
                    if (prose := _without_tool_output_echo(item))
                )
        return retry_answer, retry_finish

    turns_used = 0
    stall_streak = 0
    raw_turn = 0
    trace = {"turns_used": 0, "tools_called": [], "ended": "unknown"}
    earlier_prose: list[str] = []
    tool_outputs: list[str] = []
    gathered_findings: list[str] = []
    truncated = False

    def _without_tool_output_echo(text: str) -> str:
        # Providers can copy retrieved content into assistant messages; compare
        # against this agent's own tool results before treating it as prose.
        normalized = " ".join(text.split())
        remaining = text
        for output in tool_outputs:
            if output:
                remaining = remaining.replace(output, "")
        normalized_remaining = " ".join(remaining.split())
        if normalized_remaining != " ".join(text.split()):
            return normalized_remaining
        if len(normalized) < 80:
            return normalized_remaining
        source = " ".join(" ".join(output.split()) for output in tool_outputs)
        if source and SequenceMatcher(
            None, normalized, source, autojunk=False,
        ).find_longest_match().size >= len(normalized) * 0.6:
            return ""
        return normalized_remaining

    max_raw_turns = max_turns * (_MAX_STALL_TURNS + 1) + _MAX_STALL_TURNS + 2
    while raw_turn < max_raw_turns:
        is_final_turn = turns_used >= max_turns or stall_streak >= _MAX_STALL_TURNS
        if is_final_turn:
            if stall_streak >= _MAX_STALL_TURNS and turns_used < max_turns:
                trace["ended"] = "stalled"
            messages.append({"role": "user", "content": _ANSWER_ONLY_INSTRUCTION})
        try:
            response = _complete(with_read_tools=not is_final_turn, force_answer=is_final_turn)
        except Exception as e:
            _notify_recon_observer(observer, model, agent_label, "failure", {"error": str(e)})
            usage_records.append(_usage_record("failed"))
            return ReconResult(
                agent=agent_label,
                model=model,
                result=final_answer.strip(),
                error=str(e),
                usage=usage_records,
                trace=trace,
            )
        _record_response(response)

        choice = response.choices[0]
        msg = choice.message
        text = msg.content or ""
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason in {"length", "max_tokens", "content_filter"}:
            truncated = True
        trace["turns_used"] = raw_turn + 1
        if getattr(msg, "tool_calls", None) and text.strip():
            earlier_prose.append(text.strip())

        if (not hasattr(msg, "tool_calls") or not msg.tool_calls) and not is_final_turn and not (
            finish_reason in {"length", "max_tokens"} and not text.strip()
        ):
            if raw_turn == 0 and not text:
                _logger.warning(
                    "Recon agent disengaged on turn 0 — model=%s, "
                    "content=%r",
                    model, msg.content,
                )
            # Prose delivered without a tool call is the agent
            # concluding: its text is the answer. Prose on a
            # tool-calling turn is narration between reads, never
            # the answer, so it is not accumulated here (Fixes #299).
            if (
                not truncated and turns_used > 0
                and is_answer_announcement(text)
            ):
                messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user", "content": _ANSWER_ONLY_INSTRUCTION})
                trace["ended"] = "prose"
                try:
                    forced = _complete(with_read_tools=False, force_answer=True)
                except Exception as e:
                    _notify_recon_observer(observer, model, agent_label, "failure", {"error": str(e)})
                    usage_records.append(_usage_record("failed"))
                    return ReconResult(
                        agent=agent_label, model=model, result="", error=str(e),
                        usage=usage_records, trace=trace,
                    )
                _record_response(forced)
                final_answer, finish_reason = _retry_forced_answer(forced, retry=False)
                if is_answer_announcement(final_answer):
                    final_answer = ""
                if not final_answer.strip() and not str(trace["ended"]).startswith("truncated:"):
                    trace["ended"] = "announced_without_answer"
                break
            final_answer = text
            if text.strip():
                earlier_prose.append(text.strip())
            if trace["ended"] != "stalled":
                trace["ended"] = "prose" if not truncated else f"truncated:{finish_reason}"
            break

        if is_final_turn or (
            finish_reason in {"length", "max_tokens"} and not text.strip()
            and not getattr(msg, "tool_calls", None)
        ):
            final_answer, finish_reason = _retry_forced_answer(response)
            if not final_answer.strip() and not str(trace["ended"]).startswith("truncated:"):
                trace["ended"] = f"empty_final:{finish_reason or 'no_answer'}"
            break

        # Execute read-only tool calls
        messages.append({"role": "assistant", "content": text, "tool_calls": [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in msg.tool_calls
        ]})

        from snodo.recon.event_log import ReconEventLog
        tool_summaries = []
        for tc in msg.tool_calls:
            try:
                parsed_args = json.loads(tc.function.arguments)
            except (json.JSONDecodeError, TypeError):
                parsed_args = {}
            tool_summaries.append({"name": tc.function.name, "arguments": ReconEventLog.summarize_arguments(parsed_args) if isinstance(parsed_args, dict) else {}})
        _notify_recon_observer(observer, model, agent_label, "tool_turn", {"tools": tool_summaries})
        turn_progressed = False
        for tc in msg.tool_calls:
            name = tc.function.name
            trace["tools_called"].append(name)
            try:
                args = json.loads(tc.function.arguments)
            except (json.JSONDecodeError, TypeError):
                args = {}

            if name not in _RECON_READ_TOOLS:
                result = f"Error: unknown tool: {name}"
            else:
                prev_turn = read_tracker.check_read(name, args)
                if prev_turn is not None:
                    result = format_repeat_read_response(name, args, prev_turn)
                else:
                    result = _execute_recon_read(name, args, workspace)
                    read_tracker.record_read(name, args, raw_turn + 1)
                    turn_progressed = True

            bounded_result = model_tool_result_text(str(result))
            if result.strip() and not result.startswith("Tool error:"):
                gathered_findings.append(bounded_result.strip())

            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": bounded_result,
            })
            if bounded_result.strip():
                tool_outputs.append(bounded_result.strip())
        if turn_progressed:
            turns_used += 1
            stall_streak = 0
        else:
            stall_streak += 1
        raw_turn += 1
        trace["turns_used"] = turns_used
    else:
        # Reached only when the loop was never broken: the reading
        # budget is spent and the agent was still calling tools on
        # its last budgeted turn. Ask once more with the read tools
        # withdrawn — the same terminal step the validator loop uses
        # (llm_validator._VERDICT_ONLY_INSTRUCTION) — and return the
        # answer from what it gathered. A hallucinated tool call
        # here is not honoured: the tools were withdrawn precisely
        # so the agent would say what it found (Fixes #299).
        messages.append({
            "role": "user",
            "content": _ANSWER_ONLY_INSTRUCTION,
        })
        try:
            response = _complete(with_read_tools=False, force_answer=True)
        except Exception as e:
            _notify_recon_observer(observer, model, agent_label, "failure", {"error": str(e)})
            usage_records.append(_usage_record("failed"))
            return ReconResult(
                agent=agent_label,
                model=model,
                result=final_answer.strip(),
                error=str(e),
                usage=usage_records,
                trace=trace,
            )
        _record_response(response)
        choice = response.choices[0]
        msg = choice.message
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason in {"length", "max_tokens", "content_filter"}:
            truncated = True
        final_answer, finish_reason = _retry_forced_answer(response)
        if not final_answer.strip() and trace["ended"] != "truncated:tool_calls":
            trace["ended"] = f"empty_final:{finish_reason or 'no_answer'}"
        trace["turns_used"] = raw_turn + 1

    if truncated and final_answer.strip():
        if str(trace.get("ended", "")).startswith("truncated:"):
            finish_reason = str(trace["ended"]).split(":", 1)[1]
        truncation_note = f"Output was truncated (finish_reason={finish_reason})."
        final_answer = (final_answer.rstrip() + "\n\n" + truncation_note).strip()
        if trace["ended"] != "stalled":
            trace["ended"] = f"truncated:{finish_reason}"
    elif trace["ended"] == "unknown":
        trace["ended"] = "completed"

    if not final_answer.strip():
        _notify_recon_observer(observer, model, agent_label, "failure", {"error": trace.get("ended", "empty result")})
        _logger.warning(
            "Recon agent returned empty result on model=%s — ending=%s, output_tokens=%s",
            model, trace.get("ended", "unknown"), output_tokens,
        )
        return ReconResult(
            agent=agent_label, model=model,
            result="",
            error=(
                f"Model returned tool calls instead of an answer after {trace['turns_used']} turns."
                if trace["ended"] == "truncated:tool_calls"
                else (
                    "Final answer unavailable; the agent announced an answer and gave none "
                    f"(run ended with {trace['ended']})."
                    if trace["ended"] == "announced_without_answer"
                    else f"Final answer unavailable; run ended with {trace['ended']}."
                )
            ),
            served_model=served_model,
            usage=[_usage_record("failed")],
            trace=trace,
        )

    _notify_recon_observer(observer, model, agent_label, "finish", {})
    return ReconResult(
        agent=agent_label,
        model=model,
        result=final_answer.strip(),
        error=(f"Output was truncated (finish_reason={finish_reason})." if truncated else None),
        served_model=served_model,
        usage=[_usage_record("succeeded")],
        trace=trace,
    )


class ReconManager:
    """Manages recon operations in .snodo/recons/ directories.

    Mirrors JobManager pattern — each recon is a subdirectory with
    state.json and results.json.
    """

    def __init__(self, project_root: str):
        snodo_dir = Path(project_root) / ".snodo"
        if not snodo_dir.is_dir():
            raise ValueError(f"Not a snodo project: {project_root} (no .snodo/ directory)")
        self.recons_dir = snodo_dir / "recons"
        self.recons_dir.mkdir(exist_ok=True)
        self.project_root = project_root

    def _generate_id(self) -> str:
        """Generate a unique recon ID: rec_<6-hex> from time.time_ns()."""
        for _ in range(10):
            raw = time.time_ns()
            recon_id = f"rec_{raw & 0xffffff:06x}"
            if not (self.recons_dir / recon_id).exists():
                return recon_id
            time.sleep(0.001)
        raise ReconError("Failed to generate unique recon ID after 10 attempts")

    def _recon_dir(self, recon_id: str) -> Path:
        recon_path = self.recons_dir / recon_id
        if not recon_path.is_dir():
            raise ReconError(f"Recon not found: {recon_id}")
        return recon_path

    def _save_state(self, recon_dir: Path, state: dict) -> None:
        state_path = recon_dir / "state.json"
        tmp_path = recon_dir / "state.json.tmp"
        with open(tmp_path, "w") as f:
            json.dump(state, f, indent=2)
        os.replace(str(tmp_path), str(state_path))

    def _load_state(self, recon_dir: Path) -> dict:
        state_path = recon_dir / "state.json"
        if not state_path.exists():
            raise ReconError(f"No state.json in {recon_dir.name}")
        with open(state_path) as f:
            return json.load(f)

    def _save_results(self, recon_dir: Path, results: list) -> None:
        results_path = recon_dir / "results.json"
        tmp_path = recon_dir / "results.json.tmp"
        payload = []
        for r in results:
            if isinstance(r, ReconResult):
                payload.append(r.model_dump())
            else:
                payload.append(r)
        with open(tmp_path, "w") as f:
            json.dump(payload, f, indent=2)
        os.replace(str(tmp_path), str(results_path))

    def _load_results(self, recon_dir: Path) -> list:
        results_path = recon_dir / "results.json"
        if not results_path.exists():
            return []
        with open(results_path) as f:
            return json.load(f)

    def _run_recon(self, recon_id: str, query: str, paths: list[str],
                   agents: list, max_tool_turns: int = RECON_DEFAULT_MAX_TOOL_TURNS,
                   max_tokens: int = RECON_DEFAULT_MAX_TOKENS,
                   deadline_seconds: int = RECON_DEFAULT_DEADLINE_SECONDS,
                   reasoning_effort: Optional[str] = None) -> None:
        """Background entry point — fans out agents, writes results, updates state."""
        try:
            call_with_reasoning_effort(self._run_recon_impl, reasoning_effort, recon_id, query, paths, agents, max_tool_turns, max_tokens, deadline_seconds)
        except Exception as e:
            _logger.debug("Recon background task error for %s: %s", recon_id, e)
            try:
                recon_dir = self._recon_dir(recon_id)
                state = self._load_state(recon_dir)
                if state.get("status") not in _TERMINAL_STATUSES:
                    state["status"] = "failed"
                    state["completed_at"] = time.time()
                    self._save_state(recon_dir, state)
                    self._append_completion_event(state, self._load_results(recon_dir))
            except Exception:
                _logger.exception("Could not record failed recon %s", recon_id)

    def _append_completion_event(self, state: dict, results: list) -> None:
        """Record a terminal recon using the result/state files as written."""
        succeeded = sum(
            1 for result in results
            if not (result.get("error") if isinstance(result, dict) else getattr(result, "error", None))
        )
        failed = max(
            len(results) - succeeded,
            len(state.get("agents", [])) - succeeded,
        )
        completed_at = state["completed_at"]
        created_at = state["created_at"]
        audit_log = _audit_log_for_project(self.project_root)
        session_id = _active_session_id(self.project_root)
        event_data = {
            "recon_id": state["recon_id"],
            "status": state["status"],
            "succeeded_agents": succeeded,
            "failed_agents": failed,
            "duration": max(0.0, completed_at - created_at),
            "completed_at": completed_at,
            "summary": _recon_answer_summary(results),
            "usage": [
                {
                    "role": "recon", "task_ref": None, "attempt": None,
                    "agent": result.get("agent"),
                    "model": item.get("model", ""),
                    "served_model": item.get("served_model"),
                    "provider": item.get("provider"), "calls": 1,
                    "input_tokens": item.get("input_tokens"),
                    "output_tokens": item.get("output_tokens"),
                    "cache_read_tokens": item.get("cache_read_tokens"),
                    "cache_write_tokens": item.get("cache_write_tokens"),
                    "cost_usd": _reported_cost_usd(item),
                    "duration_ms": item.get("duration_ms"),
                    "outcome": "succeeded" if item.get("outcome") in ("success", "succeeded") else "failed",
                    "error_class": item.get("error_class"),
                }
                for result in [r.model_dump() if isinstance(r, ReconResult) else r for r in results]
                if isinstance(result, dict)
                for item in (result.get("usage") or []) if isinstance(item, dict)
            ],
        }
        from snodo.recon.cloud_answers import add_answers

        add_answers(event_data, results, self.project_root, session_id, audit_log)
        audit_log.append_event("recon_completed", event_data)
        # Recon completion is already recorded locally. Cloud delivery is an
        # independent best-effort side effect, shared by CLI and MCP callers.
        try:
            from snodo.infrastructure.cloud_sync import sync_if_enabled

            sync_if_enabled(session_id, self.project_root, audit_log)
        except Exception:  # noqa: BLE001 — cloud sync must never fail a recon
            _logger.debug("Could not start cloud sync after recon completion", exc_info=True)

    def _run_recon_impl(self, recon_id: str, query: str, paths: list[str],
                        agents: list, max_tool_turns: int = RECON_DEFAULT_MAX_TOOL_TURNS,
                        max_tokens: int = RECON_DEFAULT_MAX_TOKENS,
                        deadline_seconds: int = RECON_DEFAULT_DEADLINE_SECONDS,
                        reasoning_effort: Optional[str] = None) -> None:
        recon_dir = self.recons_dir / recon_id

        lanes = normalize_recon_agents(agents)
        resolved_lanes = []
        for lane in lanes:
            resolved = [resolve_agent_model(model) for model in lane]
            resolved_lanes.append((lane[0], resolved))

        from snodo.recon.event_log import ReconEventLog
        event_log = ReconEventLog(recon_dir)
        results = []
        # Persist each lane as it finishes. A recon interrupted while another
        # provider is still running must not lose completed answers/traces.
        self._save_results(recon_dir, results)
        executor = ThreadPoolExecutor(max_workers=min(len(resolved_lanes), 4))
        try:
            futures = {}
            for lane_position, (agent_label, models) in enumerate(resolved_lanes):
                def observe(event, lane=lane_position):
                    event_log.append(lane, event.agent, event.model, event.kind, event.detail)
                chain_args = (self.project_root, models, query, paths, agent_label, max_tool_turns, max_tokens)
                chain_kwargs = recon_call_kwargs(call_agent_chain, reasoning_effort, observe)
                future = executor.submit(call_agent_chain, *chain_args, **chain_kwargs)
                futures[future] = (lane_position, agent_label)

            pending = set(futures)
            deadlines = {future: time.monotonic() + deadline_seconds for future in futures}
            while pending:
                expired = [future for future in pending if time.monotonic() >= deadlines[future]]
                for future in expired:
                    future.cancel()
                    lane_position, agent_label = futures[future]
                    results.append(ReconResult(
                        agent=agent_label, lane=lane_position, model="", result="",
                        error=f"Agent deadline exceeded ({deadline_seconds} seconds).",
                        trace={"ended": "deadline_exceeded", "deadline_seconds": deadline_seconds},
                    ))
                    pending.remove(future)
                    self._save_results(recon_dir, results)
                if not pending:
                    break
                done = {future for future in pending if future.done()}
                if not done:
                    time.sleep(min(0.05, max(0.001, min(deadlines[f] for f in pending) - time.monotonic())))
                    continue
                for future in done:
                    lane_position, agent_label = futures[future]
                    try:
                        result = future.result()
                    except Exception as e:
                        result = ReconResult(
                            agent=agent_label,
                            lane=lane_position,
                            model="",
                            result="",
                            error=str(e),
                            trace={"ended": "error"},
                        )
                    result.lane = lane_position
                    results.append(result)
                    self._save_results(recon_dir, results)
                    pending.remove(future)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        state = self._load_state(recon_dir)
        succeeded = sum(1 for r in results if isinstance(r, ReconResult) and not r.error)
        state["status"] = "complete" if succeeded > 0 else "failed"
        state["completed_at"] = time.time()
        self._save_state(recon_dir, state)
        self._append_completion_event(state, results)

    def submit(self, query: str, paths: list[str],
               agents: Optional[list] = None,
               max_tool_turns: int = RECON_DEFAULT_MAX_TOOL_TURNS,
               max_tokens: int = RECON_DEFAULT_MAX_TOKENS,
               deadline_seconds: int = RECON_DEFAULT_DEADLINE_SECONDS,
               reasoning_effort: Optional[str] = None) -> str:
        """Submit a recon query — returns immediately with a recon_id.

        Args:
            query: The exploration question
            paths: List of paths to search within
            agents: One failover chain per agent. A flat list
                    ``["m1", "m2"]`` runs two single-model agents in
                    parallel; a nested list ``[["m1", "m2"]]`` runs one
                    agent that tries m1 then m2. ``"default"`` resolves to
                    the configured model. Named models pass through directly.

        Returns:
            Recon ID string (rec_...)
        """
        if agents is None:
            agents = ["default"]

        lanes = normalize_recon_agents(agents)

        recon_id = self._generate_id()
        recon_dir = self.recons_dir / recon_id
        recon_dir.mkdir()

        state = {
            "recon_id": recon_id,
            "query": query,
            "paths": paths,
            "agents": lanes,
            "status": "running",
            "created_at": time.time(),
            "pid": os.getpid(),
            "completed_at": None,
        }
        self._save_state(recon_dir, state)

        _audit_log_for_project(self.project_root).append_event("recon_started", {
            "recon_id": recon_id,
            "query": query,
            "paths": paths,
            "agent_count": len(lanes),
            "agent_models": lanes,
            "session_id": _active_session_id(self.project_root),
            "created_at": state["created_at"],
        })

        thread = Thread(
            target=self._run_recon,
            args=(recon_id, query, paths, lanes),
            kwargs=recon_run_kwargs(self._run_recon, reasoning_effort, max_tool_turns, max_tokens, deadline_seconds),
            daemon=True,
        )
        thread.start()
        _threads.append(thread)

        return recon_id

    def shutdown(self, timeout: float = 5.0) -> None:
        """Wait for background recon threads and a bounded answer-upload wait."""
        for thread in _threads:
            thread.join(timeout=timeout)
        _threads.clear()
        from snodo.recon.cloud_answers import wait_for_uploads

        wait_for_uploads()

    def get_status(self, recon_id: str) -> dict:
        """Get the current status of a recon.

        Include answers persisted so far and identify lanes that have not
        produced a result yet. A stopped recon carries its full recorded output.
        """
        recon_dir = self._recon_dir(recon_id)
        state = self._load_state(recon_dir)
        results = self._load_results(recon_dir)
        completed_agents = {
            result.get("agent") for result in results if isinstance(result, dict)
        }
        pending_agents = [
            lane[0] if isinstance(lane, list) else lane
            for lane in state.get("agents", [])
            if (lane[0] if isinstance(lane, list) else lane) not in completed_agents
        ]
        return {**state, "results": results, "pending_agents": pending_agents}

    def get_results(self, recon_id: str) -> dict:
        """Get the raw results of a terminal recon.

        A failure is a result too: a failed recon reports what stopped it
        rather than refusing. A recon still running has nothing to hand over.
        """
        recon_dir = self._recon_dir(recon_id)
        state = self._load_state(recon_dir)
        status = state.get("status")
        if status not in _TERMINAL_STATUSES:
            raise ReconError(
                f"Recon {recon_id} is not complete (status: {status})"
            )
        results = self._load_results(recon_dir)
        return {
            "recon_id": recon_id,
            "status": status,
            "results": results,
        }

    def list_recons(self, limit: int = 20) -> list:
        """List recent recons, newest first."""
        recons = []
        if not self.recons_dir.exists():
            return recons

        for entry in self.recons_dir.iterdir():
            if not entry.is_dir() or not entry.name.startswith("rec_"):
                continue
            try:
                state = self._load_state(entry)
                recons.append({
                    "recon_id": entry.name,
                    "query": state.get("query", ""),
                    "status": state.get("status", "unknown"),
                    "created_at": state.get("created_at", 0),
                    "agents": state.get("agents", []),
                })
            except (ReconError, json.JSONDecodeError):
                continue

        recons.sort(key=lambda r: r["created_at"], reverse=True)
        return recons[:limit]
