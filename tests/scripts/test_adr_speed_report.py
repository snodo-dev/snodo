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
