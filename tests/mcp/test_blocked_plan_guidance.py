"""Guard guidance for fixing blocked plans forward in place."""

from pathlib import Path
import subprocess

from snodo.mcp.server import ProtocolMCPServer
from snodo.mcp.transport import _build_instructions
from snodo.protocols import template_protocol


ROOT = Path(__file__).resolve().parents[2]


def test_connect_time_instructions_prioritize_finishing_blocked_plans(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    server = ProtocolMCPServer(template_protocol("solo"), str(tmp_path), mode_id="producer")

    text = _build_instructions(server)

    assert "A blocked plan is unfinished work" in text
    assert "fix it forward within that same plan before starting new work" in text


def test_plan_loop_guidance_fixes_forward_in_same_plan():
    planning = (ROOT / "docs/authoring-a-plan.md").read_text(encoding="utf-8")
    outcomes = (ROOT / "docs/outcomes.md").read_text(encoding="utf-8")
    automation = (ROOT / "docs/running-unattended.md").read_text(encoding="utf-8")

    for text in (planning, outcomes, automation):
        normalized = " ".join(text.lower().split())
        assert "blocked plan is unfinished work" in normalized
        assert "same plan" in normalized
        assert "one-off" in normalized
        assert "every wave lands" in normalized
        assert "healthy" in normalized and "main" in normalized


def test_plan_guidance_markers_remain_present():
    for path, marker in (
        ("docs/authoring-a-plan.md", 'topic="planning"'),
        ("docs/outcomes.md", 'topic="outcomes"'),
        ("docs/running-unattended.md", 'topic="automation"'),
    ):
        assert marker in (ROOT / path).read_text(encoding="utf-8")


def test_blocked_plan_instruction_reports_delivery_per_wave(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from snodo.mcp.plan_handlers import PlanToolHandler

    def git(*args):
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    git("init", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    (tmp_path / "file").write_text("base\n")
    git("add", "file")
    git("commit", "-m", "base")
    git("branch", "integration")
    git("checkout", "integration")
    (tmp_path / "file").write_text("wave one\n")
    git("commit", "-am", "task wave-one-task")
    wave_one = git("rev-parse", "HEAD")
    git("checkout", "main")
    git("merge", "--ff-only", wave_one)
    git("checkout", "integration")
    (tmp_path / "file").write_text("wave two\n")
    git("commit", "-am", "task wave-two-task")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "status.json").write_text('{"integration": {"branch": "integration"}}')
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)
    handler = PlanToolHandler(SimpleNamespace(planner=SimpleNamespace(
        plans_dir=tmp_path, project_root=str(tmp_path),
    )))

    instruction = handler._blocked_plan_instruction("p", {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
        {"id": "2", "tasks": ["wave-two-task"]},
    ]}, {"blocked": "blocked", "wave-one-task": "completed",
         "wave-two-task": "completed"})

    assert "delivered to the base branch: 1" in instruction
    assert "not delivered: 2" in instruction
    assert instruction.count("Completed waves") == 1


def test_blocked_plan_instruction_reports_queue_held_waves(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from snodo.mcp.plan_handlers import PlanToolHandler

    monkeypatch.setenv("SNODO_QUEUE_INTEGRATION_BRANCH", "queue/integration")
    handler = PlanToolHandler(SimpleNamespace(planner=SimpleNamespace(
        plans_dir=tmp_path, project_root=str(tmp_path),
    )))

    instruction = handler._blocked_plan_instruction(
        "p", {"waves": [{"id": "1", "tasks": ["done"]}]},
        {"blocked": "blocked", "done": "completed"},
    )

    assert "held on the integration branch until the queue succeeds" in instruction
