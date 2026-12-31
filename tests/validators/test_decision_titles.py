"""The first decision-record prompt lists every record once: shortlist or title."""

from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.tools.workspace import WorkspaceMCP
from snodo.validators import decision_shortlist
from snodo.validators.context import ValidatorContext
from snodo.validators.llm_validator import LLMValidator


def _record(title, status, decision):
    return f"# {title}\n\n## Status\n{status}\n\n## Decision\n{decision}\n"


def _validator():
    return Validator(
        validator_id="architect",
        validator_type="architecture",
        evaluation_phase="post_execute",
        criteria=["Respect the recorded decisions."],
        tools=["read_file", "list_files", "summarize_directory"],
    )


def _run(tmp_path, spec="alpha ticket", limit=2):
    completion = MagicMock()
    response = MagicMock()
    response.choices = [MagicMock()]
    call = MagicMock()
    call.id = "verdict"
    call.function.name = "submit_verdict"
    call.function.arguments = '{"task_id":"t1","severity":"pass","justification":"ok"}'
    response.choices[0].message.content = None
    response.choices[0].message.tool_calls = [call]
    completion.return_value = response
    validator = LLMValidator(_validator(), completion)
    context = ValidatorContext(
        task=Task(id="t1", spec=spec),
        completion_fn=completion,
        model="gpt-4",
        workspace_mcp=WorkspaceMCP(str(tmp_path)),
        git_mcp=MagicMock(),
        phase="post_execute",
        decision_shortlist_path="docs/decisions",
        decision_shortlist_limit=limit,
    )
    result = validator.evaluate(context)
    return completion.call_args.kwargs["messages"][0]["content"], result


def _write_records(root, count=0):
    decisions = root / "docs" / "decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    (decisions / "alpha.md").write_text(
        _record("Alpha Sessions", "Accepted", "Use alpha sessions for tickets."),
        encoding="utf-8",
    )
    (decisions / "beta.md").write_text(
        _record("Beta Storage", "Proposed", "Store data in beta."),
        encoding="utf-8",
    )
    (decisions / "gamma.md").write_text(
        _record("Gamma Logging", "Superseded", "Log through gamma."),
        encoding="utf-8",
    )
    for index in range(count):
        (decisions / f"filler-{index:03}.md").write_text(
            _record(f"Filler {index}", "Accepted", f"unrelated filler {index}"),
            encoding="utf-8",
        )
    return decisions


def test_first_message_lists_every_record_exactly_once(tmp_path):
    decisions = _write_records(tmp_path)
    (decisions / "README.md").write_text(
        _record("Index", "Accepted", "alpha index should never appear"),
        encoding="utf-8",
    )

    message, result = _run(tmp_path, limit=1)

    assert result.severity == "pass"
    for path in ("docs/decisions/alpha.md", "docs/decisions/beta.md", "docs/decisions/gamma.md"):
        assert message.count(path) == 1, path
    assert "README.md" not in message
    assert "Alpha Sessions" in message and "status: Accepted" in message
    assert "Beta Storage" in message and "status: Proposed" in message
    assert "Gamma Logging" in message and "status: Superseded" in message
    other = message.split("### Other Decision Records", 1)[1]
    assert "docs/decisions/beta.md" in other
    assert "docs/decisions/gamma.md" in other
    assert "docs/decisions/alpha.md" not in other
    assert "complete" in other.lower()


def test_words_do_not_ask_to_check_the_full_set(tmp_path):
    _write_records(tmp_path)
    message, _ = _run(tmp_path, limit=1)

    assert "full set" not in message
    assert "check them against" not in message
    assert "Judge from the short list" in message
    assert "titles of the other records" in message
    assert "Open a record when its title concerns the ticket" in message
    assert "leave the others closed" in message


def test_directory_over_300_records_is_capped_and_reports_missing(tmp_path):
    _write_records(tmp_path, count=302)
    message, _ = _run(tmp_path, limit=1)

    record_lines = [
        line for line in message.splitlines()
        if line.startswith("- docs/decisions/")
    ]
    assert len(record_lines) == 300
    assert "5 missing" in message
    assert "list_files" in message
    assert "summarize_directory" in message
    assert "docs/decisions/filler-301.md" not in message


def test_failing_ranking_leaves_both_lists_out(tmp_path, monkeypatch):
    _write_records(tmp_path)

    def fail(*args, **kwargs):
        raise RuntimeError("ranking failed")

    monkeypatch.setattr(decision_shortlist, "rank_decision_records", fail)
    message, result = _run(tmp_path, limit=1)

    assert result.severity == "pass"
    assert "Suggested Decision Records" not in message
    assert "Other Decision Records" not in message
    assert "docs/decisions/" not in message


def test_empty_shortlist_leaves_both_lists_out(tmp_path, monkeypatch):
    _write_records(tmp_path)
    monkeypatch.setattr(decision_shortlist, "rank_decision_records", lambda *args: [])
    message, result = _run(tmp_path, limit=1)

    assert result.severity == "pass"
    assert "Suggested Decision Records" not in message
    assert "Other Decision Records" not in message
    assert "docs/decisions/" not in message
