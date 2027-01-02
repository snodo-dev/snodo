import json

import pytest

from snodo.infrastructure import model_history


def _event(usage, succeeded=None):
    return {"event_type": "recon_completed", "data": {
        "usage": usage, "succeeded_agents": succeeded or [], "failed_agents": [],
    }}


def _usage(agent="a", model="provider/model", **extra):
    return {"agent": agent, "model": model, "calls": 1,
            "duration_ms": 10, "input_tokens": 4, "output_tokens": 6, **extra}


def _write(path, *events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(event) for event in events) + "\n")


def test_aggregates_current_and_rotated_logs_and_skips_bad_events(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": 1, "output_cost": 2, "cost_unit": "per_token"})
    audit = tmp_path / ".snodo" / "audit.log"
    _write(audit.with_name("audit.log.2026-w47"), _event([_usage()], ["a"]))
    audit.write_text("not json\n" + json.dumps({"event_type": "recon_completed", "data": {}})
                     + "\n" + json.dumps(_event([_usage(agent="b")], [])) + "\n")
    stats = model_history.get_model_history(tmp_path)
    assert stats == [model_history.ModelStats("provider/model", 2, 1, 10, 10, 16)]


def test_unknown_tokens_and_unpriced_model_remain_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    audit = tmp_path / ".snodo" / "audit.log"
    _write(audit, _event([_usage(model="unknown", input_tokens=None)]))
    result = model_history.get_model_history(tmp_path)[0]
    assert result.avg_total_tokens is None
    assert result.avg_cost_usd is None


def test_filter_and_served_model_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": 1, "output_cost": 1, "cost_unit": "per_token"})
    audit = tmp_path / ".snodo" / "audit.log"
    item = _usage(model="", served_model="served/name")
    _write(audit, _event([item]))
    assert model_history.get_model_history(tmp_path, models=["other"]) == []
    assert model_history.get_model_history(tmp_path, models=["served/name"])[0].model == "served/name"


def test_unsupported_activity_raises(tmp_path):
    with pytest.raises(ValueError):
        model_history.get_model_history(tmp_path, activity="coding")


def test_reader_does_not_write(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    audit = tmp_path / ".snodo" / "audit.log"
    _write(audit, _event([_usage()]))
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    model_history.get_model_history(tmp_path)
    after = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert after == before


def test_validator_usage_aggregates_configured_models_and_skips_bad_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": 1, "output_cost": 1, "cost_unit": "per_token"})
    jobs = tmp_path / ".snodo" / "jobs"

    def write_job(job_id, value):
        path = jobs / job_id / "state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    write_job("one", {"usage": [
        {"role": "validator:security", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 12, "input_tokens": 3, "output_tokens": 4},
        {"role": "validator:security", "model": "claude-haiku", "outcome": "error",
         "duration_ms": None, "input_tokens": None, "output_tokens": 2},
        {"role": "coder", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 1, "input_tokens": 1, "output_tokens": 1},
    ]})
    write_job("two", {"usage": [
        {"role": "validator:policy", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 20, "input_tokens": 5, "output_tokens": 5},
    ]})
    bad = jobs / "broken" / "state.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{")

    stats = model_history.get_model_history(
        tmp_path, activity="validators",
        models=["deepseek/deepseek-flash", "anthropic/claude-haiku"],
    )
    assert stats == [
        model_history.ModelStats("anthropic/claude-haiku", 1, 0, None, None, None),
        model_history.ModelStats("deepseek/deepseek-flash", 2, 2, 16, 8.5, 8.5),
    ]
    assert model_history.get_model_history(
        tmp_path, activity="validators", models=["anthropic/claude-haiku"],
    )[0].calls == 1


