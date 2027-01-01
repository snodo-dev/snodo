"""CLI tests for ``snodo adr link``.

FILE: tests/cli/test_adr_link.py

The command moves copied decision rules out of the protocol and links it to
the collected rules file.  These tests pin the diff, the yes/no/Enter gate,
the non-terminal and --yes forms, comment and unrelated-criterion
preservation, the check that only had copies, a record missing its Rules
section, a second run, and a changed protocol that would not load.
"""

from __future__ import annotations

import sys

import yaml
from typer.testing import CliRunner

from snodo.cli.commands import adr_link
from snodo.cli.commands.adr_cmd import app


RECORD = """\
# 001 Identity

## Status

Accepted

## Decision

Never reconcile projects by name.

## Rules

- Never reconcile projects by name.
- Keep two.
"""

PROTOCOL = '''\
# protocol header comment stays
protocol_id: "demo"
name: "Demo"
version: "1.0.0"

modes:
  - mode_id: "producer"
    name: "Producer"
    tools:
      - "edit"
      - "validate"
    validators:
      - "quality"
      - "adr"

validators:
  - validator_id: "quality"
    validator_type: "quality"
    evaluation_phase: "post_execute"
    criteria:
      - "tests pass"
      # a comment beside an unrelated criterion stays
      - "docs stay true (from docs/other/note.md)"

  - validator_id: "adr"
    validator_type: "architecture"
    evaluation_phase: "pre_execute"
    # keep this validator comment
    criteria:
      # copied criteria go
      - "Never reconcile projects by name. (from docs/decisions/001-identity.md)"
      - "Keep two. (from docs/decisions/001-identity.md)"

initial_mode: "producer"
'''


def _setup(tmp_path, protocol=PROTOCOL, record=RECORD):
    folder = tmp_path / "docs" / "decisions"
    folder.mkdir(parents=True, exist_ok=True)
    if record is not None:
        (folder / "001-identity.md").write_text(record, encoding="utf-8")
    snodo = tmp_path / ".snodo"
    snodo.mkdir(parents=True, exist_ok=True)
    protocol_path = snodo / "protocol.yml"
    protocol_path.write_text(protocol, encoding="utf-8")
    return folder, protocol_path


def _backups(protocol_path):
    return sorted(protocol_path.parent.glob("protocol.yml.bak-*"))


def _invoke(*args, input=None):
    return CliRunner().invoke(app, ["link", *args], input=input)


def _run(monkeypatch, tmp_path, *, ask=None, yes=False):
    monkeypatch.chdir(tmp_path)
    return adr_link.adr_link_command(ask=ask, yes=yes)


