"""Tests for readiness assessment engine (snodo/readiness/checker.py).

FILE: tests/engine/test_readiness.py (Fixes #216)

PROVES:
- Readiness is a property of method scaffolding relative to the protocol.
- Architecture validator with no decision records reports findings and a low figure.
- Fully satisfied protocol declarations report zero findings and a 100% full figure.
- Decision records present on disk in working tree but uncommitted in git HEAD are
  reported as missing from branch / uncommitted.
- Unset environment variable appears in workstation report without altering the
  repository readiness figure.
- Findings are ordered by cheapest fix at highest severity first.
- Whole protocol is assessed regardless of active mode, with demanding modes tagged.
- A real path cited in criteria is still reported when missing and when uncommitted.
- A slash-separated English phrase in criteria is never reported as a path (Fixes #313).
"""

import subprocess
from pathlib import Path
import pytest

from snodo.compiler.models import (
    DisagreementPolicy,
    Mode,
    Protocol,
    Validator,
)
from snodo.readiness.checker import _extract_cited_paths, _test_command_runners, assess_readiness
from snodo.readiness.models import FindingSeverity, ReadinessKind


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """Create a clean git repository fixture."""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("# Test Repo\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True)
    return root


def _make_protocol(
    validators=None,
    modes=None,
    protocol_id="test-proto",
) -> Protocol:
    if validators is None:
        validators = [
            Validator(
                validator_id="val_quality",
                validator_type="quality",
                tooling={"test_command": "pytest"},
            )
        ]
    if modes is None:
        modes = [
            Mode(
                mode_id="build",
                name="Build Mode",
                validators=[v.validator_id for v in validators],
            )
        ]
    return Protocol(
        protocol_id=protocol_id,
        name="Test Protocol",
        version="1.0.0",
        modes=modes,
        validators=validators,
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode=modes[0].mode_id,
        roles=[],
    )


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("(test -f x || exit 0) && pytest", ["pytest"]),
        ("FOO=1 npm test", ["npm"]),
        ("cd web && make test", ["make"]),
        ("pytest --version", ["pytest"]),
    ],
)
def test_test_command_runner_parsing(command: str, expected: list[str]):
    assert _test_command_runners(command) == expected


def test_unparseable_test_command_has_no_runner():
    assert _test_command_runners("pytest 'unterminated") == []


def test_fully_satisfied_protocol_scores_full_figure(git_repo: Path):
    """A protocol whose method declarations are all committed and satisfied scores 100%."""
    # 1. Commit .snodo/protocol.yml
    snodo_dir = git_repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text("protocol_id: test-proto\n")
    subprocess.run(["git", "add", ".snodo/protocol.yml"], cwd=git_repo, check=True)

    # 2. Commit a decision record
    dec_dir = git_repo / "docs" / "decisions"
    dec_dir.mkdir(parents=True)
    (dec_dir / "001-init.md").write_text("# 001 Initial Decision\n")
    subprocess.run(["git", "add", "docs/decisions/001-init.md"], cwd=git_repo, check=True)

    # 3. Commit a cited path
    (git_repo / "docs" / "architecture.md").write_text("# Architecture\n")
    subprocess.run(["git", "add", "docs/architecture.md"], cwd=git_repo, check=True)

    subprocess.run(["git", "commit", "-qm", "scaffolding ready"], cwd=git_repo, check=True)

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Check docs/decisions/", "Adhere to docs/architecture.md"],
            ),
            Validator(
                validator_id="val_quality",
                validator_type="quality",
                tooling={"test_command": "pytest"},
            ),
        ],
        modes=[
            Mode(mode_id="design", name="Design", validators=["val_arch"]),
            Mode(mode_id="build", name="Build", validators=["val_arch", "val_quality"]),
        ],
    )

    assessment = assess_readiness(git_repo, protocol)

    assert assessment.score == 100
    assert assessment.passed_checks == assessment.total_checks
    assert len(assessment.repository_findings) == 0


