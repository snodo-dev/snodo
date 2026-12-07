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
