"""Tests for the read-only current task job view."""

import json
import os

import pytest

from snodo.web.plan_now_job import task_job


@pytest.fixture
def project(tmp_path):
    jobs = tmp_path / '.snodo' / 'jobs'
    jobs.mkdir(parents=True)

    def add(name, task, timestamp, **metadata):
        job = jobs / name
        job.mkdir()
        (job / 'task.json').write_text(json.dumps({
            'task_plan': 'plan', 'task_id': task, **metadata,
        }))
        os.utime(job, (timestamp, timestamp))
        return job

    old = add('j_a1', 'task', 100, model='old')
    new = add('j_b2', 'task', 200, model='opencode-cli/openai/gpt-6.1-terra',
              parent_job='j_c3')
    other = add('j_d4', 'other', 300)
    return tmp_path, old, new, other


def test_newest_matching_job_and_missing_log(project):
    root, _, _, _ = project
    assert task_job(root, 'plan', 'task') == {
        'job_id': 'j_b2', 'model': 'opencode-cli/openai/gpt-6.1-terra',
        'parent_job': 'j_c3', 'last_line': '',
    }
    assert task_job(root, 'plan', 'missing') == {}
    assert task_job(root, 'another', 'task') == {}


def test_last_nonempty_line_and_truncation(project):
    root, _, new, _ = project
    (new / 'stdout.log').write_text('first\n' + 'x' * 250 + '\n  \n')
    assert task_job(root, 'plan', 'task')['last_line'] == 'x' * 200


def test_redacts_before_truncating(project):
    root, _, new, _ = project
    (new / 'stdout.log').write_text('progress token=supersecret\n')
    assert task_job(root, 'plan', 'task')['last_line'] == 'progress [redacted]'


def test_ignores_invalid_job_directory(project):
    root, _, _, _ = project
    bad = root / '.snodo' / 'jobs' / 'not-a-job'
    bad.mkdir()
    (bad / 'task.json').write_text(json.dumps({'task_plan': 'plan', 'task_id': 'task'}))
    os.utime(bad, (400, 400))
    assert task_job(root, 'plan', 'task')['job_id'] == 'j_b2'


def test_bounded_tail_and_bad_project(project):
    root, _, new, _ = project
    (new / 'stdout.log').write_text('old\n' + 'x' * (20 * 1024) + '\nlatest\n')
    assert task_job(root, 'plan', 'task')['last_line'] == 'latest'
    assert task_job(None, 'plan', 'task') == {}


def test_log_symlink_outside_state_is_not_read(project, tmp_path):
    root, _, new, _ = project
    outside = tmp_path / 'outside.log'
    outside.write_text('private')
    (new / 'stdout.log').symlink_to(outside)
    assert task_job(root, 'plan', 'task')['last_line'] == ''
