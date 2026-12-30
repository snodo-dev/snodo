from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ACTION_FILE = REPO_ROOT / "action.yml"
PYPROJECT_FILE = REPO_ROOT / "pyproject.toml"
README_FILE = REPO_ROOT / "action" / "README.md"
COMMIT_PIN = re.compile(r"^[0-9a-f]{40}$")


def _action() -> dict:
    return yaml.safe_load(ACTION_FILE.read_text(encoding="utf-8"))


def _steps(action: dict) -> list[dict]:
    return action["runs"]["steps"]


def _install_step(action: dict) -> dict:
    return next(step for step in _steps(action) if step.get("id") == "install")


def test_installed_version_comes_from_adjacent_pyproject():
    action = _action()
    install = _install_step(action)

    assert "snodo-version" in action["inputs"]
    assert install["env"]["INPUT_SNODO_VERSION"] == "${{ inputs.snodo-version }}"
    assert "pyproject.toml" in install["run"]
    assert "tomllib" in install["run"]
    assert '["project"]["version"]' in install["run"]
    assert "snodo==${version}" in install["run"]

    version = tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8"))["project"]["version"]
    assert version


def test_snodo_version_input_changes_installed_version():
    action = _action()
    install = _install_step(action)
    run = install["run"]

    assert 'requested="${INPUT_SNODO_VERSION:-}"' in run
    assert 'elif [ "${requested}" = "latest" ]' in run
    assert 'spec="snodo"' in run
    assert 'spec="snodo==${requested}"' in run


def test_inputs_reach_shell_commands_only_through_environment():
    action = _action()
    input_expression = re.compile(r"\$\{\{\s*inputs\.")

    for step in _steps(action):
        run = step.get("run")
        if not run:
            continue
        assert not input_expression.search(run), step.get("name")

    install_env = _install_step(action)["env"]
    assert install_env["INPUT_SNODO_VERSION"] == "${{ inputs.snodo-version }}"

    validate = next(step for step in _steps(action) if step.get("id") == "validate")
    assert validate["env"]["INPUT_MODEL"] == "${{ inputs.model }}"
    assert validate["env"]["INPUT_PROTOCOL"] == "${{ inputs.protocol }}"
    assert not input_expression.search(validate["run"])


def test_actions_from_others_are_pinned_to_commits():
    action = _action()
    remote_actions = []

    for step in _steps(action):
        uses = step.get("uses")
        if not uses:
            continue
        name, _, ref = uses.partition("@")
        if name.startswith("./") or name.startswith("docker://"):
            continue
        assert COMMIT_PIN.fullmatch(ref), uses
        remote_actions.append(name)

    assert "actions/setup-python" in remote_actions


def test_python_setup_matches_requires_python_without_changing_caller():
    action = _action()
    pyproject = tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8"))
    match = re.search(r">=\s*(\d+)\.(\d+)", pyproject["project"]["requires-python"])
    assert match is not None
    required = (int(match.group(1)), int(match.group(2)))

    setup = next(
        step
        for step in _steps(action)
        if step.get("uses", "").startswith("actions/setup-python@")
    )
    configured = setup["with"]["python-version"]
    assert tuple(int(part) for part in str(configured).split(".")[:2]) >= required
    assert setup["with"]["update-environment"] is False


def test_readme_documents_inputs_and_both_provider_examples():
    readme = README_FILE.read_text(encoding="utf-8")

    assert "`snodo-version`" in readme
    assert "`model`" in readme
    assert "secrets.OPENAI_API_KEY" in readme
    assert "secrets.OPENROUTER_API_KEY" in readme
    assert "openrouter/openai/gpt-4o-mini" in readme
    assert "provider-api-key-env: OPENROUTER_API_KEY" in readme


def test_review_inputs_and_comment_switches_reach_the_runner():
    action = _action()
    inputs = action["inputs"]

    assert "models" in inputs
    assert "review" in inputs
    assert "comment" in inputs
    assert str(inputs["review"]["default"]).lower() == "true"
    assert str(inputs["comment"]["default"]).lower() == "true"

    validate = next(step for step in _steps(action) if step.get("id") == "validate")
    assert validate["env"]["INPUT_MODELS"] == "${{ inputs.models }}"
    assert validate["env"]["INPUT_MODEL"] == "${{ inputs.model }}"
    assert validate["env"]["INPUT_REVIEW"] == "${{ inputs.review }}"
    assert validate["env"]["INPUT_COMMENT"] == "${{ inputs.comment }}"
    assert validate["env"]["GITHUB_REPOSITORY"] == "${{ github.repository }}"
    assert "run_validation.py" in validate["run"]


def test_outputs_parse_only_validation_verdict_and_status():
    action = _action()
    outputs = action["outputs"]

    assert set(outputs) == {"verdict", "status"}
    assert outputs["verdict"]["value"] == "${{ steps.validate.outputs.verdict }}"
    assert outputs["status"]["value"] == "${{ steps.validate.outputs.status }}"


def test_comment_permission_and_github_api_reach_the_runner():
    action = _action()
    validate = next(step for step in _steps(action) if step.get("id") == "validate")

    assert "pull-requests: write" in action["inputs"]["github-token"]["description"]
    assert "pull-requests: write" in action["inputs"]["comment"]["description"]
    assert validate["env"]["INPUT_GITHUB_TOKEN"] == "${{ inputs.github-token }}"
    assert validate["env"]["GITHUB_API_URL"] == "${{ github.api_url }}"
