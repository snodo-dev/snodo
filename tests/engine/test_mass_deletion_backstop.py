"""Tests for the post-execution mass-deletion backstop.

FILE: tests/engine/test_mass_deletion_backstop.py
"""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from snodo.compiler.models import DisagreementPolicy, Mode, Protocol, Validator
from snodo.core.interfaces import ValidatorResult
from snodo.engine.loop import GraphBuilder
from snodo.tools.git import GitMCP
from snodo.validators.mass_deletion import (
    MASS_DELETION_THRESHOLDS,
    VALIDATOR_ID,
    mass_deletion_result,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _write(repo: Path, path: str, content: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _lines(count: int, prefix: str = "line") -> str:
    return "".join(f"{prefix} {i}\n" for i in range(count))


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main", ".")
    _git(root, "config", "user.email", "tester@example.com")
    _git(root, "config", "user.name", "Mass Tester")
    _write(root, "big.txt", _lines(400))
    _commit(root, "base")
    return root


def test_mass_deletion_diff_produces_blocker_with_file_removed_and_resulting_size(tmp_path):
    repo = _repo(tmp_path)
    base_ref = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "task")
    _write(repo, "big.txt", _lines(10))
    _commit(repo, "coder dropped most of the file")

    result = mass_deletion_result(GitMCP(str(repo)), base_ref)

    assert result is not None
    assert result.validator_id == VALIDATOR_ID
    assert result.severity == "blocker"
    assert "big.txt" in result.justification
    assert "390" in result.justification
    assert "10 lines" in result.justification


def test_ordinary_rewrite_does_not_fire(tmp_path):
    repo = _repo(tmp_path)
    base_ref = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "task")
    _write(repo, "big.txt", _lines(400, prefix="rewritten"))
    _commit(repo, "ordinary full rewrite")

    assert mass_deletion_result(GitMCP(str(repo)), base_ref) is None


def test_deliberate_file_deletion_does_not_fire(tmp_path):
    repo = _repo(tmp_path)
    base_ref = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "task")
    (repo / "big.txt").unlink()
    _commit(repo, "delete the file on purpose")

    assert mass_deletion_result(GitMCP(str(repo)), base_ref) is None


def test_rename_does_not_fire(tmp_path):
    repo = _repo(tmp_path)
    base_ref = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "task")
    _git(repo, "mv", "big.txt", "renamed.txt")
    _commit(repo, "rename the file")

    assert mass_deletion_result(GitMCP(str(repo)), base_ref) is None


def test_post_validate_blocks_mass_deletion_through_existing_blocker_path(tmp_path):
    repo = _repo(tmp_path)
    base_ref = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "task")
    _write(repo, "big.txt", _lines(10))
    _commit(repo, "mass deletion")

    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit"],
                validators=["security"],
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check the change"],
                evaluation_phase="post_execute",
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
    )

    def mock_validator_fn(task, validators, shell_mcp, **kwargs):
        return [ValidatorResult(
            validator_id="security",
            severity="pass",
            justification="looks fine",
        )]

    builder = GraphBuilder(
        protocol,
        git_mcp=GitMCP(str(repo)),
        validator_fn=mock_validator_fn,
        audit_log=MagicMock(),
    )
    result = builder._post_validate_node({
        "task": {"id": "task_001", "spec": "rewrite big.txt"},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": ["big.txt"],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "halt_type": None,
        "base_ref": base_ref,
        "metadata": {},
    })

    assert result["is_blocked"] is True
    assert result["halt_type"] == "blocked"
    blockers = [
        r for r in result["validation_results"]
        if r["validator_id"] == VALIDATOR_ID and r["severity"] == "blocker"
    ]
    assert blockers
    assert "big.txt" in blockers[0]["justification"]
    assert "390" in blockers[0]["justification"]
    assert "10 lines" in blockers[0]["justification"]


def test_thresholds_leave_room_for_ordinary_changes():
    assert MASS_DELETION_THRESHOLDS["min_removed_lines"] >= 50
    assert MASS_DELETION_THRESHOLDS["min_removed_fraction"] >= 0.75
    assert MASS_DELETION_THRESHOLDS["max_resulting_fraction"] <= 0.25
