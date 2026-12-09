"""Tests for the Textual-free job log follower."""

import json

from snodo.dashboard.log_tail import follow_job_log


def _job(tmp_path):
    folder = tmp_path / ".snodo" / "jobs" / "j_test"
    folder.mkdir(parents=True)
    return folder


def test_tail_then_appended_complete_lines(tmp_path):
    folder = _job(tmp_path)
    (folder / "stdout.log").write_text("one\ntwo\n")
    (folder / "state.json").write_text('{"status":"running"}')
    ticks = iter([0, 1, 2, 3])
    def sleep(_):
        with (folder / "stdout.log").open("a") as log:
            log.write("three\n")
        (folder / "state.json").write_text('{"status":"completed"}')
    lines = list(follow_job_log(tmp_path, "j_test", poll_interval=0, clock=lambda: next(ticks), sleep=sleep))
    assert lines == ["one\n", "two\n", "three\n"]


def test_waits_for_late_log_and_reports_unavailable(tmp_path):
    folder = _job(tmp_path)
    (folder / "state.json").write_text('{"status":"completed"}')
    def sleep(_):
        (folder / "stdout.log").write_text("late\n")
    assert list(follow_job_log(tmp_path, "j_test", wait_seconds=2, poll_interval=1,
                                clock=iter([0, 0, 1]).__next__, sleep=sleep)) == ["late\n"]
    assert list(follow_job_log(tmp_path, "missing", wait_seconds=0, clock=lambda: 1)) == [None]


def test_truncation_and_terminal_drain(tmp_path):
    folder = _job(tmp_path)
    path = folder / "stdout.log"
    path.write_text("before\n")
    (folder / "state.json").write_text('{"status":"running"}')
    def sleep(_):
        path.write_text("after\n")
        (folder / "state.json").write_text(json.dumps({"status": "completed"}))
    result = list(follow_job_log(tmp_path, "j_test", poll_interval=0, sleep=sleep))
    assert result == ["before\n", "after\n"]
