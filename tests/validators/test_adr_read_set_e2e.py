"""End-to-end reuse of an ADR judge's recorded workspace reads."""

import json
from unittest.mock import MagicMock


from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.tools.workspace import WorkspaceMCP
from snodo.validators.verdict_cache import VerdictCache
from tests.validators.test_verdict_cache import _protocol, _run


class _AdrJudge:
    """Script an ADR-oriented judge that reads, inventories and summarizes."""

    def __init__(self):
        self.calls = 0

    def __call__(self, **kwargs):
        self.calls += 1
        messages = kwargs["messages"]
        from snodo.validators.verdict_subject import subject_id_from_instruction

        task_id = next(
            subject_id_from_instruction(message["content"])
            for message in messages
            if isinstance(message.get("content"), str)
            and subject_id_from_instruction(message["content"]) is not None
        )
        response = MagicMock()
        response.choices = [MagicMock()]
        call = MagicMock()
        call.id = f"adr-{self.calls}"
        if self.calls % 4 == 1:
            call.function.name = "read_file"
            arguments = {"path": "docs/decisions/ADR-1.md"}
        elif self.calls % 4 == 2:
            call.function.name = "list_files"
            arguments = {"directory": "docs/decisions"}
        elif self.calls % 4 == 3:
            call.function.name = "summarize_directory"
            arguments = {"directory": "docs/decisions"}
        else:
            call.function.name = "submit_verdict"
            arguments = {
                "task_id": task_id,
                "severity": "pass",
                "justification": "The proposed approach follows the recorded decisions.",
            }
        call.function.arguments = json.dumps(arguments)
        response.choices[0].message.content = None
        response.choices[0].message.tool_calls = [call]
        response.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
        return response


def test_adr_verdict_reuse_tracks_decisions_read_by_judge(tmp_path):
    decisions = tmp_path / "docs" / "decisions"
    decisions.mkdir(parents=True)
    adr = decisions / "ADR-1.md"
    adr.write_text("# Storage\nUse SQLite.", encoding="utf-8")
    (decisions / "ADR-2.md").write_text("# API\nUse REST.", encoding="utf-8")
    (tmp_path / "src").mkdir()
    unrelated = tmp_path / "src" / "unread.py"
    unrelated.write_text("initial", encoding="utf-8")

    validator = Validator(
        validator_id="adr_judge",
        validator_type="architecture",
        evaluation_phase="pre_execute",
        criteria=["The proposal respects applicable architecture decisions."],
        tools=["read_file", "list_files", "summarize_directory"],
        decision_shortlist_path="docs/decisions",
        decision_shortlist_limit=5,
    )
    protocol = _protocol([validator])
    workspace = WorkspaceMCP(str(tmp_path))
    git = MagicMock()
    git.get_head_sha.side_effect = [f"head-{n}" for n in range(20)]
    git.read_diff.side_effect = [f"diff-{n}" for n in range(20)]
    git.get_status.return_value = "modified"
    cache = VerdictCache(tmp_path / "verdict-cache.json", project_root=str(tmp_path))
    completion = _AdrJudge()

    def validate(spec="Use the architecture decisions", task_id="adr-task"):
        results, _ = _run(
            protocol, [validator], cache, completion,
            phase="pre_execute", workspace_mcp=workspace, git_mcp=git,
            task=Task(id=task_id, spec=spec),
        )
        return results[0]

    first = validate()
    assert first.reused is False
    assert completion.calls == 4

    # A retry advances both HEAD and diff, but the judged observations are stable.
    second = validate()
    assert second.reused is True
    assert completion.calls == 4

    adr.write_text("# Storage\nUse object storage.", encoding="utf-8")
    changed_record = validate()
    assert changed_record.reused is False
    assert completion.calls == 8

    unrelated.write_text("changed, but not read by the judge", encoding="utf-8")
    unread_change = validate()
    assert unread_change.reused is True
    assert completion.calls == 8

    (decisions / "ADR-3.md").write_text("# Logging\nUse structured logs.", encoding="utf-8")
    added_record = validate()
    assert added_record.reused is False
    assert completion.calls == 12

    # A legacy/incomplete cache entry cannot authorize reuse without observations.
    key = next(iter(cache._entries))
    cache._entries[key].pop("read_set", None)
    missing_read_set = validate()
    assert missing_read_set.reused is False
    assert completion.calls == 16

    changed_spec = validate(spec="Avoid all existing architecture decisions")
    assert changed_spec.reused is False
    assert completion.calls == 20
