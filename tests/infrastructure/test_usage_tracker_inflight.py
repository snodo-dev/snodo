"""In-flight tracking from the litellm UsageTracker hook."""

from __future__ import annotations

import json
from types import SimpleNamespace

from snodo.infrastructure.inflight_calls import read_calls
from snodo.infrastructure.usage_tracker import UsageTracker, register_usage_tracker


def _setup_job(tmp_path, job_id="j_inflight_01"):
    job_dir = tmp_path / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(
        json.dumps({"job_id": job_id, "usage": []}), encoding="utf-8"
    )
    return job_dir


def _kwargs(call_id="call-1", model="gpt-test", role="coder", task_id="task_1"):
    return {
        "litellm_call_id": call_id,
        "model": model,
        "metadata": {"role": role, "task_id": task_id},
    }


def test_pre_call_begins_and_success_ends_inflight_call(tmp_path, monkeypatch):
    job_id = "j_inflight_success"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    tracker = UsageTracker()
    kwargs = _kwargs(model="gpt-test", role="coder", task_id="task_1")
    tracker.log_pre_api_call("gpt-test", [{"content": "secret prompt"}], kwargs)

    calls = read_calls(job_dir)
    assert len(calls) == 1
    assert calls[0]["id"] == "call-1"
    assert calls[0]["role"] == "coder"
    assert calls[0]["model"] == "gpt-test"
    assert calls[0]["task_ref"] == "task_1"
    stored = (job_dir / "inflight.json").read_text(encoding="utf-8")
    assert "secret prompt" not in stored

    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2)
    )
    tracker.log_success_event(kwargs, response, 1.0, 1.5)
    assert read_calls(job_dir) == []


def test_pre_call_begins_and_failure_ends_inflight_call(tmp_path, monkeypatch):
    job_id = "j_inflight_failure"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    tracker = UsageTracker()
    kwargs = _kwargs(call_id="call-2", role="validator", task_id="1.1_task")
    tracker.log_pre_api_call("gpt-test", [], kwargs)
    assert [c["id"] for c in read_calls(job_dir)] == ["call-2"]

    tracker.log_failure_event(kwargs, RuntimeError("boom"), 1.0, 1.2)
    assert read_calls(job_dir) == []


def test_pre_call_without_job_folder_writes_nothing_and_does_not_raise(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", "j_missing")
    tracker = UsageTracker()
    tracker.log_pre_api_call("gpt-test", [], _kwargs())
    assert not (tmp_path / ".snodo").exists()


def test_pre_call_without_metadata_does_nothing(tmp_path, monkeypatch):
    job_id = "j_inflight_missing_meta"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    tracker = UsageTracker()
    tracker.log_pre_api_call("gpt-test", [], {"model": "gpt-test"})
    tracker.log_pre_api_call(
        "gpt-test", [], {"litellm_call_id": "c", "model": "gpt-test", "metadata": {}}
    )
    assert read_calls(job_dir) == []


def test_success_record_is_unchanged_by_inflight_hook(tmp_path, monkeypatch):
    job_id = "j_inflight_record"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    tracker = UsageTracker()
    kwargs = _kwargs(call_id="call-3", task_id="task_3")
    tracker.log_pre_api_call("gpt-test", [], kwargs)
    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7)
    )
    tracker.log_success_event(kwargs, response, 10.0, 10.25)

    state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
    assert len(state["usage"]) == 1
    record = state["usage"][0]
    assert set(record) == {
        "timestamp",
        "model",
        "served_model",
        "provider",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "cost",
        "cost_source",
        "duration_ms",
        "outcome",
        "job_id",
        "task_id",
        "role",
    }
    assert record["model"] == "gpt-test"
    assert record["input_tokens"] == 11
    assert record["output_tokens"] == 7
    assert record["total_tokens"] == 18
    assert record["outcome"] == "success"
    assert record["job_id"] == job_id
    assert record["task_id"] == "task_3"
    assert record["role"] == "coder"


def test_register_usage_tracker_sets_all_three_callback_lists():
    module = SimpleNamespace()
    register_usage_tracker(module)
    register_usage_tracker(module)

    for name in ("success_callback", "failure_callback", "input_callback"):
        callbacks = getattr(module, name)
        assert len(callbacks) == 2
        assert all(isinstance(cb, UsageTracker) for cb in callbacks)
    assert module.success_callback[0] is not module.success_callback[1]
    assert module.failure_callback[0] is not module.failure_callback[1]
    assert module.input_callback[0] is not module.input_callback[1]


def test_input_callback_tracker_writes_no_usage_record(tmp_path, monkeypatch):
    job_id = "j_inflight_input"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    module = SimpleNamespace()
    register_usage_tracker(module)
    input_tracker = module.input_callback[0]
    input_tracker.log_pre_api_call("gpt-test", [], _kwargs(call_id="call-4"))

    assert [c["id"] for c in read_calls(job_dir)] == ["call-4"]
    state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
    assert state["usage"] == []