def test_coder_usage_counts_calls_but_keeps_gate_quality_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": 1, "output_cost": 1, "cost_unit": "per_token"})
    jobs = tmp_path / ".snodo" / "jobs"
    for job_id, usage in {
        "one": [
            {"role": "coder", "model": "deepseek-flash", "outcome": "success",
             "duration_ms": 12, "input_tokens": 3, "output_tokens": 4},
            {"role": "coder", "model": "claude-haiku", "outcome": "failed",
             "duration_ms": 20, "input_tokens": 5, "output_tokens": 5},
        ],
        "two": [{"role": "coder", "model": "deepseek-flash", "outcome": "error",
                 "duration_ms": 16, "input_tokens": 5, "output_tokens": 6}],
    }.items():
        path = jobs / job_id / "state.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"usage": usage}))

    stats = model_history.get_model_history(
        tmp_path, activity="coder",
        models=["deepseek/deepseek-flash", "anthropic/claude-haiku"],
    )
    assert [(row.model, row.calls, row.successes) for row in stats] == [
        ("anthropic/claude-haiku", 1, None),
        ("deepseek/deepseek-flash", 2, None),
    ]
    assert model_history.get_model_history(
        tmp_path, activity="coder", models=["anthropic/claude-haiku"]
    )[0].calls == 1


def test_each_model_is_priced_once_however_many_calls_it_has(tmp_path, monkeypatch):
    lookups = []

    def counting_lookup(model):
        lookups.append(model)
        return {"input_cost": 1, "output_cost": 2, "cost_unit": "per_token"}

    monkeypatch.setattr(model_history, "lookup", counting_lookup)
    audit = tmp_path / ".snodo" / "audit.log"
    _write(audit, _event([_usage(agent=f"a{n}") for n in range(200)]),
           _event([_usage(agent="b", model="other/model")]))
    stats = {item.model: item for item in model_history.get_model_history(tmp_path)}
    assert sorted(lookups) == ["other/model", "provider/model"]
    assert stats["provider/model"].calls == 200
    assert stats["provider/model"].avg_cost_usd == 16


def _write_job_state(tmp_path, job_id, usage):
    path = tmp_path / ".snodo" / "jobs" / job_id / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"usage": usage}))
    return path


def _count_state_reads(monkeypatch):
    from pathlib import Path

    reads = []
    real_read_text = Path.read_text

    def counting_read_text(self, *args, **kwargs):
        if self.name == "state.json":
            reads.append(self)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    return reads


def test_second_call_does_not_reparse_unchanged_job_files(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        {"role": "validator:security", "model": "deepseek-flash",
         "outcome": "success", "duration_ms": 12, "input_tokens": 3, "output_tokens": 4},
    ])
    _write_job_state(tmp_path, "two", [
        {"role": "validator:policy", "model": "deepseek-flash",
         "outcome": "error", "duration_ms": 20, "input_tokens": 5, "output_tokens": 5},
    ])
    reads = _count_state_reads(monkeypatch)

    first = model_history.get_model_history(tmp_path, activity="validators")
    assert len(reads) == 2
    reads.clear()

    second = model_history.get_model_history(tmp_path, activity="validators")
    assert reads == []
    assert second == first


def test_changed_and_new_jobs_are_picked_up(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": 1, "output_cost": 1, "cost_unit": "per_token"})
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        {"role": "validator:security", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 10, "input_tokens": 1, "output_tokens": 1},
    ])
    assert model_history.get_model_history(tmp_path, activity="validators")[0].calls == 1

    _write_job_state(tmp_path, "one", [
        {"role": "validator:security", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 10, "input_tokens": 1, "output_tokens": 1},
        {"role": "validator:security", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 30, "input_tokens": 7, "output_tokens": 9},
    ])
    _write_job_state(tmp_path, "two", [
        {"role": "validator:policy", "model": "deepseek-flash", "outcome": "error",
         "duration_ms": 20, "input_tokens": 3, "output_tokens": 3},
    ])

    stats = model_history.get_model_history(tmp_path, activity="validators")
    assert len(stats) == 1
    assert stats[0].model == "deepseek-flash"
    assert stats[0].calls == 3
    assert stats[0].successes == 2
    assert stats[0].median_duration_ms == 20


def test_removed_job_drops_out_of_history(tmp_path, monkeypatch):
    import shutil

    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        {"role": "coder", "model": "deepseek-flash",
         "outcome": "success", "duration_ms": 10, "input_tokens": 1, "output_tokens": 1},
    ])
    _write_job_state(tmp_path, "two", [
        {"role": "coder", "model": "deepseek-flash",
         "outcome": "success", "duration_ms": 20, "input_tokens": 1, "output_tokens": 1},
    ])
    assert model_history.get_model_history(tmp_path, activity="coder")[0].calls == 2

    shutil.rmtree(tmp_path / ".snodo" / "jobs" / "one")
    stats = model_history.get_model_history(tmp_path, activity="coder")
    assert len(stats) == 1
    assert stats[0].calls == 1


