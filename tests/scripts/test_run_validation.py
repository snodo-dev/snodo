from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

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


def option(name):
    return args[args.index(name) + 1] if name in args else ""


if args and args[0] == "ready":
    protocol = Path(option("--protocol") or ".snodo/protocol.yml")
    if not protocol.is_file():
        print(json.dumps({"schema": "snodo.ready.v3", "ok": False, "error": "Could not load protocol: .snodo/protocol.yml"}))
        sys.exit(4)
    print(json.dumps({"schema": "snodo.ready.v3", "ok": True}))
    sys.exit(0)

if args and args[0] == "review":
    code = int(os.environ.get("MOCK_REVIEW_EXIT", "0"))
    if code:
        print(os.environ.get("MOCK_REVIEW_ERROR", "Error: no model answered"), file=sys.stderr)
        sys.exit(code)
    output = Path(option("--output"))
    output.write_text(os.environ.get("MOCK_REVIEW_TEXT", "Mock review finding.") + "\\n", encoding="utf-8")
    print("review complete")
    sys.exit(0)

code = int(os.environ.get("MOCK_VALIDATE_EXIT", "0"))
status = {0: "pass", 1: "blocker", 2: "escalate", 3: "validator_error"}.get(code, "internal_error")
print(json.dumps({
    "schema": "snodo.validate.v1",
    "ok": code == 0,
    "status": status,
    "results": [{"validator_id": "mock", "severity": "info" if code == 0 else "blocker", "justification": os.environ.get("MOCK_VALIDATE_JUSTIFICATION", "mock result")}],
}))
sys.exit(code)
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
    mock_env: dict[str, str] | None = None,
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
        "INPUT_MODELS",
        "INPUT_KEY",
        "INPUT_KEY_ENV",
        "INPUT_PR",
        "INPUT_GITHUB_TOKEN",
        "INPUT_REVIEW",
        "INPUT_COMMENT",
        "GITHUB_EVENT_NUMBER",
        "GITHUB_EVENT_PATH",
        "GITHUB_EVENT_NAME",
        "GITHUB_STEP_SUMMARY",
        "GITHUB_OUTPUT",
        "GITHUB_REPOSITORY",
        "GITHUB_API_URL",
        "GITHUB_TOKEN",
        "MOCK_VALIDATE_JUSTIFICATION",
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
    env["INPUT_COMMENT"] = "false"
    if mock_env:
        env.update(mock_env)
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
    assert calls[0][0] == "ready"
    assert calls[1] == [
        "validate",
        "--protocol",
        ".snodo/protocol.yml",
        "--pr",
        "123",
        "--json",
    ]
    assert calls[2][0] == "review"
    assert calls[2][calls[2].index("--pr") + 1] == "123"
    assert outputs == {"verdict": "pass", "status": "0"}
    assert "pass" in summary and "mock" in summary
    assert "Snodo review" in summary


def test_pr_number_input_wins_over_event_file(tmp_path):
    result, _, _, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_PR": "456"},
    )

    assert result.returncode == 0, result.stderr
    assert calls[1][calls[1].index("--pr") + 1] == "456"
    assert calls[2][calls[2].index("--pr") + 1] == "456"
    assert "123" not in calls[1]
    assert "123" not in calls[2]


def test_no_protocol_runs_only_the_review(tmp_path):
    secret = "super-secret-provider-key"
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_KEY": secret},
        with_project=False,
        with_protocol=False,
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["review"]
    assert calls[0][calls[0].index("--pr") + 1] == "123"
    assert "--output" in calls[0]
    assert outputs == {"verdict": "", "status": ""}
    assert "Snodo review" in summary
    assert "Mock review finding." in summary
    assert "Snodo protocol validation" not in summary
    assert secret not in summary