def test_architecture_validator_with_no_decision_records_scores_low(git_repo: Path):
    """Architecture validator declared with no decision records reports findings and low score."""
    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Follow recorded decisions"],
            )
        ],
        modes=[
            Mode(mode_id="plan", name="Plan", validators=["val_arch"]),
        ],
    )

    assessment = assess_readiness(git_repo, protocol)

    # Should report missing decision records finding
    assert assessment.score < 100
    assert len(assessment.repository_findings) >= 1

    arch_findings = [f for f in assessment.repository_findings if "architecture_decisions" in f.id]
    assert len(arch_findings) == 1
    assert arch_findings[0].severity == FindingSeverity.BLOCKER
    assert "val_arch" in arch_findings[0].description
    assert "plan" in arch_findings[0].modes


def test_uncommitted_decision_record_reported_as_missing_from_head(git_repo: Path):
    """Decision records present on disk but uncommitted in git HEAD are flagged as uncommitted."""
    # Create docs/decisions/001-adr.md on disk, but do NOT git add / git commit it
    dec_dir = git_repo / "docs" / "decisions"
    dec_dir.mkdir(parents=True)
    (dec_dir / "001-adr.md").write_text("# Decision\n")

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Check docs/decisions/"],
            )
        ]
    )

    assessment = assess_readiness(git_repo, protocol)

    # Must flag that decision record is uncommitted in HEAD
    uncommitted = [f for f in assessment.repository_findings if "uncommitted" in f.id and "architecture" in f.id]
    assert len(uncommitted) == 1
    assert uncommitted[0].severity == FindingSeverity.BLOCKER
    assert uncommitted[0].fix_cost == 1  # Trivial git add fix
    assert "uncommitted in git HEAD" in uncommitted[0].description


def test_committed_decision_record_in_docs_adr_satisfies_readiness(git_repo: Path):
    """Readiness accepts committed records in the shared docs/adr location."""
    adr_dir = git_repo / "docs" / "adr"
    adr_dir.mkdir(parents=True)
    (adr_dir / "001-adr.md").write_text("# Decision\n")
    subprocess.run(["git", "add", "docs/adr/001-adr.md"], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "add adr"], cwd=git_repo, check=True)

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Follow recorded decisions"],
            )
        ]
    )

    assessment = assess_readiness(git_repo, protocol)

    assert not any(
        f.id.startswith("architecture_decisions")
        for f in assessment.repository_findings
    )


def test_uncommitted_decision_record_in_docs_adr_names_actual_path(git_repo: Path):
    """Uncommitted records report the conventional directory they occupy."""
    adr_dir = git_repo / "docs" / "adr"
    adr_dir.mkdir(parents=True)
    (adr_dir / "001-adr.md").write_text("# Decision\n")

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Follow recorded decisions"],
            )
        ]
    )

    assessment = assess_readiness(git_repo, protocol)

    uncommitted = [
        f for f in assessment.repository_findings
        if f.id == "architecture_decisions_uncommitted:val_arch"
    ]
    assert len(uncommitted) == 1
    assert "docs/adr/" in uncommitted[0].description
    assert "git add docs/adr/*.md" in uncommitted[0].remediation


def test_unset_environment_variable_reported_without_altering_score(git_repo: Path, monkeypatch):
    """Unset API credentials appear in workstation report but do not move repository readiness score."""
    # Commit required scaffolding
    snodo_dir = git_repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text("protocol_id: test-proto\n")
    subprocess.run(["git", "add", ".snodo/protocol.yml"], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "commit proto"], cwd=git_repo, check=True)

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_quality",
                validator_type="quality",
                tooling={"test_command": "pytest"},
                model="claude-3-7-sonnet",
            )
        ]
    )

    # Ensure ANTHROPIC_API_KEY is unset
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    assessment = assess_readiness(git_repo, protocol)

    # Repository score remains 100% because all git-level scaffolding is satisfied
    assert assessment.score == 100
    assert len(assessment.repository_findings) == 0

    # Workstation findings carry the missing credential
    cred_findings = [f for f in assessment.workstation_findings if f.id.startswith("credential_missing")]
    assert len(cred_findings) == 1
    assert cred_findings[0].kind == ReadinessKind.WORKSTATION
    assert "ANTHROPIC_API_KEY" in cred_findings[0].description


