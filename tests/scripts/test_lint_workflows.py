from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from unittest.mock import Mock

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/lint_workflows.py"
spec = importlib.util.spec_from_file_location("lint_workflows", SCRIPT)
lint_workflows = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(lint_workflows)


def test_version_parsed_from_sample_workflow() -> None:
    workflow = '''jobs:\n  lint:\n    steps:\n      - name: Lint workflows (zizmor)\n        run: uvx "zizmor@1.30.0" --format=github .\n'''
    assert lint_workflows.zizmor_version(workflow) == "1.30.0"


def _run_main(monkeypatch, tmp_path, env, workflow, run):
    ci = tmp_path / ".github/workflows"
    ci.mkdir(parents=True)
    (ci / "ci.yml").write_text(workflow, encoding="utf-8")
    monkeypatch.setattr(lint_workflows, "__file__", str(tmp_path / "scripts/lint_workflows.py"))
    monkeypatch.setattr(lint_workflows.os, "environ", env)
    monkeypatch.setattr(lint_workflows.subprocess, "run", run)


def test_environment_token_is_passed_without_output(monkeypatch, tmp_path, capsys) -> None:
    token = "secret-token-value"
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)
    _run_main(monkeypatch, tmp_path, {"GH_TOKEN": token}, '- name: Lint workflows (zizmor)\n  run: uvx "zizmor@1.2.3" --format=github .\n', run)
    assert lint_workflows.main() == 0
    assert calls[0][0] == ["uvx", "zizmor@1.2.3", "--format=github", "."]
    assert calls[0][1]["env"]["GH_TOKEN"] == token
    assert token not in capsys.readouterr().out


def test_offline_fallback_notice_and_status(monkeypatch, tmp_path, capsys) -> None:
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if command[0] == "gh":
            raise FileNotFoundError
        return subprocess.CompletedProcess(command, 7)
    _run_main(monkeypatch, tmp_path, {}, '- name: Lint workflows (zizmor)\n  run: uvx "zizmor@1.2.3" --format=github .\n', run)
    assert lint_workflows.main() == 7
    assert calls[-1] == ["uvx", "zizmor@1.2.3", "--format=github", "--offline", "."]
    assert "online audits were skipped" in capsys.readouterr().out


def test_gh_token_used_when_environment_token_missing(monkeypatch, tmp_path) -> None:
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="gh-secret\n") if command[0] == "gh" else subprocess.CompletedProcess(command, 0)
    _run_main(monkeypatch, tmp_path, {}, '- name: Lint workflows (zizmor)\n  run: uvx "zizmor@1.2.3" --format=github .\n', run)
    assert lint_workflows.main() == 0
    assert calls[1][1]["env"]["GH_TOKEN"] == "gh-secret"


def test_missing_version_fails(monkeypatch, tmp_path, capsys) -> None:
    run = Mock()
    _run_main(monkeypatch, tmp_path, {}, "jobs: {}\n", run)
    assert lint_workflows.main() != 0
    assert "Could not read zizmor version" in capsys.readouterr().err
    run.assert_not_called()
