"""A repair round that finds nothing to change still runs the checks again.

When a failed test sends a task back to the built-in coder, the coder may run
the test, see it pass and answer in words that nothing needs to change without
calling submit_files. If the task branch already carries the earlier attempt's
committed work, that answer is taken as "nothing to change": the executor
continues to the checks with the existing work, exactly as command-line coders
already do. First attempts, empty replies and cut-off or turn-budget outcomes
keep their current outcomes.
"""

import json
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from snodo.coders.litellm import LiteLLMAdapter
from snodo.coders.mock import mock_completion_fn
from snodo.core.interfaces import ValidatorResult
from snodo.engine.closure import run_to_closure
from snodo.engine.loop import GraphBuilder
from snodo.infrastructure.tokens import TokenIssuer
from snodo.infrastructure.worktree import create_worktree, merge_task_branch
from snodo.protocols import load_protocol
from snodo.tools.git import GitMCP
from snodo.tools.shell import ShellMCP
from snodo.tools.workspace import WorkspaceMCP
from snodo.validators.quality import QualityValidator
from tests.conftest import TEST_SECRET

ROOT = Path(__file__).resolve().parents[2]
SOLO_TEMPLATE = (
    ROOT
    / "packages"
    / "snodo-foundation"
    / "src"
    / "snodo"
    / "protocols"
    / "templates"
    / "solo.yml"
)
SPEC = "Add a multiply function to src/calc.py while keeping add and sub working."
TASK_ID = "task_1"

GOOD_BODY = """def add(a, b):
    return a + b


def sub(a, b):
    return a - b


def multiply(a, b):
    return a * b
"""

BREAK_ADD_BODY = GOOD_BODY.replace("return a + b", "return a + b + 1")

TEST_CALC = """import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from calc import add, sub


def test_add():
    assert add(5, 2) == 7


def test_sub():
    assert sub(5, 2) == 3
"""


def _git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True,
    )


def _init_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    _git("init", "-q", "-b", "main", cwd=project)
    _git("config", "user.email", "test@test.com", cwd=project)
    _git("config", "user.name", "Test", cwd=project)
    (project / "src").mkdir()
    (project / "tests").mkdir()
    (project / "src" / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n\n\n"
        "def sub(a, b):\n    return a - b\n",
        encoding="utf-8",
    )
    (project / "tests" / "test_calc.py").write_text(TEST_CALC, encoding="utf-8")
    _git("add", "-A", cwd=project)
    _git("commit", "-qm", "initial", cwd=project)
    return project


def _response(content=None, tool_calls=None, finish_reason="stop"):
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = content
    response.choices[0].message.tool_calls = tool_calls or []
    response.choices[0].finish_reason = finish_reason
    response.usage = None
    return response


def _read(path: str):
    call = MagicMock()
    call.id = "call_read"
    call.function.name = "read_file"
    call.function.arguments = json.dumps({"path": path})
    return call


def _submit(path: str, content: str):
    call = MagicMock()
    call.id = "call_submit"
    call.function.name = "submit_files"
    call.function.arguments = json.dumps({
        "files": [{"path": path, "content": content}],
    })
    return call


def _flaky_gate(tmp_path: Path) -> tuple[str, Path]:
    """A full test command that fails once by chance, then reports the truth."""
    gate_dir = tmp_path / "gate"
    gate_dir.mkdir()
    counter = gate_dir / "count"
    script = gate_dir / "gate.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "count_file=" + shlex.quote(str(counter)) + "\n"
        "n=0\n"
        'if [ -f "$count_file" ]; then n=$(cat "$count_file"); fi\n'
        "n=$((n + 1))\n"
        'echo "$n" > "$count_file"\n'
        f"if {shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider "
        ">/dev/null 2>&1; then\n"
        '  if [ "$n" -eq 1 ]; then\n'
        '    echo "transient gate failure"\n'
        "    exit 1\n"
        "  fi\n"
        '  echo "tests passed"\n'
        "  exit 0\n"
        "fi\n"
        'echo "gate failed"\n'
        "exit 1\n",
        encoding="utf-8",
    )
    return f"bash {shlex.quote(str(script))}", counter


