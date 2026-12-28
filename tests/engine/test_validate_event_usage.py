"""Validate audit events carry the validator usage of their phase."""

import json
import threading
import time
from unittest.mock import MagicMock

from snodo.compiler.models import DisagreementPolicy, Mode, Protocol, Validator
from snodo.core.interfaces import ValidatorResult
from snodo.engine.loop import GraphBuilder
from snodo.infrastructure import cloud_usage, inflight_calls
from snodo.infrastructure.inflight_calls import begin_call, end_call

TASK_ID = "task_001"
JOB_ID = "j_validate_usage"


def _protocol():
    return Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[Mode(
            mode_id="producer",
            name="Producer Mode",
            tools=["edit", "test"],
            validators=["security", "quality"],
        )],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check OWASP Top 10"],
                evaluation_phase="pre_execute",
            ),
            Validator(
                validator_id="quality",
                validator_type="quality",
                criteria=["Tests pass"],
                evaluation_phase="post_execute",
            ),
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
    )


def _state(task_id=TASK_ID):
    return {
        "task": {"id": task_id, "spec": "Implement feature X"},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {},
    }


def _passing_validator_fn(on_phase=None):
    def validator_fn(task, validators, shell_mcp, **kwargs):
        if on_phase is not None:
            on_phase(kwargs.get("phase"), task, validators)
        return [
            ValidatorResult(
                validator_id=v.validator_id,
                severity="pass",
                justification="ok",
            )
            for v in validators
        ]
    return validator_fn


def _make_job(tmp_path, job_id=JOB_ID):
    job_dir = tmp_path / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(
        json.dumps({"job_id": job_id, "usage": []}), encoding="utf-8"
    )
    return job_dir


def _append_call(
    job_dir,
    validator_id,
    model,
    *,
    task_id=TASK_ID,
    timestamp=None,
    input_tokens=10,
    output_tokens=5,
):
    state_path = job_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state.setdefault("usage", []).append({
        "role": f"validator:{validator_id}",
        "task_id": task_id,
        "timestamp": time.time() if timestamp is None else timestamp,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "outcome": "success",
    })
    state_path.write_text(json.dumps(state), encoding="utf-8")


def _validate_events(audit):
    return [
        call.args[1]
        for call in audit.append_event.call_args_list
        if call.args and call.args[0] == "validate"
    ]


def _builder(tmp_path, validator_fn, audit, *, job_id=JOB_ID):
    return GraphBuilder(
        _protocol(),
        validator_fn=validator_fn,
        audit_log=audit,
        project_root=str(tmp_path),
        job_id=job_id,
    )


def _set_job_env(monkeypatch, tmp_path, job_id=JOB_ID):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)


def test_both_validate_events_carry_their_phase_rows_and_do_not_overlap(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)

    def record_phase(phase, task, validators):
        if phase == "pre_execute":
            _append_call(
                job_dir, "security", "pre-model",
                input_tokens=100, output_tokens=20,
            )
            _append_call(
                job_dir, "security", "pre-model",
                input_tokens=50, output_tokens=10,
            )
        elif phase == "post_execute":
            _append_call(
                job_dir, "quality", "post-model",
                input_tokens=40, output_tokens=8,
            )

    audit = MagicMock()
    builder = _builder(
        tmp_path, _passing_validator_fn(record_phase), audit
    )

    pre_result = builder._validate_node(_state())
    builder._post_validate_node(pre_result)

    events = {event["phase"]: event for event in _validate_events(audit)}
    assert set(events) == {"pre_execute", "post_execute"}

    pre_usage = events["pre_execute"]["usage"]
    assert len(pre_usage) == 1
    assert pre_usage[0]["phase"] == "pre"
    assert pre_usage[0]["validator_id"] == "security"
    assert pre_usage[0]["model"] == "pre-model"
    assert pre_usage[0]["calls"] == 2
    assert pre_usage[0]["input_tokens"] == 150
    assert pre_usage[0]["output_tokens"] == 30

    post_usage = events["post_execute"]["usage"]
    assert len(post_usage) == 1
    assert post_usage[0]["phase"] == "post"
    assert post_usage[0]["validator_id"] == "quality"
    assert post_usage[0]["model"] == "post-model"
    assert post_usage[0]["calls"] == 1
    assert post_usage[0]["input_tokens"] == 40
    assert post_usage[0]["output_tokens"] == 8

    # The pre and post rows describe disjoint calls.
    assert pre_usage[0]["model"] != post_usage[0]["model"]
    assert pre_usage[0]["validator_id"] != post_usage[0]["validator_id"]


def test_validator_with_fallback_model_gives_one_row_per_requested_model(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)

    def record_phase(phase, task, validators):
        if phase == "pre_execute":
            _append_call(job_dir, "security", "primary-model", input_tokens=10)
            _append_call(job_dir, "security", "fallback-model", input_tokens=20)

    audit = MagicMock()
    builder = _builder(tmp_path, _passing_validator_fn(record_phase), audit)
    builder._validate_node(_state())

    usage = _validate_events(audit)[0]["usage"]
    assert [(row["validator_id"], row["model"], row["calls"]) for row in usage] == [
        ("security", "primary-model", 1),
        ("security", "fallback-model", 1),
    ]


