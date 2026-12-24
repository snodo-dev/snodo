"""Tests for the private model-selection shadow log."""

import json
from concurrent.futures import ThreadPoolExecutor

from snodo.infrastructure.model_selection_shadow import append_record, read_records, summarize


def record(**updates):
    row = {
        "ts": "2026-12-01T00:00:00+00:00", "activity": "recon", "subject_id": "r1",
        "objective": "choose", "candidates": ["a", "b"], "jev_pick": "a",
        "jev_probability": 0.7, "jev_decided_by": "jev", "scorer_pick": "a",
        "scorer_abstained": False, "scorer_reason": "score", "query": "secret task text",
    }
    row.update(updates)
    return row


def test_round_trip_computes_each_agreement(tmp_path):
    path = tmp_path / ".snodo/model_selection_shadow.jsonl"
    cases = [({}, "agree"), ({"scorer_pick": "b"}, "disagree"),
             ({"scorer_abstained": True}, "abstain"),
             ({"jev_decided_by": "default"}, "no_jev")]
    for values, expected in cases:
        assert append_record(record(**values), path)
    rows = read_records(path)
    assert [r["agreement"] for r in rows] == [e for _, e in cases]
    assert "query" not in rows[0]
    assert "secret task text" not in path.read_text()


def test_reader_skips_malformed_line(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_text('{"ok":1}\nnot json\n[1]\n')
    assert read_records(path) == [{"ok": 1}]


def test_write_failure_returns_false(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    assert append_record(record(), blocker / "log.jsonl") is False


def test_concurrent_appends_are_whole_lines(tmp_path):
    path = tmp_path / "log.jsonl"
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(lambda i: append_record(record(subject_id=str(i)), path), range(80)))
    lines = path.read_text().splitlines()
    assert len(lines) == 80
    assert all(isinstance(json.loads(line), dict) for line in lines)


def test_summary_counts_and_no_comparisons(tmp_path):
    path = tmp_path / "log.jsonl"
    for updates in ({}, {"scorer_pick": "b"}, {"scorer_abstained": True},
                    {"jev_decided_by": "default"}):
        assert append_record(record(**updates), path)
    summary = summarize("recon", path=path)
    assert summary["agreement_counts"] == {"agree": 1, "disagree": 1, "abstain": 1, "no_jev": 1}
    assert summary["agreement_rate"] == 0.5
    assert summary["jev_picks"] == {"a": 3}
    assert summary["scorer_picks"] == {"a": 3, "b": 1}
    assert summarize("other", path=path)["agreement_rate"] is None


def test_summary_includes_decisions_and_abstain_reasons():
    records = [
        record(scorer_abstained=True, scorer_reason="insufficient_history", agreement="abstain"),
        record(subject_id="r2", scorer_abstained=True, scorer_reason="insufficient_history", agreement="abstain"),
        record(subject_id="r3", scorer_abstained=True, scorer_reason=None, agreement="abstain"),
        record(subject_id="r4", scorer_abstained=False, agreement="agree"),
        record(activity="survey", scorer_abstained=True, scorer_reason="other"),
    ]
    summary = summarize("recon", records=records)
    assert summary["total_decisions"] == 4
    assert summary["abstain_reasons"] == {"insufficient_history": 2, "unspecified": 1}
    assert summary["activity"] == "recon"
    assert summary["agreement_counts"] == {"agree": 1, "disagree": 0, "abstain": 3, "no_jev": 0}
    assert summary["agreement_rate"] == 1.0
    assert summary["jev_picks"] == {"a": 4}
    assert summary["scorer_picks"] == {"a": 4}


def test_summary_without_abstentions_has_empty_reason_mapping():
    summary = summarize("recon", records=[record(), record(scorer_reason="irrelevant")])
    assert summary["abstain_reasons"] == {}


def test_optional_jev_distribution_fields_are_validated_and_task_is_not_stored(tmp_path):
    path = tmp_path / "log.jsonl"
    assert append_record(record(
        jev_probabilities={"a": 0.55, "b": 0.45},
        jev_confidence=0.55,
        task_text_length=123,
        task="private task text",
    ), path)
    [row] = read_records(path)
    assert row["jev_probabilities"] == {"a": 0.55, "b": 0.45}
    assert row["jev_confidence"] == 0.55
    assert row["task_text_length"] == 123
    assert "task" not in row
    assert "private task text" not in path.read_text()


def test_malformed_optional_fields_are_omitted_and_legacy_row_shape_is_unchanged(tmp_path):
    path = tmp_path / "log.jsonl"
    assert append_record(record(
        jev_probabilities={"a": "likely", "b": False},
        jev_confidence=True,
        task_text_length=-1,
    ), path)
    [row] = read_records(path)
    assert not {"jev_probabilities", "jev_confidence", "task_text_length"} & row.keys()

    old_path = tmp_path / "old.jsonl"
    assert append_record(record(), old_path)
    expected = {
        key: record()[key]
        for key in ("ts", "activity", "subject_id", "objective", "candidates", "jev_pick",
                    "jev_probability", "jev_decided_by", "scorer_pick", "scorer_abstained",
                    "scorer_reason")
    }
    expected["agreement"] = "agree"
    assert old_path.read_text() == json.dumps(expected, ensure_ascii=False, separators=(",", ":")) + "\n"


def test_summary_reports_candidate_confidence_and_task_size_buckets():
    rows = [
        record(jev_pick="a", jev_probability=0.7, jev_probabilities={"a": 0.7, "b": 0.3}, task_text_length=100),
        record(jev_pick="b", jev_probability=0.8, jev_probabilities={"a": 0.2, "b": 0.8}, task_text_length=600),
        record(jev_pick="a", jev_probability=0.9, task_text_length=1500),
        record(jev_pick="legacy", jev_probability=0.6),
    ]
    summary = summarize("recon", records=rows)
    assert summary["candidate_wins"] == {"a": 2, "b": 1, "legacy": 1}
    assert summary["mean_top_probability"] == 0.75
    assert summary["task_size_buckets"] == {
        "0-499": {"decisions": 1, "winners": {"a": 1}, "mean_top_probability": 0.7},
        "500-999": {"decisions": 1, "winners": {"b": 1}, "mean_top_probability": 0.8},
        "1000-1999": {"decisions": 1, "winners": {"a": 1}, "mean_top_probability": 0.9},
    }

def test_sampling_fields_round_trip_and_agreement_uses_argmax(tmp_path):
    path = tmp_path / "log.jsonl"
    assert append_record(record(
        jev_pick="b", scorer_pick="a", sampled=True, temperature=0.7, jev_argmax="a",
    ), path)
    [row] = read_records(path)
    assert row["jev_pick"] == "b"
    assert row["sampled"] is True
    assert row["temperature"] == 0.7
    assert row["jev_argmax"] == "a"
    assert row["agreement"] == "agree"


def test_sampling_fields_are_optional_and_validated(tmp_path):
    path = tmp_path / "log.jsonl"
    assert append_record(record(sampled=False, temperature=0), path)
    assert append_record(record(sampled="yes", temperature=True, jev_argmax=7), path)
    rows = read_records(path)
    assert rows[0]["sampled"] is False
    assert rows[0]["temperature"] == 0
    assert not {"sampled", "temperature", "jev_argmax"} & rows[1].keys()


def test_summary_counts_sampled_records_and_treats_legacy_as_not_sampled():
    rows = [
        record(sampled=True, temperature=0.5, jev_pick="b", jev_argmax="a"),
        record(sampled=False, temperature=0),
        record(),
    ]
    summary = summarize("recon", records=rows)
    assert summary["sampled_decisions"] == 1
    assert summary["total_decisions"] == 3
    legacy = {"activity": "recon", "jev_pick": "a", "scorer_pick": "a",
              "jev_decided_by": "jev", "agreement": "agree"}
    assert summarize("recon", records=[legacy])["sampled_decisions"] == 0

