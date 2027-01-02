"""Security-scanning workflow gates.

FILE: tests/golden/test_security_workflows.py

Guards the four security gates added to CI plus the publish-step change:

- CodeQL (codeql.yml) runs on push to main and on pull requests.
- OpenSSF Scorecard (scorecard.yml) publishes results so the badge endpoint
  works (publish_results: true).
- ci.yml runs pip-audit (fails the build on a known CVE in current deps),
  zizmor (security-lints the workflow files) and actionlint (checks workflow
  expressions and structure).
- release.yml publishes via pypa/gh-action-pypi-publish with attestations: true
  (PEP 740 provenance) instead of `uv publish`.

Every third-party action is pinned to a commit SHA with the tag as a trailing
comment — Scorecard checks this and it is the correct posture regardless.
"""

from pathlib import Path

import yaml

from scripts.lint_workflows import actionlint_version, zizmor_version

ROOT = Path(__file__).parent.parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

#: Third-party actions that must be pinned to a commit SHA (not a tag).
#: `actions/checkout` is first-party GitHub but is pinned too, for consistency.
_THIRD_PARTY_ACTIONS = (
    "actions/checkout",
    "actions/upload-artifact",
    "astral-sh/setup-uv",
    "codecov/codecov-action",
    "github/codeql-action",
    "ossf/scorecard-action",
    "pypa/gh-action-pip-audit",
    "pypa/gh-action-pypi-publish",
)


def _workflow(name: str) -> str:
    return (WORKFLOWS_DIR / name).read_text(encoding="utf-8")


def test_codeql_runs_on_main_and_prs():
    text = _workflow("codeql.yml")
    assert "github/codeql-action/init" in text
    assert "github/codeql-action/analyze" in text
    assert "languages: ${{ matrix.language }}" in text
    assert "python" in text
    assert "branches: [main]" in text
    assert "pull_request" in text


def test_scorecard_publishes_results():
    text = _workflow("scorecard.yml")
    assert "ossf/scorecard-action" in text
    assert "publish_results: true" in text
    assert "results_format: sarif" in text
    assert "github/codeql-action/upload-sarif" in text
    assert "id-token: write" in text


def test_ci_runs_pip_audit_and_zizmor():
    text = _workflow("ci.yml")
    assert "pip-audit" in text
    assert "requirements-audit.txt" in text
    assert "zizmor" in text


def test_ci_runs_actionlint_next_to_zizmor_without_a_token():
    text = _workflow("ci.yml")
    data = yaml.safe_load(text)
    security = data["jobs"]["security"]
    steps = security["steps"]
    zizmor = next(step for step in steps if step.get("name") == "Lint workflows (zizmor)")
    actionlint = next(
        step for step in steps if step.get("name") == "Lint workflows (actionlint)"
    )
    assert "zizmor@" in zizmor["run"]
    assert "actionlint-py@" in actionlint["run"]
    assert "-shellcheck=" in actionlint["run"]
    assert "GH_TOKEN" not in actionlint.get("env", {})
    assert "token" not in actionlint["run"].lower()
    # The job inherits the workflow's read-only contents permission.
    assert security.get("permissions", {"contents": "read"}) == {"contents": "read"}
    assert text.index("- name: Lint workflows (zizmor)") < text.index(
        "- name: Lint workflows (actionlint)"
    )


def test_ci_workflow_pins_match_the_lint_script_parser():
    text = _workflow("ci.yml")
    assert zizmor_version(text) is not None
    assert actionlint_version(text) is not None


def test_release_uses_read_only_default_permissions():
    text = _workflow("release.yml")
    assert "\npermissions:\n  contents: read\n" in text
    assert "    permissions:\n      id-token: write\n      contents: write\n" in text


def test_release_publishes_with_attestations():
    text = _workflow("release.yml")
    assert "pypa/gh-action-pypi-publish" in text
    assert "attestations: true" in text
    assert "uv publish" not in text


def test_every_third_party_action_is_pinned_to_a_sha():
    for name in sorted(WORKFLOWS_DIR.glob("*.yml")):
        text = name.read_text(encoding="utf-8")
        for action in _THIRD_PARTY_ACTIONS:
            if action not in text:
                continue
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped.startswith("uses:"):
                    continue
                uses = stripped.split("uses:", 1)[1].strip()
                if not uses.startswith(action + "@"):
                    continue
                ref = uses.split("@", 1)[1].split()[0]
                assert len(ref) == 40 and all(c in "0123456789abcdef" for c in ref), (
                    f"{name.name}: {action} is not pinned to a commit SHA "
                    f"(got {ref!r})"
                )
                assert "# v" in uses, (
                    f"{name.name}: {action} pin is missing the tag comment"
                )


def test_dependabot_updates_docker_images_weekly_with_cooldown_and_groups():
    text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    docker_entry = text.split('  - package-ecosystem: "docker"', 1)[1]
    assert 'directory: "/docker"' in docker_entry
    assert 'interval: "weekly"' in docker_entry
    assert "default-days: 7" in docker_entry
    assert "minor-and-patch:" in docker_entry
    assert '"minor"' in docker_entry and '"patch"' in docker_entry
    assert "major:" in docker_entry and '"major"' in docker_entry


def test_release_workflows_do_not_run_the_full_test_suite():
    for name in ("release.yml", "release-dry-run.yml"):
        text = _workflow(name)
        assert "pytest tests/" not in text


def test_release_smokes_built_packages_before_publishing():
    text = _workflow("release.yml")
    assert "scripts/smoke_built_packages.sh" in text
    assert "Build all packages" in text
    assert "Check PyPI projects exist" in text
    assert "Publish all artifacts" in text
    assert text.index("Build all packages") < text.index("scripts/smoke_built_packages.sh")
    assert text.index("Check PyPI projects exist") < text.index("scripts/smoke_built_packages.sh")
    assert text.index("scripts/smoke_built_packages.sh") < text.index("Publish all artifacts")
    assert "RELEASE_TAG: ${{ github.ref_name }}" in text
    assert '--version "$RELEASE_TAG"' in text


def test_release_dry_run_smokes_built_packages():
    text = _workflow("release-dry-run.yml")
    assert "scripts/smoke_built_packages.sh" in text
    assert text.index("Build all packages") < text.index("scripts/smoke_built_packages.sh")
    assert text.index("scripts/smoke_built_packages.sh") < text.index("Dry run guard npm publish")