class TestDiffAndGate:
    def test_diff_shows_decision_rules_and_removal_of_copies_only(
        self, tmp_path, monkeypatch, capsys
    ):
        _folder, protocol_path = _setup(tmp_path)
        original = protocol_path.read_text(encoding="utf-8")

        rc = _run(monkeypatch, tmp_path, ask=lambda _prompt: "n")

        assert rc != 0
        out = capsys.readouterr().out
        assert "--- .snodo/protocol.yml" in out
        assert "+++ .snodo/protocol.yml" in out
        assert '+decision_rules: "docs/decisions/adr_protocol_rules.yml"' in out
        assert '-      - "Never reconcile projects by name.' in out
        assert '-      - "Keep two.' in out
        assert "docs/other/note.md" not in "\n".join(
            line for line in out.splitlines() if line.startswith(("+", "-"))
        )
        assert protocol_path.read_text(encoding="utf-8") == original
        assert _backups(protocol_path) == []

    def test_yes_backs_up_writes_and_names_the_backup(
        self, tmp_path, monkeypatch, capsys
    ):
        _folder, protocol_path = _setup(tmp_path)
        original = protocol_path.read_text(encoding="utf-8")

        rc = _run(monkeypatch, tmp_path, ask=lambda _prompt: "y")

        assert rc == 0
        out = capsys.readouterr().out
        backups = _backups(protocol_path)
        assert len(backups) == 1
        assert backups[0].read_text(encoding="utf-8") == original
        assert backups[0].name in out
        data = yaml.safe_load(protocol_path.read_text(encoding="utf-8"))
        assert data["decision_rules"] == "docs/decisions/adr_protocol_rules.yml"
        adr = next(
            validator
            for validator in data["validators"]
            if validator["validator_id"] == "adr"
        )
        assert adr["decision_shortlist_path"] == "docs/decisions"
        assert adr["criteria"] == [
            "A ticket must not break a decision in force."
        ]
        quality = next(
            validator
            for validator in data["validators"]
            if validator["validator_id"] == "quality"
        )
        assert quality["criteria"] == [
            "tests pass",
            "docs stay true (from docs/other/note.md)",
        ]
        assert "decision_shortlist_path" not in quality

    def test_no_writes_nothing(self, tmp_path, monkeypatch):
        _folder, protocol_path = _setup(tmp_path)
        original = protocol_path.read_bytes()

        rc = _run(monkeypatch, tmp_path, ask=lambda _prompt: "n")

        assert rc != 0
        assert protocol_path.read_bytes() == original
        assert _backups(protocol_path) == []

    def test_enter_means_no(self, tmp_path, monkeypatch, capsys):
        _folder, protocol_path = _setup(tmp_path)
        original = protocol_path.read_bytes()

        rc = _run(monkeypatch, tmp_path, ask=lambda _prompt: "")

        assert rc != 0
        assert protocol_path.read_bytes() == original
        assert _backups(protocol_path) == []
        assert "nothing was written" in capsys.readouterr().out.casefold()

    def test_without_terminal_shows_diff_and_writes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        _folder, protocol_path = _setup(tmp_path)
        original = protocol_path.read_bytes()
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

        rc = adr_link.adr_link_command()

        assert rc != 0
        out = capsys.readouterr().out
        assert "+decision_rules:" in out
        assert protocol_path.read_bytes() == original
        assert _backups(protocol_path) == []

    def test_yes_flag_writes_without_prompt(self, tmp_path, monkeypatch):
        _folder, protocol_path = _setup(tmp_path)
        monkeypatch.chdir(tmp_path)

        result = _invoke("--yes")

        assert result.exit_code == 0, result.output
        data = yaml.safe_load(protocol_path.read_text(encoding="utf-8"))
        assert data["decision_rules"] == "docs/decisions/adr_protocol_rules.yml"
        assert len(_backups(protocol_path)) == 1


class TestProtocolText:
    def test_comments_and_unrelated_lines_stay(
        self, tmp_path, monkeypatch
    ):
        _folder, protocol_path = _setup(tmp_path)

        rc = _run(monkeypatch, tmp_path, yes=True)

        assert rc == 0
        updated = protocol_path.read_text(encoding="utf-8")
        for line in (
            "# protocol header comment stays\n",
            "    # keep this validator comment\n",
            "      # copied criteria go\n",
            "      # a comment beside an unrelated criterion stays\n",
            '      - "tests pass"\n',
            '      - "docs stay true (from docs/other/note.md)"\n',
        ):
            assert line in updated

    def test_validator_with_a_non_copied_criterion_keeps_it(
        self, tmp_path, monkeypatch
    ):
        protocol = PROTOCOL.replace(
            '      - "Keep two. (from docs/decisions/001-identity.md)"',
            '      - "Keep two. (from docs/decisions/001-identity.md)"\n'
            '      - "Read the decision records."',
        )
        _folder, protocol_path = _setup(tmp_path, protocol=protocol)

        rc = _run(monkeypatch, tmp_path, yes=True)

        assert rc == 0
        data = yaml.safe_load(protocol_path.read_text(encoding="utf-8"))
        adr = next(
            validator
            for validator in data["validators"]
            if validator["validator_id"] == "adr"
        )
        assert adr["criteria"] == ["Read the decision records."]
        assert "decision_shortlist_path" not in adr

    def test_check_with_only_copies_gets_shortlist_path_and_one_criterion(
        self, tmp_path, monkeypatch
    ):
        protocol = PROTOCOL.replace(
            '      - "Keep two. (from docs/decisions/001-identity.md)"\n',
            "",
        )
        _folder, protocol_path = _setup(tmp_path, protocol=protocol)

        rc = _run(monkeypatch, tmp_path, yes=True)

        assert rc == 0
        data = yaml.safe_load(protocol_path.read_text(encoding="utf-8"))
        adr = next(
            validator
            for validator in data["validators"]
            if validator["validator_id"] == "adr"
        )
        assert adr["decision_shortlist_path"] == "docs/decisions"
        assert len(adr["criteria"]) == 1
        assert "must not break a decision in force" in adr["criteria"][0]


