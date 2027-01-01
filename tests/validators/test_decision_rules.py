"""Collect and render the rules of decision records in force."""

from pathlib import Path

import yaml

from snodo.validators import decision_rules
from snodo.validators.decision_rules import (
    collect_rules,
    render_prompt,
    render_yaml,
)


def _write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _record(title: str, status: str, rules: str = "") -> str:
    body = f"# {title}\n\n"
    if status:
        body += f"## Status\n\n{status.strip()}\n\n"
    body += "## Decision\n\nSomething was decided.\n"
    if rules:
        body += f"\n## Rules\n\n{rules}"
    return body


def test_public_names_are_exactly_the_declared_api():
    assert set(decision_rules.__all__) == {
        "DecisionRules",
        "RuleSet",
        "collect_rules",
        "render_yaml",
        "render_prompt",
    }
    public = {
        name
        for name in vars(decision_rules)
        if not name.startswith("_") and name != "annotations"
    }
    assert public == set(decision_rules.__all__)


def test_each_form_of_a_status(tmp_path):
    folder = tmp_path / "docs" / "decisions"
    folder.mkdir(parents=True)
    _write(folder, "001-section.md", _record("Section", "Accepted", "- Keep one.\n"))
    _write(
        folder,
        "002-inline.md",
        "# Inline\n\n- **Status**: Accepted\n\n## Rules\n\n- Keep two.\n",
    )
    _write(folder, "003-none.md", "# No status\n\n## Rules\n\n- Keep three.\n")

    rule_set = collect_rules(folder, tmp_path)

    assert [record.adr for record in rule_set.records] == ["001", "002", "003"]
    assert [record.rules for record in rule_set.records] == [
        ["Keep one."],
        ["Keep two."],
        ["Keep three."],
    ]
    assert rule_set.missing == []


