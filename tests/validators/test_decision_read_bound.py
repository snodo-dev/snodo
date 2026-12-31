"""A shortlisted check opens at most 16 different decision records."""

import json
from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.tools.workspace import WorkspaceMCP
from snodo.validators import llm_validator
from snodo.validators.context import ValidatorContext
from snodo.validators.llm_validator import LLMValidator
from snodo.validators.verdict_cache import VerdictCache
from tests.validators.test_verdict_cache import _protocol, _run


def _write_records(root, count=40):
    decisions = root / "docs" / "decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(1, count + 1):
        path = decisions / f"ADR-{index:02d}.md"
        path.write_text(
            f"# Architecture Decision {index}\n\n"
            "## Status\nAccepted\n\n"
            f"## Decision\nArchitecture decision {index} applies to this ticket.\n",
            encoding="utf-8",
        )
        paths.append(f"docs/decisions/ADR-{index:02d}.md")
    return paths


def _validator(shortlist=True, limit=5):
    options = {}
    if shortlist:
        options = {
            "decision_shortlist_path": "docs/decisions",
            "decision_shortlist_limit": limit,
        }
    return Validator(
        validator_id="architect",
        validator_type="architecture",
        evaluation_phase="post_execute",
        criteria=["Respect the recorded decisions."],
        tools=["read_file", "list_files", "summarize_directory"],
        **options,
    )


def _response(tool_calls, number=0):
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = None
    calls = []
    for index, (name, args) in enumerate(tool_calls):
        call = MagicMock()
        call.id = f"call-{number}-{index}"
        call.function.name = name
        call.function.arguments = json.dumps(args)
        calls.append(call)
    response.choices[0].message.tool_calls = calls
    response.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
    return response


class _RecordJudge:
    def __init__(self, requests, task_id="t1", batch_first=False):
        self.requests = list(requests)
        self.task_id = task_id
        self.batch_first = batch_first
        self.calls = 0
        self.offered = []
        self.tool_responses = []

    def __call__(self, **kwargs):
        self.calls += 1
        tools = {tool["function"]["name"] for tool in kwargs.get("tools", [])}
        self.offered.append(tools)
        self.tool_responses = [
            message["content"] for message in kwargs.get("messages", [])
            if message.get("role") == "tool"
        ]
        verdict = ("submit_verdict", {
            "task_id": self.task_id,
            "severity": "pass",
            "justification": "checked the short list",
        })
        if self.batch_first:
            if self.calls == 1:
                return _response(
                    [("read_file", {"path": path}) for path in self.requests],
                    self.calls,
                )
            return _response([verdict], self.calls)
        if "read_file" in tools and self.requests:
            path = self.requests.pop(0)
            return _response([("read_file", {"path": path})], self.calls)
        return _response([verdict], self.calls)


def _run_judge(tmp_path, judge, *, shortlist=True, max_tool_turns=80, monkeypatch=None):
    builtin_calls = []
    original = llm_validator.execute_builtin_tool

    def recording_execute(name, args, workspace, git):
        builtin_calls.append((name, args))
        return original(name, args, workspace, git)

    if monkeypatch is not None:
        monkeypatch.setattr(llm_validator, "execute_builtin_tool", recording_execute)
    workspace = WorkspaceMCP(str(tmp_path))
    git = MagicMock()
    validator = LLMValidator(_validator(shortlist=shortlist), judge)
    context = ValidatorContext(
        task=Task(id="t1", spec="architecture decision ticket"),
        completion_fn=judge,
        model="gpt-4",
        workspace_mcp=workspace,
        git_mcp=git,
        phase="post_execute",
        max_tool_turns=max_tool_turns,
        decision_shortlist_path="docs/decisions" if shortlist else None,
        decision_shortlist_limit=5 if shortlist else None,
    )
    result = validator.evaluate(context)
    return result, builtin_calls, judge


def _read_record_paths(builtin_calls):
    return [
        args["path"] for name, args in builtin_calls
        if name == "read_file" and args["path"].endswith(".md")
        and args["path"].startswith("docs/decisions/")
    ]


def test_shortlist_check_opens_16_then_forces_verdict(tmp_path, monkeypatch):
    paths = _write_records(tmp_path)
    judge = _RecordJudge(paths)

    result, builtin_calls, judge = _run_judge(
        tmp_path, judge, monkeypatch=monkeypatch,
    )

    opened = _read_record_paths(builtin_calls)
    assert len(opened) == 16
    assert len(set(opened)) == 16
    assert result.error is False
    assert result.severity == "pass"
    assert judge.offered[-1] == {"submit_verdict"}
    refusal = next(item for item in judge.tool_responses if item.startswith("Not opened"))
    assert "short list" in refusal and "titles" in refusal and "above" in refusal
    assert "submit_verdict" in refusal
    assert "name it in the verdict" in refusal
    assert any("asked for and not opened" in item for item in result.examined)


