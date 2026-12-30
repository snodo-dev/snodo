from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "run_validation.py"

MOCK_SNODO = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with Path(os.environ["MOCK_SNODO_LOG"]).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(args) + "\\n")

if args and args[0] == "ready":
    protocol = Path.cwd() / ".snodo" / "protocol.yml"
    if not (Path.cwd() / ".snodo").is_dir():
        print(json.dumps({"schema": "snodo.ready.v3", "ok": False, "error": "Not inside a snodo project."}))
        sys.exit(4)
    if not protocol.is_file():
        print(json.dumps({"schema": "snodo.ready.v3", "ok": False, "error": "Could not load protocol: .snodo/protocol.yml"}))
        sys.exit(4)
    print(json.dumps({"schema": "snodo.ready.v3", "ok": True}))
    sys.exit(0)

print(json.dumps({
    "schema": "snodo.validate.v1",
    "ok": True,
    "status": "pass",
    "results": [{"validator_id": "mock", "severity": "info", "justification": "mock pass"}],
}))
sys.exit(0)
"""


def _outputs(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        values[name] = value
    return values


def _invocations(path: Path) -> list[list[str]]:
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _run(
    tmp_path: Path,
    *,
    event: dict | None = None,
    inputs: dict[str, str] | None = None,
    with_project: bool = True,
    with_protocol: bool = True,
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    executable = bin_dir / "snodo"
    executable.write_text(MOCK_SNODO, encoding="utf-8")
    executable.chmod(0o755)

    if with_project:
        (tmp_path / ".snodo").mkdir(exist_ok=True)
    if with_project and with_protocol:
        protocol = tmp_path / ".snodo" / "protocol.yml"
        protocol.parent.mkdir(exist_ok=True)
        protocol.write_text("protocol_id: test\n", encoding="utf-8")

    summary_path = tmp_path / "summary.md"
    output_path = tmp_path / "outputs.txt"
    log_path = tmp_path / "snodo.log"
    env = os.environ.copy()
    for name in (
        "INPUT_PROTOCOL",
        "INPUT_MODE",
        "INPUT_MODEL",
        "INPUT_KEY",
        "INPUT_KEY_ENV",
        "INPUT_PR",
        "INPUT_GITHUB_TOKEN",
        "GITHUB_EVENT_NUMBER",
        "GITHUB_EVENT_PATH",
        "GITHUB_EVENT_NAME",
        "GITHUB_STEP_SUMMARY",
        "GITHUB_OUTPUT",
    ):
        env.pop(name, None)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["MOCK_SNODO_LOG"] = str(log_path)
    env["GITHUB_STEP_SUMMARY"] = str(summary_path)
    env["GITHUB_OUTPUT"] = str(output_path)
    if event is not None:
        event_path = tmp_path / "event.json"
        event_path.write_text(json.dumps(event), encoding="utf-8")
        env["GITHUB_EVENT_PATH"] = str(event_path)
    if inputs:
        env.update(inputs)

    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    summary = summary_path.read_text(encoding="utf-8") if summary_path.is_file() else ""
    return result, summary, _outputs(output_path), _invocations(log_path)


def test_reads_pr_number_from_pull_request_event_file(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"number": 999, "pull_request": {"number": 123}},
    )

    assert result.returncode == 0, result.stderr
    assert calls[1] == [
        "validate",
        "--protocol",
        ".snodo/protocol.yml",
        "--pr",
        "123",
        "--json",
    ]
    assert outputs == {"verdict": "pass", "status": "0"}
    assert "pass" in summary and "mock" in summary


def test_pr_number_input_wins_over_event_file(tmp_path):
    result, _, _, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_PR": "456"},
    )

    assert result.returncode == 0, result.stderr
    assert calls[1][calls[1].index("--pr") + 1] == "456"
    assert "123" not in calls[1]


def test_run_without_project_writes_reason_summary_and_outputs(tmp_path):
    secret = "super-secret-provider-key"
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_KEY": secret},
        with_project=False,
    )

    assert result.returncode == 4
    assert [call[0] for call in calls] == ["ready"]
    assert outputs == {"verdict": "internal_error", "status": "4"}
    assert "Not inside a snodo project" in summary
    assert "snodo init" in summary
    assert secret not in summary


def test_run_without_protocol_writes_reason_summary_and_outputs(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        with_project=True,
        with_protocol=False,
    )

    assert result.returncode == 4
    assert [call[0] for call in calls] == ["ready"]
    assert outputs == {"verdict": "internal_error", "status": "4"}
    assert "protocol" in summary.lower()
    assert "snodo init" in summary


def test_event_without_pull_request_reports_missing_pr(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"ref": "refs/heads/main"},
    )

    assert result.returncode == 4
    assert [call[0] for call in calls] == ["ready"]
    assert outputs == {"verdict": "internal_error", "status": "4"}
    assert "pull_request.number" in summary
    assert "pr-number" in summary

def test_model_input_is_passed_to_validate(tmp_path):
    model = "openrouter/openai/gpt-4o-mini"
    result, _, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_MODEL": model},
    )

    assert result.returncode == 0, result.stderr
    assert "--model" in calls[1]
    assert calls[1][calls[1].index("--model") + 1] == model
    assert outputs == {"verdict": "pass", "status": "0"}


def test_no_model_option_without_model_input(tmp_path):
    result, _, _, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
    )

    assert result.returncode == 0, result.stderr
    assert "--model" not in calls[1]
