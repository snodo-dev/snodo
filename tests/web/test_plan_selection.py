import json
import os

from snodo.infrastructure.plan_selection import validator_selection
from snodo.web.plan_stage import MAX_LOG_BYTES


def job(tmp_path, name, task, log=None, plan='plan', timestamp=1):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': task, 'task_plan': plan}))
    if log is not None:
        (directory / 'stdout.log').write_text(log)
    os.utime(directory, (timestamp, timestamp))
    return directory


def test_selected_and_started_lines(tmp_path):
    job(tmp_path, 'one', 'a', '\n'.join([
        '    security: model selected qwen4 (decided_by=jev, p=0.85, runner_up=other (p=0.10))',
        '    security: started (model different)',
        '    adr: model selected fallback (decided_by=default)',
        '    review: model selected model-x (decided_by=jev)',
        '    only-started: started (model ignored)',
        '    broken: model selected bad (decided_by=jev, p=invalid)',
    ]))
    assert validator_selection(tmp_path, 'plan', ['a', 'missing']) == {
        'a': {
            'security': {'model': 'qwen4', 'decided_by': 'jev', 'probability': 0.85},
            'adr': {'model': 'fallback', 'decided_by': 'default', 'probability': None},
            'review': {'model': 'model-x', 'decided_by': 'jev', 'probability': None},
        }
    }


def test_newest_matching_job_wins(tmp_path):
    job(tmp_path, 'old', 'a', '    adr: model selected old (decided_by=jev)', timestamp=1)
    job(tmp_path, 'new', 'a', '    adr: model selected new (decided_by=jev)', timestamp=2)
    job(tmp_path, 'other', 'a', '    adr: model selected wrong (decided_by=jev)', plan='other', timestamp=3)
    assert validator_selection(tmp_path, 'plan', ['a']) == {
        'a': {'adr': {'model': 'new', 'decided_by': 'jev', 'probability': None}}
    }


def test_missing_unreadable_and_unexpected_errors(tmp_path, monkeypatch):
    job(tmp_path, 'old', 'missing', '    adr: model selected old (decided_by=jev)', timestamp=1)
    job(tmp_path, 'missing', 'missing', timestamp=2)
    job(tmp_path, 'unreadable', 'unreadable', 'ignored')
    job(tmp_path, 'good', 'good', '    adr: model selected good (decided_by=jev)')
    from snodo.infrastructure import plan_selection
    original = plan_selection._tail

    def tail(directory, root):
        if directory.name == 'unreadable':
            raise PermissionError('unreadable')
        return original(directory, root)

    monkeypatch.setattr(plan_selection, '_tail', tail)
    assert validator_selection(tmp_path, 'plan', ['missing', 'unreadable', 'good']) == {
        'missing': {}, 'unreadable': {},
        'good': {'adr': {'model': 'good', 'decided_by': 'jev', 'probability': None}},
    }


def test_bounded_log_and_symlink(tmp_path):
    job(tmp_path, 'long', 'long', '    lost: model selected old (decided_by=jev)\n'
        + 'x' * MAX_LOG_BYTES + '\n    kept: model selected new (decided_by=jev)\n')
    outside = tmp_path / 'outside.log'
    outside.write_text('    secret: model selected hidden (decided_by=jev)')
    directory = job(tmp_path, 'link', 'link')
    (directory / 'stdout.log').symlink_to(outside)
    assert validator_selection(tmp_path, 'plan', ['long', 'link']) == {
        'long': {'kept': {'model': 'new', 'decided_by': 'jev', 'probability': None}}, 'link': {}
    }
    assert validator_selection(tmp_path, '../plan', ['long']) == {}


def test_web_modules_do_not_reference_dashboard():
    from pathlib import Path

    from snodo.infrastructure import plan_selection, plan_selection_log

    for module in (plan_selection, plan_selection_log):
        source = Path(module.__file__).read_text()
        assert 'snodo.dashboard' not in source
