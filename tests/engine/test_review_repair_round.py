"""The post-test review sends one finding back to the coder once.

These tests run the whole engine with a scripted coder and a stand-in review
model.  A first-round finding or missing part starts one repair round; a
finding the coder rejects without a change still reaches the checks and the
ticket merges; a missing part that stays missing ends as recovery_stalled; and
a ticket without findings needs no repair round.
"""

import json
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml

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
from snodo.validators.context import ValidatorContext
from snodo.validators.quality import QualityValidator
from snodo.validators.review_check import ReviewValidator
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
SPEC = (
    "Add multiply and divide to src/calc.py while keeping add and sub working.\n\n"
    "WHAT IT SHOULD DO\n"
    "- add(a, b) returns a + b.\n"
    "- sub(a, b) returns a - b.\n"
    "- multiply(a, b) returns a * b.\n"
    "- divide(a, b) returns a / b.\n\n"
    "ACCEPTANCE\n"
    "- add, sub, multiply and divide work.\n"
)
TASK_ID = "task_1"

BASE_BODY = """def add(a, b):
    return a + b


def sub(a, b):
    return a - b
"""

MULTIPLY_ONLY = BASE_BODY + """

def multiply(a, b):
    return a * b
"""

BAD_MULTIPLY = BASE_BODY + """

def multiply(a, b):
    return a + b
"""

FULL_BODY = MULTIPLY_ONLY + """

def divide(a, b):
    return a / b
"""

TEST_CALC = """import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from calc import add, sub


def test_add():
    assert add(5, 2) == 7


def test_sub():
    assert sub(5, 2) == 3
"""


@pytest.fixture(autouse=True)
def _plain_completions(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda _model: False,
    )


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
    (project / "src" / "calc.py").write_text(BASE_BODY, encoding="utf-8")
    (project / "tests" / "test_calc.py").write_text(TEST_CALC, encoding="utf-8")
    _git("add", "-A", cwd=project)
    _git("commit", "-qm", "initial", cwd=project)
    return project


def _protocol_with_review(tmp_path: Path, test_command: str):
    data = yaml.safe_load(SOLO_TEMPLATE.read_text(encoding="utf-8"))
    data["validators"].append({
        "validator_id": "review",
        "validator_type": "review",
        "evaluation_phase": "post_execute",
        "severity_cap": "blocker",
    })
    for mode in data["modes"]:
        if mode["mode_id"] == "producer":
            mode["validators"].append("review")
    path = tmp_path / "protocol.yml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    protocol = load_protocol(path)
    quality = protocol.get_validator("quality")
    assert quality is not None
    quality.tooling["test_command"] = test_command
    return protocol


def _counting_gate(tmp_path: Path) -> tuple[str, Path]:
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
        f"{shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider\n",
        encoding="utf-8",
    )
    return f"bash {shlex.quote(str(script))}", counter


def _gate_count(counter: Path) -> int:
    if not counter.exists():
        return 0
    return int(counter.read_text(encoding="utf-8").strip())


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


def _review_answer(missing=None, findings=None):
    return _response(content=json.dumps({
        "missing": missing or [],
        "findings": findings or [],
    }))


def _run(tmp_path: Path, coder_responses, review_answers):
    test_command, counter = _counting_gate(tmp_path)
    project = _init_project(tmp_path)
    wt = create_worktree(str(project), TASK_ID, SPEC)
    protocol = _protocol_with_review(tmp_path, test_command)
    assert protocol is not None

    adapter = LiteLLMAdapter(model="gpt-4o", max_tool_turns=10)
    pending_coder = list(coder_responses)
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
            return pending_coder.pop(0)
        return mock_completion_fn(**kwargs)

    adapter._completion_fn = MagicMock(side_effect=complete)
    adapter._fake_coder_calls = coder_calls

    pending_review = list(review_answers)
    review_calls = []

    def review_completion(**kwargs):
        review_calls.append(kwargs)
        return pending_review.pop(0)

    audit = MagicMock()

    def validator_fn(task, validators, shell, current_mode="", **kwargs):
        results = []
        quality_results = []
        for validator in validators:
            phase = kwargs.get("phase")
            if phase == "post_execute" and validator.validator_type == "quality":
                qv = QualityValidator(validator, working_directory=str(wt))
                context = SimpleNamespace(
                    task=task,
                    base_ref=kwargs.get("base_ref"),
                    audit_log=audit,
                    protocol=protocol,
                )
                result = qv.evaluate(context)
                quality_results.append(result)
                results.append(result)
            elif phase == "post_execute" and validator.validator_type == "review":
                rv = ReviewValidator(validator, completion_fn=review_completion, model="stand-in")
                context = ValidatorContext(
                    task=task,
                    completion_fn=review_completion,
                    model="stand-in",
                    phase="post_execute",
                    workspace_mcp=WorkspaceMCP(str(wt)),
                    git_mcp=GitMCP(str(wt)),
                    base_ref=kwargs.get("base_ref"),
                    working_directory=str(wt),
                    artifacts=list(kwargs.get("artifacts") or []),
                    execution_evidence=list(quality_results),
                    protocol=protocol,
                )
                results.append(rv.evaluate(context))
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
    return SimpleNamespace(
        final_state=final_state,
        tree=tree,
        adapter=adapter,
        review_calls=review_calls,
        gate_count=_gate_count(counter),
        main_calc=main_calc,
    )


