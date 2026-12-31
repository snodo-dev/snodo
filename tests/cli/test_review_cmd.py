"""Tests for `snodo review` with stand-in models and providers."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer import Typer
from typer.testing import CliRunner

from snodo.cli.commands import review_cmd


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _repository(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(root, "config", "user.email", "t@t.co")
    _git(root, "config", "user.name", "Test")
    (root / "a.py").write_text("x = 1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-qb", "feature")
    (root / "a.py").write_text("x = 2\n")
    (root / "new.py").write_text("y = 3\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "head")
    head = _git(root, "rev-parse", "HEAD")
    return root, base, head


def _answer(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        result=text,
        error=None,
        usage=[{"input_tokens": 10, "output_tokens": 5}],
        trace={},
    )


def _finding_json(file: str = "a.py", line: int = 1) -> str:
    return json.dumps(
        {
            "findings": [
                {
                    "file": file,
                    "line": line,
                    "wrong": "The guard is skipped.",
                    "effect": "A bad value reaches the store.",
                }
            ]
        }
    )


class StandInModels:
    def __init__(self, *, findings: str | None = None) -> None:
        self.queries: list[tuple[str, list[str], str]] = []
        self.findings = findings if findings is not None else _finding_json()

    def __call__(
        self, project_root, models, query, paths, agent_label, max_turns, max_tokens,
    ):
        self.queries.append((project_root, list(models), query))
        if query.startswith("Below are findings"):
            numbers = [int(number) for number in re.findall(r"^(\d+)\. model:", query, re.M)]
            return _answer(json.dumps({"groups": [numbers]} if numbers else {"groups": []}))
        return _answer(self.findings)


class StandInProvider:
    def __init__(self, base: str, head: str, title: str = "Add a feature") -> None:
        self.base = base
        self.head = head
        self.title = title
        self.resolved: list[str] = []
        self.discussed: list[str] = []

    def resolve_change_request_refs(self, number: str):
        self.resolved.append(number)
        return self.base, self.head

    def read_change_request_discussion(self, number: str):
        self.discussed.append(number)
        return json.dumps({
            "title": self.title,
            "description": "It explains the change.",
            "comments": [],
        })


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-review-test-key")


@pytest.fixture
def models(monkeypatch):
    stand_in = StandInModels()
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", stand_in)
    return stand_in


def _args(**values):
    defaults = {
        "base": None,
        "head": None,
        "pr": None,
        "model": ["openai/test-model"],
        "output": None,
        "json": False,
    }
    defaults.update(values)
    return SimpleNamespace(**defaults)


def test_default_review_compares_current_branch_with_default_branch(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, base, head = _repository(tmp_path)
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args()) == 0

    captured = capsys.readouterr()
    assert "a.py" in captured.out
    assert "The guard is skipped." in captured.out
    assert len(models.queries) == 1
    query = models.queries[0][2]
    assert "x = 2" in query
    assert "new.py" in query
    assert models.queries[0][1] == ["openai/test-model"]
    assert base != head


def test_two_refs_are_reviewed_when_named(tmp_path, monkeypatch, key, models, capsys):
    root, _base, _head = _repository(tmp_path)
    _git(root, "checkout", "-q", "main")
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(base="main", head="feature")) == 0

    assert "x = 2" in models.queries[0][2]
    assert "found by 1 of 1" in capsys.readouterr().out


def test_pull_request_uses_stand_in_provider(tmp_path, monkeypatch, key, models, capsys):
    root, base, head = _repository(tmp_path)
    provider = StandInProvider(base, head, title="Add a feature")
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *a, **k: provider)

    assert review_cmd.review_command(_args(pr=17)) == 0

    assert provider.resolved == ["17"]
    assert provider.discussed == ["17"]
    query = models.queries[0][2]
    assert "Add a feature" in query
    assert "It explains the change." in query
    assert "The guard is skipped." in capsys.readouterr().out


def test_findings_keep_exit_code_zero(tmp_path, monkeypatch, key, models, capsys):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    code = review_cmd.review_command(_args())

    assert code == 0
    output = capsys.readouterr().out
    assert "1 finding from 1 model." in output
    assert "found by 1 of 1:** openai/test-model" in output


def test_missing_key_exits_four_and_names_the_variable(
    tmp_path, monkeypatch, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert review_cmd.review_command(_args()) == 4

    err = capsys.readouterr().err
    assert "OPENAI_API_KEY" in err
    assert models.queries == []


def test_no_change_exits_four(tmp_path, monkeypatch, key, models, capsys):
    root, _base, _head = _repository(tmp_path)
    _git(root, "checkout", "-q", "main")
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args()) == 4

    err = capsys.readouterr().err
    assert "current branch adds nothing to the default branch main" in err
    assert "--base" in err and "--head" in err and "--pr" in err
    assert models.queries == []


def test_no_change_message_is_the_json_error(tmp_path, monkeypatch, key, models, capsys):
    root, _base, _head = _repository(tmp_path)
    _git(root, "checkout", "-q", "main")
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(json=True)) == 4

    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "snodo.review.v1"
    assert data["ok"] is False
    assert "current branch adds nothing to the default branch main" in data["error"]
    assert "--base" in data["error"] and "--head" in data["error"]


def test_output_writes_the_markdown_report(tmp_path, monkeypatch, key, models, capsys):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    out_file = tmp_path / "review.md"

    assert review_cmd.review_command(_args(output=out_file)) == 0

    printed = capsys.readouterr().out
    written = out_file.read_text()
    assert written == printed
    assert "The guard is skipped." in written
    assert "found by 1 of 1" in written


def test_json_has_the_review_schema_and_fields(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(json=True)) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "snodo.review.v1"
    expected_fields = {
        "schema", "summary", "advisory", "blocks", "finding_count",
        "shown_finding_count", "missing_finding_count",
        "models", "answered_models", "failed", "unreadable", "groups",
        "seconds", "model_seconds", "input_tokens", "output_tokens", "tokens",
        "cost_usd", "cost_reported", "omitted_files", "diff_truncated",
        "report_truncated", "comparison",
    }
    assert set(data) == expected_fields
    assert data["advisory"] is True
    assert data["blocks"] is False
    assert data["finding_count"] == 1
    assert data["models"] == ["openai/test-model"]
    assert data["answered_models"] == ["openai/test-model"]
    assert data["failed"] == []
    assert data["tokens"] == 15
    assert data["cost_usd"] is None
    group = data["groups"][0]
    assert group["file"] == "a.py"
    assert group["line"] == 1
    assert group["wrong"] == "The guard is skipped."
    assert group["effect"] == "A bad value reaches the store."
    assert group["models"] == ["openai/test-model"]
    assert group["model_count"] == 1
    assert group["of_models"] == 1
    assert group["others"] == []


def test_json_failure_is_one_error_object(tmp_path, monkeypatch, models, capsys):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert review_cmd.review_command(_args(json=True)) == 4

    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "snodo.review.v1"
    assert data["ok"] is False
    assert "OPENAI_API_KEY" in data["error"]


def test_repository_without_snodo_gets_no_new_file_and_no_change(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    before_files = sorted(
        path.relative_to(root).as_posix() for path in root.rglob("*")
        if "__pycache__" not in path.parts
    )
    before_head = _git(root, "rev-parse", "HEAD")
    before_status = _git(root, "status", "--porcelain")
    assert not (root / ".snodo").exists()

    assert review_cmd.review_command(_args()) == 0

    after_files = sorted(
        path.relative_to(root).as_posix() for path in root.rglob("*")
        if "__pycache__" not in path.parts
    )
    assert after_files == before_files
    assert not (root / ".snodo").exists()
    assert _git(root, "rev-parse", "HEAD") == before_head
    assert _git(root, "status", "--porcelain") == before_status
    capsys.readouterr()


def test_failed_review_leaves_branch_and_working_tree_alone(
    tmp_path, monkeypatch, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    before_head = _git(root, "rev-parse", "HEAD")
    before_branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    before_status = _git(root, "status", "--porcelain")

    assert review_cmd.review_command(_args()) == 4

    assert _git(root, "rev-parse", "HEAD") == before_head
    assert _git(root, "rev-parse", "--abbrev-ref", "HEAD") == before_branch
    assert _git(root, "status", "--porcelain") == before_status
    capsys.readouterr()


def test_cli_exposes_review_options(capsys):
    app = Typer()
    review_cmd.register(app)
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    for option in ("--base", "--head", "--pr", "--model", "--output", "--json"):
        assert option in plain


def test_two_models_and_the_comparison_tokens_are_in_the_total(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    assert review_cmd.review_command(
        _args(model=["openai/test-model", "openai/other-model"], json=True)
    ) == 0

    data = json.loads(capsys.readouterr().out)
    # Two answers and the comparison each used 10 in + 5 out.
    assert data["tokens"] == 45
    assert data["input_tokens"] == 30
    assert data["output_tokens"] == 15
    assert data["comparison"]["tokens"] == 15
    assert data["comparison"]["input_tokens"] == 10
    assert data["comparison"]["output_tokens"] == 5
    assert data["finding_count"] == 1
    assert data["groups"][0]["models"] == [
        "openai/test-model", "openai/other-model",
    ]


def test_markdown_total_tokens_include_the_comparison(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    assert review_cmd.review_command(
        _args(model=["openai/test-model", "openai/other-model"])
    ) == 0

    output = capsys.readouterr().out
    assert "Tokens: 45 (30 in, 15 out)" in output


def test_base_alone_compares_with_current_head(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(base="main")) == 0

    query = models.queries[0][2]
    assert "x = 2" in query
    assert "new.py" in query
    assert "The guard is skipped." in capsys.readouterr().out


def test_head_alone_compares_with_default_branch(
    tmp_path, monkeypatch, key, models, capsys,
):
    root, _base, _head = _repository(tmp_path)
    _git(root, "checkout", "-q", "main")
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(head="feature")) == 0

    query = models.queries[0][2]
    assert "x = 2" in query
    assert "new.py" in query
    assert "The guard is skipped." in capsys.readouterr().out


def test_pull_request_with_base_is_refused(tmp_path, monkeypatch, key, models, capsys):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(pr=17, base="main")) == 4

    err = capsys.readouterr().err
    assert "Use --pr, or --base and --head, not both." in err
    assert models.queries == []


@pytest.mark.parametrize("option", ["base", "head"])
def test_unknown_ref_names_the_ref(
    tmp_path, monkeypatch, key, models, capsys, option,
):
    root, _base, _head = _repository(tmp_path)
    if option == "head":
        _git(root, "checkout", "-q", "main")
    monkeypatch.chdir(root)

    assert review_cmd.review_command(_args(**{option: "no-such-branch"})) == 4

    err = capsys.readouterr().err
    assert "no-such-branch" in err
    assert "not in the local repository" in err
    assert models.queries == []
