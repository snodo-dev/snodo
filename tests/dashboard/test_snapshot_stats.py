import json
from datetime import datetime, timezone

from snodo.dashboard.snapshot_stats import merge_model_stats, model_stats

NOW = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)


def _write(root, kind, name, state, mtime=None):
    path = root / ".snodo" / kind / name / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))
    if mtime is None:
        mtime = NOW.timestamp()
    import os
    os.utime(path, (mtime, mtime))
    return path


def _record(**extra):
    return {"timestamp": "2026-01-10T10:00:00Z", "model": "m", "provider": "p", "role": "coder",
            "job_id": "j", "task_id": "t", "input_tokens": 100, "output_tokens": 40,
            "cache_read_tokens": 25, "duration_ms": 2000, "cost": 0.5, **extra}


def test_token_cache_rate_and_first_token_are_reported_correctly(tmp_path):
    _write(tmp_path, "jobs", "j", {"usage": [_record()]})
    stats = model_stats(tmp_path, 1, NOW)
    model = stats["models"][0]
    assert model["input_tokens"] == 100
    assert model["output_tokens"] == 40
    assert model["cache_hit_pct"] == 25
    assert model["output_tokens_per_second"] == 20
    assert "first_token_seconds" not in model
    assert not any("First-token timing" in note for note in stats["notes"])
    assert stats["notes"] == ["0 landed tasks had no coder record and are not attributed."]


def test_deduplicates_jobs_and_tasks(tmp_path):
    row = _record()
    _write(tmp_path, "jobs", "j", {"usage": [row]})
    _write(tmp_path, "tasks", "t", {"usage": [row]})
    assert model_stats(tmp_path, 1, NOW)["totals"]["calls"] == 1


def test_window_and_mtime_bound(tmp_path):
    old = _record(timestamp="2025-12-01T00:00:00Z")
    _write(tmp_path, "jobs", "old", {"usage": [old]})
    _write(tmp_path, "jobs", "stale", {"usage": [_record()]}, NOW.timestamp() - 3 * 86400)
    assert model_stats(tmp_path, 1, NOW)["totals"]["calls"] == 1
    assert len(model_stats(tmp_path, 1, NOW)["by_day"]) == 1


def test_landed_attribution_first_try_and_unattributed_task(tmp_path, monkeypatch):
    from snodo.dashboard.providers import DashboardDataProvider
    from snodo.web import flow
    tasks = [{"task_id": "t", "status": "completed"}, {"task_id": "no-coder", "status": "completed"}]
    monkeypatch.setattr(DashboardDataProvider, "get_tasks", lambda self, _: tasks)
    monkeypatch.setattr(flow, "_task_records", lambda root: {"t": {"completed_at": NOW.isoformat(), "halt": {"attempts": {"total": 1}}}, "no-coder": {"completed_at": NOW.isoformat()}})
    monkeypatch.setattr(flow, "blocked_attempts", lambda path: [])
    _write(tmp_path, "jobs", "j", {"usage": [_record()]})
    result = model_stats(tmp_path, 1, NOW)
    assert result["models"][0]["landed"] == 1
    assert result["models"][0]["first_try_landed"] == 1
    assert result["models"][0]["first_try_rate"] == 1
    assert result["notes"][0].startswith("1 landed tasks")



def test_landed_attribution_matches_plan_qualified_job_records(tmp_path, monkeypatch):
    from snodo.dashboard.providers import DashboardDataProvider

    tasks = [
        {"task_id": "task-a", "task_ref": "plan-a:task-a", "status": "completed"},
        {"task_id": "task-retried", "task_ref": "plan-a:task-retried", "status": "completed"},
        {"task_id": "no-record", "task_ref": "plan-a:no-record", "status": "completed"},
    ]
    monkeypatch.setattr(DashboardDataProvider, "get_tasks", lambda self, _: tasks)
    _write(tmp_path, "jobs", "old-job", {"usage": [
        _record(task_id="plan-a:task-a", model="winner"),
        _record(task_id="task-a", model="other"),
        _record(task_id="plan-a:task-a", model="winner", timestamp="2026-01-10T10:01:00Z"),
        _record(task_id="plan-a:task-retried", model="winner"),
    ]}, NOW.timestamp() - 3 * 86400)

    for task_id in ("task-a", "task-retried", "no-record"):
        _write(tmp_path, "tasks", task_id, {"completed_at": NOW.isoformat(), "halt": {"attempts": {"total": 1}}})
    attempt = tmp_path / ".snodo/tasks/task-retried/attempts/1.json"
    attempt.parent.mkdir(parents=True)
    attempt.write_text(json.dumps({"halt": {"status": "blocked"}}))

    result = model_stats(tmp_path, 1, NOW)
    models = {row["model"]: row for row in result["models"]}
    assert models["winner"]["landed"] == 2
    assert models["winner"]["first_try_landed"] == 1
    assert models["other"]["landed"] == 0
    assert result["notes"][0].startswith("1 landed tasks")