def test_shortlist_batch_asks_40_gets_16_and_records_unopened_count(tmp_path, monkeypatch):
    paths = _write_records(tmp_path)
    judge = _RecordJudge(paths, batch_first=True)

    result, builtin_calls, judge = _run_judge(
        tmp_path, judge, monkeypatch=monkeypatch,
    )

    opened = _read_record_paths(builtin_calls)
    assert len(opened) == 16
    refusals = [item for item in judge.tool_responses if item.startswith("Not opened")]
    assert len(refusals) == 24
    assert result.error is False
    assert any("24 decision record(s) asked for and not opened" in item for item in result.examined)
    observed = {
        entry["arguments"]["path"] for entry in result.read_set
        if entry.get("tool") == "read_file"
    }
    assert observed == set(paths[:16])
    assert not any(path in observed for path in paths[16:])


def test_shortlist_reading_five_gets_all_five(tmp_path, monkeypatch):
    paths = _write_records(tmp_path)
    judge = _RecordJudge(paths[:5])

    result, builtin_calls, judge = _run_judge(
        tmp_path, judge, monkeypatch=monkeypatch,
    )

    assert _read_record_paths(builtin_calls) == paths[:5]
    assert result.error is False
    assert result.severity == "pass"
    assert not any(item.startswith("Not opened") for item in judge.tool_responses)
    assert not any("asked for and not opened" in item for item in result.examined)


def test_other_files_list_and_summary_are_read_after_bound(tmp_path, monkeypatch):
    paths = _write_records(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "other.py").write_text("print('other')\n", encoding="utf-8")
    requests = paths[:16] + [
        "src/other.py",
    ]

    class _OtherJudge(_RecordJudge):
        def __call__(self, **kwargs):
            self.calls += 1
            tools = {tool["function"]["name"] for tool in kwargs.get("tools", [])}
            self.offered.append(tools)
            self.tool_responses = [
                message["content"] for message in kwargs.get("messages", [])
                if message.get("role") == "tool"
            ]
            if self.requests:
                path = self.requests.pop(0)
                return _response([("read_file", {"path": path})], self.calls)
            if self.calls == len(paths[:16]) + 2:
                return _response([("list_files", {"directory": "."})], self.calls)
            if self.calls == len(paths[:16]) + 3:
                return _response([("summarize_directory", {"directory": "docs/decisions"})], self.calls)
            if self.calls == len(paths[:16]) + 4:
                return _response([("read_file", {"path": paths[16]})], self.calls)
            return _response([("submit_verdict", {
                "task_id": "t1",
                "severity": "pass",
                "justification": "checked",
            })], self.calls)

    judge = _OtherJudge(requests)
    result, builtin_calls, judge = _run_judge(
        tmp_path, judge, monkeypatch=monkeypatch,
    )

    assert _read_record_paths(builtin_calls) == paths[:16]
    assert any(name == "read_file" and args["path"] == "src/other.py" for name, args in builtin_calls)
    assert any(name == "list_files" for name, _ in builtin_calls)
    assert any(name == "summarize_directory" for name, _ in builtin_calls)
    # A further record after the bound is still refused, not opened.
    assert not any(name == "read_file" and args["path"] == paths[16] for name, args in builtin_calls)
    assert any(item.startswith("Not opened") for item in judge.tool_responses)
    assert result.severity == "pass"


def test_check_without_shortlist_reads_40(tmp_path, monkeypatch):
    paths = _write_records(tmp_path)
    judge = _RecordJudge(paths)

    result, builtin_calls, judge = _run_judge(
        tmp_path, judge, shortlist=False, monkeypatch=monkeypatch,
    )

    assert _read_record_paths(builtin_calls) == paths
    assert len(paths) == 40
    assert not any(item.startswith("Not opened") for item in judge.tool_responses)
    assert result.error is False
    assert result.severity == "pass"


def test_unopened_record_is_not_in_the_reusable_read_set(tmp_path):
    paths = _write_records(tmp_path)
    validator = _validator()
    protocol = _protocol([validator])
    workspace = WorkspaceMCP(str(tmp_path))
    git = MagicMock()
    git.read_diff.return_value = ""
    git.get_status.return_value = "modified"
    git.get_head_sha.return_value = "head"
    cache = VerdictCache(tmp_path / "verdict-cache.json", project_root=str(tmp_path))
    judge = _RecordJudge(paths, batch_first=True)

    def run():
        return _run(
            protocol, [validator], cache, judge,
            phase="post_execute", workspace_mcp=workspace, git_mcp=git,
            task=Task(id="t1", spec="architecture decision ticket"),
        )[0][0]

    first = run()
    assert first.reused is False
    assert judge.calls == 2
    assert not any(
        entry.get("tool") == "read_file"
        and entry.get("arguments", {}).get("path") == paths[39]
        for entry in (first.read_set or [])
    )

    # The unopened record was not examined, so changing its decision body
    # does not invalidate reuse of the verdict.
    denied = tmp_path / paths[39]
    denied.write_text(
        "# Architecture Decision 40\n\n## Status\nAccepted\n\n"
        "## Decision\nA completely different unopened decision body.\n",
        encoding="utf-8",
    )
    second = run()
    assert second.reused is True
    assert judge.calls == 2