def test_disk_cache_serves_unchanged_jobs_without_reading_state_files(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        {"role": "validator:security", "model": "deepseek-flash",
         "outcome": "success", "duration_ms": 12, "input_tokens": 3, "output_tokens": 4},
    ])
    baseline = model_history.get_model_history(tmp_path, activity="validators")
    cache_path = tmp_path / ".snodo" / model_history._JOB_CACHE_FILE
    assert cache_path.is_file()

    model_history._job_cache.clear()
    reads = _count_state_reads(monkeypatch)
    cached = model_history.get_model_history(tmp_path, activity="validators")
    assert reads == []
    assert cached == baseline


def test_corrupt_missing_or_foreign_cache_falls_back_to_full_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        {"role": "validator:security", "model": "deepseek-flash",
         "outcome": "success", "duration_ms": 12, "input_tokens": 3, "output_tokens": 4},
    ])
    baseline = model_history.get_model_history(tmp_path, activity="validators")
    cache_path = tmp_path / ".snodo" / model_history._JOB_CACHE_FILE

    for payload in (
        "{not json",
        json.dumps({"schema": 999, "jobs": {}}),
        json.dumps({"schema": model_history._JOB_CACHE_SCHEMA, "jobs": "not-a-map"}),
    ):
        cache_path.write_text(payload)
        model_history._job_cache.clear()
        reads = _count_state_reads(monkeypatch)
        assert model_history.get_model_history(tmp_path, activity="validators") == baseline
        assert len(reads) == 1

    cache_path.unlink()
    model_history._job_cache.clear()
    reads = _count_state_reads(monkeypatch)
    assert model_history.get_model_history(tmp_path, activity="validators") == baseline
    assert len(reads) == 1
    assert cache_path.is_file()


def test_cached_statistics_match_full_scan_with_filters_fallback_and_invalid_numbers(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": 1, "output_cost": 2, "cost_unit": "per_token"})
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        {"role": "validator:security", "model": "", "served_model": "served/name",
         "outcome": "success", "duration_ms": 10, "input_tokens": 4, "output_tokens": 6},
        {"role": "validator:security", "model": "deepseek-flash",
         "outcome": "error", "duration_ms": -1, "input_tokens": True, "output_tokens": -3},
        {"role": "coder", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": 5, "input_tokens": 2, "output_tokens": 3},
    ])
    _write_job_state(tmp_path, "two", [
        {"role": "validator:policy", "model": "deepseek-flash", "outcome": "success",
         "duration_ms": float("nan"), "input_tokens": 1, "output_tokens": 2},
        {"role": "coder", "served_model": "served/name",
         "outcome": "failed", "duration_ms": 9, "input_tokens": 8, "output_tokens": 7},
    ])
    cache_path = tmp_path / ".snodo" / model_history._JOB_CACHE_FILE
    for activity in ("validators", "coder"):
        for models in (None, ["deepseek/deepseek-flash", "served/name"]):
            model_history._job_cache.clear()
            if cache_path.exists():
                cache_path.unlink()
            full = model_history.get_model_history(
                tmp_path, activity=activity, models=models)
            cached = model_history.get_model_history(
                tmp_path, activity=activity, models=models)
            assert cached == full


NOW = 1_700_000_000.0
_MISSING = object()


def _model_record(
    model="m5/mistral5-nano",
    role="validator:security",
    outcome="success",
    timestamp=NOW - 60,
    duration_ms=12000,
    output_tokens=800,
    **extra,
):
    record = {
        "role": role,
        "model": model,
        "outcome": outcome,
        "duration_ms": duration_ms,
        "output_tokens": output_tokens,
        **extra,
    }
    if timestamp is not _MISSING:
        record["timestamp"] = timestamp
    return record


