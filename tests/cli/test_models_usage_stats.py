import json

from snodo.cli.commands.models_usage_stats import build_usage_stats


def record(timestamp, *, role="validator:adr", job="j", task="t", provider="p", model="m", inp=100, out=10, duration=1000):
    return {"timestamp": timestamp, "role": role, "job_id": job, "task_id": task,
            "provider": provider, "served_model": model, "input_tokens": inp,
            "output_tokens": out, "cache_read_tokens": 50, "duration_ms": duration}


def state(root, kind, name, usage):
    path = root / ".snodo" / kind / name
    path.mkdir(parents=True)
    (path / "state.json").write_text(json.dumps({"usage": usage}))


def test_aggregation_dedup_filters_and_routes(tmp_path):
    state(tmp_path, "jobs", "a", [record(100000), record(100001, provider="q", model="n", duration=3000),
                                      record(0), record(100002, role="coder")])
    state(tmp_path, "tasks", "b", [record(100000)])
    result = build_usage_stats(tmp_path, days=1)
    assert set(result) == {"schema", "generated_at", "window_days", "role", "empty", "overall", "validations", "routes"}
    assert result["overall"]["calls"] == 2
    assert result["validations"]["count"] == 2
    assert [route["provider"] for route in result["routes"]] == ["q", "p"]
    assert result["routes"][0]["output_tokens_per_second"] == 3.3
    assert result["routes"][0]["time_share_pct"] > result["routes"][1]["time_share_pct"]
    assert json.loads(json.dumps(result)) == result


def test_empty_has_stable_shape_on_missing_or_unreadable(tmp_path):
    result = build_usage_stats(tmp_path)
    assert result["empty"] is True
    assert set(result) == {"schema", "generated_at", "window_days", "role", "empty", "overall", "validations", "routes"}
    assert result["overall"] == {"calls": 0, "input_tokens": 0, "cache_hit_pct": 0.0, "model_seconds": 0.0}
    assert result["routes"] == []


def test_cache_rate_normalizes_inclusive_and_separate_provider_tokens(tmp_path):
    inclusive = {**record(100000, inp=100), "cache_read_tokens": 25}
    separate = {**record(100001, inp=10), "cache_read_tokens": 90}
    state(tmp_path, "jobs", "j", [inclusive, separate])
    result = build_usage_stats(tmp_path, days=1)
    assert result["overall"]["cache_hit_pct"] == 57.5


def test_cache_rate_never_exceeds_100_when_cache_exceeds_input(tmp_path):
    row = {**record(100000, inp=10), "cache_read_tokens": 90}
    state(tmp_path, "jobs", "j", [row])
    result = build_usage_stats(tmp_path, days=1)
    pct = result["overall"]["cache_hit_pct"]
    assert 0 <= pct <= 100
    assert pct == 90.0


def test_cache_rate_without_cache_information_keeps_existing_output(tmp_path):
    row = record(100000, inp=100, out=10)
    row.pop("cache_read_tokens")
    state(tmp_path, "jobs", "j", [row])
    result = build_usage_stats(tmp_path, days=1)
    assert result["overall"] == {"calls": 1, "input_tokens": 100, "cache_hit_pct": 0.0, "model_seconds": 1.0}
    assert len(result["routes"]) == 1


def test_cache_rate_uses_prompt_tokens_basis_like_dashboard(tmp_path):
    from snodo.dashboard.snapshot_stats import _cache_totals

    row = {**record(100000, inp=10), "cache_read_tokens": 90, "prompt_tokens": 120}
    state(tmp_path, "jobs", "j", [row])
    result = build_usage_stats(tmp_path, days=1)
    cached, prompt, has_cache_data = _cache_totals([row])
    assert result["overall"]["cache_hit_pct"] == 75.0
    assert result["overall"]["cache_hit_pct"] == round(cached / prompt * 100, 1)
    assert has_cache_data


def test_cache_rate_matches_dashboard_for_same_records(tmp_path):
    from snodo.dashboard.snapshot_stats import _cache_totals

    rows = [
        {**record(100000, inp=100), "cache_read_tokens": 25},
        {**record(100001, inp=10), "cache_read_tokens": 90},
        {**record(100002, inp=10), "cache_read_tokens": 90, "prompt_tokens": 120},
        {**record(100003, inp=200), "cache_read_tokens": 50},
    ]
    state(tmp_path, "jobs", "j", rows)
    cli_pct = build_usage_stats(tmp_path, days=1)["overall"]["cache_hit_pct"]
    cached, prompt, has_cache_data = _cache_totals(rows)
    dashboard_pct = round(cached / prompt * 100, 1) if has_cache_data and prompt else 0.0
    assert cli_pct == dashboard_pct
    assert 0 <= cli_pct <= 100
