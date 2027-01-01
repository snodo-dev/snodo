"""A pre-execute decision check with decision_rules reads all rules first."""

import json
from unittest.mock import MagicMock

from snodo.compiler.models import DisagreementPolicy, Mode, Protocol, Validator
from snodo.core.interfaces import Task
from snodo.tools.workspace import WorkspaceMCP
from snodo.validators.context import ValidatorContext
from snodo.validators.decision_rules import collect_rules, render_yaml
from snodo.validators.llm_validator import LLMValidator
from snodo.validators.verdict_cache import VerdictCache
from snodo.validators.runner import run_validators


def _record(title, rules, decision="Something was decided."):
    return (
        f"# {title}\n\n## Status\n\nAccepted\n\n"
        f"## Decision\n\n{decision}\n\n"
        f"## Rules\n\n" + "".join(f"- {rule}\n" for rule in rules)
    )


def _write_records(root, count=3):
    decisions = root / "docs" / "decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(1, count + 1):
        name = f"{index:03d}-record-{index}.md"
        path = decisions / name
        if index == 1:
            title = "First Identity Record"
            rules = ["Never reconcile projects by name."]
            decision = "The first record decides identity."
        elif index == 2:
            title = "Untouched Storage Title"
            rules = ["Keep storage local."]
            decision = "The second record decides storage."
        else:
            title = f"Record {index}"
            rules = [f"Rule {index} holds."]
            decision = f"Decision {index} applies."
        path.write_text(_record(title, rules, decision), encoding="utf-8")
        paths.append(f"docs/decisions/{name}")
    return paths


def _write_rules_file(root, count=3):
    decisions = root / "docs" / "decisions"
    rule_set = collect_rules(decisions, root)
    (decisions / "adr_protocol_rules.yml").write_text(
        render_yaml(rule_set), encoding="utf-8"
    )


def _validator(*, phase="pre_execute", limit=8):
    return Validator(
        validator_id="architect",
        validator_type="architecture",
        evaluation_phase=phase,
        criteria=["Respect the recorded decisions."],
        tools=["read_file", "list_files", "summarize_directory"],
        decision_shortlist_path="docs/decisions",
        decision_shortlist_limit=limit,
    )


def _protocol(validator, decision_rules="docs/decisions/adr_protocol_rules.yml"):
    return Protocol(
        protocol_id="p_rules",
        name="Decision Rules Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit"],
                validators=[validator.validator_id],
            )
        ],
        validators=[validator],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
        decision_rules=decision_rules,
    )


def _text_response(text):
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = text
    response.choices[0].message.tool_calls = []
    response.usage = MagicMock(prompt_tokens=11, completion_tokens=3)
    return response


def _tool_response(tool_calls, number=0):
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
    response.usage = MagicMock(prompt_tokens=11, completion_tokens=3)
    return response


class _Judge:
    def __init__(
        self, *, touched=("001.1",), first_text=None, fail_first=False,
        batch_reads=None,
    ):
        self.touched = list(touched)
        self.first_text = first_text
        self.fail_first = fail_first
        self.batch_reads = batch_reads
        self.calls = []
        self.questions = 0
        self.verdicts = 0

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if "tools" not in kwargs:
            self.questions += 1
            if self.fail_first:
                raise ValueError("first question failed")
            if self.first_text is not None:
                return _text_response(self.first_text)
            payload = {
                "touched": [
                    {"rule": rule, "why": "the ticket touches it"}
                    for rule in self.touched
                ]
            }
            return _text_response(json.dumps(payload))
        self.verdicts += 1
        if self.batch_reads is not None:
            reads = self.batch_reads
            self.batch_reads = None
            return _tool_response(
                [("read_file", {"path": path}) for path in reads], self.verdicts,
            )
        return _tool_response([("submit_verdict", {
            "task_id": "t1",
            "severity": "pass",
            "justification": "checked against the rules",
        })], self.verdicts)


