"""Recorded plan stage evidence is scoped, bounded and redacted."""

import json
from datetime import datetime, timezone

import pytest
import yaml

from snodo.infrastructure.plan_audit_events import read_plan_events
from snodo.infrastructure.plan_detail import build_plan_detail
from snodo.web.plan_stage import MAX_JUSTIFICATION_CHARS, MAX_LOG_BYTES, build_stage_detail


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


@pytest.mark.parametrize('content', [None, '', 'waves: [invalid\n'])
def test_missing_empty_or_broken_plan_file(project, content):
    (project / '.snodo/plans/demo/plan.yml').unlink()
    if content is not None:
        (project / '.snodo/plans/demo/plan.yml').write_text(content)
    detail = build_stage_detail(project, 'demo', 'plan', 'demo')
    assert detail is not None
    assert [e['type'] for e in detail['events']] == ['plan_run']
    assert build_stage_detail(project, 'demo', 'wave', '1') is None
    assert build_stage_detail(project, 'demo', 'task', 'a') is None


def test_symlinked_plan_file_outside_is_not_read(project, tmp_path):
    outside = tmp_path / 'outside.yml'
    outside.write_text(yaml.safe_dump({'waves': [{'id': 99, 'tasks': ['secret']}]}))
    plan = project / '.snodo/plans/demo/plan.yml'
    plan.unlink()
    plan.symlink_to(outside)
    assert build_stage_detail(project, 'demo', 'wave', '99') is None
    assert build_stage_detail(project, 'demo', 'task', 'secret') is None
    detail = build_stage_detail(project, 'demo', 'plan', 'demo')
    assert detail is not None and [e['type'] for e in detail['events']] == ['plan_run']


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


def _write_events(project, events):
    lines = []
    for index, (kind, data) in enumerate(events):
        lines.append(json.dumps({
            'timestamp': f'2025-01-01T00:00:{index:02d}+00:00',
            'event_type': kind,
            'data': data,
        }))
    (project / '.snodo/audit.log').write_text('\n'.join(lines) + '\n')


def _write_task_state(project, task_id, started_at, completed_at):
    directory = project / '.snodo' / 'tasks' / task_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'state.json').write_text(json.dumps({
        'started_at': started_at,
        'completed_at': completed_at,
        'status': 'completed' if completed_at is not None else 'in_progress',
    }))


def test_validator_verdict_and_duration(project):
    _write_events(project, [
        ('validate', {
            'task_ref': 'a', 'phase': 'post_execute', 'outcome': 'warn',
            'validators_invoked': ['security'],
            'results': [{
                'validator_id': 'security', 'severity': 'warn',
                'severity_original': 'blocker', 'justification': 'looks good',
                'reused': True, 'model': 'validator-model',
            }],
        }),
    ])
    _write_task_state(project, 'a', 1000, 1042.5)
    detail = build_stage_detail(project, 'demo', 'agent', 'a', 'security')
    agent = detail['agent_detail']
    assert agent['role'] == 'validator'
    assert agent['model'] == 'validator-model'
    assert agent['duration_seconds'] == 42.5
    run, = agent['runs']
    assert run['t'] == datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
    assert (run['phase'], run['outcome']) == ('post_execute', 'warn')
    assert (run['severity'], run['severity_original']) == ('warn', 'blocker')
    assert run['justification'] == 'looks good'
    assert run['reused'] is True
    assert run['justification_truncated'] is False
    assert 'results' not in detail['events'][0]


