"""Tests for counting live in-flight model calls per configured candidate."""

import json

from snodo.infrastructure.inflight_load import count_inflight_by_model

NOW = 1_800_000_000.0


def _write_store(root, job_id, calls):
    job = root / ".snodo" / "jobs" / job_id
    job.mkdir(parents=True, exist_ok=True)
    (job / "inflight.json").write_text(json.dumps(calls), encoding="utf-8")
    return job


def _call(role, model, task_ref, started_at):
    return {"role": role, "model": model, "task_ref": task_ref,
            "started_at": started_at}


def test_counts_two_models_over_two_job_folders(tmp_path):
    _write_store(tmp_path, "j_a", {
        "a1": _call("coder", "model-a", "1.1", NOW - 30),
        "a2": _call("validator:1", "model-b", "1.2", NOW - 10),
    })
    _write_store(tmp_path, "j_b", {
        "b1": _call("coder", "model-a", "2.1", NOW - 20),
        "b2": _call("coder", "model-b", "2.2", NOW - 5),
    })
    counts = count_inflight_by_model(tmp_path, ["model-a", "model-b"], now=NOW)
    assert counts == {"model-a": 2, "model-b": 2}


def test_requested_model_with_no_calls_is_zero(tmp_path):
    _write_store(tmp_path, "j_a", {
        "a1": _call("coder", "model-a", "1.1", NOW - 10),
    })
    counts = count_inflight_by_model(
        tmp_path, ["model-a", "model-unused"], now=NOW,
    )
    assert counts == {"model-a": 1, "model-unused": 0}


def test_call_older_than_max_age_is_ignored(tmp_path):
    _write_store(tmp_path, "j_a", {
        "old": _call("coder", "model-a", "1.1", NOW - 1801),
        "fresh": _call("coder", "model-a", "1.2", NOW - 1799),
    })
    _write_store(tmp_path, "j_b", {
        "way_old": _call("coder", "model-a", "2.1", NOW - 7201),
    })
    counts = count_inflight_by_model(tmp_path, ["model-a"], now=NOW)
    assert counts == {"model-a": 1}
    counts = count_inflight_by_model(
        tmp_path, ["model-a"], now=NOW, max_age_seconds=60,
    )
    assert counts == {"model-a": 0}


def test_corrupt_inflight_file_is_skipped_while_others_count(tmp_path):
    _write_store(tmp_path, "j_bad", {})
    bad = tmp_path / ".snodo" / "jobs" / "j_bad" / "inflight.json"
    bad.write_text("{not json", encoding="utf-8")
    _write_store(tmp_path, "j_ok", {
        "ok": _call("coder", "model-a", "1.1", NOW - 10),
    })
    counts = count_inflight_by_model(tmp_path, ["model-a"], now=NOW)
    assert counts == {"model-a": 1}


def test_missing_jobs_folder_returns_none(tmp_path):
    assert count_inflight_by_model(tmp_path, ["model-a"], now=NOW) is None
    not_a_dir = tmp_path / ".snodo" / "jobs"
    not_a_dir.parent.mkdir(parents=True)
    not_a_dir.write_text("x", encoding="utf-8")
    assert count_inflight_by_model(tmp_path, ["model-a"], now=NOW) is None


def test_now_parameter_sets_the_cutoff(tmp_path):
    _write_store(tmp_path, "j_a", {
        "a1": _call("coder", "model-a", "1.1", NOW - 10),
    })
    assert count_inflight_by_model(
        tmp_path, ["model-a"], now=NOW
    ) == {"model-a": 1}
    later = NOW + 1801
    assert count_inflight_by_model(
        tmp_path, ["model-a"], now=later
    ) == {"model-a": 0}


def test_model_name_matching_rule(tmp_path):
    _write_store(tmp_path, "j_a", {
        "exact": _call("coder", "model-a", "1.1", NOW - 10),
        "prefixed": _call("coder", "model-b", "1.2", NOW - 10),
        "ambiguous": _call("coder", "model-c", "1.3", NOW - 10),
        "unknown": _call("coder", "model-x", "1.4", NOW - 10),
    })
    counts = count_inflight_by_model(
        tmp_path,
        ["model-a", "provider/model-b", "p1/model-c", "p2/model-c"],
        now=NOW,
    )
    # Exact match wins; a unique configured candidate with a provider prefix
    # matches its suffix; ambiguous and unmatched recorded models are ignored.
    assert counts == {
        "model-a": 1,
        "provider/model-b": 1,
        "p1/model-c": 0,
        "p2/model-c": 0,
    }


def test_job_without_inflight_file_does_not_count(tmp_path):
    empty = tmp_path / ".snodo" / "jobs" / "j_empty"
    empty.mkdir(parents=True)
    (empty / "state.json").write_text("{}", encoding="utf-8")
    _write_store(tmp_path, "j_ok", {
        "ok": _call("coder", "model-a", "1.1", NOW - 10),
    })
    assert count_inflight_by_model(
        tmp_path, ["model-a"], now=NOW
    ) == {"model-a": 1}
