"""Recorded plan stage evidence is scoped, bounded and redacted."""

import json

import pytest
import yaml

from snodo.web.plan_stage import MAX_LOG_BYTES, build_stage_detail


@pytest.fixture
def project(tmp_path):
    root = tmp_path / '.snodo'
    plan = root / 'plans' / 'demo'
    plan.mkdir(parents=True)
    (plan / 'plan.yml').write_text(yaml.safe_dump({'waves': [{'id': 1, 'tasks': ['a']},
                                                             {'id': 2, 'tasks': ['b']}]}))
    events = [
        ('plan_run', {'plan_name': 'demo'}),
        ('dispatch', {'task_ref': 'a'}),
        ('validate', {'task_ref': 'a', 'validators_invoked': ['security'], 'outcome': 'pass'}),
        ('dispatch', {'task_ref': 'b'}),
    ]
    (root / 'audit.log').write_text(''.join(json.dumps({'timestamp': f'2025-01-01T00:00:0{i}+00:00',
        'event_type': kind, 'data': data}) + '\n' for i, (kind, data) in enumerate(events)))
    queue = root / 'jobs' / 'queue'
    queue.mkdir(parents=True)
    (queue / 'task.json').write_text(json.dumps({'plan_name': 'demo'}))
    (queue / 'stdout.log').write_text('Plan demo\nWave 1:\nfirst\nWave 2:\nsecond\nPlan progress: 2/2 completed\n')
    job = root / 'jobs' / 'task'
    job.mkdir()
    (job / 'task.json').write_text(json.dumps({'task_id': 'a', 'task_plan': 'demo', 'parent_job': 'queue'}))
    (job / 'stdout.log').write_text('start\nsecurity: pass\njustification: looks good\ntoken=abc123\n')
    return tmp_path


def test_stages(project):
    plan = build_stage_detail(project, 'demo', 'plan', 'demo')
    assert len(plan['events']) == 4
    assert 'Plan progress:' in plan['log']['text'] and 'first' not in plan['log']['text']
    wave = build_stage_detail(project, 'demo', 'wave', '1')
    assert len(wave['events']) == 2 and 'first' in wave['log']['text'] and 'second' not in wave['log']['text']
    task = build_stage_detail(project, 'demo', 'task', 'a')
    assert len(task['events']) == 2 and 'abc123' not in task['log']['text']
    coder = build_stage_detail(project, 'demo', 'agent', 'a', 'coder')
    assert [e['type'] for e in coder['events']] == ['dispatch']
    validator = build_stage_detail(project, 'demo', 'agent', 'a', 'security')
    assert [e['type'] for e in validator['events']] == ['validate']
    assert 'looks good' in validator['log']['text']
    assert build_stage_detail(project, 'demo', 'agent', 'a', 'unknown') is None


def test_missing_and_unsafe(project):
    assert build_stage_detail(project, 'missing', 'plan', 'missing') is None
    assert build_stage_detail(project, 'demo', 'task', '../a') is None
    assert build_stage_detail(project, 'demo', 'task', 'b')['log'] is None
    assert build_stage_detail(project, 'demo', 'task', 'b')['note']


def test_tail_and_secrets(project):
    path = project / '.snodo/jobs/task/stdout.log'
    path.write_text('x' * (MAX_LOG_BYTES + 1) + '\nsndo_abcdefgh sk-abcdef ghp_abcdef Bearer abcdef\n')
    log = build_stage_detail(project, 'demo', 'task', 'a')['log']
    assert log['truncated']
    for secret in ('sndo_abcdefgh', 'sk-abcdef', 'ghp_abcdef', 'Bearer abcdef'):
        assert secret not in log['text']


def test_symlinked_log_is_not_read(project, tmp_path):
    outside = tmp_path / 'secret'
    outside.write_text('private')
    log = project / '.snodo/jobs/task/stdout.log'
    log.unlink()
    log.symlink_to(outside)
    assert build_stage_detail(project, 'demo', 'task', 'a')['log'] is None