def test_findings_ordering_cheapest_fix_at_highest_severity_first(git_repo: Path):
    """Findings are ordered: blocker (cost 1 then 2) before warn (cost 1 then 2)."""
    # 1. Uncommitted protocol -> warn, cost 1
    snodo_dir = git_repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text("protocol_id: test-proto\n")

    # 2. Decision record on disk uncommitted -> blocker, cost 1
    dec_dir = git_repo / "docs" / "decisions"
    dec_dir.mkdir(parents=True)
    (dec_dir / "001-adr.md").write_text("# Decision\n")

    # 3. Missing cited path -> warn, cost 2
    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["docs/decisions/", "Check missing/spec.md"],
            ),
            Validator(
                validator_id="val_quality",
                validator_type="quality",
                # No tooling.test_command and no marker file -> blocker, cost 2
                tooling={},
            ),
        ]
    )

    assessment = assess_readiness(git_repo, protocol)
    findings = assessment.all_findings

    # Expected order:
    # 1. blocker with cost 1 (architecture_decisions_uncommitted)
    # 2. blocker with cost 2 (quality_test_command_unresolvable)
    # 3. warn with cost 1 (protocol_uncommitted)
    # 4. warn with cost 2 (cited_path_missing)

    severities = [f.severity for f in findings]
    # All blockers must appear before all warns
    first_warn_idx = next(i for i, s in enumerate(severities) if s == FindingSeverity.WARN)
    blockers = findings[:first_warn_idx]
    warns = findings[first_warn_idx:]

    assert all(f.severity == FindingSeverity.BLOCKER for f in blockers)
    assert all(f.severity == FindingSeverity.WARN for f in warns)

    # Within blockers: cost 1 <= cost 2
    assert blockers[0].fix_cost <= blockers[-1].fix_cost


def test_readiness_assesses_whole_protocol_across_all_modes(git_repo: Path):
    """Checks derive from all modes in the protocol and tag the demanding modes."""
    protocol = _make_protocol(
        validators=[
            Validator(validator_id="val_plan", validator_type="architecture"),
            Validator(validator_id="val_quality", validator_type="quality", tooling={"test_command": "pytest"}),
        ],
        modes=[
            Mode(mode_id="plan_mode", name="Plan Mode", validators=["val_plan"]),
            Mode(mode_id="code_mode", name="Code Mode", validators=["val_quality"]),
        ],
    )

    assessment = assess_readiness(git_repo, protocol)

    # The architecture finding should specifically cite 'plan_mode'
    plan_findings = [f for f in assessment.repository_findings if "architecture" in f.id]
    assert len(plan_findings) == 1
    assert "plan_mode" in plan_findings[0].modes

    # Filtering for 'code_mode' should exclude the plan_mode architecture finding
    code_mode_findings = assessment.findings_for_mode("code_mode")
    assert not any("architecture" in f.id for f in code_mode_findings)


def test_opencode_resolved_binary_reports_path_and_version(git_repo: Path, monkeypatch):
    """Readiness names WHICH opencode (and version) PATH resolution picked.

    A bare existence check cannot tell two installs apart, so an operator whose
    coder runs an already-uninstalled opencode sees "opencode is present" and
    chases the wrong thing. The workstation report names the resolved path and
    the version it reports (Fixes #290).
    """
    protocol = _make_protocol(
        modes=[Mode(mode_id="build", name="Build", coder="opencode-cli")],
    )

    monkeypatch.setattr(
        "snodo.readiness.checker.shutil.which",
        lambda name: "/home/op/.opencode/bin/opencode" if name == "opencode" else None,
    )
    monkeypatch.setattr(
        "snodo.coders.availability.read_binary_version",
        lambda path, args=("--version",): "1.18.31",
    )

    assessment = assess_readiness(git_repo, protocol)

    resolved = [
        f for f in assessment.workstation_findings
        if f.id == "coder_binary_resolved:opencode"
    ]
    assert len(resolved) == 1
    finding = resolved[0]
    assert finding.kind == ReadinessKind.WORKSTATION
    assert finding.severity == FindingSeverity.INFO
    assert "/home/op/.opencode/bin/opencode" in finding.description
    assert "1.18.31" in finding.description


