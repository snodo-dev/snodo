"""Exercise takeover through real subprocess adapters and their output streams."""
import json
import sys
from datetime import timedelta

import pytest

from snodo.coders.agy_adapter import AGYAdapter
from snodo.coders.base import LLMCallError
from snodo.coders.opencode_cli_adapter import OpenCodeCLIAdapter
from snodo.core.interfaces import TaskSpec
from snodo.engine.nodes.coder_takeover import execute_with_takeover
from snodo.infrastructure import coder_rest
from tests.engine.test_coder_takeover import setup


@pytest.mark.parametrize("structured", [True, False])
@pytest.mark.parametrize("failure", [True, False])
def test_real_process_takeover(monkeypatch, tmp_path, structured, failure):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path / "home")
    builder, state, calls, _, _ = setup(monkeypatch, tmp_path, {"second": "done"})
    coder = (OpenCodeCLIAdapter if structured else AGYAdapter)(workspace=tmp_path, model="first")
    builder.coder = coder
    message = "[error] The usage limit has been reached"
    if structured:
        events = ([
            {"type": "text", "part": {"text": "resets at 2099-01-01T00:00Z"}},
            {"type": "error", "error": {"message": "invalid configuration"}},
            {"type": "error", "error": {"message": message}},
        ] if failure else [
            {"type": "error", "error": {"message": message}},
            {"type": "text", "part": {"text": message}},
            {"type": "tool", "part": {"tool": "shell", "state": {"title": message, "output": message}}},
            {"type": "error", "error": {"message": "invalid configuration"}},
        ])
        stdout = "\n".join(map(json.dumps, events)) + "\n"
        stderr = ""
    else:
        stdout = "working\n" if failure else message + "\n"
        stderr = "invalid configuration\n" + message + "\n" if failure else message + "\ninvalid configuration\n"
    script = tmp_path / "standin.py"
    script.write_text(f"import sys\nsys.stdout.write({stdout!r})\nsys.stderr.write({stderr!r})\nsys.exit(1)\n")
    monkeypatch.setattr(coder, "_build_argv", lambda *args: [sys.executable, str(script)])
    monkeypatch.setattr(coder, "_record_binary_provenance", lambda: None)
    monkeypatch.setattr(coder, "_read_changes_from_disk", lambda: [])
    original = builder.executor_fn
    def execute(task, token, active, workspace, git, **kwargs):
        if active is coder:
            return coder._run_in_place(TaskSpec(description="work", constraints=[], project_context={}))
        # setup's stand-in expects a previous unfinished file.
        (tmp_path / "work.txt").write_text("unfinished")
        return original(task, token, active, workspace, git, **kwargs)
    builder.executor_fn = execute
    if failure:
        assert execute_with_takeover(builder, state) == ["done"]
        assert [call[0] for call in calls] == ["second"]
        assert "first" in coder_rest.resting_models()
        assert coder_rest.resting_models()["first"] <= coder_rest._now() + timedelta(hours=1)
    else:
        with pytest.raises(LLMCallError):
            execute_with_takeover(builder, state)
        assert not calls
        assert not coder_rest.resting_models()


def test_last_structured_error_and_reset_are_authoritative(tmp_path):
    coder = OpenCodeCLIAdapter(workspace=tmp_path)
    def event(message):
        return json.dumps({"type": "error", "error": {"message": message}})
    first = event("usage limit exceeded; resets at 2099-01-01T00:00Z")
    second = event("Service Unavailable")
    assert coder._provider_failure_report(first + "\n" + second, "") == "[error] Service Unavailable"
    report = coder._provider_failure_report(second + "\n" + first, "")
    assert coder_rest.allowance_returns_at(report) is None
    assert coder._provider_failure_report(first + "\n" + event("bad config"), "") == "[error] bad config"


def test_last_stderr_failure_wins_and_far_reset_defaults_to_one_hour(monkeypatch, tmp_path):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    coder = AGYAdapter(workspace=tmp_path)
    report = coder._provider_failure_report("", "usage limit exceeded\ninvalid config\n")
    from snodo.infrastructure.provider_errors import provider_cannot_work
    assert not provider_cannot_work(report)
    report = coder._provider_failure_report("", "invalid config\nusage limit exceeded; resets at 2099-01-01T00:00Z\n")
    before = coder_rest._now()
    coder_rest.rest_after_failure("first", report)
    assert before + timedelta(hours=1) <= coder_rest.resting_models()["first"] <= coder_rest._now() + timedelta(hours=1)