def test_no_protocol_with_project_but_no_file_still_reviews(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        with_project=True,
        with_protocol=False,
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["review"]
    assert outputs == {"verdict": "", "status": ""}
    assert "Snodo protocol validation" not in summary
    assert "Snodo review" in summary
    assert "Mock review finding." in summary


def test_run_without_project_writes_reason_summary_and_outputs(tmp_path):
    secret = "super-secret-provider-key"
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_KEY": secret, "INPUT_MODEL": "mock"},
        with_project=False,
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["review"]
    assert outputs == {"verdict": "", "status": ""}
    assert "Snodo review" in summary
    assert "Mock review finding." in summary
    assert "Snodo protocol validation" not in summary
    assert "snodo init" not in summary
    assert secret not in summary


def test_run_without_protocol_writes_reason_summary_and_outputs(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        with_project=True,
        with_protocol=False,
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["review"]
    assert outputs == {"verdict": "", "status": ""}
    assert "Snodo review" in summary
    assert "Snodo protocol validation" not in summary


def test_protocol_and_review_put_rules_first_then_review(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["ready", "validate", "review"]
    assert summary.index("Snodo protocol validation") < summary.index("Snodo review")
    assert "Mock review finding." in summary
    assert outputs == {"verdict": "pass", "status": "0"}


def test_blocking_rules_exit_one_and_keep_review(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        mock_env={"MOCK_VALIDATE_EXIT": "1"},
    )

    assert result.returncode == 1
    assert [call[0] for call in calls] == ["ready", "validate", "review"]
    assert outputs == {"verdict": "blocker", "status": "1"}
    assert "blocker" in summary
    assert "Mock review finding." in summary


def test_failed_review_with_passing_rules_exits_zero(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        mock_env={
            "MOCK_REVIEW_EXIT": "4",
            "MOCK_REVIEW_ERROR": "Error: No model answered.",
        },
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["ready", "validate", "review"]
    assert outputs == {"verdict": "pass", "status": "0"}
    assert "Snodo protocol validation" in summary
    assert "The review could not be made" in summary
    assert "No model answered" in summary
    assert "The review could not be made: No model answered." in summary
    assert "Error:" not in summary


def test_failed_review_without_protocol_exits_zero(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        with_project=False,
        with_protocol=False,
        mock_env={"MOCK_REVIEW_EXIT": "4", "MOCK_REVIEW_ERROR": "no key for model"},
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["review"]
    assert outputs == {"verdict": "", "status": ""}
    assert "The review could not be made: no key for model" in summary


def test_both_parts_switched_off_runs_only_validation(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_REVIEW": "false", "INPUT_COMMENT": "false"},
    )

    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["ready", "validate"]
    assert outputs == {"verdict": "pass", "status": "0"}
    assert "Snodo protocol validation" in summary
    assert "Snodo review" not in summary


def test_both_parts_switched_off_without_protocol_does_nothing(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        with_project=False,
        with_protocol=False,
        inputs={"INPUT_REVIEW": "false", "INPUT_COMMENT": "false"},
    )

    assert result.returncode == 0, result.stderr
    assert calls == []
    assert outputs == {"verdict": "", "status": ""}
    assert summary == ""


def test_event_without_pull_request_reports_missing_pr(tmp_path):
    result, summary, outputs, calls = _run(
        tmp_path,
        event={"ref": "refs/heads/main"},
    )

    assert result.returncode == 4
    assert calls == []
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
    assert "--model" in calls[2]
    assert calls[2][calls[2].index("--model") + 1] == model
    assert outputs == {"verdict": "pass", "status": "0"}


def test_models_input_drives_review_while_model_stays_for_rules(tmp_path):
    result, _, _, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={
            "INPUT_MODEL": "rules-model",
            "INPUT_MODELS": "alpha, beta, alpha",
        },
    )

    assert result.returncode == 0, result.stderr
    assert calls[1][calls[1].index("--model") + 1] == "rules-model"
    review = calls[2]
    review_models = [
        review[index + 1]
        for index, value in enumerate(review)
        if value == "--model"
    ]
    assert review_models == ["alpha", "beta"]


def test_no_model_option_without_model_input(tmp_path):
    result, _, _, calls = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
    )

    assert result.returncode == 0, result.stderr
    assert "--model" not in calls[1]
    assert "--model" not in calls[2]


def test_secrets_never_reach_summary_or_log(tmp_path):
    secret = "super-secret-provider-key"
    result, summary, _, _ = _run(
        tmp_path,
        event={"pull_request": {"number": 123}},
        inputs={"INPUT_KEY": secret, "INPUT_MODEL": "mock"},
        mock_env={"MOCK_REVIEW_ERROR": f"failed with {secret}"},
    )

    assert result.returncode == 0, result.stderr
    assert secret not in summary
    assert secret not in result.stdout
    assert secret not in result.stderr


def _comment_server():
    state = {"bodies": [], "deny": False, "error": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _send(self, status: int, payload: object) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/user":
                self._send(200, {"login": "snodo-bot"})
                return
            if parsed.path == "/repos/acme/repo/issues/1/comments":
                if state["deny"]:
                    self._send(403, {"message": "Resource not accessible by integration"})
                    return
                self._send(200, [])
                return
            self._send(404, {"message": "Not Found"})

        def do_POST(self):
            if state["deny"]:
                self._send(403, {"message": "Resource not accessible by integration"})
                return
            if state["error"] is not None:
                self._send(*state["error"])
                return
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            state["bodies"].append(data.get("body", ""))
            self._send(201, {"id": 1, "body": data.get("body", "")})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return state, server, thread


def test_comment_has_the_same_text_as_summary(tmp_path):
    state, server, thread = _comment_server()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        result, summary, _, _ = _run(
            tmp_path,
            event={"pull_request": {"number": 1}},
            inputs={
                "INPUT_COMMENT": "true",
                "INPUT_GITHUB_TOKEN": "mock-token",
            },
            mock_env={
                "GITHUB_REPOSITORY": "acme/repo",
                "GITHUB_API_URL": base_url,
            },
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode == 0, result.stderr
    assert len(state["bodies"]) == 1
    body = state["bodies"][0]
    assert body.startswith("<!-- snodo-action-comment -->")
    assert summary.strip() in body
    assert "Snodo protocol validation" in body
    assert "Mock review finding." in body


def test_comment_permission_failure_keeps_summary_and_names_permission(tmp_path):
    state, server, thread = _comment_server()
    state["deny"] = True
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        result, summary, _, _ = _run(
            tmp_path,
            event={"pull_request": {"number": 1}},
            inputs={
                "INPUT_COMMENT": "true",
                "INPUT_GITHUB_TOKEN": "mock-token",
            },
            mock_env={
                "GITHUB_REPOSITORY": "acme/repo",
                "GITHUB_API_URL": base_url,
            },
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode == 0, result.stderr
    assert "Snodo protocol validation" in summary
    assert "Mock review finding." in summary
    assert "pull-requests: write" in summary
    assert "pull-requests: write" in result.stdout


def test_long_comment_is_shortened_while_summary_keeps_the_whole_text(tmp_path):
    state, server, thread = _comment_server()
    base_url = f"http://127.0.0.1:{server.server_port}"
    lines = [f"line {index:04d} " + "x" * 80 for index in range(1000)]
    long_review = "\n".join(lines)
    try:
        result, summary, _, _ = _run(
            tmp_path,
            event={"pull_request": {"number": 1}},
            inputs={
                "INPUT_COMMENT": "true",
                "INPUT_GITHUB_TOKEN": "mock-token",
            },
            mock_env={
                "GITHUB_REPOSITORY": "acme/repo",
                "GITHUB_API_URL": base_url,
                "MOCK_REVIEW_TEXT": long_review,
            },
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode == 0, result.stderr
    assert len(state["bodies"]) == 1
    body = state["bodies"][0]
    assert len(body) <= 65_536
    assert "This comment was shortened" in body
    assert "summary of the run" in body
    assert "line 0000" in body
    assert "line 0999" not in body
    assert "line 0000" in summary
    assert "line 0999" in summary
    assert len(summary) > 65_536


def test_comment_server_error_gives_its_reason_and_no_permission(tmp_path):
    state, server, thread = _comment_server()
    state["error"] = (500, {"message": "Server exploded"})
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        result, summary, _, _ = _run(
            tmp_path,
            event={"pull_request": {"number": 1}},
            inputs={
                "INPUT_COMMENT": "true",
                "INPUT_GITHUB_TOKEN": "mock-token",
            },
            mock_env={
                "GITHUB_REPOSITORY": "acme/repo",
                "GITHUB_API_URL": base_url,
            },
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode == 0, result.stderr
    assert "Snodo protocol validation" in summary
    assert "Server exploded" in result.stdout
    assert "Server exploded" in summary
    assert "pull-requests: write" not in summary
    assert "pull-requests: write" not in result.stdout
    assert "permission" not in summary.lower()


def test_rule_reasons_are_plain_text_in_summary_and_comment(tmp_path):
    state, server, thread = _comment_server()
    base_url = f"http://127.0.0.1:{server.server_port}"
    reason = "@name <b>|x\r\nsecond line"
    try:
        result, summary, _, _ = _run(
            tmp_path,
            event={"pull_request": {"number": 1}},
            inputs={
                "INPUT_COMMENT": "true",
                "INPUT_GITHUB_TOKEN": "mock-token",
            },
            mock_env={
                "GITHUB_REPOSITORY": "acme/repo",
                "GITHUB_API_URL": base_url,
                "MOCK_VALIDATE_JUSTIFICATION": reason,
            },
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode == 0, result.stderr
    assert len(state["bodies"]) == 1
    for text in (summary, state["bodies"][0]):
        assert "@name" not in text
        assert "<b>" not in text
        assert "&lt;b&gt;" in text
        assert "\\|" in text
        assert "\r" not in text
        rows = [line for line in text.splitlines() if line.startswith("| mock |")]
        assert len(rows) == 1
        assert "second line" in rows[0]


def test_comment_without_token_names_permission_and_keeps_review(tmp_path):
    result, summary, _, _ = _run(
        tmp_path,
        event={"pull_request": {"number": 1}},
        inputs={"INPUT_COMMENT": "true"},
        mock_env={"GITHUB_REPOSITORY": "acme/repo"},
    )

    assert result.returncode == 0, result.stderr
    assert "Snodo protocol validation" in summary
    assert "Snodo review" in summary
    assert "pull-requests: write" in summary
    assert "pull-requests: write" in result.stdout
    assert "::notice::" in result.stdout


def test_failed_review_reason_is_safe_in_comment_and_summary(tmp_path):
    state, server, thread = _comment_server()
    secret = "provider-secret-value"
    try:
        result, summary, _, _ = _run(
            tmp_path,
            event={"pull_request": {"number": 1}},
            inputs={"INPUT_COMMENT": "true", "INPUT_GITHUB_TOKEN": "mock-token"},
            mock_env={
                "GITHUB_REPOSITORY": "acme/repo",
                "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}",
                "PROVIDER_API_KEY": secret,
                "MOCK_REVIEW_EXIT": "4",
                "MOCK_REVIEW_ERROR": (
                    "Asking 3 models; deadline 300 s.\n"
                    "model-a started\nmodel-b started\nmodel-c started\n"
                    "model-a 4 s no answer\n"
                    "Error: No model answered. The model model-a could not answer.\n"
                    f"Check {secret} and contact @person <script>."
                ),
            },
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode == 0
    assert len(state["bodies"]) == 1
    assert summary.strip() in state["bodies"][0]
    for text in (summary, state["bodies"][0]):
        assert "Asking 3 models" not in text
        assert "No model answered. The model model-a could not answer." in text
        assert r"Check \*\*\*" in text
        assert secret not in text
        assert "@person" not in text
        assert "<script>" not in text
    assert secret not in result.stderr