class TestMissingRulesAndSecondRun:
    def test_missing_rules_section_names_record_and_changes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        record = "# 001 Identity\n\n## Status\n\nAccepted\n\n## Decision\n\nSomething.\n"
        _folder, protocol_path = _setup(tmp_path, record=record)
        original = protocol_path.read_bytes()

        rc = _run(monkeypatch, tmp_path, yes=True)

        assert rc != 0
        out = capsys.readouterr().out
        assert "docs/decisions/001-identity.md" in out
        assert "## Rules" in out
        assert "snodo adr rules" in out
        assert protocol_path.read_bytes() == original
        assert _backups(protocol_path) == []

    def test_second_run_says_already_linked_and_changes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        _folder, protocol_path = _setup(tmp_path)
        monkeypatch.chdir(tmp_path)
        assert adr_link.adr_link_command(yes=True) == 0
        after_first = protocol_path.read_bytes()
        backups = _backups(protocol_path)
        capsys.readouterr()

        rc = adr_link.adr_link_command(yes=True)

        out = capsys.readouterr().out
        assert rc == 0
        assert "already links" in out
        assert "docs/decisions/adr_protocol_rules.yml" in out
        assert protocol_path.read_bytes() == after_first
        assert _backups(protocol_path) == backups


class TestWouldNotLoad:
    def test_changed_protocol_that_would_not_load_is_not_written(
        self, tmp_path, monkeypatch, capsys
    ):
        protocol = PROTOCOL.replace(
            'initial_mode: "producer"', 'initial_mode: "missing"'
        )
        _folder, protocol_path = _setup(tmp_path, protocol=protocol)
        original = protocol_path.read_bytes()

        rc = _run(monkeypatch, tmp_path, yes=True)

        assert rc != 0
        out = capsys.readouterr()
        assert "would not load" in (out.out + out.err) or "invalid" in (out.out + out.err)
        assert protocol_path.read_bytes() == original
        assert _backups(protocol_path) == []

    def test_validation_finding_refuses_the_write(
        self, tmp_path, monkeypatch
    ):
        _folder, protocol_path = _setup(tmp_path)
        original = protocol_path.read_bytes()
        monkeypatch.setattr(
            adr_link,
            "validate_protocol",
            lambda _path: [
                {"path": "$", "message": "refused by check", "severity": "blocker"}
            ],
        )

        rc = _run(monkeypatch, tmp_path, yes=True)

        assert rc != 0
        assert protocol_path.read_bytes() == original
        assert _backups(protocol_path) == []


NO_RULE_CHECK = PROTOCOL.replace(
    '      - "Never reconcile projects by name. (from docs/decisions/001-identity.md)"\n'
    '      - "Keep two. (from docs/decisions/001-identity.md)"',
    '      - "Review architecture."',
)


def test_offer_adds_check_and_second_run_is_unchanged(tmp_path, monkeypatch, capsys):
    protocol = NO_RULE_CHECK.replace(
        '\nvalidators:\n',
        '\n  - mode_id: "other"\n    name: "Other"\n'
        '    tools: ["edit", "validate"]\n    validators: ["adr"]\n'
        '\nvalidators:\n', 1,
    )
    _, path = _setup(tmp_path, protocol=protocol)
    calls = []
    assert _run(monkeypatch, tmp_path, ask=lambda p: calls.append(p) or "yes") == 0
    out = capsys.readouterr().out
    assert "No pre-execution check currently uses the decision rules" in out
    assert '+  - validator_id: "decision-rules"' in out
    assert len(calls) == 1
    data = yaml.safe_load(path.read_text())
    check = next(v for v in data["validators"] if v["validator_id"] == "decision-rules")
    assert check["evaluation_phase"] == "pre_execute"
    assert check["decision_shortlist_path"] == "docs/decisions"
    assert "model" not in check
    assert all("decision-rules" in m["validators"] for m in data["modes"])
    first = path.read_bytes()
    backups = _backups(path)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    assert path.read_bytes() == first
    assert _backups(path) == backups