def _run_direct(root, judge, *, progress=None, rules_path="docs/decisions/adr_protocol_rules.yml"):
    validator = _validator()
    protocol = _protocol(validator, decision_rules=rules_path)
    context = ValidatorContext(
        task=Task(id="t1", spec="This ticket renames a project."),
        completion_fn=judge,
        model="gpt-4",
        workspace_mcp=WorkspaceMCP(str(root)),
        git_mcp=MagicMock(),
        phase="pre_execute",
        protocol=protocol,
        decision_shortlist_path=validator.decision_shortlist_path,
        decision_shortlist_limit=validator.decision_shortlist_limit,
        job_id="job-1",
        task_id="t1",
        progress_callback=progress,
    )
    return LLMValidator(validator, judge).evaluate(context), judge


def _run_cached(root, protocol, validator, cache, judge):
    results, _ = run_validators(
        protocol=protocol,
        validators=[validator],
        task=Task(id="t1", spec="This ticket renames a project."),
        phase="pre_execute",
        completion_fn=judge,
        default_model="gpt-4",
        validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
        workspace_mcp=WorkspaceMCP(str(root)),
        git_mcp=MagicMock(),
        current_mode=protocol.initial_mode,
        verdict_cache=cache,
    )
    return results[0]


def test_both_questions_are_asked_with_usage_metadata_and_no_shortlist(tmp_path):
    _write_records(tmp_path)
    _write_rules_file(tmp_path)
    result, judge = _run_direct(tmp_path, _Judge())

    assert result.severity == "pass"
    assert result.error is False
    assert judge.questions == 1
    assert judge.verdicts == 1
    assert len(judge.calls) == 2
    first, second = judge.calls
    assert "tools" not in first
    assert "tools" in second
    for call in judge.calls:
        metadata = call["metadata"]
        assert metadata["role"] == "validator:architect"
        assert metadata["job_id"] == "job-1"
        assert metadata["task_id"] == "t1"
        assert call["max_tokens"] == 1500

    first_prompt = first["messages"][0]["content"]
    assert "Never reconcile projects by name." in first_prompt
    assert "Keep storage local." in first_prompt
    assert "Rule 3 holds." in first_prompt
    assert "## Question" in first_prompt
    assert "This ticket renames a project." in first_prompt

    verdict_prompt = second["messages"][0]["content"]
    assert "## Decision check" in verdict_prompt
    assert "Respect the recorded decisions." in verdict_prompt
    assert "Never reconcile projects by name." in verdict_prompt
    assert "Keep storage local." in verdict_prompt
    assert "Rule 3 holds." in verdict_prompt
    assert "001.1" in verdict_prompt
    assert "The first record decides identity." in verdict_prompt
    assert "Suggested Decision Records" not in verdict_prompt
    assert "Other Decision Records" not in verdict_prompt
    assert "Untouched Storage Title" not in verdict_prompt
    assert "docs/decisions/002-record-2.md" not in verdict_prompt

    examined = result.examined or []
    assert any("001.1" in item and "rules" in item for item in examined)
    assert any(
        "docs/decisions/001-record-1.md" in item for item in examined
    )


def test_failed_first_call_continues_with_rules_alone(tmp_path):
    _write_records(tmp_path)
    _write_rules_file(tmp_path)
    result, judge = _run_direct(tmp_path, _Judge(fail_first=True))

    assert result.severity == "pass"
    assert result.error is False
    assert judge.questions == 1
    assert judge.verdicts == 1
    verdict_prompt = judge.calls[1]["messages"][0]["content"]
    assert "Never reconcile projects by name." in verdict_prompt
    assert "found no touched rules" in verdict_prompt
    assert "The first record decides identity." not in verdict_prompt
    assert any("001.1" in item for item in (result.examined or []))


def test_unusable_first_answer_continues_with_rules_alone(tmp_path):
    _write_records(tmp_path)
    _write_rules_file(tmp_path)
    result, judge = _run_direct(
        tmp_path, _Judge(first_text="not an answer about rules"),
    )

    assert result.severity == "pass"
    assert result.error is False
    assert judge.questions == 1
    assert judge.verdicts == 1
    verdict_prompt = judge.calls[1]["messages"][0]["content"]
    assert "Never reconcile projects by name." in verdict_prompt
    assert "found no touched rules" in verdict_prompt
    assert "The first record decides identity." not in verdict_prompt