def test_recent_history_window_includes_recent_and_excludes_old_and_future(tmp_path):
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        _model_record(timestamp=NOW - 1800, duration_ms=12000, output_tokens=800),
        _model_record(timestamp=NOW - 7200, duration_ms=4000, output_tokens=100),
        _model_record(timestamp=NOW - 7201, duration_ms=4000, output_tokens=100),
        _model_record(timestamp=NOW + 1, duration_ms=4000, output_tokens=100),
    ])
    result = model_history.get_recent_model_history(tmp_path, 2, now=NOW)
    assert result == [
        model_history.RecentModelStats("m5/mistral5-nano", 2, 8.0, 450.0, 0, 0.0),
    ]


def test_recent_history_skips_missing_or_invalid_timestamps(tmp_path):
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        _model_record(timestamp=NOW - 10),
        _model_record(timestamp=_MISSING),
        _model_record(timestamp=None),
        _model_record(timestamp="not-a-timestamp"),
        _model_record(timestamp=True),
        _model_record(timestamp=float("nan")),
    ])
    result = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
    assert result[0].calls == 1


def test_recent_history_counts_errors_and_uses_partial_averages(tmp_path):
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        _model_record(timestamp=NOW - 10, outcome="success",
                      duration_ms=1000, output_tokens=100),
        _model_record(timestamp=NOW - 20, outcome="rate_limit",
                      duration_ms=None, output_tokens=200),
        _model_record(timestamp=NOW - 30, outcome=None,
                      duration_ms=3000, output_tokens=None),
    ])
    result = model_history.get_recent_model_history(tmp_path, 1, now=NOW)[0]
    assert result.calls == 3
    assert result.errors == 2
    assert result.error_rate == pytest.approx(2 / 3)
    assert result.avg_seconds == 2.0
    assert result.avg_output_tokens == 150.0


def test_recent_history_includes_requested_models_with_no_calls(tmp_path):
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        _model_record(model="mistral5-nano", timestamp=NOW - 10),
    ])
    result = model_history.get_recent_model_history(
        tmp_path, 1, models=["m5/mistral5-nano", "m5/qwen4"], now=NOW,
    )
    by_model = {item.model: item for item in result}
    assert sorted(by_model) == ["m5/mistral5-nano", "m5/qwen4"]
    assert by_model["m5/mistral5-nano"].calls == 1
    assert by_model["m5/qwen4"] == model_history.RecentModelStats(
        "m5/qwen4", 0, None, None, 0, 0.0,
    )
    unfiltered = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
    assert [item.model for item in unfiltered] == ["mistral5-nano"]


def test_recent_history_filters_by_validator_id(tmp_path):
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        _model_record(role="validator:security", timestamp=NOW - 10,
                      duration_ms=1000, output_tokens=10),
        _model_record(role="validator:policy", timestamp=NOW - 10,
                      outcome="error", duration_ms=5000, output_tokens=50),
    ])
    all_rows = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
    assert all_rows[0].calls == 2
    assert all_rows[0].errors == 1
    assert all_rows[0].avg_seconds == 3.0
    assert all_rows[0].avg_output_tokens == 30.0

    security = model_history.get_recent_model_history(
        tmp_path, 1, validator_id="security", now=NOW,
    )[0]
    assert security == model_history.RecentModelStats(
        "m5/mistral5-nano", 1, 1.0, 10.0, 0, 0.0, 1, 1.0, 1.0, 10.0,
    )
    policy = model_history.get_recent_model_history(
        tmp_path, 1, validator_id="policy", now=NOW,
    )[0]
    assert policy == model_history.RecentModelStats(
        "m5/mistral5-nano", 1, 5.0, 50.0, 1, 1.0, 1.0, 5.0, 1.0, 50.0,
    )


def test_recent_history_ignores_coder_records(tmp_path):
    model_history._job_cache.clear()
    _write_job_state(tmp_path, "one", [
        _model_record(role="coder", model="coder-only", timestamp=NOW - 10),
        _model_record(role="validator:security", model="validator-only", timestamp=NOW - 10),
    ])
    result = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
    assert [item.model for item in result] == ["validator-only"]
    requested = model_history.get_recent_model_history(
        tmp_path, 1, models=["coder-only"], now=NOW,
    )[0]
    assert requested.calls == 0


