"""Run Snodo validation and publish its structured verdict to GitHub Actions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    protocol = os.environ.get("INPUT_PROTOCOL", ".snodo/protocol.yml")
    mode = os.environ.get("INPUT_MODE", "")
    model = os.environ.get("INPUT_MODEL", "")
    api_key = os.environ.get("INPUT_KEY", "")
    key_env = os.environ.get("INPUT_KEY_ENV", "OPENAI_API_KEY")
    pr_number = os.environ.get("INPUT_PR", "").strip() or _event_pr_number()

    if api_key:
        os.environ[key_env] = api_key
    if os.environ.get("INPUT_GITHUB_TOKEN"):
        os.environ["GITHUB_TOKEN"] = os.environ["INPUT_GITHUB_TOKEN"]

    # Fixed executable/argument structure; input values are separate argv items.
    ready = subprocess.run(  # noqa: S603
        ["snodo", "ready", "--protocol", protocol, "--json"],  # noqa: S607
        text=True,
        capture_output=True,
        check=False,
    )
    if ready.stdout:
        print(ready.stdout, end="")
    if ready.stderr:
        print(ready.stderr, end="", file=sys.stderr)
    if ready.returncode:
        ready_payload = _parse_object(ready.stdout)
        message = _readiness_failure_message(
            ready_payload, ready.stderr, ready.returncode, protocol
        )
        return _fail(message, ready.returncode, ready_payload)

    if not pr_number:
        return _fail(_missing_pull_request_message(), 4)

    command = ["snodo", "validate", "--protocol", protocol, "--pr", pr_number, "--json"]
    if mode:
        command.extend(["--mode", mode])
    if model:
        command.extend(["--model", model])
    result = subprocess.run(command, text=True, capture_output=True, check=False)  # noqa: S603
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)

    payload = _parse_object(result.stdout)
    if not payload:
        payload = {"status": "internal_error", "results": [], "error": result.stderr}
    verdict = str(payload.get("status", "internal_error"))
    _set_output("verdict", verdict)
    _set_output("status", str(result.returncode))
    _write_summary(payload, result.returncode)
    return result.returncode


def _parse_object(text: str) -> dict:
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _event_pr_number() -> str:
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not event_path:
        return ""
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ""
    if not isinstance(event, dict):
        return ""
    pull_request = event.get("pull_request")
    if not isinstance(pull_request, dict):
        return ""
    number = pull_request.get("number")
    if isinstance(number, bool):
        return ""
    if isinstance(number, int) and number > 0:
        return str(number)
    if isinstance(number, str) and number.strip():
        return number.strip()
    return ""


def _readiness_failure_message(
    payload: dict, stderr: str, code: int, protocol: str
) -> str:
    detail = str(payload.get("error") or "").strip() or stderr.strip()
    first_line = next((line.strip() for line in detail.splitlines() if line.strip()), "")
    reason = first_line.rstrip().rstrip(".") or f"`snodo ready` exited with code {code}"
    lowered = reason.lower()
    if "not inside a snodo project" in lowered or "not inside a project" in lowered:
        return (
            "Snodo could not check this pull request because no `.snodo` project folder "
            f"was found in the workspace ({reason}). Run `snodo init --template solo` "
            "and commit `.snodo/protocol.yml`, or set the `protocol` input to your "
            "protocol file, then re-run the workflow."
        )
    if "could not load protocol" in lowered or (
        "protocol" in lowered
        and any(word in lowered for word in ("missing", "not found", "no such file"))
    ):
        return (
            f"Snodo could not check this pull request because the protocol file `{protocol}` "
            f"could not be loaded ({reason}). Run `snodo init --template solo` to create "
            "`.snodo/protocol.yml` or set the `protocol` input to your protocol file, then "
            "re-run the workflow."
        )
    return (
        f"Snodo could not check this pull request because `snodo ready` failed ({reason}). "
        "Fix the readiness problem (or run `snodo init --template solo` if the project "
        "is not initialized) and re-run the workflow."
    )


def _missing_pull_request_message() -> str:
    return (
        "No pull request number was found because the event payload has no "
        "`pull_request.number` and the `pr-number` input is empty. Run this action on "
        "a `pull_request` event or set `pr-number` to the pull request number."
    )


def _fail(message: str, code: int, payload: dict | None = None) -> int:
    message = _redact(message)
    failure_payload = dict(payload) if isinstance(payload, dict) else {}
    failure_payload["status"] = "internal_error"
    failure_payload["results"] = []
    failure_payload["error"] = message
    print(f"::error::{message}")
    _set_output("verdict", "internal_error")
    _set_output("status", str(code))
    _write_summary(failure_payload, code)
    return code


def _set_output(name: str, value: str) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(f"{name}={value}\n")


def _redact(text: str) -> str:
    for name in ("INPUT_KEY", "INPUT_GITHUB_TOKEN", "GITHUB_TOKEN"):
        secret = os.environ.get(name, "")
        if secret:
            text = text.replace(secret, "***")
    return text


def _write_summary(payload: dict, code: int) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    verdict = payload.get("status", "internal_error")
    lines = ["## Snodo protocol validation", "", f"**Verdict:** `{verdict}`", ""]
    if payload.get("error"):
        lines.extend([f"**Error:** {payload['error']}", ""])
    results = payload.get("results") or []
    if results:
        lines.extend(["| Validator | Severity | Justification |", "|---|---|---|"])
        for item in results:
            validator = str(item.get("validator_id", "")).replace("|", "\\|")
            severity = str(item.get("severity", "")).replace("|", "\\|")
            justification = str(item.get("justification", "")).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {validator} | {severity} | {justification} |")
    lines.extend(["", f"Validation exit code: `{code}`", ""])
    with Path(summary).open("a", encoding="utf-8") as stream:
        stream.write(_redact("\n".join(lines)))


if __name__ == "__main__":
    raise SystemExit(main())
