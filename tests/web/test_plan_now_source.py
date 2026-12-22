"""Contract tests for the coder-model log format consumed by the plan view."""

import pytest

from snodo.web.plan_now_source import coder_source


MODEL = "opencode-cli/openai/gpt-6.1-terra"
JOB = "j_ab123"


def write_log(project, contents):
    log = project / ".snodo" / "jobs" / JOB / "stdout.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(contents, encoding="utf-8")


def test_latest_matching_model_and_trimmed_source(tmp_path):
    # Mirrors format_coder_model_log_line without importing the engine-facing module.
    write_log(
        tmp_path,
        f"coder model: {MODEL} (source: default)\n"
        f"coder model: {MODEL}-other (source: ignored)\n"
        "progress\n"
        f"coder model: {MODEL} (source: jev   )\n"
        "coder model: another (source: ignored)\n",
    )
    assert coder_source(tmp_path, JOB, MODEL) == "jev"
    assert coder_source(tmp_path, JOB, "absent") == ""


def test_long_log_finds_match_near_end(tmp_path):
    write_log(tmp_path, "progress\n" * 40000 + f"coder model: {MODEL} (source: jev)\n")
    assert coder_source(tmp_path, JOB, MODEL) == "jev"


def test_match_outside_window_is_ignored(tmp_path):
    write_log(tmp_path, f"coder model: {MODEL} (source: jev)\n" + "progress\n" * 40000)
    assert coder_source(tmp_path, JOB, MODEL) == ""


def test_partial_line_at_window_start_is_ignored(tmp_path):
    line = f"coder model: {MODEL} (source: jev)\n"
    write_log(tmp_path, "x" * (256 * 1024) + line + "x" * (256 * 1024 - len(line)))
    assert coder_source(tmp_path, JOB, MODEL) == ""


@pytest.mark.parametrize("job", ["", "j_", "j_ABC", "j_123/../j_ab123", "../j_ab123", None])
def test_invalid_parent_job(tmp_path, job):
    assert coder_source(tmp_path, job, MODEL) == ""


def test_missing_log(tmp_path):
    assert coder_source(tmp_path, JOB, MODEL) == ""


def test_unreadable_path_does_not_raise(tmp_path):
    assert coder_source(None, JOB, MODEL) == ""
