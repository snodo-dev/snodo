from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/lint_workflows.py"
spec = importlib.util.spec_from_file_location("lint_workflows", SCRIPT)
lint_workflows = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(lint_workflows)

SAMPLE_WORKFLOW = '''jobs:
  security:
    steps:
      - name: Lint workflows (zizmor)
        run: uvx "zizmor@1.30.0" --format=github .
        env:
          GH_TOKEN: ${{ github.token }}
      - name: Lint workflows (actionlint)
        run: uvx --from "actionlint-py@1.7.12.25" actionlint -shellcheck=
'''


def test_versions_parsed_from_sample_workflow() -> None:
    assert lint_workflows.zizmor_version(SAMPLE_WORKFLOW) == "1.30.0"
    assert lint_workflows.actionlint_version(SAMPLE_WORKFLOW) == "1.7.12.25"


def _run_main(monkeypatch, tmp_path, env, workflow, run):
    ci = tmp_path / ".github/workflows"
    ci.mkdir(parents=True, exist_ok=True)
    (ci / "ci.yml").write_text(workflow, encoding="utf-8")
    monkeypatch.setattr(lint_workflows, "__file__", str(tmp_path / "scripts/lint_workflows.py"))
    monkeypatch.setattr(lint_workflows.os, "environ", env)
    monkeypatch.setattr(lint_workflows.subprocess, "run", run)


def _is_tool(command: list[str], name: str) -> bool:
    return any(name in part for part in command)


def test_both_tools_are_called_with_their_versions(monkeypatch, tmp_path, capsys) -> None:
    token = "secret-token-value"
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    _run_main(monkeypatch, tmp_path, {"GH_TOKEN": token}, SAMPLE_WORKFLOW, run)
    assert lint_workflows.main() == 0
    zizmor_calls = [call for call in calls if _is_tool(call[0], "zizmor")]
    actionlint_calls = [call for call in calls if _is_tool(call[0], "actionlint")]
    assert len(zizmor_calls) == 1
    assert len(actionlint_calls) == 1
    assert zizmor_calls[0][0] == ["uvx", "zizmor@1.30.0", "--format=github", "."]
    assert actionlint_calls[0][0] == [
        "uvx",
        "--from",
        "actionlint-py@1.7.12.25",
        "actionlint",
        "-shellcheck=",
    ]
    assert zizmor_calls[0][1]["env"]["GH_TOKEN"] == token
    assert "GH_TOKEN" not in actionlint_calls[0][1]["env"]
    assert token not in capsys.readouterr().out


def test_offline_fallback_notice_and_status(monkeypatch, tmp_path, capsys) -> None:
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[0] == "gh":
            raise FileNotFoundError
        return subprocess.CompletedProcess(command, 7)

    _run_main(monkeypatch, tmp_path, {}, SAMPLE_WORKFLOW, run)
    assert lint_workflows.main() == 7
    zizmor_calls = [call for call in calls if _is_tool(call, "zizmor")]
    assert zizmor_calls == [["uvx", "zizmor@1.30.0", "--format=github", "--offline", "."]]
    assert "online audits were skipped" in capsys.readouterr().out


def test_gh_token_used_when_environment_token_missing(monkeypatch, tmp_path) -> None:
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if command[0] == "gh":
            return subprocess.CompletedProcess(command, 0, stdout="gh-secret\n")
        return subprocess.CompletedProcess(command, 0)

    _run_main(monkeypatch, tmp_path, {}, SAMPLE_WORKFLOW, run)
    assert lint_workflows.main() == 0
    zizmor_call = next(call for call in calls if _is_tool(call[0], "zizmor"))
    assert zizmor_call[1]["env"]["GH_TOKEN"] == "gh-secret"


def test_missing_zizmor_version_fails(monkeypatch, tmp_path, capsys) -> None:
    run = Mock()
    _run_main(monkeypatch, tmp_path, {}, "jobs: {}\n", run)
    assert lint_workflows.main() != 0
    assert "Could not read zizmor version" in capsys.readouterr().err
    run.assert_not_called()


def test_missing_actionlint_version_fails(monkeypatch, tmp_path, capsys) -> None:
    workflow = '''jobs:
  security:
    steps:
      - name: Lint workflows (zizmor)
        run: uvx "zizmor@1.30.0" --format=github .
''' + "      - name: Other\n        run: true\n"
    run = Mock()
    _run_main(monkeypatch, tmp_path, {}, workflow, run)
    assert lint_workflows.main() != 0
    assert "Could not read actionlint version" in capsys.readouterr().err
    run.assert_not_called()


def test_finding_from_either_tool_fails(monkeypatch, tmp_path) -> None:
    for failing, expected in (("zizmor", 7), ("actionlint", 9)):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[0] == "gh":
                raise FileNotFoundError
            return subprocess.CompletedProcess(command, expected if _is_tool(command, failing) else 0)

        _run_main(monkeypatch, tmp_path, {}, SAMPLE_WORKFLOW, run)
        assert lint_workflows.main() == expected
        assert any(_is_tool(call, "zizmor") for call in calls)
        assert any(_is_tool(call, "actionlint") for call in calls)


def test_both_tools_run_when_first_fails(monkeypatch, tmp_path) -> None:
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[0] == "gh":
            raise FileNotFoundError
        return subprocess.CompletedProcess(command, 7 if _is_tool(command, "zizmor") else 0)

    _run_main(monkeypatch, tmp_path, {}, SAMPLE_WORKFLOW, run)
    assert lint_workflows.main() == 7
    assert any(_is_tool(call, "zizmor") for call in calls)
    assert any(_is_tool(call, "actionlint") for call in calls)


def test_tool_that_cannot_start_is_named_and_fails(monkeypatch, tmp_path, capsys) -> None:
    for missing in ("zizmor", "actionlint"):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[0] == "gh":
                raise FileNotFoundError
            if _is_tool(command, missing):
                raise FileNotFoundError(f"{missing} missing")
            return subprocess.CompletedProcess(command, 0)

        _run_main(monkeypatch, tmp_path, {}, SAMPLE_WORKFLOW, run)
        assert lint_workflows.main() != 0
        captured = capsys.readouterr()
        assert f"Could not run {missing}" in captured.err
        other = "actionlint" if missing == "zizmor" else "zizmor"
        assert any(_is_tool(call, other) for call in calls)


def test_pinned_versions_come_from_the_workflow(monkeypatch, tmp_path) -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    actionlint_pin = lint_workflows.actionlint_version(workflow)
    zizmor_pin = lint_workflows.zizmor_version(workflow)
    assert actionlint_pin is not None
    assert zizmor_pin is not None
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[0] == "gh":
            raise FileNotFoundError
        return subprocess.CompletedProcess(command, 0)

    _run_main(monkeypatch, tmp_path, {}, workflow, run)
    assert lint_workflows.main() == 0
    assert any(f"zizmor@{zizmor_pin}" in call for call in calls)
    assert any(f"actionlint-py@{actionlint_pin}" in call for call in calls)