def test_superseded_by_its_own_word(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    _write(
        folder,
        "001-old.md",
        _record("Old", "Superseded by ADR 002", "- Old rule.\n"),
    )
    _write(folder, "002-new.md", _record("New", "Accepted", "- New rule.\n"))

    rule_set = collect_rules(folder, tmp_path)

    by_adr = {record.adr: record for record in rule_set.records}
    assert by_adr["001"].rules == []
    assert by_adr["002"].rules == ["New rule."]
    assert rule_set.missing == []


def test_superseded_by_the_word_of_another_record(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    _write(folder, "001-old.md", _record("Old", "Accepted", "- Old rule.\n"))
    _write(
        folder,
        "002-new.md",
        _record("New", "Accepted. Supersedes ADR 001.", "- New rule.\n"),
    )

    rule_set = collect_rules(folder, tmp_path)

    by_adr = {record.adr: record for record in rule_set.records}
    assert by_adr["001"].rules == []
    assert by_adr["002"].rules == ["New rule."]


def test_proposed_and_rejected_give_no_rules(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    _write(folder, "001-proposed.md", _record("P", "Proposed", "- Maybe.\n"))
    _write(folder, "002-rejected.md", _record("R", "Rejected", "- Never.\n"))
    _write(folder, "003-accepted.md", _record("A", "Accepted", "- Yes.\n"))

    rule_set = collect_rules(folder, tmp_path)

    by_adr = {record.adr: record for record in rule_set.records}
    assert by_adr["001"].rules == []
    assert by_adr["002"].rules == []
    assert by_adr["003"].rules == ["Yes."]
    assert rule_set.missing == []


def test_missing_section_and_section_without_a_list(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    _write(folder, "001-empty-section.md", _record("Empty", "Accepted", ""))
    (folder / "001-empty-section.md").write_text(
        "# Empty\n\n## Status\n\nAccepted\n\n## Rules\n\nThis record adds no rule.\n",
        encoding="utf-8",
    )
    _write(folder, "002-no-section.md", _record("None", "Accepted"))
    _write(folder, "003-proposed.md", _record("P", "Proposed"))
    _write(folder, "004-ruled.md", _record("R", "Accepted", "- One rule.\n"))

    rule_set = collect_rules(folder, tmp_path)

    assert rule_set.missing == ["decisions/002-no-section.md"]
    by_adr = {record.adr: record for record in rule_set.records}
    assert by_adr["001"].rules == []
    assert by_adr["003"].rules == []


def test_rule_over_two_lines_is_one_rule(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    _write(
        folder,
        "012-wrapped.md",
        _record(
            "Wrapped",
            "Accepted",
            "- Never reconcile projects\n  by name.\n- Keep two.\n",
        ),
    )

    rule_set = collect_rules(folder, tmp_path)

    assert rule_set.records[0].rules == [
        "Never reconcile projects by name.",
        "Keep two.",
    ]


def test_exact_yaml_text_and_parses_back(tmp_path):
    folder = tmp_path / "docs" / "decisions"
    folder.mkdir(parents=True)
    _write(
        folder,
        "012-project-identity.md",
        _record("Identity", "Accepted", "- Never reconcile projects by name.\n"),
    )
    _write(
        folder,
        "013-empty.md",
        _record("Empty", "Accepted", ""),
    )
    _write(
        folder,
        "014-second.md",
        _record("Second", "Accepted", "- Second rule.\n"),
    )

    rule_set = collect_rules(folder, tmp_path)
    text = render_yaml(rule_set)

    assert text == (
        "# Generated by snodo adr rules. Do not edit by hand.\n"
        "# The record is the authority.\n"
        "\n"
        "version: 1\n"
        "records:\n"
        "- adr: '012'\n"
        "  source: docs/decisions/012-project-identity.md\n"
        "  rules:\n"
        "  - Never reconcile projects by name.\n"
        "- adr: '014'\n"
        "  source: docs/decisions/014-second.md\n"
        "  rules:\n"
        "  - Second rule.\n"
    )
    assert render_yaml(rule_set) == text
    parsed = yaml.safe_load(text)
    assert parsed == {
        "version": 1,
        "records": [
            {
                "adr": "012",
                "source": "docs/decisions/012-project-identity.md",
                "rules": ["Never reconcile projects by name."],
            },
            {
                "adr": "014",
                "source": "docs/decisions/014-second.md",
                "rules": ["Second rule."],
            },
        ],
    }


def test_prompt_lines(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    _write(
        folder,
        "012-identity.md",
        _record("Identity", "Accepted", "- Never reconcile projects by name.\n- Keep two.\n"),
    )
    _write(folder, "015-next.md", _record("Next", "Accepted", "- Next rule.\n"))

    rule_set = collect_rules(folder, tmp_path)

    assert render_prompt(rule_set) == (
        "012.1 Never reconcile projects by name.\n"
        "012.2 Keep two.\n"
        "015.1 Next rule."
    )


def test_non_text_record_does_not_stop_others_and_counts_as_missing(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    (folder / "001-binary.md").write_bytes(b"\xff\xfe\x00\x01 not text")
    _write(folder, "002-good.md", _record("Good", "Accepted", "- Good rule.\n"))
    _write(folder, "003-also-good.md", _record("Also", "Accepted", "- Also good.\n"))

    rule_set = collect_rules(folder, tmp_path)

    assert [record.rules for record in rule_set.records] == [
        [],
        ["Good rule."],
        ["Also good."],
    ]
    assert rule_set.missing == ["decisions/001-binary.md"]
    assert render_prompt(rule_set) == (
        "002.1 Good rule.\n003.1 Also good."
    )


def test_exclusions_report_reasons_and_replacing_file(tmp_path):
    folder = tmp_path / "decisions"
    folder.mkdir()
    for name, status in [("001-old.md", "Replaced by ADR-002"),
                         ("002-new.md", "Accepted"),
                         ("003-proposed.md", "Proposed"),
                         ("004-rejected.md", "Rejected")]:
        _write(folder, name, _record(name, status, "- A rule.\n"))
    result = collect_rules(folder, tmp_path)
    assert [(e.source, e.reason, e.replaced_by) for e in result.excluded] == [
        ("decisions/001-old.md", "replaced", "decisions/002-new.md"),
        ("decisions/003-proposed.md", "proposed", None),
        ("decisions/004-rejected.md", "rejected", None),
    ]
