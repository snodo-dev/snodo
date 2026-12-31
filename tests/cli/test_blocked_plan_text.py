"""Text at the end of a blocked plan names both ways to replace a task spec."""

from snodo.cli.commands.plan_delivery import print_blocked_plan_outcome


def _run(capsys, tmp_path, plan_name, statuses):
    print_blocked_plan_outcome(
        tmp_path,
        plan_name,
        {"waves": []},
        statuses,
        None,
    )
    return capsys.readouterr().out


def test_blocked_plan_text_for_one_blocked_ticket(tmp_path, capsys):
    output = _run(capsys, tmp_path, "demo-plan", {"1.1_stuck": "blocked"})

    assert output.startswith(
        "Plan unfinished: blocked task(s) 1.1_stuck. Completed waves "
    )
    assert (
        "snodo plan add-task demo-plan 1.1_stuck --spec-file "
        f"{tmp_path}/.snodo/plans/demo-plan/wave_1/1.1_stuck_task.md --replace"
    ) in output
    assert "generate_spec with replace=true" in output
    assert "by hand is not used and gives no new tries" in output


def test_blocked_plan_text_for_two_blocked_tickets_uses_first_as_example(tmp_path, capsys):
    output = _run(
        capsys,
        tmp_path,
        "demo-plan",
        {"2.2_other": "blocked", "1.1_stuck": "blocked"},
    )

    assert "blocked task(s) 1.1_stuck, 2.2_other." in output
    assert (
        "snodo plan add-task demo-plan 1.1_stuck --spec-file "
        f"{tmp_path}/.snodo/plans/demo-plan/wave_1/1.1_stuck_task.md --replace"
    ) in output
    assert "2.2_other --spec-file" not in output
    assert "generate_spec with replace=true" in output
    assert "by hand is not used and gives no new tries" in output