def test_row_saved_shortly_after_validator_returns_is_included(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cloud_usage, "VALIDATOR_USAGE_POLL_SECONDS", 0.01)
    threads = []

    def start_late_save(phase, task, validators):
        if phase != "pre_execute":
            return
        begin_call(job_dir, "call-late", "validator:security", "late-model", TASK_ID)

        def save_later():
            time.sleep(0.08)
            _append_call(
                job_dir, "security", "late-model",
                input_tokens=12, output_tokens=8,
            )
            end_call(job_dir, "call-late")

        thread = threading.Thread(target=save_later)
        threads.append(thread)
        thread.start()

    audit = MagicMock()
    builder = _builder(tmp_path, _passing_validator_fn(start_late_save), audit)

    builder._validate_node(_state())
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()

    usage = _validate_events(audit)[0]["usage"]
    assert len(usage) == 1
    assert usage[0]["validator_id"] == "security"
    assert usage[0]["model"] == "late-model"
    assert usage[0]["calls"] == 1
    assert usage[0]["input_tokens"] == 12
    assert usage[0]["output_tokens"] == 8


def test_call_that_never_finishes_delays_event_by_the_bounded_limit(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cloud_usage, "VALIDATOR_USAGE_WAIT_SECONDS", 0.15)
    monkeypatch.setattr(cloud_usage, "VALIDATOR_USAGE_POLL_SECONDS", 0.01)

    def leave_call_in_flight(phase, task, validators):
        if phase == "pre_execute":
            begin_call(
                job_dir, "call-stuck", "validator:security", "stuck-model", TASK_ID
            )

    audit = MagicMock()
    builder = _builder(
        tmp_path, _passing_validator_fn(leave_call_in_flight), audit
    )

    started = time.monotonic()
    result = builder._validate_node(_state())
    elapsed = time.monotonic() - started

    assert elapsed >= 0.1
    assert elapsed < 0.6
    assert result["is_blocked"] is False
    usage = _validate_events(audit)[0]["usage"]
    assert usage == []


def test_no_job_id_gives_empty_usage_without_waiting(tmp_path, monkeypatch):
    job_dir = _make_job(tmp_path)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    monkeypatch.setattr(cloud_usage, "VALIDATOR_USAGE_WAIT_SECONDS", 5.0)

    def leave_call_in_flight(phase, task, validators):
        begin_call(job_dir, "call-1", "validator:security", "model", TASK_ID)

    audit = MagicMock()
    builder = _builder(
        tmp_path, _passing_validator_fn(leave_call_in_flight), audit, job_id=None
    )

    started = time.monotonic()
    result = builder._validate_node(_state())
    elapsed = time.monotonic() - started

    assert elapsed < 0.5
    assert result["is_blocked"] is False
    assert _validate_events(audit)[0]["usage"] == []


def test_engine_job_id_is_the_fallback_when_env_is_absent(tmp_path, monkeypatch):
    job_dir = _make_job(tmp_path)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)

    def record_call(phase, task, validators):
        if phase == "pre_execute":
            _append_call(job_dir, "security", "model", input_tokens=7)

    audit = MagicMock()
    builder = _builder(tmp_path, _passing_validator_fn(record_call), audit)
    builder._validate_node(_state())

    usage = _validate_events(audit)[0]["usage"]
    assert len(usage) == 1
    assert usage[0]["validator_id"] == "security"
    assert usage[0]["input_tokens"] == 7


def test_phase_with_no_validator_call_gives_empty_usage_without_waiting(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cloud_usage, "VALIDATOR_USAGE_WAIT_SECONDS", 5.0)

    # An older call still in flight (started before this phase) must not make
    # a phase that makes no call of its own wait.
    begin_call(job_dir, "old-call", "validator:security", "old-model", TASK_ID)
    time.sleep(0.01)

    def reused_verdict(task, validators, shell_mcp, **kwargs):
        return [
            ValidatorResult(
                validator_id=v.validator_id,
                severity="pass",
                justification="reused",
                reused=True,
            )
            for v in validators
        ]

    audit = MagicMock()
    builder = _builder(tmp_path, reused_verdict, audit)

    started = time.monotonic()
    result = builder._validate_node(_state())
    elapsed = time.monotonic() - started

    assert elapsed < 0.5
    assert result["is_blocked"] is False
    assert _validate_events(audit)[0]["usage"] == []


def test_exception_while_reading_usage_leaves_verdict_and_outcome_unchanged(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)

    def record_call(phase, task, validators):
        if phase == "pre_execute":
            _append_call(job_dir, "security", "model", input_tokens=7)

    def raise_usage(*args, **kwargs):
        raise RuntimeError("usage store unavailable")

    monkeypatch.setattr(cloud_usage, "validator_usage_records", raise_usage)

    audit = MagicMock()
    builder = _builder(tmp_path, _passing_validator_fn(record_call), audit)
    result = builder._validate_node(_state())

    assert result["is_blocked"] is False
    assert result["halt_type"] is None
    assert result["metadata"]["pre_validation"]["outcome"] == "passed"
    assert result["validation_results"][0]["severity"] == "pass"
    event = _validate_events(audit)[0]
    assert event["outcome"] == "passed"
    assert event["usage"] == []


def test_exception_while_waiting_leaves_verdict_and_outcome_unchanged(
    tmp_path, monkeypatch
):
    job_dir = _make_job(tmp_path)
    _set_job_env(monkeypatch, tmp_path)

    def record_call(phase, task, validators):
        if phase == "pre_execute":
            _append_call(job_dir, "security", "model", input_tokens=7)

    def raise_read_calls(*args, **kwargs):
        raise RuntimeError("inflight store unavailable")

    monkeypatch.setattr(inflight_calls, "read_calls", raise_read_calls)

    audit = MagicMock()
    builder = _builder(tmp_path, _passing_validator_fn(record_call), audit)
    result = builder._validate_node(_state())

    assert result["is_blocked"] is False
    assert result["halt_type"] is None
    assert result["metadata"]["pre_validation"]["outcome"] == "passed"
    assert result["validation_results"][0]["severity"] == "pass"
    event = _validate_events(audit)[0]
    assert event["outcome"] == "passed"
    assert event["usage"] == []
