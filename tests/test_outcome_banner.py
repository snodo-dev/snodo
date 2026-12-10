"""Tests for the foreground task outcome banner."""

from snodo.cli.outcome_banner import build_outcome_banner


def test_banner_for_escalated_task():
    lines = build_outcome_banner("escalated", "1.2_feedback-table-migration", 3)
    assert len(lines) == 4
    assert lines[1].strip("│ ") == "FINAL OUTCOME: ESCALATED"
    assert lines[2].strip("│ ") == "Task 1.2_feedback-table-migration · 3 attempts"
    assert lines[0].startswith("╭") and lines[0].endswith("╮")
    assert lines[3].startswith("╰") and lines[3].endswith("╯")


def test_banner_uses_singular_attempt():
    lines = build_outcome_banner("resolved", "task-1", 1)
    assert "FINAL OUTCOME: RESOLVED" in lines[1]
    assert "Task task-1 · 1 attempt" in lines[2]
    assert "attempts" not in lines[2]


def test_banner_displays_unknown_outcome():
    lines = build_outcome_banner("unknown", "task-1", 2)
    assert "FINAL OUTCOME: UNKNOWN" in lines[1]


def test_report_closure_prints_banner_after_followup_once(capsys):
    from snodo.engine.closure import ClosureNode
    from snodo.cli.commands.run_cmd import _report_closure

    payload = {
        "task_id": "task-1", "final_decision": "escalate", "status": "blocked",
        "reason": "test", "validator_results": [],
    }
    tree = ClosureNode(task_id="task-1", depth=0, outcome="escalated", attempts_used=3,
                       halt_payload=payload)
    assert _report_closure(tree, {}, session_id="sess") == 1
    print("caller after report")
    output = capsys.readouterr().out
    banner = build_outcome_banner("escalated", "task-1", 3)
    assert output.count("FINAL OUTCOME: ESCALATED") == 1
    assert output.index("Follow-up:") < output.index(banner[0])
    assert output.index(banner[-1]) < output.index("caller after report")


def test_report_closure_prints_resolved_banner_and_keeps_exit_code(capsys):
    from snodo.engine.closure import ClosureNode
    from snodo.cli.commands.run_cmd import _report_closure

    tree = ClosureNode(
        task_id="task-1", depth=0, outcome="resolved", attempts_used=1,
        halt_payload={"task_id": "task-1", "final_decision": "completed", "phase": "complete"},
    )
    assert _report_closure(tree, {"is_blocked": False, "artifacts": []}) == 0
    print("caller after report")
    output = capsys.readouterr().out
    assert "FINAL OUTCOME: RESOLVED" in output
    assert "Task task-1 · 1 attempt" in output
    assert output.index("FINAL OUTCOME: RESOLVED") < output.index("caller after report")
