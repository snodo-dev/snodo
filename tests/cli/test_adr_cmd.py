"""CLI tests for ``snodo adr rules``.

FILE: tests/cli/test_adr_cmd.py

The command collects the rules of decision records into one file and checks
whether that file is current.  These tests pin the first write, the unchanged
rerun, a record missing its Rules section, the three --check outcomes, the
no-folder path, and that no model library is loaded.
"""

from __future__ import annotations

import subprocess
import sys

import yaml
from typer.testing import CliRunner

from snodo.cli.commands.adr_cmd import app


def _record(title: str, rules: str | None = None, status: str = "Accepted") -> str:
    text = f"# {title}\n\n## Status\n\n{status}\n\n## Decision\n\nSomething was decided.\n"
    if rules is not None:
        text += f"\n## Rules\n\n{rules}"
    return text


def _write(folder, name: str, text: str):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _invoke(*args: str):
    return CliRunner().invoke(app, ["rules", *args])


class TestWrite:
    def test_first_run_writes_rules_and_reports_counts(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        _write(
            folder,
            "001-identity.md",
            _record("Identity", "- Never reconcile projects by name.\n- Keep two.\n"),
        )
        _write(
            folder,
            "002-scope.md",
            _record("Scope", "- Every query carries an org filter.\n"),
        )
        monkeypatch.chdir(tmp_path)

        result = _invoke()

        assert result.exit_code == 0
        output = tmp_path / "docs" / "decisions" / "adr_protocol_rules.yml"
        assert output.is_file()
        parsed = yaml.safe_load(output.read_text(encoding="utf-8"))
        assert parsed == {
            "version": 1,
            "records": [
                {
                    "adr": "001",
                    "source": "docs/decisions/001-identity.md",
                    "rules": [
                        "Never reconcile projects by name.",
                        "Keep two.",
                    ],
                },
                {
                    "adr": "002",
                    "source": "docs/decisions/002-scope.md",
                    "rules": ["Every query carries an org filter."],
                },
            ],
        }
        assert "Wrote 3 rule(s) from 2 record(s)" in result.output
        assert "docs/decisions/adr_protocol_rules.yml" in result.output
        assert "## Rules" not in result.output

    def test_second_run_changes_nothing(self, tmp_path, monkeypatch):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-identity.md", _record("Identity", "- One rule.\n"))
        monkeypatch.chdir(tmp_path)

        first = _invoke()
        assert first.exit_code == 0
        output = folder / "adr_protocol_rules.yml"
        before = output.read_bytes()
        before_stat = output.stat()

        second = _invoke()

        assert second.exit_code == 0
        assert "nothing changed" in second.output
        assert output.read_bytes() == before
        assert output.stat().st_mtime_ns == before_stat.st_mtime_ns
        assert "Wrote " not in second.output
        assert not list(folder.glob(".adr_protocol_rules.*"))


class TestMissingRulesSection:
    def test_lists_records_without_rules_and_still_writes_the_file(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-good.md", _record("Good", "- A rule.\n"))
        _write(folder, "002-missing.md", _record("Missing"))
        monkeypatch.chdir(tmp_path)

        result = _invoke()

        assert result.exit_code == 0
        output = folder / "adr_protocol_rules.yml"
        assert output.is_file()
        parsed = yaml.safe_load(output.read_text(encoding="utf-8"))
        assert [record["adr"] for record in parsed["records"]] == ["001"]
        assert "docs/decisions/002-missing.md" in result.output
        assert "Rules section" in result.output
        assert "## Rules" in result.output

    def test_superseded_and_proposed_records_are_not_missing(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-old.md", _record("Old", status="Superseded by ADR 002"))
        _write(folder, "002-new.md", _record("New", "- New rule.\n"))
        _write(folder, "003-draft.md", _record("Draft", status="Proposed"))
        monkeypatch.chdir(tmp_path)

        result = _invoke()

        assert result.exit_code == 0
        assert "No Rules section" not in result.output


class TestCheck:
    def test_up_to_date_file_with_no_missing_section_exits_zero(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-good.md", _record("Good", "- A rule.\n"))
        monkeypatch.chdir(tmp_path)
        assert _invoke().exit_code == 0
        output = folder / "adr_protocol_rules.yml"
        before = output.read_bytes()

        result = _invoke("--check")

        assert result.exit_code == 0
        assert "up to date" in result.output
        assert output.read_bytes() == before

    def test_out_of_date_file_exits_one_and_writes_nothing(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        record = _write(folder, "001-good.md", _record("Good", "- A rule.\n"))
        monkeypatch.chdir(tmp_path)
        assert _invoke().exit_code == 0
        output = folder / "adr_protocol_rules.yml"
        output.write_text("old: true\n", encoding="utf-8")
        before = output.read_bytes()

        result = _invoke("--check")

        assert result.exit_code == 1
        assert "snodo adr rules" in result.output
        assert output.read_bytes() == before
        assert record.read_text(encoding="utf-8").startswith("# Good")

    def test_missing_rules_section_exits_one_and_says_what_to_add(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-good.md", _record("Good", "- A rule.\n"))
        _write(folder, "002-missing.md", _record("Missing"))
        monkeypatch.chdir(tmp_path)
        assert _invoke().exit_code == 0
        output = folder / "adr_protocol_rules.yml"
        before = output.read_bytes()

        result = _invoke("--check")

        assert result.exit_code == 1
        assert "docs/decisions/002-missing.md" in result.output
        assert "## Rules" in result.output
        assert output.read_bytes() == before

    def test_missing_output_file_exits_one_without_creating_it(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-good.md", _record("Good", "- A rule.\n"))
        monkeypatch.chdir(tmp_path)

        result = _invoke("--check")

        assert result.exit_code == 1
        assert "snodo adr rules" in result.output
        assert not (folder / "adr_protocol_rules.yml").exists()


class TestNoDecisionFolder:
    def test_says_how_to_start_one_and_exits_zero(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)

        result = _invoke()

        assert result.exit_code == 0
        assert "No decision records folder" in result.output
        assert "docs/decisions" in result.output
        assert not (tmp_path / "docs" / "decisions" / "adr_protocol_rules.yml").exists()

    def test_check_with_no_decision_folder_also_exits_zero(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)

        result = _invoke("--check")

        assert result.exit_code == 0
        assert "No decision records folder" in result.output


class TestNoModelLibrary:
    def test_rules_command_does_not_load_the_model_library(self, tmp_path):
        folder = tmp_path / "docs" / "decisions"
        _write(folder, "001-good.md", _record("Good", "- A rule.\n"))
        script = """
import sys
from typer.testing import CliRunner
from snodo.cli.commands.adr_cmd import app

result = CliRunner().invoke(app, ["rules"])
assert result.exit_code == 0, result.output
for name in ("litellm", "langchain", "langchain_core", "langgraph"):
    assert name not in sys.modules, name
print("ok")
"""
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.strip() == "ok"
        assert (folder / "adr_protocol_rules.yml").is_file()


def test_prefixed_records_and_unrecognized_warning(tmp_path, monkeypatch):
    folder = tmp_path / "docs" / "adr"
    _write(folder, "ADR-010-one.md", _record("one", "- One\n"))
    _write(folder, "ADR-0010-two.md", _record("two", "- Two\n"))
    monkeypatch.chdir(tmp_path)
    result = _invoke()
    assert result.exit_code == 0
    records = yaml.safe_load((folder / "adr_protocol_rules.yml").read_text())["records"]
    assert {r["adr"] for r in records} == {"ADR-010-one.md", "ADR-0010-two.md"}
    for path in folder.glob("*.md"):
        path.unlink()
    _write(folder, "README.md", "readme")
    _write(folder, "template.md", "template")
    result = _invoke()
    assert "No decision records recognized" in result.output
    assert "README.md" in result.output and "template.md" in result.output


def test_exclusion_lines_end_write_and_check_output(tmp_path, monkeypatch):
    folder = tmp_path / "docs" / "decisions"
    for name, status in [("001-old.md", "Replaced by ADR-002"),
                         ("002-new.md", "Accepted"),
                         ("003-proposed.md", "Proposed"),
                         ("004-rejected.md", "Rejected")]:
        _write(folder, name, _record(name, "- A rule.\n", status))
    monkeypatch.chdir(tmp_path)
    expected = [
        "Excluded replaced: docs/decisions/001-old.md (by docs/decisions/002-new.md)",
        "Excluded proposed: docs/decisions/003-proposed.md",
        "Excluded rejected: docs/decisions/004-rejected.md",
    ]
    for args in [(), ("--check",)]:
        result = _invoke(*args)
        assert result.exit_code == 0
        assert result.output.strip().splitlines()[-3:] == expected


def test_draft_reports_exclusions_before_question(tmp_path, monkeypatch, capsys):
    from snodo.cli.commands import adr_draft

    folder = tmp_path / "docs" / "decisions"
    _write(folder, "001-old.md", _record("Old", status="Rejected"))
    _write(folder, "002-live.md", _record("Live"))
    monkeypatch.setattr(adr_draft, "_resolve_model_and_settings", lambda: ("test", {}))
    def ask(_prompt):
        assert "Excluded rejected: docs/decisions/001-old.md" in capsys.readouterr().out
        return "no"
    assert adr_draft.adr_draft_command(project_root=tmp_path, ask=ask) == 0
