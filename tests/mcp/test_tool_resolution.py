"""Tests for pure tool resolution of a protocol mode.

FILE: tests/mcp/test_tool_resolution.py

The rule that decides which tools a server offers for a protocol mode lives
in ``snodo.mcp.tool_resolution.resolve_tool_names`` without needing a running
server. These tests prove it matches the server for every shipped protocol and
template mode, and pin its origins and edge cases.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from snodo.compiler.models import Protocol
from snodo.mcp.server import ProtocolMCPServer
from snodo.mcp.tool_resolution import resolve_tool_names
from snodo.mcp.tools import (
    JOB_OBSERVATION_TOOLS,
    WORK_STARTING_TOOLS,
)
from snodo.protocols import list_templates, load_protocol, template_protocol

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sample_protocols():
    repo_protocol = load_protocol(REPO_ROOT / ".snodo" / "protocol.yml")
    assert repo_protocol is not None
    samples = [("repository", repo_protocol)]
    for name in list_templates():
        samples.append((name, template_protocol(name)))
    return samples


def _protocol_data(tools, mode_id="only"):
    return {
        "protocol_id": "resolution_test",
        "name": "Resolution Test",
        "version": "1.0.0",
        "initial_mode": mode_id,
        "modes": [
            {
                "mode_id": mode_id,
                "name": "Only",
                "tools": list(tools),
                "validators": ["quality"],
            },
        ],
        "validators": [
            {
                "validator_id": "quality",
                "validator_type": "quality",
                "tooling": {"test_command": "echo test passed"},
                "criteria": ["Tests pass"],
            },
        ],
        "disagreement_policy": "unanimous",
    }


@pytest.fixture
def project_dir():
    d = tempfile.mkdtemp()
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.co"], cwd=d, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=d, check=True)
    (Path(d) / "README.md").write_text("test")
    subprocess.run(["git", "add", "."], cwd=d, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=d, check=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


class TestFunctionMatchesServer:
    @pytest.mark.parametrize(
        "label, protocol",
        _sample_protocols(),
        ids=[label for label, _ in _sample_protocols()],
    )
    def test_every_mode_resolves_to_the_servers_tools(self, project_dir, label, protocol):
        for mode in protocol.modes:
            resolved = resolve_tool_names(protocol, mode.mode_id)
            assert resolved is not None, f"{label}:{mode.mode_id} returned None"
            server = ProtocolMCPServer(protocol, project_dir, mode_id=mode.mode_id)
            server_names = [tool["name"] for tool in server.get_tools()]
            assert [name for name, _ in resolved] == server_names, (
                f"{label}:{mode.mode_id} resolution differs from server"
            )
            assert {name for name, _ in resolved} == set(server_names)

    @pytest.mark.parametrize(
        "label, protocol",
        _sample_protocols(),
        ids=[label for label, _ in _sample_protocols()],
    )
    def test_validate_task_origin_is_always(self, label, protocol):
        for mode in protocol.modes:
            resolved = resolve_tool_names(protocol, mode.mode_id)
            assert resolved is not None
            origins = dict(resolved)
            assert origins["validate_task"] == "always"


class TestResolutionEdgeCases:
    def test_missing_mode_returns_none(self):
        protocol = Protocol(**_protocol_data(["read"]))
        assert resolve_tool_names(protocol, "missing") is None

    def test_unknown_grant_name_adds_nothing(self):
        known_only = Protocol(**_protocol_data(["read"]))
        with_unknown = Protocol(**_protocol_data(["read", "not_a_real_capability"]))
        assert resolve_tool_names(with_unknown, "only") == resolve_tool_names(
            known_only, "only"
        )

    def test_paired_observers_appear_only_with_their_starter(self):
        with_starter = Protocol(**_protocol_data(["plan"]))
        resolved = resolve_tool_names(with_starter, "only")
        assert resolved is not None
        origins = dict(resolved)
        assert "run_plan" in origins
        for observer in JOB_OBSERVATION_TOOLS:
            assert origins[observer] == "paired"

        without_starter = Protocol(**_protocol_data(["read"]))
        resolved = resolve_tool_names(without_starter, "only")
        assert resolved is not None
        names = {name for name, _ in resolved}
        assert not (set(WORK_STARTING_TOOLS) & names)
        assert not (set(JOB_OBSERVATION_TOOLS) & names)

    def test_granted_origin_wins_over_always_and_paired(self):
        protocol = Protocol(**_protocol_data(["plan"]))
        resolved = resolve_tool_names(protocol, "only")
        assert resolved is not None
        origins = dict(resolved)
        # run_plan is granted by the plan capability, never re-labelled.
        assert origins["run_plan"] == "granted"
        assert origins["queue_run"] == "granted"
        assert origins["validate_task"] == "always"
