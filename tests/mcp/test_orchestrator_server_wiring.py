"""Verify that orchestrator mail handlers are registered for dispatch."""

import subprocess

from snodo.compiler.models import Protocol
from snodo.mcp.server import ProtocolMCPServer


def test_orchestrator_mail_handlers_are_registered(tmp_path):
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("test")
    (tmp_path / ".snodo").mkdir()
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True, check=True)
    protocol = Protocol(**{
        "protocol_id": "orchestrator_test", "name": "Orchestrator test", "version": "1.0.0",
        "initial_mode": "planner",
        "modes": [
            {"mode_id": "planner", "name": "Planner", "tools": ["plan"], "validators": ["v"]},
        ],
        "validators": [{"validator_id": "v", "validator_type": "quality", "criteria": ["ok"]}],
        "disagreement_policy": "unanimous",
    })

    server = ProtocolMCPServer(protocol, str(tmp_path), mode_id="planner")

    for name in (
        "orchestrator_register", "orchestrator_list", "message_send", "message_read",
        "ask_operator", "end_operator_request",
    ):
        assert name in server._dispatch
        assert callable(server._dispatch[name])