def test_success_saves_usage_before_ending_inflight_call(tmp_path, monkeypatch):
    job_id = "j_inflight_success_order"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    import snodo.infrastructure.usage_tracker as usage_tracker_module

    tracker = UsageTracker()
    kwargs = _kwargs(call_id="call-order-success")
    tracker.log_pre_api_call("gpt-test", [], kwargs)
    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2)
    )

    original_end_call = usage_tracker_module.end_call
    observed = {}

    def _checking_end_call(job_dir_arg, call_id):
        state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
        observed["usage_at_end"] = list(state["usage"])
        observed["inflight_at_end"] = [c["id"] for c in read_calls(job_dir)]
        original_end_call(job_dir_arg, call_id)

    monkeypatch.setattr(usage_tracker_module, "end_call", _checking_end_call)
    tracker.log_success_event(kwargs, response, 1.0, 1.5)

    assert observed["inflight_at_end"] == ["call-order-success"]
    assert len(observed["usage_at_end"]) == 1
    assert observed["usage_at_end"][0]["outcome"] == "success"
    assert read_calls(job_dir) == []


def test_failure_saves_usage_before_ending_inflight_call(tmp_path, monkeypatch):
    job_id = "j_inflight_failure_order"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    import snodo.infrastructure.usage_tracker as usage_tracker_module

    tracker = UsageTracker()
    kwargs = _kwargs(call_id="call-order-failure", role="validator", task_id="1.1_task")
    tracker.log_pre_api_call("gpt-test", [], kwargs)

    original_end_call = usage_tracker_module.end_call
    observed = {}

    def _checking_end_call(job_dir_arg, call_id):
        state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
        observed["usage_at_end"] = list(state["usage"])
        observed["inflight_at_end"] = [c["id"] for c in read_calls(job_dir)]
        original_end_call(job_dir_arg, call_id)

    monkeypatch.setattr(usage_tracker_module, "end_call", _checking_end_call)
    tracker.log_failure_event(kwargs, RuntimeError("boom"), 1.0, 1.2)

    assert observed["inflight_at_end"] == ["call-order-failure"]
    assert len(observed["usage_at_end"]) == 1
    assert observed["usage_at_end"][0]["outcome"] == "error"
    assert observed["usage_at_end"][0]["error_class"] == "RuntimeError"
    assert read_calls(job_dir) == []


def test_inflight_call_ends_when_saving_usage_raises(tmp_path, monkeypatch):
    job_id = "j_inflight_save_raises"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    import snodo.infrastructure.usage_tracker as usage_tracker_module

    tracker = UsageTracker()
    success_kwargs = _kwargs(call_id="call-save-raises-success")
    tracker.log_pre_api_call("gpt-test", [], success_kwargs)

    def _failing_persist(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(usage_tracker_module, "_persist_usage", _failing_persist)
    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1)
    )
    tracker.log_success_event(success_kwargs, response, 1.0, 1.1)
    assert read_calls(job_dir) == []

    failure_kwargs = _kwargs(call_id="call-save-raises-failure", task_id="1.1_task")
    tracker.log_pre_api_call("gpt-test", [], failure_kwargs)
    tracker.log_failure_event(failure_kwargs, RuntimeError("boom"), 1.0, 1.1)
    assert read_calls(job_dir) == []


def test_callback_signatures_match_litellm_keyword_names():
    import inspect
    from litellm import CustomLogger

    for name in ("log_pre_api_call", "log_success_event", "log_failure_event"):
        assert list(inspect.signature(getattr(UsageTracker, name)).parameters) == list(
            inspect.signature(getattr(CustomLogger, name)).parameters
        )


def test_recording_mistake_never_escapes_or_leaves_inflight(tmp_path, monkeypatch):
    job_id = "j_inflight_record_mistake"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("secret prompt")

    monkeypatch.setattr(UsageTracker, "_record", _boom)
    tracker = UsageTracker()

    success_kwargs = _kwargs(call_id="call-boom-success")
    tracker.log_pre_api_call("gpt-test", [], success_kwargs)
    tracker.log_success_event(
        kwargs=success_kwargs, response_obj=None, start_time=1.0, end_time=1.1
    )
    assert read_calls(job_dir) == []

    failure_kwargs = _kwargs(call_id="call-boom-failure", task_id="1.1_task")
    tracker.log_pre_api_call("gpt-test", [], failure_kwargs)
    tracker.log_failure_event(
        kwargs={**failure_kwargs, "exception": RuntimeError("secret")},
        response_obj=None,
        start_time=1.0,
        end_time=1.1,
    )
    assert read_calls(job_dir) == []