def test_validator_runs_oldest_first(project):
    _write_events(project, [
        ('validate', {
            'task_ref': 'a', 'phase': 'pre_execute', 'outcome': 'pass',
            'validators_invoked': ['security'],
            'results': [{'validator_id': 'security', 'severity': 'pass',
                         'justification': 'first', 'model': 'model-one'}],
        }),
        ('validate', {
            'task_ref': 'a', 'phase': 'post_execute', 'outcome': 'warn',
            'validators_invoked': ['security'],
            'results': [{'validator_id': 'security', 'severity': 'warn',
                         'justification': 'second', 'model': 'model-two'}],
        }),
    ])
    agent = build_stage_detail(project, 'demo', 'agent', 'a', 'security')['agent_detail']
    assert agent['model'] == 'model-two'
    assert [run['justification'] for run in agent['runs']] == ['first', 'second']
    assert [run['severity'] for run in agent['runs']] == ['pass', 'warn']
    assert agent['runs'][0]['reused'] is None
    assert agent['runs'][0]['severity_original'] is None


def test_coder_agent_detail(project):
    _write_events(project, [
        ('dispatch', {'task_ref': 'a', 'phase': 'execute', 'outcome': 'pass',
                      'coder_model': 'coder-model'}),
    ])
    _write_task_state(project, 'a', 200, None)
    detail = build_stage_detail(project, 'demo', 'agent', 'a', 'coder')
    agent = detail['agent_detail']
    assert agent['role'] == 'coder'
    assert agent['model'] == 'coder-model'
    assert agent['duration_seconds'] is None
    run, = agent['runs']
    assert (run['phase'], run['outcome']) == ('execute', 'pass')
    assert 'severity' not in run and 'justification' not in run


def test_validator_without_results_has_nulls(project):
    _write_events(project, [
        ('validate', {'task_ref': 'a', 'phase': 'pre_execute', 'outcome': 'pass',
                      'validators_invoked': ['security']}),
    ])
    run, = build_stage_detail(project, 'demo', 'agent', 'a', 'security')['agent_detail']['runs']
    assert run['severity'] is None
    assert run['severity_original'] is None
    assert run['justification'] is None
    assert run['reused'] is None
    assert run['justification_truncated'] is False


def test_validator_malformed_results_do_not_raise(project):
    _write_events(project, [
        ('validate', {
            'task_ref': 'a', 'validators_invoked': ['security'],
            'results': ['not-a-record', {'validator_id': 'security',
                                         'severity': ['bad'], 'justification': 12}],
        }),
    ])
    run, = build_stage_detail(project, 'demo', 'agent', 'a', 'security')['agent_detail']['runs']
    assert run['severity'] is None and run['justification'] is None


def test_long_justification_is_cut(project):
    long_text = 'x' * (MAX_JUSTIFICATION_CHARS + 100)
    _write_events(project, [
        ('validate', {
            'task_ref': 'a', 'validators_invoked': ['security'],
            'results': [{'validator_id': 'security', 'severity': 'warn',
                         'justification': long_text}],
        }),
    ])
    run, = build_stage_detail(project, 'demo', 'agent', 'a', 'security')['agent_detail']['runs']
    assert len(run['justification']) == MAX_JUSTIFICATION_CHARS
    assert run['justification_truncated'] is True


def test_justification_secret_is_redacted(project):
    _write_events(project, [
        ('validate', {
            'task_ref': 'a', 'validators_invoked': ['security'],
            'results': [{'validator_id': 'security', 'severity': 'warn',
                         'justification': 'checked token=abc123 and looks good'}],
        }),
    ])
    detail = build_stage_detail(project, 'demo', 'agent', 'a', 'security')
    assert 'abc123' not in json.dumps(detail)
    assert '[redacted]' in detail['agent_detail']['runs'][0]['justification']


def test_plan_detail_payload_keeps_out_verdict_text(project):
    verdict = 'unique-verdict-text-marker'
    _write_events(project, [
        ('validate', {
            'task_ref': 'a', 'validators_invoked': ['security'],
            'results': [{'validator_id': 'security', 'severity': 'blocker',
                         'justification': verdict, 'model': 'secret-model'}],
        }),
    ])
    detail = build_plan_detail(project, 'demo')
    assert detail is not None
    assert verdict not in json.dumps(detail)
    assert all('results' not in event for event in detail['events'])
    events = read_plan_events(project, 'demo', ['a'])
    assert all('results' not in event for event in events)
