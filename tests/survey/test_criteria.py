"""Proposing validator criteria from decision records.

FILE: tests/survey/test_criteria.py

The proposal pass is deliberately deterministic: a rule's sentence is one that
sits under a record's Decision heading, and a record that states only a
consequence, a rejected alternative, or background is not stating a rule. The
tests hold both halves of that boundary and the attribution invariant — every
proposal carries the record it came from, resolved against the repository.
"""

from __future__ import annotations

from pathlib import Path

from snodo.survey.criteria import (
    UnknownValidatorError,
    append_criteria,
    propose_criteria,
    select_validator,
)

RULE_RECORD = """\
# ADR 001 — Derive org_id server-side

## Status

Accepted

## Context

The org id used to be taken from the request body, which let a caller name any
tenant.

## Decision

The org_id is derived server-side from the API key lookup, never accepted from
the request.

- Every D1 query carries an org filter.

## Consequences

Some queries are slower.

## Alternatives considered

Trust the client-provided org id: rejected.
"""

NON_RULE_RECORD = """\
# ADR 002 — Name the project

## Status

Accepted

## Context

We needed a name.

## Consequences

The name is long to type.

## Alternatives considered

A shorter name: rejected.
"""

EMPTY_DECISION_RECORD = """\
# ADR 003 — Record the shape

## Decision

```yaml
modules:
  - module_id: "api"
```

[See the module spec](spec.md)
"""

SUPERSEDED_RECORD = """\
# ADR 001 — Route through the API gateway

## Status

Superseded by ADR 002

## Context

Callers each grew their own auth.

## Decision

Every external call is routed through the API gateway.

## Consequences

Gateway latency is on the hot path.
"""

SUPERSEDING_RECORD = """\
# ADR 002 — Call services directly

## Status

Accepted, supersedes ADR 001

## Context

The gateway became a second runtime.

## Decision

Services call each other directly, over mTLS.

## Consequences

Each service owns its own retries.
"""

NO_STATUS_RECORD = """\
# ADR 004 — Scope every query

## Decision

Every D1 query carries an org filter, derived server-side.
"""


def _write_records(root: Path, records: dict) -> Path:
    decisions = root / "docs" / "decisions"
    decisions.mkdir(parents=True)
    for name, text in records.items():
        (decisions / name).write_text(text)
    return decisions


class TestWhatIsProposable:
    def test_a_rule_record_is_proposed_with_its_citation(self, tmp_path):
        _write_records(tmp_path, {"001-rule.md": RULE_RECORD})

        proposals = propose_criteria(tmp_path)

        criteria = [p.criterion for p in proposals]
        assert any("org_id is derived server-side" in c for c in criteria)
        assert any("Every D1 query carries an org filter" in c for c in criteria)
        for proposal in proposals:
            assert proposal.record_path == "docs/decisions/001-rule.md"
            assert (tmp_path / proposal.record_path).is_file()
            assert proposal.record_section.casefold().startswith("decision")

    def test_a_lead_in_before_nested_points_is_not_proposed(self, tmp_path):
        record = """\
# ADR 005 — Keep boundaries explicit

## Decision

The service boundary is governed by these rules:

  - Every request is authenticated before it reaches the service.
  - Every response carries the request correlation identifier.
"""
        _write_records(tmp_path, {"005-boundaries.md": record})

        assert [p.criterion for p in propose_criteria(tmp_path)] == [
            "Every request is authenticated before it reaches the service.",
            "Every response carries the request correlation identifier.",
        ]

    def test_a_colon_terminated_sentence_without_points_is_proposed(self, tmp_path):
        record = """\
# ADR 006 — Keep boundaries explicit

## Decision

The service boundary is governed by these rules:
"""
        _write_records(tmp_path, {"006-boundaries.md": record})

        assert [p.criterion for p in propose_criteria(tmp_path)] == [
            "The service boundary is governed by these rules:"
        ]

    def test_a_record_without_a_decision_states_no_rule(self, tmp_path):
        _write_records(tmp_path, {"002-naming.md": NON_RULE_RECORD})

        assert propose_criteria(tmp_path) == []

    def test_context_consequences_and_alternatives_are_left_on_the_table(self, tmp_path):
        decisions = _write_records(
            tmp_path,
            {"001-rule.md": RULE_RECORD, "002-naming.md": NON_RULE_RECORD},
        )
        # The non-rule record's sections mention a consequence and a rejected
        # alternative; neither is proposed even alongside a rule record.
        proposals = propose_criteria(tmp_path, decision_paths=["docs/decisions"])

        joined = "\n".join(p.criterion for p in proposals)
        assert "org filter" in joined
        assert "long to type" not in joined
        assert "rejected" not in joined
        assert {p.record_path for p in proposals} == {"docs/decisions/001-rule.md"}
        assert decisions.is_dir()

    def test_a_decision_of_only_examples_proposes_nothing(self, tmp_path):
        _write_records(tmp_path, {"003-shape.md": EMPTY_DECISION_RECORD})

        assert propose_criteria(tmp_path) == []

    def test_a_record_with_no_records_proposes_nothing(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "main.py").write_text("x = 1\n")

        assert propose_criteria(tmp_path) == []