def test_offer_no_writes_nothing(tmp_path, monkeypatch, capsys):
    _, path = _setup(tmp_path, protocol=NO_RULE_CHECK)
    original = path.read_bytes()
    assert _run(monkeypatch, tmp_path, ask=lambda _: "no") != 0
    assert "No pre-execution check currently uses" in capsys.readouterr().out
    assert path.read_bytes() == original
    assert not _backups(path)


def test_already_linked_without_check_gets_offer(tmp_path, monkeypatch, capsys):
    protocol = NO_RULE_CHECK.replace('version: "1.0.0"',
        'version: "1.0.0"\ndecision_rules: "docs/decisions/adr_protocol_rules.yml"')
    _, path = _setup(tmp_path, protocol=protocol)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    assert "No pre-execution check currently uses" in capsys.readouterr().out
    assert any(v.get("decision_shortlist_path") == "docs/decisions"
               for v in yaml.safe_load(path.read_text())["validators"])


def test_existing_rules_check_is_unchanged(tmp_path, monkeypatch, capsys):
    protocol = NO_RULE_CHECK.replace('    # keep this validator comment',
        '    decision_shortlist_path: "docs/decisions"\n    # keep this validator comment')
    _, path = _setup(tmp_path, protocol=protocol)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    assert "No pre-execution check currently uses" not in capsys.readouterr().out
    assert len(yaml.safe_load(path.read_text())["validators"]) == 2


def test_link_prefixed_and_no_records(tmp_path, monkeypatch, capsys):
    protocol = PROTOCOL.replace("001-identity.md", "ADR-001-identity.md")
    folder, protocol_path = _setup(tmp_path, protocol=protocol, record=None)
    (folder / "ADR-001-identity.md").write_text(RECORD)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    assert "Never reconcile projects by name. (from" not in protocol_path.read_text()
    (folder / "ADR-001-identity.md").unlink()
    (folder / "README.md").write_text("readme")
    (folder / "template.md").write_text("template")
    before = protocol_path.read_bytes()
    backups = _backups(protocol_path)
    assert _run(monkeypatch, tmp_path, yes=True) != 0
    out = capsys.readouterr().out
    assert "No decision records recognized" in out
    assert "README.md" in out and "template.md" in out
    assert protocol_path.read_bytes() == before
    assert _backups(protocol_path) == backups


def test_existing_folder_checks_from_other_projects(tmp_path, monkeypatch, capsys):
    for name, criterion in (
        ("architecture", "The change must not contradict a decision recorded in docs/decisions/."),
        ("adr", "Everything must follow the decision records in docs/decisions."),
    ):
        project = tmp_path / name
        protocol = NO_RULE_CHECK.replace('"adr"', f'"{name}"').replace(
            '"Review architecture."', f'"{criterion}"')
        _, path = _setup(project, protocol=protocol)
        assert _run(monkeypatch, project, yes=True) == 0
        out = capsys.readouterr().out
        assert f"Chose check '{name}' because" in out
        checks = yaml.safe_load(path.read_text())["validators"]
        chosen = next(v for v in checks if v["validator_id"] == name)
        assert chosen["criteria"] == [criterion]
        assert chosen["decision_shortlist_path"] == "docs/decisions"
        assert len(checks) == 2


