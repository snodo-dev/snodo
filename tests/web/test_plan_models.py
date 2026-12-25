import json
import os

from snodo.infrastructure.plan_models import validator_models


def job(tmp_path, name, task, usage=None, plan='plan', timestamp=1):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': task, 'task_plan': plan}))
    (directory / 'state.json').write_text(json.dumps({'usage': usage}))
    os.utime(directory, (timestamp, timestamp))
    return directory


def entry(role, model, timestamp, served_model=None):
    return {'role': role, 'model': model, 'served_model': served_model, 'timestamp': timestamp}


def test_models_and_latest_usage(tmp_path):
    job(tmp_path, 'one', 'a', [
        entry('validator:adr', 'requested', '2026-01-02', 'qwen4'),
        entry('validator:adr', 'older', '2026-01-01'),
        entry('validator:review', 'fallback', '2026-01-03', ''),
        entry('coder', 'private', '2026-01-04'),
        entry('validator:invalid', 123, '2026-01-04'),
    ])
    assert validator_models(tmp_path, 'plan', ['a', 'missing']) == {
        'a': {'adr': 'qwen4', 'review': 'fallback'}
    }


def test_retry_and_other_plan(tmp_path):
    job(tmp_path, 'old', 'a', [entry('validator:adr', 'old', '1')], timestamp=1)
    job(tmp_path, 'new', 'a', [entry('validator:adr', 'new', '2')], timestamp=2)
    job(tmp_path, 'other', 'a', [entry('validator:adr', 'wrong', '3')], plan='other', timestamp=3)
    job(tmp_path, 'no-usage', 'b', None)
    assert validator_models(tmp_path, 'plan', ['a', 'b']) == {'a': {'adr': 'new'}, 'b': {}}


def test_bad_files_do_not_hide_other_tasks(tmp_path):
    bad = job(tmp_path, 'bad', 'bad')
    (bad / 'state.json').write_text('{')
    big = job(tmp_path, 'big', 'big')
    (big / 'state.json').write_text(' ' * (128 * 1024 + 1))
    job(tmp_path, 'good', 'good', [entry('validator:adr', 'good-model', '1')])
    assert validator_models(tmp_path, 'plan', ['bad', 'big', 'good']) == {
        'bad': {}, 'big': {}, 'good': {'adr': 'good-model'}
    }


def test_unsafe_plan_and_symlink(tmp_path):
    outside = tmp_path / 'outside.json'
    outside.write_text(json.dumps({'usage': [entry('validator:adr', 'secret', '1')]}))
    directory = job(tmp_path, 'link', 'a')
    (directory / 'state.json').unlink()
    (directory / 'state.json').symlink_to(outside)
    assert validator_models(tmp_path, '../plan', ['a']) == {}
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {}}