def test_records_given_in_prompt_do_not_count_against_the_open_bound(tmp_path):
    paths = _write_records(tmp_path, count=25)
    _write_rules_file(tmp_path, count=25)
    touched = ("001.1", "002.1", "003.1", "004.1", "005.1")
    judge = _Judge(touched=touched, batch_reads=paths)

    result, judge = _run_direct(tmp_path, judge)

    assert result.severity == "pass"
    assert result.error is False
    tool_messages = [
        message["content"]
        for message in judge.calls[-1]["messages"]
        if message.get("role") == "tool"
    ]
    refusals = [item for item in tool_messages if item.startswith("Not opened")]
    assert len(refusals) == 4
    assert all("short list" not in item and "titles" not in item for item in refusals)
    assert any(
        "4 decision record(s) asked for and not opened" in item
        for item in (result.examined or [])
    )
    # The five given records are excluded from the bound, so sixteen of the
    # remaining twenty records were opened.
    observed = {
        entry["arguments"]["path"] for entry in (result.read_set or [])
        if entry.get("tool") == "read_file"
    }
    assert len(observed) == 21
    assert set(paths[:5]).issubset(observed)
    assert not any(path in observed for path in paths[21:])


def test_verdict_reuse_tracks_rules_given_records_and_setting(tmp_path):
    paths = _write_records(tmp_path)
    _write_rules_file(tmp_path)
    validator = _validator()
    protocol = _protocol(validator)
    cache = VerdictCache(tmp_path / "verdict_cache.json", project_root=str(tmp_path))
    judge = _Judge()

    first = _run_cached(tmp_path, protocol, validator, cache, judge)
    assert first.reused is False
    assert judge.questions == 1 and judge.verdicts == 1

    unchanged = _run_cached(tmp_path, protocol, validator, cache, judge)
    assert unchanged.reused is True
    assert judge.questions == 1 and judge.verdicts == 1

    # A rule changed in a record the check was not given changes all rules.
    record3 = tmp_path / paths[2]
    record3.write_text(
        record3.read_text(encoding="utf-8").replace(
            "Rule 3 holds.", "Rule 3 holds, changed."
        ),
        encoding="utf-8",
    )
    changed_rule = _run_cached(tmp_path, protocol, validator, cache, judge)
    assert changed_rule.reused is False
    assert judge.questions == 2 and judge.verdicts == 2

    assert _run_cached(tmp_path, protocol, validator, cache, judge).reused is True

    # The body of a record given to the check changes, with its rules unchanged.
    record1 = tmp_path / paths[0]
    record1.write_text(
        record1.read_text(encoding="utf-8").replace(
            "The first record decides identity.",
            "The first record decides identity differently.",
        ),
        encoding="utf-8",
    )
    changed_record = _run_cached(tmp_path, protocol, validator, cache, judge)
    assert changed_record.reused is False
    assert judge.questions == 3 and judge.verdicts == 3

    assert _run_cached(tmp_path, protocol, validator, cache, judge).reused is True

    # Switching decision_rules off uses the old short list and never reuses
    # the verdict made with the setting.
    plain = _protocol(validator, decision_rules=None)
    switched = _run_cached(tmp_path, plain, validator, cache, judge)
    assert switched.reused is False
    # The short-list path makes one model call, not the first decision question.
    assert judge.questions == 3 and judge.verdicts == 4
    assert _run_cached(tmp_path, protocol, validator, cache, judge).reused is True


def test_missing_and_stale_rules_file_is_noted_once_naming_the_command(tmp_path):
    _write_records(tmp_path)
    missing_lines = []
    result, judge = _run_direct(
        tmp_path, _Judge(), progress=missing_lines.append,
    )
    assert result.severity == "pass"
    notes = [line for line in missing_lines if "snodo adr rules" in line]
    assert len(notes) == 1
    assert "missing" in notes[0]

    stale_file = tmp_path / "docs" / "decisions" / "adr_protocol_rules.yml"
    stale_file.write_text("version: 1\nrecords: []\n", encoding="utf-8")
    stale_lines = []
    result, judge = _run_direct(
        tmp_path, _Judge(), progress=stale_lines.append,
    )
    assert result.severity == "pass"
    notes = [line for line in stale_lines if "snodo adr rules" in line]
    assert len(notes) == 1
    assert "out of date" in notes[0] or "differs" in notes[0]