class TestSupersededRecordsProposeNothing:
    """A superseded decision is no longer in force, so it proposes no rule.

    Either side of the statement is enough to know: the superseded record's
    own title or status, or the claim in the record that replaced it. No other
    status value is read — supersession is one state with one meaning.
    """

    def test_a_record_marked_superseded_proposes_nothing(self, tmp_path):
        _write_records(tmp_path, {"001-gateway.md": SUPERSEDED_RECORD})

        assert propose_criteria(tmp_path) == []

    def test_the_record_superseding_it_proposes_normally(self, tmp_path):
        _write_records(
            tmp_path,
            {"001-gateway.md": SUPERSEDED_RECORD, "002-direct.md": SUPERSEDING_RECORD},
        )

        proposals = propose_criteria(tmp_path)

        assert {p.record_path for p in proposals} == {"docs/decisions/002-direct.md"}
        joined = "\n".join(p.criterion for p in proposals)
        assert "call each other directly" in joined
        # The superseded rule is gone: the operator is never asked to enforce
        # the architecture the project abandoned.
        assert "API gateway" not in joined

    def test_either_statement_alone_is_enough_to_know(self, tmp_path):
        # The superseded record still says "Accepted"; only the replacement's
        # status claims it. The claim alone is enough to stop proposing.
        silent = SUPERSEDED_RECORD.replace("Superseded by ADR 002", "Accepted")
        _write_records(
            tmp_path,
            {"001-gateway.md": silent, "002-direct.md": SUPERSEDING_RECORD},
        )

        proposals = propose_criteria(tmp_path)

        assert {p.record_path for p in proposals} == {"docs/decisions/002-direct.md"}

    def test_a_record_superseded_only_in_its_title_proposes_nothing(self, tmp_path):
        titled = """\
# ADR 007 — Wrote-ahead logging at render time (superseded by ADR 009)

## Status

Accepted

## Decision

WAL mode is enabled when the render worker starts.
"""
        _write_records(tmp_path, {"007-wal.md": titled})

        assert propose_criteria(tmp_path) == []

    def test_a_supersession_word_in_the_prose_is_not_a_state(self, tmp_path):
        # "supersedes" in the Decision text describes the code, not the
        # record's state; reading claims there would drop live records.
        prose = """\
# ADR 011 — Two-tier cache

## Status

Accepted

## Decision

The edge cache supersedes the origin cache for reads.
"""
        _write_records(tmp_path, {"011-cache.md": prose})

        proposals = propose_criteria(tmp_path)

        assert {p.record_path for p in proposals} == {"docs/decisions/011-cache.md"}

    def test_a_record_with_no_status_section_is_unaffected(self, tmp_path):
        _write_records(tmp_path, {"004-scoping.md": NO_STATUS_RECORD})

        proposals = propose_criteria(tmp_path)

        assert {p.criterion for p in proposals} == {
            "Every D1 query carries an org filter, derived server-side."
        }

    def test_an_unreadable_status_is_not_a_superseded_one(self, tmp_path):
        unreadable = """\
# ADR 012 — Sign webhooks

## Status

| ▓▓▓ |

## Decision

Every webhook payload is signed before it leaves the origin.
"""
        _write_records(tmp_path, {"012-sign.md": unreadable})

        proposals = propose_criteria(tmp_path)

        assert {p.record_path for p in proposals} == {"docs/decisions/012-sign.md"}

    def test_status_is_otherwise_still_metadata(self, tmp_path):
        proposed = """\
# ADR 013 — Consider a queue

## Status

Proposed

## Decision

Consider moving ingest onto a queue before the next release.
"""
        _write_records(tmp_path, {"013-queue.md": proposed})

        proposals = propose_criteria(tmp_path)

        # "Proposed" is metadata, not supersession: the record proposes.
        assert {p.record_path for p in proposals} == {"docs/decisions/013-queue.md"}