def test_landed_plan_style_task_attributed_to_inplace_coder(tmp_path):
    plan_status = tmp_path / ".snodo/plans/p/status.json"
    plan_status.parent.mkdir(parents=True)
    plan_status.write_text(json.dumps({"tasks": {
        "1.1_example": "completed",
        "2.2_uncoded": "completed",
    }}))
    for task_id in ("1.1_example", "2.2_uncoded"):
        _write(tmp_path, "tasks", task_id, {
            "task_id": task_id,
            "completed_at": NOW.isoformat(),
            "halt": {"attempts": {"total": 1}},
        })
    _write(tmp_path, "jobs", "j-plan", {"usage": [
        _record(task_id="1.1_example", model="claude-sonnet-4-5",
                source="inplace_coder", coder="opencode-cli"),
    ]})

    result = model_stats(tmp_path, 1, NOW)
    model = {row["model"]: row for row in result["models"]}["claude-sonnet-4-5"]
    assert model["landed"] == 1
    assert model["first_try_landed"] == 1
    assert model["first_try_rate"] == 1
    assert result["notes"][0].startswith("1 landed tasks")


def test_malformed_input_and_merge(tmp_path):
    path = tmp_path / ".snodo/jobs/bad/state.json"
    path.parent.mkdir(parents=True)
    path.write_text("not json")
    assert model_stats(tmp_path, 1, NOW)["totals"]["calls"] == 0
    part = {"window_days": 1, "models": [{"model": "m", "providers": ["p"], "roles": ["coder"], "calls": 2,
            "input_tokens": 200, "output_tokens": 80, "cache_read_tokens": 50, "model_seconds": 4,
            "cost": 1, "estimated_cost_calls": 1, "landed": 2, "first_try_landed": 1, "median_call_seconds": 2}],
            "by_day": [{"date": "2026-01-10", "input_tokens": 200, "output_tokens": 80}],
            "notes": ["0 landed tasks had no coder record and are not attributed."]}
    merged = merge_model_stats([part, part])
    model = merged["models"][0]
    assert model["calls"] == 4
    assert model["cache_hit_pct"] == 25
    assert model["output_tokens_per_second"] == 20
    assert model["first_try_rate"] == 0.5
    assert merged["totals"]["cost"] == 2
    assert model["estimated_cost_calls"] == 2
    assert merged["totals"]["estimated_cost_calls"] == 2
    assert "first_token_seconds" not in model
    assert not any("First-token timing" in note for note in merged["notes"])


def test_cache_rate_normalizes_inclusive_and_separate_provider_tokens(tmp_path):
    inclusive = _record(model="inclusive", input_tokens=100, cache_read_tokens=25)
    separate = _record(model="separate", input_tokens=10, cache_read_tokens=90)
    _write(tmp_path, "jobs", "inclusive", {"usage": [inclusive]})
    _write(tmp_path, "jobs", "separate", {"usage": [separate]})

    stats = model_stats(tmp_path, 1, NOW)
    rates = {model["model"]: model["cache_hit_pct"] for model in stats["models"]}
    assert rates == {"inclusive": 25, "separate": 90}
    assert stats["totals"]["cache_hit_pct"] == 115 / 200 * 100
    assert all(0 <= rate <= 100 for rate in (*rates.values(), stats["totals"]["cache_hit_pct"]))


def test_cache_rate_without_cache_information_is_none(tmp_path):
    row = _record()
    row.pop("cache_read_tokens")
    _write(tmp_path, "jobs", "j", {"usage": [row]})
    stats = model_stats(tmp_path, 1, NOW)
    assert stats["models"][0]["cache_hit_pct"] is None
    assert stats["totals"]["cache_hit_pct"] is None


