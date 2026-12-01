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
