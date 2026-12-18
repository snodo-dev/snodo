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
