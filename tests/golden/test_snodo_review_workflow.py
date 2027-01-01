"""Contract for this repository's advisory Snodo review workflow."""

import os
import re
import subprocess
from pathlib import Path

import yaml

from snodo.infrastructure.config import load_llm_config

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/snodo-review.yml"


def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def test_triggers_permissions_and_concurrency():
    data = workflow()
    # PyYAML interprets the YAML 1.1 key "on" as True.
    events = data[True]
    assert data["name"] == "Snodo review"
    assert set(events) == {"pull_request", "workflow_dispatch"}
    assert events["pull_request"]["types"] == ["opened", "reopened", "ready_for_review"]
    assert events["workflow_dispatch"]["inputs"]["pr_number"]["required"] is True
    assert data["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert data["concurrency"]["cancel-in-progress"] is True
    assert "github.event.pull_request.number || inputs.pr_number" in data["concurrency"]["group"]
    job = data["jobs"]["review"]
    assert "github.event_name == 'workflow_dispatch'" in job["if"]
    assert "!github.event.pull_request.draft" in job["if"]
    assert "github.event.pull_request.head.repo.full_name == github.repository" in job["if"]
    assert "github.event.pull_request.user.login != 'dependabot[bot]'" in job["if"]
    resolve = job["steps"][0]
    assert '.head.repo.full_name' in resolve["run"]
    assert '.draft' in resolve["run"]
    assert '${{' not in resolve["run"]


def test_action_checkout_and_secrets():
    text = WORKFLOW.read_text()
    steps = workflow()["jobs"]["review"]["steps"]
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"] == {"persist-credentials": False, "fetch-depth": 0}
    action = steps[-1]
    assert action["uses"] == "snodo-dev/snodo@a466a229d007236416ee6e0d7ac876221009e715"
    assert "# v0.47.0" in text
    assert action["with"]["pr-number"] == "${{ steps.pr.outputs.number }}"
    assert not (ROOT / action["with"]["protocol"]).exists()
    assert "private server" in text
    assert "model" not in action["with"] and "models" not in action["with"]
    names = {"OCGO_API_KEY"}
    assert set(action["env"]) == names
    assert set(re.findall(r"secrets\.([A-Z0-9_]+)", text)) == names
    assert all(action["env"][name] == "${{ secrets." + name + " }}" for name in names)
    assert all('${{' not in step.get('run', '') for step in steps)


def test_config_step_writes_readable_private_config(tmp_path):
    steps = workflow()["jobs"]["review"]["steps"]
    config_step = next(step for step in steps if step.get("name") == "Configure snodo")
    result = subprocess.run(
        ["bash", "-e", "-c", config_step["run"]], cwd=ROOT,
        env={**os.environ, "HOME": str(tmp_path)}, capture_output=True, text=True, check=True,
    )
    config = tmp_path / ".snodo/config.yml"
    assert config.stat().st_mode & 0o777 == 0o600
    assert config.parent.stat().st_mode & 0o777 == 0o700
    assert result.stdout == result.stderr == ""
    assert load_llm_config(str(config.parent)).recon.models == [
        "ocgo1/deepseek-v4.1-flash", "ocgo1/qwen3.8-flash", "ocgo1/mimo-v2.6-flash",
    ]
    data = yaml.safe_load(config.read_text())
    assert "cloud" not in data
    assert {name: value["api_key_env"] for name, value in data["providers"].items()} == {
        "ocgo1": "OCGO_API_KEY",
    }
    assert data["providers"]["ocgo1"] == {
        "api_key_env": "OCGO_API_KEY",
        "base_url": "https://opencode.ai/zen/go/v1",
        "litellm_provider": "openai",
        "extra_headers": {"x-opencode-session": "{task_id}"},
    }