def test_missing_opencode_still_reports_the_missing_binary(git_repo: Path, monkeypatch):
    """A truly absent opencode is still the WARN the operator installs."""
    protocol = _make_protocol(
        modes=[Mode(mode_id="build", name="Build", coder="opencode-cli")],
    )
    monkeypatch.setattr("snodo.readiness.checker.shutil.which", lambda name: None)

    assessment = assess_readiness(git_repo, protocol)

    missing = [
        f for f in assessment.workstation_findings
        if f.id == "coder_binary_missing:opencode"
    ]
    assert len(missing) == 1
    assert missing[0].severity == FindingSeverity.WARN
    assert not any(
        f.id.startswith("coder_binary_resolved") for f in assessment.workstation_findings
    )


def test_cited_path_missing_is_still_reported(git_repo: Path):
    """A real path cited in criteria and absent from the tree is still cited_path_missing (Fixes #313)."""
    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Follow docs/decisions/ and the layout in docs/layout.md"],
            )
        ]
    )

    assessment = assess_readiness(git_repo, protocol)

    missing = [f for f in assessment.repository_findings if f.id == "cited_path_missing:docs/layout.md"]
    assert len(missing) == 1
    assert missing[0].severity == FindingSeverity.WARN
    assert "docs/layout.md" in missing[0].description


def test_cited_path_uncommitted_is_still_reported(git_repo: Path):
    """A cited directory that exists on disk but is uncommitted is still cited_path_uncommitted (Fixes #313)."""
    (git_repo / "docs" / "specs").mkdir(parents=True)
    (git_repo / "docs" / "specs" / "001.md").write_text("# Spec\n")

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_arch",
                validator_type="architecture",
                criteria=["Read the specs in docs/specs/."],
            )
        ]
    )

    assessment = assess_readiness(git_repo, protocol)

    uncommitted = [f for f in assessment.repository_findings if f.id == "cited_path_uncommitted:docs/specs/"]
    assert len(uncommitted) == 1
    assert uncommitted[0].severity == FindingSeverity.WARN
    assert uncommitted[0].fix_cost == 1


def test_slash_separated_english_phrase_is_not_a_cited_path(git_repo: Path):
    """Prose slashes — alternatives, ratios, short lists — produce no finding (Fixes #313)."""
    prose = "Check authentication/authorization and open/closed principles; a ratio of 909/1031 is not a path."
    assert _extract_cited_paths(prose) == []

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_quality",
                validator_type="quality",
                tooling={"test_command": "pytest"},
                criteria=[
                    "Check authentication/authorization boundaries",
                    "Apply open/closed and Liskov substitution",
                    "The path dev/deploy/install is three words in a sentence",
                ],
            )
        ]
    )

    assessment = assess_readiness(git_repo, protocol)

    assert not any(f.id.startswith("cited_path_") for f in assessment.repository_findings)


def test_unborn_head_is_reported_as_repository_blocker(tmp_path: Path):
    root = tmp_path / "unborn"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    assessment = assess_readiness(root, _make_protocol())
    finding = next(f for f in assessment.repository_findings if f.id == "git_unborn_head")
    assert finding.severity == FindingSeverity.BLOCKER


def test_push_delivery_without_remote_is_reported(git_repo: Path):
    protocol = _make_protocol(modes=[Mode(mode_id="build", name="Build", delivery="push_branch")])
    assessment = assess_readiness(git_repo, protocol)
    finding = next(f for f in assessment.repository_findings if f.id == "delivery_remote_missing")
    assert finding.severity == FindingSeverity.BLOCKER


