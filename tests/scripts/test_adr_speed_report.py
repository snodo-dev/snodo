import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "adr_speed_report.py"
spec = importlib.util.spec_from_file_location("adr_speed_report", SCRIPT)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def _record(t, *, role="validator:adr", job="j", task="t", provider="p", model="m", inp=100, out=10, duration=1000):
    return {
        "timestamp": t,
        "role": role,
        "job_id": job,
        "task_id": task,
        "provider": provider,
        "served_model": model,
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_tokens": 50,
        "duration_ms": duration,
    }


def _state(root, kind, name, usage):
    path = root / ".snodo" / kind / name
    path.mkdir(parents=True)
    (path / "state.json").write_text(json.dumps({"usage": usage}))


def test_main_renders_deduplicated_validation_stats_and_route_names(tmp_path, capsys):
    calls = [_record(i * 301, inp=10 + i, duration=1000 * (i + 1)) for i in range(4)]
    calls += [_record("not-a-timestamp"), _record(1204, role="coder")]
    _state(tmp_path, "jobs", "j", calls)
    _state(tmp_path, "tasks", "t", calls[:1])

    assert report.main(["--root", str(tmp_path), "--days", "14", "--role", "validator:adr"]) == 0

    output = capsys.readouterr().out
    assert "p/m" in output
    assert "Validations" in output
    assert any(line.strip().endswith("4") and line.strip().startswith("Calls") for line in output.splitlines())
    assert any(line.strip().endswith("4") and line.strip().startswith("Validations") for line in output.splitlines())
    assert "Turns median / p90" in output


def test_main_json_reports_aggregated_stats(tmp_path, capsys):
    _state(tmp_path, "jobs", "j", [_record(0), _record(301)])

    assert report.main(["--root", str(tmp_path), "--json", "--days", "1"]) == 0

    stats = json.loads(capsys.readouterr().out)
    assert stats["overall"]["calls"] == 2
    assert stats["validations"]["count"] == 2
    assert stats["routes"][0]["provider"] == "p"


def test_main_empty_project_prints_friendly_sentence(tmp_path, capsys):
    assert report.main(["--root", str(tmp_path)]) == 0

    assert "No usage records matched validator:adr" in capsys.readouterr().out


def test_gap_is_only_split_when_over_300_seconds(tmp_path, capsys):
    _state(tmp_path, "jobs", "j", [_record(0), _record(300, inp=101), _record(601, inp=102)])

    assert report.main(["--root", str(tmp_path), "--json"]) == 0

    stats = json.loads(capsys.readouterr().out)
    assert stats["validations"]["count"] == 2
    assert stats["validations"]["turns_median"] == 1.5


def test_role_days_filters_and_empty_case(tmp_path, capsys):
    _state(tmp_path, "jobs", "j", [
        _record(0),
        _record(100000, inp=101),
        _record(100000, role="coder", inp=102),
    ])

    assert report.main(["--root", str(tmp_path), "--days", "1", "--role", "validator:adr", "--json"]) == 0

    stats = json.loads(capsys.readouterr().out)
    assert stats["overall"]["calls"] == 1
    assert stats["role"] == "validator:adr"
    assert stats["window_days"] == 1


def test_median_and_p90_values(tmp_path, capsys):
    _state(tmp_path, "jobs", "j", [_record(i * 301, inp=100 + i) for i in range(10)])

    assert report.main(["--root", str(tmp_path), "--json"]) == 0

    validations = json.loads(capsys.readouterr().out)["validations"]
    assert validations["turns_median"] == 1
    assert validations["turns_p90"] == 1
