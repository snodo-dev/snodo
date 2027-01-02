"""Provider failures hand a single dispatch to an untried coder."""
from types import SimpleNamespace

import pytest

from snodo.coders.base import (
    AdapterError, CoderTimeoutError, CoderUnavailableError, LLMCallError,
    ParseError, TurnBudgetExhausted,
)
from snodo.core.interfaces import NoFileOperationsError
from snodo.engine.nodes.coder_takeover import execute_with_takeover


class StandIn:
    def __init__(self, model, **kwargs):
        self.model = model
        self.reasoning_effort = None


def setup(monkeypatch, tmp_path, outcomes, fallback=("second", "third"), pinned=None):
    import snodo.coders
    import snodo.coders.inert_settings
    import snodo.infrastructure.config

    settings = SimpleNamespace(fallback=list(fallback), max_tokens=100, max_tool_turns=5,
                               timeout_seconds=30, silence_timeout_seconds=10,
                               reasoning_effort=None, sandboxed=False)
    monkeypatch.setattr(snodo.infrastructure.config, "load_llm_config", lambda: SimpleNamespace(coder=settings))
    monkeypatch.setattr(snodo.coders, "resolve_adapter_class", lambda model: StandIn)
    monkeypatch.setattr(snodo.coders, "resolve_coder_name", lambda **kwargs: "standin")
    monkeypatch.setattr(snodo.coders.inert_settings, "explicit_coder_settings", lambda *args: {})
    monkeypatch.setattr(snodo.coders.inert_settings, "report_inert_coder_settings", lambda *args, **kwargs: None)
    monkeypatch.setattr("sys.argv", ["snodo"])
    calls, events, progress = [], [], []
    work = tmp_path / "work.txt"

    def execute(task, token, coder, workspace, git, **kwargs):
        calls.append((coder.model, kwargs["memory_summary"], task.depth, token))
        outcome = outcomes[coder.model]
        if isinstance(outcome, Exception):
            work.write_text("unfinished")
            raise outcome
        if len(calls) > 1:
            assert work.read_text() == "unfinished"
        return [outcome]

    mode = SimpleNamespace(coder_config={"model": pinned} if pinned else {})
    builder = SimpleNamespace(
        coder=StandIn("first"), protocol=SimpleNamespace(initial_mode="producer", get_mode=lambda mode: mode_obj),
        workspace_mcp=SimpleNamespace(project_root=tmp_path), git_mcp=None,
        _job_id=None, _default_model="judge", _validator_runner=SimpleNamespace(_completion_fn=None), _project_context_cache={},
        executor_fn=execute, _coder_memory_summary=lambda state: "history",
        _audit=lambda event, data: events.append((event, data)), _progress=progress.append,
    )
    mode_obj = mode
    state = SimpleNamespace(task=SimpleNamespace(depth=0), validation_token=object(), current_mode="producer")
    return builder, state, calls, events, progress


def exhausted():
    return LLMCallError("The usage limit has been reached")


@pytest.mark.parametrize("failures", [1, 2])
def test_takeover_preserves_work_and_attempt(monkeypatch, tmp_path, failures):
    outcomes = {"first": exhausted(), "second": exhausted() if failures == 2 else "done", "third": "done"}
    builder, state, calls, events, progress = setup(monkeypatch, tmp_path, outcomes)
    assert execute_with_takeover(builder, state) == ["done"]
    assert [call[0] for call in calls] == ["first", "second", "third"][:failures + 1]
    assert all(call[2:] == (0, state.validation_token) for call in calls)
    assert all("Another coder stopped before it was done" in call[1] for call in calls[1:])
    assert len(events) == failures and all(event == "coder_respawned" for event, _ in events)
    assert any(f"coder model: {calls[-1][0]} (source: fallback)" == line for line in progress)


def test_exhaustion_names_all_models(monkeypatch, tmp_path):
    builder, state, calls, _, _ = setup(monkeypatch, tmp_path, {name: exhausted() for name in ("first", "second", "third")})
    with pytest.raises(LLMCallError, match="first, second, third"):
        execute_with_takeover(builder, state)
    assert len(calls) == 3


@pytest.mark.parametrize("error", [LLMCallError("bad result"), ParseError("The usage limit has been reached"),
    CoderTimeoutError("The usage limit has been reached"), TurnBudgetExhausted("The usage limit has been reached"),
    CoderUnavailableError("missing"), NoFileOperationsError("no files")])
def test_other_failures_do_not_take_over(monkeypatch, tmp_path, error):
    builder, state, calls, events, _ = setup(monkeypatch, tmp_path, {"first": error})
    with pytest.raises(type(error)):
        execute_with_takeover(builder, state)
    assert len(calls) == 1 and not events


@pytest.mark.parametrize("pin", ["cli", "mode"])
def test_pinned_model_is_not_replaced(monkeypatch, tmp_path, pin):
    builder, state, calls, events, _ = setup(monkeypatch, tmp_path, {"first": exhausted()}, pinned="first" if pin == "mode" else None)
    if pin == "cli":
        monkeypatch.setattr("sys.argv", ["snodo", "run", "--model", "first"])
    with pytest.raises(LLMCallError):
        execute_with_takeover(builder, state)
    assert len(calls) == 1 and not events


def test_empty_fallback_keeps_original_error(monkeypatch, tmp_path):
    error = exhausted()
    builder, state, calls, _, _ = setup(monkeypatch, tmp_path, {"first": error}, fallback=())
    with pytest.raises(LLMCallError) as caught:
        execute_with_takeover(builder, state)
    assert caught.value is error and len(calls) == 1


def test_subprocess_failure_keeps_unfinished_files(monkeypatch, tmp_path):
    import subprocess
    from snodo.coders.agy_adapter import AGYAdapter
    from snodo.core.interfaces import TaskSpec

    coder = AGYAdapter(workspace=tmp_path)
    coder._provider_takeover_enabled = True
    monkeypatch.setattr(coder, "_record_binary_provenance", lambda: None)

    def run(*args):
        (tmp_path / "unfinished.txt").write_text("partial")
        return subprocess.CompletedProcess([], 1, "working\n", "The usage limit has been reached\n")

    monkeypatch.setattr(coder, "_run_subprocess", run)
    with pytest.raises(LLMCallError, match="usage limit"):
        coder._run_in_place(TaskSpec(description="work", constraints=[], project_context={}))
    assert (tmp_path / "unfinished.txt").read_text() == "partial"
