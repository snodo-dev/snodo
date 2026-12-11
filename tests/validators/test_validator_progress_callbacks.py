"""Progress and verdict callbacks are separate, always delivered, never fatal.

A validator used to narrate its tool turns into ``context.progress_callback``,
which the runner had overloaded to also carry verdicts (a two-argument
callback).  The narration therefore raised ``TypeError`` on every turn, was
swallowed into a debug log, and an operator watching a run never saw that the
validators were doing anything.  These tests pin the split:

- a tool-using validator's turn narration reaches the progress sink;
- a validator that declares no tools still reports starting and finishing;
- a sink that raises is reported once and never stops validation.
"""

from unittest.mock import MagicMock
import time

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.runner import run_validators


def _protocol(validator: Validator) -> MagicMock:
    protocol = MagicMock()
    protocol.get_mode.return_value = MagicMock(
        name="producer",
        tools=[],
        transitions={},
        validators=[validator.validator_id],
    )
    return protocol


def _tool_response(tool_calls):
    resp = MagicMock()
    msg = MagicMock()
    msg.content = ""
    msg.tool_calls = tool_calls
    resp.choices = [MagicMock()]
    resp.choices[0].message = msg
    resp.usage = MagicMock(prompt_tokens=10, completion_tokens=5)
    return resp


def _tool_call(call_id, name, arguments):
    tc = MagicMock()
    tc.id = call_id
    tc.function.name = name
    tc.function.arguments = arguments
    return tc


def test_tool_validator_turn_narration_reaches_progress_sink():
    """The turn line the validator writes is delivered — not lost to a TypeError."""
    validator = Validator(
        validator_id="security",
        validator_type="security",
        evaluation_phase="pre_execute",
        criteria=["Check the thing"],
        tools=["read_file"],
    )
    completion = MagicMock(side_effect=[
        _tool_response([_tool_call("c1", "read_file", '{"path": "src/app.py"}')]),
        _tool_response([
            _tool_call(
                "c2",
                "submit_verdict",
                '{"task_id": "t1", "severity": "pass", "justification": "Looks good"}',
            )
        ]),
    ])

    workspace = MagicMock()
    workspace.project_root = "/tmp/project"
    workspace.read_file.return_value = "print(1)"

    narration: list[str] = []
    verdicts: list[tuple[str, str]] = []

    results, _ = run_validators(
        protocol=_protocol(validator),
        validators=[validator],
        task=Task(id="t1", spec="do the thing"),
        phase="pre_execute",
        completion_fn=completion,
        validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
        workspace_mcp=workspace,
        git_mcp=MagicMock(),
        current_mode="producer",
        progress_cb=narration.append,
        verdict_cb=lambda vid, result: verdicts.append((vid, result.severity)),
    )

    assert results[0].severity == "pass"
    assert any("Turn 1: read_file(src/app.py)" in line for line in narration), narration
    assert ("security", "pass") in verdicts


def test_no_tools_validator_reports_starting_and_finishing():
    """A validator with nothing to narrate is still visible as out and done."""
    validator = Validator(
        validator_id="quality",
        validator_type="security",
        evaluation_phase="pre_execute",
        criteria=["Check the thing"],
        tools=[],
    )
    narration: list[str] = []

    def dispatch(v_spec, ctx, reg):
        return ValidatorResult(
            validator_id=v_spec.validator_id, severity="pass", justification="ok"
        )

    results, _ = run_validators(
        protocol=_protocol(validator),
        validators=[validator],
        task=Task(id="t1", spec="do the thing"),
        phase="pre_execute",
        completion_fn=None,
        validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
        current_mode="producer",
        dispatch_fn=dispatch,
        progress_cb=narration.append,
    )

    assert results[0].severity == "pass"
    assert any("quality: started" in line for line in narration), narration
    assert any("quality: finished" in line for line in narration), narration


def test_raising_progress_sink_does_not_stop_validation(capsys):
    """A broken sink is reported once and the quorum runs to completion."""
    validator = Validator(
        validator_id="quality",
        validator_type="security",
        evaluation_phase="pre_execute",
        criteria=["Check the thing"],
        tools=[],
    )

    calls = {"n": 0}

    def broken(msg):
        calls["n"] += 1
        raise RuntimeError("sink is broken")

    def dispatch(v_spec, ctx, reg):
        return ValidatorResult(
            validator_id=v_spec.validator_id, severity="pass", justification="ok"
        )

    results, _ = run_validators(
        protocol=_protocol(validator),
        validators=[validator],
        task=Task(id="t1", spec="do the thing"),
        phase="pre_execute",
        completion_fn=None,
        validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
        current_mode="producer",
        dispatch_fn=dispatch,
        progress_cb=broken,
    )

    assert results[0].severity == "pass"
    err = capsys.readouterr().err
    assert err.count("sink failed") == 1, err