def test_merge_recomputes_cache_rate_from_combined_totals():
    first = {"window_days": 1, "models": [{"model": "m", "providers": ["p"], "roles": ["coder"],
             "calls": 1, "input_tokens": 100, "output_tokens": 1, "cache_read_tokens": 25,
             "cache_hit_pct": 25, "model_seconds": 1, "cost": None, "landed": 0,
             "first_try_landed": 0, "median_call_seconds": 1}], "by_day": [], "notes": []}
    second = {"window_days": 1, "models": [{"model": "m", "providers": ["p"], "roles": ["coder"],
              "calls": 1, "input_tokens": 10, "output_tokens": 1, "cache_read_tokens": 90,
              "cache_hit_pct": 90, "model_seconds": 1, "cost": None, "landed": 0,
              "first_try_landed": 0, "median_call_seconds": 1}], "by_day": [], "notes": []}
    merged = merge_model_stats([first, second])
    assert merged["models"][0]["cache_hit_pct"] == 115 / 200 * 100
    assert merged["totals"]["cache_hit_pct"] == 115 / 200 * 100


def test_recorded_positive_cost_is_kept_and_zero_or_missing_cost_is_estimated(tmp_path, monkeypatch):
    from snodo.infrastructure import model_price_estimate

    calls = []

    def fake_estimate(name, uncached, cached, output):
        calls.append((name, uncached, cached, output))
        return 0.25

    monkeypatch.setattr(model_price_estimate, "estimate_cost", fake_estimate)
    _write(tmp_path, "jobs", "j", {"usage": [
        _record(model="recorded", cost=0.5),
        _record(model="zero", cost=0, timestamp="2026-01-10T10:01:00Z"),
        _record(model="missing", cost=None, timestamp="2026-01-10T10:02:00Z"),
        _record(model="separate", cost=0, input_tokens=10, cache_read_tokens=90,
                timestamp="2026-01-10T10:03:00Z"),
    ]})

    stats = model_stats(tmp_path, 1, NOW)
    models = {row["model"]: row for row in stats["models"]}
    assert models["recorded"]["cost"] == 0.5
    assert models["recorded"]["estimated_cost_calls"] == 0
    for name in ("zero", "missing", "separate"):
        assert models[name]["cost"] == 0.25
        assert models[name]["estimated_cost_calls"] == 1
    assert ("separate", 10, 90, 40) in calls
    assert ("zero", 75, 25, 40) in calls
    assert not any(call[0] == "recorded" for call in calls)
    assert stats["totals"]["cost"] == 0.5 + 0.25 * 3
    assert stats["totals"]["estimated_cost_calls"] == 3


def test_unpriceable_calls_leave_cost_empty_when_only_calls(tmp_path, monkeypatch):
    from snodo.infrastructure import model_price_estimate

    monkeypatch.setattr(model_price_estimate, "estimate_cost", lambda *args: None)
    _write(tmp_path, "jobs", "j", {"usage": [_record(cost=0)]})

    stats = model_stats(tmp_path, 1, NOW)
    model = stats["models"][0]
    assert model["cost"] is None
    assert model["estimated_cost_calls"] == 0
    assert stats["totals"]["cost"] is None
    assert stats["totals"]["estimated_cost_calls"] == 0


def test_missing_catalog_cache_leaves_cost_unpriced(tmp_path, monkeypatch):
    from snodo.infrastructure import model_price_estimate

    monkeypatch.setattr(model_price_estimate, "get_cached_catalog", lambda: None)
    _write(tmp_path, "jobs", "j", {"usage": [_record(cost=0)]})

    stats = model_stats(tmp_path, 1, NOW)
    assert stats["models"][0]["cost"] is None
    assert stats["models"][0]["estimated_cost_calls"] == 0
    assert stats["totals"]["cost"] is None


def test_estimator_failure_never_breaks_stats(tmp_path, monkeypatch):
    from snodo.infrastructure import model_price_estimate

    def boom(*args):
        raise RuntimeError("bad catalog")

    monkeypatch.setattr(model_price_estimate, "estimate_cost", boom)
    _write(tmp_path, "jobs", "j", {"usage": [_record(model="recorded", cost=0.5), _record(model="other", cost=0)]})

    stats = model_stats(tmp_path, 1, NOW)
    models = {row["model"]: row for row in stats["models"]}
    assert models["recorded"]["cost"] == 0.5
    assert models["other"]["cost"] is None
    assert stats["totals"]["cost"] == 0.5
