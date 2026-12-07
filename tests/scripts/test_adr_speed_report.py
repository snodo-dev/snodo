import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "adr_speed_report.py"
spec = importlib.util.spec_from_file_location("adr_speed_report", SCRIPT)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def _record(t, *, role="validator:adr", job="j", task="t", provider="p", model="m", inp=100, out=10, duration=1000):
    return {"timestamp": t, "role": role, "job_id": job, "task_id": task, "provider": provider, "served_model": model, "input_tokens": inp, "output_tokens": out, "cache_read_tokens": 50, "duration_ms": duration}


def _state(root, kind, name, usage):
    path = root / ".snodo" / kind / name
    path.mkdir(parents=True)
    (path / "state.json").write_text(json.dumps({"usage": usage}))


def test_deduplication_split_stats_and_model_table(tmp_path):
    calls = [_record(i * 301, inp=10 + i, duration=1000 * (i + 1)) for i in range(4)]
    _state(tmp_path, "jobs", "j", calls)
    _state(tmp_path, "tasks", "t", calls[:1])
    records = report.load_records(tmp_path)
    assert len(records) == 4
    selected, groups = report.analyze(records)
    assert len(groups) == 4
    # Four single-call validations: median and nearest-rank p90 are both checked.
    assert report._median([len(g) for g in groups]) == 1
    assert report._percentile([len(g) for g in groups], .9) == 1
    text = report.render(selected, groups, "validator:adr")
    assert "Overall" in text and "By provider and served model" in text
    assert "p | m | 4 | 4 | 1" in text


def test_gap_is_only_split_when_over_300_seconds():
    records = [_record(0), _record(300), _record(601)]
    for r in records:
        r["_timestamp"] = float(r["timestamp"])
    _, groups = report.analyze(records)
    assert [len(g) for g in groups] == [2, 1]


def test_role_days_filters_and_empty_case():
    records = [_record(0), _record(100000), _record(100000, role="coder")]
    for r in records:
        r["_timestamp"] = float(r["timestamp"])
    selected, groups = report.analyze(records, days=1)
    assert len(selected) == 1 and len(groups) == 1
    assert report.render([], [], "validator:adr").startswith("No usage records")


def test_median_and_p90_values():
    assert report._median([1, 2, 3, 4]) == 2.5
    assert report._percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], .9) == 9