def test_local_mode_does_not_require_remote_when_protocol_has_delivery_mode(git_repo: Path):
    protocol = _make_protocol(modes=[
        Mode(mode_id="local", name="Local", delivery=None, auto_merge=False),
        Mode(mode_id="publish", name="Publish", delivery="push_branch"),
    ])
    assessment = assess_readiness(git_repo, protocol)
    finding = next(f for f in assessment.repository_findings if f.id == "delivery_remote_missing")
    assert finding.modes == ["publish"]


def test_unknown_model_provider_is_reported(git_repo: Path):
    protocol = _make_protocol(validators=[Validator(
        validator_id="val_quality", validator_type="quality",
        tooling={"test_command": "pytest"}, model="unknown-model-xyz",
    )])
    assessment = assess_readiness(git_repo, protocol)
    finding = next(f for f in assessment.workstation_findings if f.id == "credential_missing:model:unknown-model-xyz")
    assert "does not resolve to a known provider" in finding.description


def test_protocol_well_formedness_is_reported(git_repo: Path):
    protocol = _make_protocol(modes=[
        Mode(mode_id="one", name="One", tools=["approve"]),
        Mode(mode_id="two", name="Two", tools=["approve"]),
    ])
    assessment = assess_readiness(git_repo, protocol)
    finding = next(f for f in assessment.repository_findings if f.id == "protocol_well_formedness")
    assert finding.severity == FindingSeverity.BLOCKER
    assert "WF1" in finding.description


def test_plaintext_api_key_reported_in_workstation_findings(git_repo: Path, tmp_path: Path, monkeypatch):
    """Plaintext API keys configured in config.yml are reported in workstation findings without affecting repo score (Fixes #227)."""
    snodo_dir = git_repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text("protocol_id: test-proto\n")
    subprocess.run(["git", "add", ".snodo/protocol.yml"], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "commit proto"], cwd=git_repo, check=True)

    protocol = _make_protocol(
        validators=[
            Validator(
                validator_id="val_quality",
                validator_type="quality",
                tooling={"test_command": "pytest"},
            )
        ]
    )

    # Set up config.yml with plaintext api_key
    custom_home = tmp_path / "snodo_home"
    custom_home.mkdir()
    config_file = custom_home / "config.yml"
    config_file.write_text(
        "providers:\n"
        "  anthropic:\n"
        "    api_key: 'sk-ant-test12345'\n"
        "    api_key_env: 'ANTHROPIC_API_KEY'\n"
    )
    monkeypatch.setenv("SNODO_HOME", str(custom_home))

    assessment = assess_readiness(git_repo, protocol)

    # Repo score remains 100%
    assert assessment.score == 100
    assert len(assessment.repository_findings) == 0

    # Workstation findings include the plaintext key notification
    pt_findings = [f for f in assessment.workstation_findings if f.id.startswith("plaintext_key_configured")]
    assert len(pt_findings) == 1
    assert pt_findings[0].id == "plaintext_key_configured"
    assert pt_findings[0].kind == ReadinessKind.WORKSTATION
    assert "Plaintext API key configured for provider 'anthropic'" in pt_findings[0].description
    assert "ANTHROPIC_API_KEY" in pt_findings[0].description
    assert "snodo config --encrypt-provider-keys" in pt_findings[0].remediation

    config_file.write_text(
        "providers:\n"
        "  anthropic:\n    api_key: 'sk-test'\n"
        "  openai:\n    api_key: 'sk-test2'\n"
        "  google:\n    api_key: '@keys/google.key'\n"
    )
    assessment = assess_readiness(git_repo, protocol)
    pt_findings = [f for f in assessment.workstation_findings if f.id.startswith("plaintext_key_configured")]
    assert len(pt_findings) == 1
    assert "anthropic" in pt_findings[0].description
    assert "openai" in pt_findings[0].description
    assert "google" not in pt_findings[0].description
    assert pt_findings[0].remediation.count("snodo config --encrypt-provider-keys") == 1


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ("credentials:\n  jira:\n    api_key: secret-jira-token\n", ["jira"]),
        ("credentials:\n  jira:\n    api_key: '@keys/jira.key'\n", []),
        ("credentials:\n  jira:\n    api_key_env: JIRA_TOKEN\n", []),
        ("providers: {}\n", []),
        ("credentials:\n  jira:\n    api_key: secret-jira-token\n"
         "  github:\n    api_key: secret-github-token\n"
         "  encrypted:\n    api_key: '@keys/encrypted.key'\n", ["github", "jira"]),
    ],
)
def test_plaintext_named_credentials(git_repo: Path, tmp_path: Path, monkeypatch, config, expected):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yml").write_text(config)
    monkeypatch.setenv("SNODO_HOME", str(home))
    assessment = assess_readiness(git_repo, _make_protocol())
    findings = [f for f in assessment.workstation_findings if f.id == "plaintext_key_configured"]
    assert len(findings) == bool(expected)
    if expected:
        finding = findings[0]
        assert finding.kind == ReadinessKind.WORKSTATION
        assert finding.severity == FindingSeverity.WARN
        assert all(f"'{name}'" in finding.description for name in expected)
        assert "encrypted" not in finding.description
        assert "secret-" not in repr(finding)
        assert "snodo config --encrypt-provider-keys" in finding.remediation