def test_prefer_focused_check_over_passing_reference(tmp_path, monkeypatch):
    protocol = NO_RULE_CHECK.replace('      - "adr"\n', '      - "adr"\n      - "other"\n', 1)
    protocol = protocol.replace('"Review architecture."', '"Follow decisions in docs/decisions."')
    protocol = protocol.replace('\ninitial_mode:', '\n  - validator_id: "other"\n'
        '    validator_type: "architecture"\n    criteria:\n'
        '      - "Check docs/decisions and other documentation."\n\ninitial_mode:')
    _, path = _setup(tmp_path, protocol=protocol)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    checks = yaml.safe_load(path.read_text())["validators"]
    assert next(v for v in checks if v["validator_id"] == "adr")["decision_shortlist_path"]
    assert "decision_shortlist_path" not in next(v for v in checks if v["validator_id"] == "other")


def test_ambiguous_selection_requires_choice_even_with_yes(tmp_path, monkeypatch, capsys):
    protocol = NO_RULE_CHECK.replace('      - "adr"\n', '      - "adr"\n      - "other"\n', 1)
    protocol = protocol.replace('"Review architecture."', '"Follow decisions in docs/decisions."')
    protocol = protocol.replace('\ninitial_mode:', '\n  - validator_id: "other"\n'
        '    validator_type: "architecture"\n    criteria:\n'
        '      - "Follow ADRs in docs/decisions."\n\ninitial_mode:')
    _, path = _setup(tmp_path, protocol=protocol)
    original = path.read_bytes()
    monkeypatch.setattr(adr_link, "_is_terminal", lambda: False)
    assert _run(monkeypatch, tmp_path, yes=True) != 0
    output = capsys.readouterr()
    assert "adr" in output.out and "other" in output.out
    assert "no terminal" in output.err
    assert path.read_bytes() == original and not _backups(path)
    answers = iter(["other", "yes"])
    assert _run(monkeypatch, tmp_path, ask=lambda _: next(answers)) == 0
    checks = yaml.safe_load(path.read_text())["validators"]
    assert next(v for v in checks if v["validator_id"] == "other")["decision_shortlist_path"]


def test_passing_reference_and_whole_folder_notice(tmp_path, monkeypatch, capsys):
    criterion = "Read all files in docs/decisions before checking the documentation."
    protocol = NO_RULE_CHECK.replace('"Review architecture."', f'"{criterion}"')
    _, path = _setup(tmp_path, protocol=protocol)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    assert "whole folder" in capsys.readouterr().out
    check = yaml.safe_load(path.read_text())["validators"][-1]
    assert check["criteria"] == [criterion]
    assert check["decision_shortlist_path"] == "docs/decisions"


def test_new_check_precedes_following_comment(tmp_path, monkeypatch):
    protocol = NO_RULE_CHECK.replace('\ninitial_mode:', '\n# Modules (ADR 041): next section\ninitial_mode:')
    _, path = _setup(tmp_path, protocol=protocol)
    assert _run(monkeypatch, tmp_path, yes=True) == 0
    updated = path.read_text()
    assert updated.index('validator_id: "decision-rules"') < updated.index('# Modules (ADR 041)')
    assert '\n\n# Modules (ADR 041): next section\ninitial_mode:' in updated


def test_no_validators_offers_new_check(tmp_path, monkeypatch):
    protocol = NO_RULE_CHECK
    start = protocol.index('\nvalidators:\n')
    end = protocol.index('\ninitial_mode:')
    protocol = protocol[:start] + '\nvalidators: []\n' + protocol[end:]
    # The original mode's references are invalid; use an empty list as well.
    start = protocol.index('    validators:\n')
    end = protocol.index('\nvalidators:', start)
    protocol = protocol[:start] + '    validators: []\n' + protocol[end:]
    updated, added = adr_link._offer_decision_check(protocol, "docs/decisions")
    assert added
    assert yaml.safe_load(updated)["validators"][0]["validator_id"] == "decision-rules"


def test_flow_mapping_candidate_preserves_criteria():
    text = ('modes: [{validators: [adr]}]\n'
            'validators: [{validator_id: adr, criteria: ["Follow decisions in docs/decisions."]}]\n')
    updated, added = adr_link._offer_decision_check(text, "docs/decisions")
    assert not added
    check = yaml.safe_load(updated)["validators"][0]
    assert check["decision_shortlist_path"] == "docs/decisions"
    assert check["criteria"] == ["Follow decisions in docs/decisions."]