def test_old_schema_cache_is_rebuilt_silently_and_serves_next_call(tmp_path, monkeypatch):
    model_history._job_cache.clear()
    state_path = _write_job_state(tmp_path, "one", [
        _model_record(timestamp=NOW - 60, duration_ms=12000, output_tokens=800),
    ])
    stat_result = state_path.stat()
    cache_path = tmp_path / ".snodo" / model_history._JOB_CACHE_FILE
    cache_path.write_text(json.dumps({
        "schema": 2,
        "jobs": {
            str(state_path): {
                "mtime_ns": stat_result.st_mtime_ns,
                "size": stat_result.st_size,
                "usage": [["validator:security", "m5/mistral5-nano", True, 999999, 3, 4, NOW - 60]],
            },
        },
    }))
    reads = _count_state_reads(monkeypatch)

    result = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
    assert len(reads) == 1
    assert result == [
        model_history.RecentModelStats("m5/mistral5-nano", 1, 12.0, 800.0, 0, 0.0, 1, 12.0, 1.0, 800.0),
    ]
    document = json.loads(cache_path.read_text())
    assert document["schema"] == model_history._JOB_CACHE_SCHEMA
    assert document["schema"] > 1
    raw_usage = document["jobs"][str(state_path)]["usage"]
    assert len(raw_usage) == 1
    assert raw_usage[0][-1] == pytest.approx(NOW - 60)

    reads.clear()
    model_history._job_cache.clear()
    cached = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
    assert reads == []
    assert cached == result


def test_get_model_history_still_counts_whole_history_with_timestamps(tmp_path):
    model_history._job_cache.clear()
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(model_history, "lookup", lambda model: {
        "input_cost": "unknown", "output_cost": "unknown", "cost_unit": "per_1m"})
    try:
        _write_job_state(tmp_path, "one", [
            {"role": "validator:security", "model": "deepseek-flash",
             "outcome": "success", "duration_ms": 10, "input_tokens": 3,
             "output_tokens": 4, "timestamp": NOW - 10},
            {"role": "validator:security", "model": "deepseek-flash",
             "outcome": "error", "duration_ms": 20, "input_tokens": 5,
             "output_tokens": 5, "timestamp": NOW - 7200},
        ])
        stats = model_history.get_model_history(tmp_path, activity="validators")
        assert stats == [
            model_history.ModelStats("deepseek-flash", 2, 1, 15, 8.5, None),
        ]
        recent = model_history.get_recent_model_history(tmp_path, 1, now=NOW)
        assert recent[0].calls == 1
    finally:
        monkeypatch.undo()


def test_whole_checks_group_by_job_role_task_round_and_attempt(tmp_path):
    records = [
        *[_model_record(model="many", duration_ms=1000, output_tokens=10) for _ in range(10)],
        *[_model_record(model="few", duration_ms=4000, output_tokens=20) for _ in range(2)],
        _model_record(model="many", role="validator:policy", duration_ms=3000),
        _model_record(model="many", repair_round=1, duration_ms=2000),
        _model_record(model="many", attempt=2, duration_ms=5000),
        _model_record(model="many", task_id="other", duration_ms=7000),
    ]
    _write_job_state(tmp_path, "one", records)
    _write_job_state(tmp_path, "two", [_model_record(model="many", duration_ms=9000)])
    rows = {row.model: row for row in model_history.get_recent_model_history(tmp_path, 1, now=NOW)}
    assert rows["many"].calls == 15
    assert rows["many"].checks == 6
    assert rows["many"].avg_check_seconds == 6
    assert rows["many"].avg_calls_per_check == 2.5
    assert rows["few"].checks == 1
    assert rows["few"].avg_check_seconds == 8
    assert rows["few"].avg_check_output_tokens == 40


def test_partial_window_or_missing_measurements_do_not_make_partial_checks(tmp_path):
    _write_job_state(tmp_path, "one", [
        _model_record(timestamp=NOW - 10),
        _model_record(timestamp=NOW - 4000),
        _model_record(model="incomplete", duration_ms=None, output_tokens=None),
    ])
    rows = {row.model: row for row in model_history.get_recent_model_history(tmp_path, 1, now=NOW)}
    assert rows["m5/mistral5-nano"].calls == 1
    assert rows["m5/mistral5-nano"].checks == 0
    assert rows["incomplete"].checks == 1
    assert rows["incomplete"].avg_check_seconds is None
    assert rows["incomplete"].avg_check_output_tokens is None
