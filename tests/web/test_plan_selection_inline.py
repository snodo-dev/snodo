import json
import os

from snodo.infrastructure.plan_selection import validator_selection


TICKET = '1.1_ticket'


def ticket_job(tmp_path, name, task, log=None, plan='plan', timestamp=1):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': task, 'task_plan': plan}))
    if log is not None:
        path = directory / 'stdout.log'
        path.write_text(log)
        os.utime(path, (timestamp, timestamp))
    os.utime(directory, (timestamp, timestamp))
    return directory


def run_job(tmp_path, name, log, timestamp=1):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'queue_run': True}))
    path = directory / 'stdout.log'
    path.write_text(log)
    os.utime(path, (timestamp, timestamp))
    os.utime(directory, (timestamp, timestamp))
    return directory


def ticket_log(model):
    return f'    security: model selected {model} (decided_by=jev)'


def run_log(plan, task, model):
    return '\n'.join([
        'Base branch: main',
        f'Plan: {plan}',
        '',
        'Wave 1:',
        f'  [{task}] executing...',
        f'    security: model selected {model} (decided_by=jev, p=0.85)',
        f'  [{task}] completed in 1s',
    ])


def chosen(model, probability=0.85):
    return {'security': {'model': model, 'decided_by': 'jev', 'probability': probability}}


def test_inline_ticket_gets_choices_from_run_log(tmp_path):
    run_job(tmp_path, 'run', run_log('plan', TICKET, 'qwen4'))
    assert validator_selection(tmp_path, 'plan', [TICKET]) == {TICKET: chosen('qwen4')}


def test_run_log_for_other_plan_is_ignored(tmp_path):
    run_job(tmp_path, 'run', run_log('other', TICKET, 'wrong'))
    assert validator_selection(tmp_path, 'plan', [TICKET]) == {}


def test_newer_run_log_beats_older_ticket_job(tmp_path):
    ticket_job(tmp_path, 'ticket', TICKET, ticket_log('old'), timestamp=10)
    run_job(tmp_path, 'run', run_log('plan', TICKET, 'new'), timestamp=20)
    assert validator_selection(tmp_path, 'plan', [TICKET]) == {TICKET: chosen('new')}


def test_newer_ticket_job_beats_older_run_log(tmp_path):
    run_job(tmp_path, 'run', run_log('plan', TICKET, 'old'), timestamp=10)
    ticket_job(tmp_path, 'ticket', TICKET, ticket_log('new'), timestamp=20)
    assert validator_selection(tmp_path, 'plan', [TICKET]) == {
        TICKET: chosen('new', None)
    }


def test_ticket_with_neither_attempt_stays_empty(tmp_path):
    assert validator_selection(tmp_path, 'plan', [TICKET]) == {}


def test_large_run_log_beyond_tail_limit_is_read(tmp_path):
    log = '\n'.join([
        'Plan: plan',
        'Wave 1:',
        f'  [{TICKET}] executing...',
        '    security: model selected big (decided_by=jev, p=0.5)',
        'x' * (300 * 1024),
    ])
    run_job(tmp_path, 'run', log)
    assert validator_selection(tmp_path, 'plan', [TICKET]) == {
        TICKET: chosen('big', 0.5)
    }


def test_unreadable_run_log_is_skipped(tmp_path, monkeypatch):
    ticket_job(tmp_path, 'ticket', TICKET, ticket_log('fallback'), timestamp=10)
    run_job(tmp_path, 'unreadable', run_log('plan', TICKET, 'skipped'), timestamp=20)
    other = '2.2_other'
    run_job(tmp_path, 'good-run', run_log('plan', other, 'good'), timestamp=5)
    from snodo.infrastructure import plan_selection
    original = plan_selection._run_log

    def run_log_reader(directory, jobs, plan_name):
        if directory.name == 'unreadable':
            raise PermissionError('unreadable')
        return original(directory, jobs, plan_name)

    monkeypatch.setattr(plan_selection, '_run_log', run_log_reader)
    assert validator_selection(tmp_path, 'plan', [TICKET, other]) == {
        TICKET: chosen('fallback', None),
        other: chosen('good'),
    }
