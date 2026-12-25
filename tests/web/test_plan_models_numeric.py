import json
import os

from snodo.infrastructure.plan_models import validator_models


def job(tmp_path, usage):
    directory = tmp_path / '.snodo' / 'jobs' / 'one'
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': 'a', 'task_plan': 'plan'}))
    (directory / 'state.json').write_text(json.dumps({'usage': usage}))
    os.utime(directory, (1, 1))


def entry(model, timestamp, served_model=None):
    return {'role': 'validator:adr', 'model': model, 'served_model': served_model, 'timestamp': timestamp}


def test_numeric_timestamp_uses_served_model(tmp_path):
    job(tmp_path, [entry('requested', 1700000000.5, 'served')])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'served'}}


def test_newest_numeric_timestamp_wins(tmp_path):
    job(tmp_path, [entry('new', 100.5), entry('old', 99)])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'new'}}


def test_bool_timestamp_is_ignored(tmp_path):
    job(tmp_path, [entry('valid', 0), entry('invalid', True), entry('also-invalid', False)])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'valid'}}


def test_mixed_timestamps_prefer_numeric(tmp_path):
    job(tmp_path, [entry('string-first', '9999'), entry('numeric', 1), entry('string-last', 'zzzz')])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'numeric'}}


def test_nonfinite_timestamps_are_ignored(tmp_path):
    job(tmp_path, [entry('valid', 1), entry('nan', float('nan')), entry('infinity', float('inf'))])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'valid'}}