class TestWhatAcceptanceWrites:
    def test_propose_criteria_can_exclude_exact_existing_text(self, tmp_path):
        _write_records(tmp_path, {"001-rule.md": RULE_RECORD})

        proposals = propose_criteria(
            tmp_path, existing_criteria=["The org_id is derived server-side from the API key lookup, never accepted from the request."]
        )

        assert [p.criterion for p in proposals] == ["Every D1 query carries an org filter."]

    def test_append_criteria_is_pure_and_appends_to_the_named_validator(self):
        protocol = {
            "validators": [
                {"validator_id": "architecture", "criteria": ["keep it simple"]},
            ]
        }

        updated = append_criteria(protocol, "architecture", ["every query is scoped"])

        assert updated["validators"][0]["criteria"] == [
            "keep it simple",
            "every query is scoped",
        ]
        # The argument is untouched: acceptance is what writes, not the builder.
        assert protocol["validators"][0]["criteria"] == ["keep it simple"]

    def test_append_criteria_does_not_add_a_criterion_twice(self):
        protocol = {
            "validators": [
                {"validator_id": "architecture", "criteria": ["every query is scoped"]},
            ]
        }

        updated = append_criteria(protocol, "architecture", ["every query is scoped"])

        assert updated["validators"][0]["criteria"] == ["every query is scoped"]

    def test_append_criteria_refuses_an_unknown_validator(self):
        protocol = {"validators": [{"validator_id": "architecture"}]}

        try:
            append_criteria(protocol, "nope", ["x"])
        except UnknownValidatorError as exc:
            assert "nope" in str(exc)
        else:
            raise AssertionError("expected UnknownValidatorError")

    def test_select_validator_prefers_architecture_then_requests(self):
        protocol = {
            "validators": [
                {"validator_id": "security", "validator_type": "security"},
                {"validator_id": "arch", "validator_type": "architecture"},
            ]
        }

        assert select_validator(protocol) == "arch"
        assert select_validator(protocol, "security") == "security"

    def test_select_validator_falls_back_to_the_first_declared(self):
        protocol = {
            "validators": [
                {"validator_id": "security", "validator_type": "security"},
                {"validator_id": "quality", "validator_type": "quality"},
            ]
        }

        assert select_validator(protocol) == "security"

    def test_select_validator_refuses_a_protocol_with_no_validators(self):
        try:
            select_validator({"validators": []})
        except UnknownValidatorError as exc:
            assert "no validators" in str(exc)
        else:
            raise AssertionError("expected UnknownValidatorError")

    def test_append_criteria_creates_the_criteria_list_when_absent(self):
        protocol = {"validators": [{"validator_id": "architecture"}]}

        updated = append_criteria(protocol, "architecture", ["a rule"])

        assert updated["validators"][0]["criteria"] == ["a rule"]

    def test_an_explicit_decision_path_that_does_not_exist_proposes_nothing(self, tmp_path):
        assert propose_criteria(tmp_path, decision_paths=["docs/nowhere"]) == []


def test_partial_and_unclear_replacements_stay_in_force():
    from snodo.survey.criteria import _superseded_records

    statuses = [
        "Accepted; ADR-0027-B superseded by ADR-0052. ADR-0027-A stands.",
        "Amended by ADR-006-K; ADR-006-K superseded by ADR-0052",
        "Accepted. Supersedes parts of ADR-0155, ADR-0156 and ADR-0157",
        "Accepted. Supersedes ADR-0019's portrait passage",
        "Accepted. Supersedes ADR-0031's layout",
        "Accepted. Supersedes ADR-0027-B",
        "Accepted. Supersedes ADR-0019 section 2",
        "Possibly replaced by ADR-0101",
        "Superseded in part by ADR-0101",
    ]
    records = {f"ADR-{n:04}.md": f"# ADR {n}\n\n## Status\n\nAccepted\n" for n in (19, 27, 31, 155, 156, 157)}
    records.update({f"other-{i}.md": f"# Other\n\n## Status\n\n{status}\n" for i, status in enumerate(statuses)})
    assert _superseded_records(records) == set()


def test_whole_replacement_wordings():
    from snodo.survey.criteria import _superseded_records

    records = {
        "001.md": "# ADR 001\n## Status\nReplaced by ADR-0101\n",
        "002.md": "# ADR 002\n## Status\nAccepted\n",
        "008.md": "# ADR 008\n## Status\nAccepted\n",
        "012.md": "# ADR 012\n## Status\nSuperseded by ADR 101\n",
        "101.md": "# ADR 101\n## Status\nAccepted. Supersedes ADR 002\n",
        "102.md": "# ADR 102\n## Status\nAccepted. Supersedes: ADR-0008\n",
    }
    assert _superseded_records(records) == {"001.md", "002.md", "008.md", "012.md"}