def test_a_finding_is_fixed_in_the_repair_round_and_merges(tmp_path):
    run = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", BAD_MULTIPLY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", FULL_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
        ],
        [
            _review_answer(findings=[{
                "file": "src/calc.py",
                "line": 8,
                "wrong": "multiply adds instead of multiplying",
                "effect": "callers receive the sum",
            }]),
            _review_answer(),
        ],
    )

    assert run.tree.outcome == "resolved"
    assert run.tree.attempts_used == 2
    assert len(run.review_calls) == 2
    assert "Part 2" in run.review_calls[0]["messages"][0]["content"]
    assert run.gate_count == 2
    assert "def multiply" in run.main_calc
    assert "return a * b" in run.main_calc
    assert "def divide" in run.main_calc


def test_a_finding_the_coder_rejects_without_a_change_still_merges(tmp_path):
    run = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", FULL_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(content="The finding is not true; the code already does this."),
            _response(content="The finding is not true; nothing needs changing."),
        ],
        [
            _review_answer(findings=[{
                "file": "src/calc.py",
                "line": 8,
                "wrong": "multiply is missing a rule",
                "effect": "no harm, but a rule is broken",
            }]),
            _review_answer(),
        ],
    )

    assert run.tree.outcome == "resolved"
    assert run.tree.attempts_used == 2
    assert len(run.review_calls) == 2
    assert run.gate_count == 2
    assert "return a * b" in run.main_calc
    assert "return a / b" in run.main_calc


def test_a_missing_part_is_finished_in_the_repair_round_and_merges(tmp_path):
    run = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", MULTIPLY_ONLY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", FULL_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
        ],
        [
            _review_answer(missing=[{"part": "divide", "where": "src/calc.py"}]),
            _review_answer(),
        ],
    )

    assert run.tree.outcome == "resolved"
    assert run.tree.attempts_used == 2
    assert len(run.review_calls) == 2
    assert "Missing from the ticket" in run.review_calls[0]["messages"][0]["content"]
    assert run.gate_count == 2
    assert "def divide" in run.main_calc
    assert "return a / b" in run.main_calc


def test_a_missing_part_that_stays_missing_ends_as_recovery_stalled(tmp_path):
    run = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", MULTIPLY_ONLY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(content="divide was not asked for; I will not change the code."),
            _response(content="divide was not asked for; I will not change the code."),
        ],
        [
            _review_answer(missing=[{"part": "divide", "where": "src/calc.py"}]),
            _review_answer(missing=[{"part": "divide", "where": "src/calc.py"}]),
        ],
    )

    assert run.tree.outcome == "recovery_stalled"
    assert run.tree.outcome != "resolved"
    assert len(run.review_calls) == 2
    assert run.gate_count == 2
    assert "def multiply" not in run.main_calc


def test_a_ticket_without_findings_needs_no_repair_round(tmp_path):
    run = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", FULL_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
        ],
        [_review_answer()],
    )

    assert run.tree.outcome == "resolved"
    assert run.tree.attempts_used == 1
    assert len(run.review_calls) == 1
    assert run.gate_count == 1
    assert "return a * b" in run.main_calc
    assert "return a / b" in run.main_calc


def test_a_review_pass_does_not_stand_against_a_failed_test():
    from snodo.compiler.models import Validator
    from snodo.core.interfaces import Task
    from snodo.engine.loop import LoopState

    audit_events = []

    def capture(op, data):
        audit_events.append((op, data))

    builder = MagicMock(spec=GraphBuilder)
    builder._audit = capture
    loop_state = LoopState(task=Task(id="t1", spec=SPEC), current_mode="producer")
    quality = ValidatorResult(
        validator_id="quality",
        severity="warn",
        justification="pytest failed (exit 2)",
    )
    review = ValidatorResult(
        validator_id="ticket-review",
        severity="pass",
        justification="The ticket check passes.",
    )
    validators = [
        Validator(
            validator_id="quality",
            validator_type="quality",
            evaluation_phase="post_execute",
        ),
        Validator(
            validator_id="ticket-review",
            validator_type="review",
            evaluation_phase="post_execute",
        ),
    ]

    GraphBuilder._detect_validator_contradictions(
        builder, loop_state, [quality, review], validators
    )

    assert review.severity == "blocker"
    assert "CONTRADICTION DETECTED" in review.justification
    assert "execution validator 'quality' failed" in review.justification
    assert audit_events and audit_events[0][0] == "validator_contradiction_detected"


def test_failed_tests_then_first_review_finding_only_blocks_once(tmp_path):
    broken = FULL_BODY.replace("return a + b", "return a - b", 1)
    finding = {"file": "src/calc.py", "line": 8, "wrong": "fault", "effect": "harm"}
    run = _run(
        tmp_path,
        [
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", broken)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(tool_calls=[_read("src/calc.py")], finish_reason="tool_calls"),
            _response(tool_calls=[_submit("src/calc.py", FULL_BODY)], finish_reason="tool_calls"),
            _response(content="Done"),
            _response(content="The finding is not true; nothing needs changing."),
            _response(content="The finding is not true; nothing needs changing."),
        ],
        [_review_answer(findings=[finding]), _review_answer(findings=[finding])],
    )
    assert run.tree.outcome == "resolved"
    assert run.tree.attempts_used == 3
    assert run.gate_count >= 3
    assert len(run.review_calls) == 2
    assert "Part 2" in run.review_calls[0]["messages"][0]["content"]
    assert "Part 2" not in run.review_calls[1]["messages"][0]["content"]
