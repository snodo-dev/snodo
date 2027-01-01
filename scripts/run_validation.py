"""Run the Snodo review and protocol validation and publish one PR comment."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

MARKER = "<!-- snodo-action-comment -->"
PERMISSION = "pull-requests: write"

_TILDE_FENCE_RE = re.compile(r"~{3,}")
_TICK_RE = re.compile(r"`+")


def _plain_text(value: object) -> str:
    """Make untrusted text safe to put in one Markdown table cell."""
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"[\x00-\x1f\x7f\s]+", " ", text).strip()
    text = text.replace("|", "\\|")
    text = _TICK_RE.sub(lambda match: "\\`" * len(match.group(0)), text)
    text = _TILDE_FENCE_RE.sub(
        lambda match: "\\~" * len(match.group(0)), text
    )
    # A zero-width space after @ keeps the visible word but breaks a mention.
    text = text.replace("@", "@\u200b")
    return text


def main() -> int:
    protocol = os.environ.get("INPUT_PROTOCOL", ".snodo/protocol.yml")
    mode = os.environ.get("INPUT_MODE", "")
    model = os.environ.get("INPUT_MODEL", "")
    models_raw = os.environ.get("INPUT_MODELS", "")
    review_enabled = _enabled("INPUT_REVIEW", default=True)
    comment_enabled = _enabled("INPUT_COMMENT", default=True)
    api_key = os.environ.get("INPUT_KEY", "")
    key_env = os.environ.get("INPUT_KEY_ENV", "OPENAI_API_KEY")
    pr_number = os.environ.get("INPUT_PR", "").strip() or _event_pr_number()

    if api_key:
        os.environ[key_env] = api_key
    if os.environ.get("INPUT_GITHUB_TOKEN"):
        os.environ["GITHUB_TOKEN"] = os.environ["INPUT_GITHUB_TOKEN"]

    if not pr_number:
        return _fail(_missing_pull_request_message(), 4)

    has_protocol = Path(protocol).is_file()
    validate_code: int | None = None
    rules_section = ""
    if has_protocol:
        ready = _run_ready(protocol)
        if ready.returncode:
            ready_payload = _parse_object(ready.stdout)
            message = _readiness_failure_message(
                ready_payload, ready.stderr, ready.returncode, protocol
            )
            validate_code = ready.returncode
            failure_payload = {
                "status": "internal_error",
                "results": [],
                "error": _redact(message),
            }
            rules_section = _render_rules_section(failure_payload, validate_code)
            _set_output("verdict", "internal_error")
            _set_output("status", str(validate_code))
            print(f"::error::{_redact(message)}")
        else:
            validate_code, rules_section = _run_validate(
                protocol=protocol,
                mode=mode,
                model=model,
                pr_number=pr_number,
            )
    else:
        _set_output("verdict", "")
        _set_output("status", "")

    review_section = ""
    if review_enabled:
        review_section = _run_review(
            pr_number=pr_number,
            models=_review_models(models_raw, model),
        )

    body = _compose_body(rules_section, review_section)
    _write_summary_text(body)

    token_available = bool(
        os.environ.get("GITHUB_TOKEN") or os.environ.get("INPUT_GITHUB_TOKEN")
    )
    repository_available = bool(os.environ.get("GITHUB_REPOSITORY", "").strip())
    if comment_enabled and body.strip():
        if token_available and repository_available:
            _maybe_post_comment(pr_number, body)
        else:
            _notify_comment_failure(print_notice=True)

    if validate_code is None:
        return 0
    return validate_code


def _enabled(name: str, *, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _review_models(models_raw: str, fallback: str) -> list[str]:
    models: list[str] = []
    for item in models_raw.split(","):
        value = item.strip()
        if value and value not in models:
            models.append(value)
    if not models and fallback.strip():
        models.append(fallback.strip())
    return models


def _run_ready(protocol: str) -> subprocess.CompletedProcess[str]:
    # Fixed executable/argument structure; input values are separate argv items.
    ready = subprocess.run(  # noqa: S603
        ["snodo", "ready", "--protocol", protocol, "--json"],  # noqa: S607
        text=True,
        capture_output=True,
        check=False,
    )
    if ready.stdout:
        print(_redact(ready.stdout), end="")
    if ready.stderr:
        print(_redact(ready.stderr), end="", file=sys.stderr)
    return ready


def _run_validate(
    *, protocol: str, mode: str, model: str, pr_number: str
) -> tuple[int, str]:
    command = ["snodo", "validate", "--protocol", protocol, "--pr", pr_number, "--json"]
    if mode:
        command.extend(["--mode", mode])
    if model:
        command.extend(["--model", model])
    result = subprocess.run(command, text=True, capture_output=True, check=False)  # noqa: S603
    if result.stdout:
        print(_redact(result.stdout), end="")
    if result.stderr:
        print(_redact(result.stderr), end="", file=sys.stderr)

    payload = _parse_object(result.stdout)
    if not payload:
        payload = {"status": "internal_error", "results": [], "error": result.stderr}
    verdict = str(payload.get("status", "internal_error"))
    _set_output("verdict", verdict)
    _set_output("status", str(result.returncode))
    return result.returncode, _render_rules_section(payload, result.returncode)


def _render_rules_section(payload: dict, code: int) -> str:
    verdict = payload.get("status", "internal_error")
    lines = ["## Snodo protocol validation", "", f"**Verdict:** `{verdict}`", ""]
    if payload.get("error"):
        lines.extend([f"**Error:** {payload['error']}", ""])
    results = payload.get("results") or []
    if results:
        lines.extend(["| Validator | Severity | Justification |", "|---|---|---|"])
        for item in results:
            if not isinstance(item, dict):
                continue
            validator = _plain_text(item.get("validator_id", ""))
            severity = _plain_text(item.get("severity", ""))
            justification = _plain_text(item.get("justification", ""))
            lines.append(f"| {validator} | {severity} | {justification} |")
    lines.extend(["", f"Validation exit code: `{code}`"])
    return "\n".join(lines)


def _run_review(*, pr_number: str, models: list[str]) -> str:
    with tempfile.TemporaryDirectory(prefix="snodo-review-") as directory:
        output_path = Path(directory) / "review.md"
        command = [
            "snodo",
            "review",
            "--pr",
            pr_number,
            "--output",
            str(output_path),
        ]
        for model in models:
            command.extend(["--model", model])
        result = subprocess.run(command, text=True, capture_output=True, check=False)  # noqa: S603
        if result.stdout:
            print(_redact(result.stdout), end="")
        if result.stderr:
            print(_redact(result.stderr), end="", file=sys.stderr)
        if result.returncode == 0 and output_path.is_file():
            try:
                markdown = output_path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError as exc:
                return _review_failure(f"the report could not be read: {exc}")
            if markdown:
                return _redact(f"## Snodo review\n\n{markdown}")
            return _review_failure("the review command wrote an empty report")
        reason = _review_reason(result)
        return _review_failure(reason)


def _review_reason(result: subprocess.CompletedProcess[str]) -> str:
    streams = (result.stderr or "", result.stdout or "")
    for detail in streams:
        errors = list(re.finditer(r"(?im)^[ \t]*Error:[ \t]*", detail))
        if errors:
            reason = detail[errors[-1].end():].strip()
            if reason:
                return reason
    detail = next((stream for stream in streams if stream.strip()), "")
    last = next((line.strip() for line in reversed(detail.splitlines()) if line.strip()), "")
    if last:
        return last
    return f"`snodo review` exited with code {result.returncode}"


def _review_failure(reason: str) -> str:
    reason = _redact(str(reason).strip()).replace("\\", "\\\\")
    reason = _plain_text(reason) or "no reason was given"
    # Escape remaining Markdown syntax so command output cannot create links,
    # headings or other markup in the comment or summary.
    reason = re.sub(r"([*_\[\]()!#])", r"\\\1", reason)
    punctuation = "" if reason.endswith((".", "!", "?")) else "."
    return f"## Snodo review\n\nThe review could not be made: {reason}{punctuation}"



def _compose_body(rules_section: str, review_section: str) -> str:
    sections = [section.strip() for section in (rules_section, review_section) if section.strip()]
    if not sections:
        return ""
    return "\n\n".join(sections) + "\n"


def _maybe_post_comment(pr_number: str, body: str) -> None:
    script = Path(__file__).with_name("pull_request_comment.py")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    with tempfile.TemporaryDirectory(prefix="snodo-comment-") as directory:
        body_path = Path(directory) / "comment.md"
        body_path.write_text(body, encoding="utf-8")
        command = [
            sys.executable,
            str(script),
            "--pr",
            pr_number,
            "--repo",
            repository,
            "--body-file",
            str(body_path),
        ]
        result = subprocess.run(command, text=True, capture_output=True, check=False)  # noqa: S603
    stdout = _redact(result.stdout)
    stderr = _redact(result.stderr)
    if stdout:
        print(stdout, end="")
    if stderr:
        print(stderr, end="", file=sys.stderr)
    if result.returncode != 0:
        notice = _notice_from(stdout)
        if notice:
            _append_summary_notice(f"> **Notice:** {notice}\n")
        else:
            reason = next(
                (line.strip() for line in stderr.splitlines() if line.strip()),
                "",
            )
            reason = reason.removeprefix("snodo:").strip() or "the comment could not be written"
            notice = f"Could not write the pull request comment: {reason}"
            print(f"::notice::{notice}")
            _append_summary_notice(f"> **Notice:** {notice}\n")


def _notice_from(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("::notice::"):
            return line[len("::notice::") :].strip()
    return ""


def _notify_comment_failure(*, print_notice: bool) -> None:
    notice = (
        "Could not write the pull request comment. Grant the workflow "
        f"`{PERMISSION}` permission (or set the `comment` input to false)."
    )
    if print_notice:
        print(f"::notice::{notice}")
    _append_summary_notice(f"> **Notice:** {notice}\n")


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
    _write_summary_text(_render_rules_section(failure_payload, code) + "\n")
    return code


def _set_output(name: str, value: str) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(f"{name}={value}\n")


def _secret_values() -> list[str]:
    values: set[str] = set()
    for name in ("INPUT_KEY", "INPUT_GITHUB_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(name, "")
        if value:
            values.add(value)
    key_env = os.environ.get("INPUT_KEY_ENV", "")
    if key_env:
        value = os.environ.get(key_env, "")
        if value:
            values.add(value)
    for name, value in os.environ.items():
        upper = name.upper()
        if not value or len(value) < 4:
            continue
        if upper.endswith(("_KEY", "_TOKEN", "_SECRET")):
            values.add(value)
    return sorted(values, key=len, reverse=True)


def _redact(text: str) -> str:
    for secret in _secret_values():
        text = text.replace(secret, "***")
    return text


def _write_summary_text(text: str) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    content = _redact(text)
    if content and not content.endswith("\n"):
        content += "\n"
    with Path(summary).open("a", encoding="utf-8") as stream:
        stream.write(content)


def _append_summary_notice(text: str) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    content = _redact(text)
    with Path(summary).open("a", encoding="utf-8") as stream:
        stream.write("\n" + content)


if __name__ == "__main__":
    raise SystemExit(main())