def test_long_running_validator_gets_heartbeats_but_fast_one_does_not():
    validators = [
        Validator(validator_id=vid, validator_type="security", evaluation_phase="pre_execute",
                  criteria=["Check"], tools=[])
        for vid in ("slow", "fast")
    ]
    narration: list[str] = []

    def dispatch(v_spec, _ctx, _reg):
        time.sleep(0.12 if v_spec.validator_id == "slow" else 0.005)
        return ValidatorResult(validator_id=v_spec.validator_id, severity="pass", justification="ok")

    results, _ = run_validators(
        protocol=_protocol(validators[0]), validators=validators,
        task=Task(id="t1", spec="do the thing"), phase="pre_execute",
        validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
        current_mode="producer", dispatch_fn=dispatch, progress_cb=narration.append,
        progress_interval=0.03,
    )

    assert [result.severity for result in results] == ["pass", "pass"]
    heartbeats = [line for line in narration if "still running" in line]
    assert heartbeats and all("slow:" in line for line in heartbeats)
    assert not any("fast:" in line for line in heartbeats)
    assert narration.index("    slow: finished") > narration.index(heartbeats[-1])


def _progress_for_model(validator, monkeypatch, *, default_model="default/model", config=None):
    from types import SimpleNamespace

    import snodo.model_selection_config

    monkeypatch.setattr(
        snodo.model_selection_config,
        "resolve_model_selection",
        lambda _root: (None, None),
    )
    narration = []

    def dispatch(v_spec, _ctx, _reg):
        return ValidatorResult(
            validator_id=v_spec.validator_id, severity="pass", justification="ok"
        )

    run_validators(
        protocol=_protocol(validator),
        validators=[validator],
        task=Task(id="t1", spec="do the thing"),
        validator_config=config or SimpleNamespace(max_tokens=1500, max_tool_turns=6),
        default_model=default_model,
        current_mode="producer",
        dispatch_fn=dispatch,
        progress_cb=narration.append,
    )
    return narration


def test_started_progress_names_default_model(monkeypatch):
    validator = Validator(
        validator_id="quality", validator_type="security",
        evaluation_phase="pre_execute", criteria=["Check"], tools=[],
    )
    narration = _progress_for_model(validator, monkeypatch)

    assert "    quality: started (model default/model)" in narration


def test_started_progress_names_pinned_validator_model(monkeypatch):
    validator = Validator(
        validator_id="quality", validator_type="security",
        evaluation_phase="pre_execute", criteria=["Check"], tools=[],
        model="pinned/model",
    )
    narration = _progress_for_model(validator, monkeypatch)

    assert "    quality: started (model pinned/model)" in narration


def test_started_progress_names_selected_validator_model(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    import snodo.model_selection_config

    validator = Validator(
        validator_id="quality", validator_type="security",
        evaluation_phase="pre_execute", criteria=["Check"], tools=[],
    )
    selection = SimpleNamespace(selector="jev", applied_to=["validators"], objective="quality")
    monkeypatch.setattr(
        snodo.model_selection_config, "resolve_model_selection",
        lambda _root: (selection, None),
    )
    chooser_module = ModuleType("snodo_validator_tool_jev.selector")
    chooser_module.choose_model = lambda candidates, _objective, _text, descriptions=None: SimpleNamespace(
        model="candidate/model", decided_by="selector"
    )
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", chooser_module)

    config = SimpleNamespace(
        max_tokens=1500, max_tool_turns=6,
        model_names=lambda: ["default/model", "candidate/model"],
        model_notes=lambda: {},
    )
    narration = []

    def dispatch(v_spec, _ctx, _reg):
        return ValidatorResult(
            validator_id=v_spec.validator_id, severity="pass", justification="ok"
        )

    run_validators(
        protocol=_protocol(validator), validators=[validator],
        task=Task(id="t1", spec="do the thing"), default_model="default/model",
        validator_config=config, current_mode="producer", dispatch_fn=dispatch,
        progress_cb=narration.append,
    )

    assert "    quality: started (model candidate/model)" in narration


def test_verdict_callback_uses_longer_limit_for_errors():
    from types import SimpleNamespace
    from snodo.engine.loop import GraphBuilder

    lines = []
    builder = GraphBuilder.__new__(GraphBuilder)
    builder._progress = lines.append
    justification = "x" * 260
    builder._validator_verdict_cb(
        "quality", SimpleNamespace(error=True, severity="blocker", justification=justification)
    )

    assert lines[0].endswith(" — " + "x" * 237 + "...")


def test_verdict_callback_keeps_short_limit_for_non_errors():
    from types import SimpleNamespace
    from snodo.engine.loop import GraphBuilder

    lines = []
    builder = GraphBuilder.__new__(GraphBuilder)
    builder._progress = lines.append
    justification = "x" * 100
    builder._validator_verdict_cb(
        "quality", SimpleNamespace(error=False, severity="warn", justification=justification)
    )

    assert lines[0].endswith(" — " + "x" * 77 + "...")


def test_verdict_callback_prints_short_error_whole():
    from types import SimpleNamespace
    from snodo.engine.loop import GraphBuilder

    lines = []
    builder = GraphBuilder.__new__(GraphBuilder)
    builder._progress = lines.append
    justification = "AttributeError: missing attribute"
    builder._validator_verdict_cb(
        "quality", SimpleNamespace(error=True, severity="blocker", justification=justification)
    )

    assert lines[0].endswith(" — " + justification)
