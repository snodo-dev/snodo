"""The acceptance check judges the whole ticket in a repair round.

A repair round's ``base_ref`` is where that round started, so judging its
diff alone can send back a finished ticket whose earlier rounds delivered the
rest of the work.  In a repair round the acceptance prompt must show every
file and the whole change of the ticket from its fork point, say that this is
a repair round, name the files this round changed, and say that a criterion
is met when the tree meets it whichever round did the work.  New commits on
the base branch are not work of the ticket.  A first round is unchanged.
"""

import json
import subprocess
from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.tools.git import GitMCP
from snodo.validators.acceptance import AcceptanceValidator
from snodo.validators.context import ValidatorContext


def _git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _make_repo(tmp_path, *, with_repair=True):
    """A ticket that delivered files across one or two rounds."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# Base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")

    _git(repo, "checkout", "-qb", "task/demo")
    (repo / "src").mkdir()
    (repo / "docs").mkdir()
    (repo / "tests").mkdir()
    (repo / "src" / "feature.py").write_text(
        "def feature():\n    return 'ROUND_ONE_FEATURE'\n", encoding="utf-8"
    )
    (repo / "docs" / "decision.md").write_text(
        "# Decision\nROUND_ONE_DECISION\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "round one delivers feature and decision")
    round_one = _git(repo, "rev-parse", "HEAD")

    if with_repair:
        (repo / "tests" / "test_repair_added.py").write_text(
            "def test_feature():\n    assert 'ROUND_TWO_TEST'\n", encoding="utf-8"
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "round two adds the missing test")
    return repo, base, round_one


def _make_response(task_id, severity="pass", justification="all met"):
    tc = MagicMock()
    tc.id = "call_verdict"
    tc.function.name = "submit_verdict"
    tc.function.arguments = json.dumps({
        "task_id": task_id,
        "severity": severity,
        "justification": justification,
    })
    resp = MagicMock()
    resp.choices = [MagicMock()]
    resp.choices[0].message.content = None
    resp.choices[0].message.tool_calls = [tc]
    resp.choices[0].finish_reason = "tool_calls"
    return resp


def _validator():
    return Validator(
        validator_id="acceptance",
        validator_type="acceptance",
        evaluation_phase="post_execute",
        severity_cap="warn",
        tools=["read_file"],
        criteria=["Judge the produced artifacts against the acceptance criteria"],
    )


_SPEC = (
    "Add the feature.\n"
    "Acceptance criteria:\n"
    "1. The feature exists.\n"
    "2. The decision is documented.\n"
    "3. A test covers the feature.\n"
)


def _prompt(repo, task_id, *, depth, base_ref, artifacts, prior_failures=None):
    completion = MagicMock(return_value=_make_response(task_id))
    validator = AcceptanceValidator(_validator())
    task = Task(
        id=task_id,
        spec=_SPEC,
        depth=depth,
        prior_failures=prior_failures or [],
        root_spec=_SPEC,
    )
    context = ValidatorContext(
        task=task,
        completion_fn=completion,
        workspace_mcp=MagicMock(),
        git_mcp=GitMCP(str(repo)),
        phase="post_execute",
        max_tool_turns=5,
        artifacts=list(artifacts),
        base_ref=base_ref,
    )
    result = validator.evaluate(context)
    assert result.severity == "pass"
    return completion.call_args[1]["messages"][0]["content"]


def test_repair_round_shows_all_ticket_files_change_and_repair_note(tmp_path):
    repo, _base, round_one = _make_repo(tmp_path)
    prompt = _prompt(
        repo,
        "t1_fix_1",
        depth=1,
        base_ref=round_one,
        artifacts=["tests/test_repair_added.py"],
        prior_failures=[{"attempt": 1, "validator_id": "acceptance",
                         "severity": "warn", "justification": "missing test"}],
    )

    for path in (
        "src/feature.py",
        "docs/decision.md",
        "tests/test_repair_added.py",
    ):
        assert path in prompt

    # The change content of the whole ticket, from both rounds.
    assert "ROUND_ONE_FEATURE" in prompt
    assert "ROUND_ONE_DECISION" in prompt
    assert "ROUND_TWO_TEST" in prompt

    # Told this is a repair round, which files it changed, and to judge the
    # tree whichever round did the work.
    assert "Repair Round" in prompt
    assert "This is a repair round" in prompt
    assert "Files changed in this round:\n  - tests/test_repair_added.py" in prompt
    assert "whichever round did the work" in prompt
    assert "MET when the tree meets it" in prompt


def test_first_round_prompt_is_unchanged(tmp_path):
    repo, base, round_one = _make_repo(tmp_path, with_repair=False)
    prompt = _prompt(
        repo,
        "t1",
        depth=0,
        base_ref=base,
        artifacts=["src/feature.py", "docs/decision.md"],
    )

    assert "## Produced Artifacts\n  - src/feature.py\n  - docs/decision.md\n" in prompt
    assert "ROUND_ONE_FEATURE" in prompt
    assert "ROUND_ONE_DECISION" in prompt
    assert f"## Code Change ({base}..HEAD)" in prompt
    assert "Repair Round" not in prompt
    assert "This is a repair round" not in prompt
    assert "Files changed in this round" not in prompt
    assert "whichever round did the work" not in prompt


def test_new_commits_on_base_branch_are_not_shown_as_ticket_work(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    repo, _base, round_one = _make_repo(tmp_path)

    _git(repo, "checkout", "main")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "base_only.md").write_text(
        "BASE_BRANCH_ONLY_MARKER\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "new commit on main")
    _git(repo, "checkout", "task/demo")

    prompt = _prompt(
        repo,
        "t1_fix_1",
        depth=1,
        base_ref=round_one,
        artifacts=["tests/test_repair_added.py"],
        prior_failures=[{"attempt": 1, "validator_id": "acceptance",
                         "severity": "warn", "justification": "missing test"}],
    )

    for path in (
        "src/feature.py",
        "docs/decision.md",
        "tests/test_repair_added.py",
    ):
        assert path in prompt
    assert "BASE_BRANCH_ONLY_MARKER" not in prompt
    assert "docs/base_only.md" not in prompt