def test_replacement_status_wordings():
    from snodo.survey.criteria import _replacement_records

    cases = [
        ("Superseded by ADR-0012 (2026-06-22); ADR-0011-A lifetime decision further superseded by ADR-0058 (2026-11-27).", True, False),
        ("Superseded by ADR-0012 (2026-06-22). ADR-0011-A lifetime decision further superseded by ADR-0058 (2026-11-27).", True, False),
        ("Accepted; ADR-0027-B superseded by ADR-0052. ADR-0027-A stands.", False, False),
        ("Superseded by ADR-0002; its naming rules stay.", False, False),
        ("Superseded by ADR-0002; ADR-0027-A remains superseded.", True, False),
        ("Superseded by ADR-0002; only ADR-0027-A was replaced again.", True, False),
        ("Superseded by ADR-0002; its status remains unclear.", True, False),
        ("Superseded by ADR-0002; ADR-0027-A remains in force.", False, False),
        ("Supersedes ADR-0001; ADR-0001-A was superseded again.", True, True),
        ("Superseded by ADR-0002 (24 September 2026)", True, False),
        ("Superseded by ADR-0002 on 2026-09-24", True, False),
        ("Superseded by ADR-0002, 2026-09-24", True, False),
        ("Superseded (2026-09-24)", True, False),
        ("Superseded by ADR-0002 — a better way", True, False),
        ("Superseded by [ADR-0002](0002-b.md)", True, False),
        ("Superseded by [2. b](0002-b.md)", True, False),
        ("Superseded by ADR-0002 and ADR-0003", True, False),
        ("Supersedes ADR-0001 — too slow", True, True),
        ("Supersedes ADR-0001 (2026-09-24)", True, True),
        ("Supersedes ADR-0001. Date 2026", True, True),
        ("Supersedes [ADR-0001](0001-a.md)", True, True),
        ("Superseded in part by ADR-0002", False, False),
        ("Superseded partly by ADR-0002", False, False),
        ("Superseded partially by ADR-0002", False, False),
        ("Supersedes parts of ADR-0001", False, True),
        ("Supersedes ADR-0001 passage", False, True),
        ("Supersedes ADR-0001 clause 2", False, True),
        ("Supersedes ADR-0001 section 2", False, True),
        ("Supersedes ADR-0001 item 2", False, True),
        ("Supersedes ADR-0001 for prices", False, True),
        ("Supersedes ADR-0001's layout", False, True),
        ("Supersedes ADR-0027-B", False, True),
        ("Accepted; ADR-0027-B superseded by ADR-0002", False, False),
        ("Amended by ADR-0003; ADR-0003 superseded by ADR-0002", False, False),
        ("Superseded by ADR-0002 — only the storage part", False, False),
        ("Supersedes ADR-0001. Its naming rules stay.", False, True),
        ("Accepted, superseded by ADR-0002", False, False),
    ]
    for wording, expected, outgoing in cases:
        variants = [wording]
        if wording.startswith("Superseded"):
            variants.append(wording.replace("Superseded", "Replaced", 1))
        elif wording.startswith("Supersedes"):
            variants.append(wording.replace("Supersedes", "Replaces", 1))
        for variant in variants:
            for dash in ("-", "–", "—") if " — " in variant else ("—",):
                status = variant.replace(" — ", f" {dash} ")
                for layout in ("Status: {}", "## Status\n\n{}"):
                    record = f"# ADR {'0002' if outgoing else '0001'}\n{layout.format(status)}\n"
                    records = {
                        "0001-a.md": "# ADR 0001\nStatus: Accepted\n",
                        "0002-b.md": "# ADR 0002\nStatus: Accepted\n",
                        "0003-c.md": "# ADR 0003\nStatus: Accepted\n",
                        "0027-b.md": "# ADR 0027\nStatus: Accepted\n",
                    }
                    records["0002-b.md" if outgoing else "0001-a.md"] = record
                    replaced = _replacement_records(records)
                    assert ("0001-a.md" in replaced) == expected, (status, layout, replaced)
                    if expected and status.lower().startswith(("superseded by adr-0002", "replaced by adr-0002", "superseded by [", "replaced by [")):
                        assert replaced["0001-a.md"] == "0002-b.md"


def test_dated_replacement_names_replacing_record_in_excluded_line(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from snodo.cli.commands.adr_cmd import app

    _write_records(tmp_path, {
        "0001-a.md": "# ADR 0001\nStatus: Replaced by ADR-0002 (24 September 2026)\n\n## Decision\n\nAn old rule applies to every request.\n",
        "0002-b.md": "# ADR 0002\nStatus: Accepted\n\n## Decision\n\nA new rule applies to every request.\n",
    })
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["rules"])
    assert result.exit_code == 0, result.output
    assert "Excluded replaced: docs/decisions/0001-a.md (by docs/decisions/0002-b.md)" in result.output


def test_project_adr_017_is_in_force():
    from snodo.survey.criteria import _superseded_records

    root = Path(__file__).resolve().parents[2]
    path = root / "docs/decisions/017-wf1-exclusive-tools.md"
    assert path.name not in _superseded_records({path.name: path.read_text()})
