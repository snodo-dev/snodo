"""Decision record discovery and ambiguous model references."""
from snodo.validators.decision_rules import collect_rules, render_prompt
from snodo.validators.decision_steps import read_touched_rules, records_for


def test_prefixed_twins_and_numeric_answers(tmp_path):
    names = ["ADR-010-one.md", "ADR-0010-two.md", "ADR-0023-A-one.md",
             "ADR-0023-two.md", "ADR-0029-one.md", "ADR-0029-stage-2.md"]
    for name in names:
        (tmp_path / name).write_text(f"# {name}\n\n## Rules\n\n- Rule for {name}\n")
    (tmp_path / "README.md").write_text("not a record")
    rules = collect_rules(tmp_path, tmp_path)
    assert {r.adr for r in rules.records} == set(names)
    for name in names:
        assert f"{name}.1" in render_prompt(rules)
        touched = read_touched_rules({"touched": [{"rule": f"{name}.1"}]}, rules)
        assert touched == [{"rule": f"{name}.1", "why": ""}]
        assert [r["source"] for r in records_for(touched, rules, lambda p: p)] == [name]
    touched = read_touched_rules({"touched": [{"rule": "10.1"}]}, rules)
    assert {item["rule"] for item in touched} == {f"{name}.1" for name in names[:2]}
    assert {r["source"] for r in records_for(["10"], rules, lambda p: p)} == set(names[:2])


def test_prefixed_supersession_and_unrecognized(tmp_path, capsys):
    (tmp_path / "ADR-001-old.md").write_text("# Old\n\n## Rules\n- Old rule\n")
    (tmp_path / "adr_002-new.md").write_text("# New\n\n## Status\nAccepted; Supersedes ADR-001\n\n## Rules\n- New rule\n")
    rules = collect_rules(tmp_path, tmp_path)
    assert not next(r for r in rules.records if r.adr == "001").rules
    assert next(r for r in rules.records if r.adr == "002").rules == ["New rule"]
    for path in tmp_path.iterdir():
        path.unlink()
    (tmp_path / "README.md").write_text("a")
    (tmp_path / "template.md").write_text("b")
    assert not collect_rules(tmp_path, tmp_path).records
    output = capsys.readouterr().out
    assert "README.md" in output and "template.md" in output