def test_plaintext_providers_and_credentials_share_finding(git_repo: Path, tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yml").write_text(
        "providers:\n  anthropic:\n    api_key: secret-provider\n"
        "credentials:\n  jira:\n    api_key: secret-credential\n"
    )
    monkeypatch.setenv("SNODO_HOME", str(home))
    assessment = assess_readiness(git_repo, _make_protocol())
    findings = [f for f in assessment.workstation_findings if f.id == "plaintext_key_configured"]
    assert len(findings) == 1
    assert "provider 'anthropic'" in findings[0].description
    assert "credential 'jira'" in findings[0].description
    assert "secret-" not in repr(findings[0])
    assert findings[0].remediation.count("snodo config --encrypt-provider-keys") == 1


def test_opencode_cli_readiness_flags_are_checked_best_effort(monkeypatch):
    from snodo.readiness.checker import _check_opencode_cli_contract

    def check(version, output=None, error=None):
        findings = []
        def probe(path, args):
            if error:
                return ""
            return output or ""
        monkeypatch.setattr("snodo.coders.availability.read_binary_output", probe)
        _check_opencode_cli_contract(findings, "build", "/usr/bin/opencode", version)
        return findings

    unsupported = check("3.0.0")
    assert len(unsupported) == 1
    assert "3.0.0" in unsupported[0].description
    assert "1, 2" in unsupported[0].description

    missing = check("2.1.0", "--format --standalone")
    assert len(missing) == 1
    assert "--auto" in missing[0].description
    assert "2.1.0" in missing[0].description

    complete = check("2.1.0", "--format --standalone --auto")
    assert complete == []
    assert check("2.1.0", error=TimeoutError()) == []
    assert check("2.1.0") == []


def test_oauth_provider_readiness_uses_local_sign_in_state(monkeypatch):
    from types import SimpleNamespace

    from snodo.config import ConfigManager
    from snodo.infrastructure import chatgpt_oauth
    from snodo.readiness.checker import _check_model_readiness

    provider = SimpleNamespace(api_key_ref=None)
    monkeypatch.setattr(ConfigManager, "provider_for_model", staticmethod(lambda model: "chatgpt"))
    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"chatgpt": provider})
    monkeypatch.setattr(ConfigManager, "provider_uses_oauth", lambda self, name: name == "chatgpt")
    findings = []

    monkeypatch.setattr(chatgpt_oauth, "chatgpt_sign_in_state", lambda: {"signed_in": True})
    _check_model_readiness("chatgpt/gpt-5", ["build"], findings)
    assert findings == []

    monkeypatch.setattr(chatgpt_oauth, "chatgpt_sign_in_state", lambda: None)
    _check_model_readiness("chatgpt/gpt-5", ["build"], findings)
    assert len(findings) == 1
    assert findings[0].severity == FindingSeverity.WARN
    assert "not signed in" in findings[0].description
    assert "snodo models --provider chatgpt --authenticate" in findings[0].remediation
    assert "API_KEY" not in findings[0].description