def _run(tmp_path: Path, responses, test_command: str):
    project = _init_project(tmp_path)
    wt = create_worktree(str(project), TASK_ID, SPEC)
    protocol = load_protocol(SOLO_TEMPLATE)
    quality = protocol.get_validator("quality")
    assert quality is not None
    quality.tooling["test_command"] = test_command

    adapter = LiteLLMAdapter(model="gpt-4o", max_tool_turns=10)
    pending = list(responses)
    coder_calls = []

    def complete(**kwargs):
        tools = kwargs.get("tools") or []
        tool_names = {
            tool.get("function", {}).get("name")
            for tool in tools
            if isinstance(tool, dict)
        }
        if "submit_files" in tool_names:
            coder_calls.append(kwargs)
            return pending.pop(0)
        # Classification and other engine helpers keep using the deterministic
        # mock response instead of the coder's scripted answers.
        return mock_completion_fn(**kwargs)

    adapter._completion_fn = MagicMock(side_effect=complete)
    adapter._fake_coder_calls = coder_calls

    audit = MagicMock()

    def validator_fn(task, validators, shell, current_mode="", **kwargs):
        results = []
        for validator in validators:
            if (
                kwargs.get("phase") == "post_execute"
                and validator.validator_type == "quality"
            ):
                qv = QualityValidator(validator, working_directory=str(wt))
                context = SimpleNamespace(
                    task=task,
                    base_ref=kwargs.get("base_ref"),
                    audit_log=audit,
                    protocol=protocol,
                )
                results.append(qv.evaluate(context))
            else:
                results.append(ValidatorResult(
                    validator_id=validator.validator_id,
                    severity="pass",
                    justification="ok",
                ))
        return results

    builder = GraphBuilder(
        protocol,
        workspace_mcp=WorkspaceMCP(str(wt)),
        git_mcp=GitMCP(str(wt)),
        shell_mcp=ShellMCP(str(wt)),
        coder=adapter,
        worktree_path=str(wt),
        project_root=str(project),
        validator_fn=validator_fn,
        token_issuer=TokenIssuer(
            secret=TEST_SECRET,
            ttl_seconds=3600,
            store_path=wt.parent / ".tokens.db",
        ),
        audit_log=audit,
    )
    final_state, tree = run_to_closure(
        builder.build_graph().compile(),
        {"id": TASK_ID, "spec": SPEC, "depth": 0},
        mode=protocol.initial_mode,
        audit_log=audit,
        max_recovery_depth=protocol.max_recovery_depth_for(protocol.initial_mode),
    )

    from snodo.cli.commands.launch_base import _should_auto_merge

    branch = _git("rev-parse", "--abbrev-ref", "HEAD", cwd=wt).stdout.strip()
    if _should_auto_merge(
        protocol,
        protocol.initial_mode,
        tree,
        str(wt),
        False,
        project_root=str(project),
        task=type("Task", (), {"id": TASK_ID, "spec": SPEC})(),
    ):
        status, conflicts = merge_task_branch(str(project), branch)
        assert status == "merged", conflicts

    main_calc = _git("show", "main:src/calc.py", cwd=project).stdout
    return final_state, tree, adapter, main_calc


def _ask_counts(counter: Path) -> int:
    if not counter.exists():
        return 0
    return int(counter.read_text(encoding="utf-8").strip())


def test_repair_round_without_change_runs_checks_again_and_resolves(tmp_path):
    test_command, counter = _flaky_gate(tmp_path)
    _, tree, adapter, main_calc = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", GOOD_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(content="The test passes; nothing to change."),
            _response(content="The test passes; nothing to change."),
        ],
        test_command,
    )

    assert tree.outcome == "resolved"
    assert tree.attempts_used == 2
    assert _ask_counts(counter) == 2
    assert "multiply" in main_calc

    # The coder was asked once to deliver through submit_files before its
    # worded answer was taken as "nothing to change".
    last_messages = adapter._fake_coder_calls[-1]["messages"]
    assert any(
        message.get("role") == "user"
        and "submit_files(files=[...])" in str(message.get("content", ""))
        for message in last_messages
    )


def test_repair_round_without_change_that_still_fails_does_not_merge(tmp_path):
    test_command, counter = _flaky_gate(tmp_path)
    _, tree, _, main_calc = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", BREAK_ADD_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(content="The test passes; nothing to change."),
            _response(content="The test passes; nothing to change."),
        ],
        test_command,
    )

    assert tree.outcome == "recovery_stalled"
    assert tree.outcome != "resolved"
    assert _ask_counts(counter) == 2
    assert "multiply" not in main_calc


def test_first_attempt_without_files_keeps_todays_execution_error(tmp_path):
    test_command, counter = _flaky_gate(tmp_path)
    _, tree, adapter, main_calc = _run(
        tmp_path,
        [
            _response(content="The test passes; nothing to change."),
            _response(content="The test passes; nothing to change."),
        ],
        test_command,
    )

    assert tree.outcome == "execution_error"
    assert "without delivering files via submit_files" in (
        tree.halt_payload["reason"] or ""
    )
    assert _ask_counts(counter) == 0
    assert "multiply" not in main_calc
    assert len(adapter._fake_coder_calls) == 2


def test_empty_reply_in_repair_round_keeps_todays_execution_error(tmp_path):
    test_command, counter = _flaky_gate(tmp_path)
    _, tree, _, main_calc = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", GOOD_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(content="The test passes; nothing to change."),
            _response(content="", finish_reason="stop"),
        ],
        test_command,
    )

    assert tree.outcome == "execution_error"
    assert tree.subtasks and tree.subtasks[0].outcome == "execution_error"
    assert "without delivering files via submit_files" in (
        tree.subtasks[0].halt_payload["reason"] or ""
    )
    assert _ask_counts(counter) == 1
    assert "multiply" not in main_calc
