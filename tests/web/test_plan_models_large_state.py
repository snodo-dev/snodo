import json
import os

from snodo.infrastructure.plan_models import validator_models


def job(tmp_path, name, task, usage, *, plan='plan', timestamp=1, padding=0):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': task, 'task_plan': plan}))
    (directory / 'state.json').write_text(json.dumps({'usage': usage, 'padding': 'x' * padding}))
    os.utime(directory, (timestamp, timestamp))
    return directory


def entry(model, timestamp=1):
    return {'role': 'validator:review', 'model': model, 'timestamp': timestamp}


def test_large_state_retains_models(tmp_path):
    directory = job(tmp_path, 'large', 'a', [entry('old'), entry('new', 2)], padding=300 * 1024)
    assert 300 * 1024 < (directory / 'state.json').stat().st_size < 301 * 1024
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'review': 'new'}}


def test_above_limit_is_skipped_and_older_job_is_used(tmp_path):
    job(tmp_path, 'old', 'a', [entry('old')], timestamp=1)
    job(tmp_path, 'large', 'a', [entry('too-large')], timestamp=2, padding=16 * 1024 * 1024)
    job(tmp_path, 'only-large', 'b', [entry('too-large')], padding=16 * 1024 * 1024)
    assert validator_models(tmp_path, 'plan', ['a', 'b']) == {'a': {'review': 'old'}, 'b': {}}


def test_empty_newer_job_falls_back_only_to_same_task_and_plan(tmp_path):
    job(tmp_path, 'old', 'a', [entry('right')], timestamp=1)
    job(tmp_path, 'other-task', 'b', [entry('wrong-task')], timestamp=2)
    job(tmp_path, 'other-plan', 'a', [entry('wrong-plan')], plan='other', timestamp=3)
    job(tmp_path, 'new', 'a', [{'role': 'coder', 'model': 'coder', 'timestamp': 4}], timestamp=4)
    job(tmp_path, 'empty', 'c', [], timestamp=5)
    assert validator_models(tmp_path, 'plan', ['a', 'c']) == {'a': {'review': 'right'}, 'c': {}}


def test_newest_job_with_models_wins_without_merging(tmp_path):
    job(tmp_path, 'old', 'a', [entry('old'), {'role': 'validator:other', 'model': 'older', 'timestamp': 1}], timestamp=1)
    job(tmp_path, 'new', 'a', [entry('new')], timestamp=2)
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'review': 'new'}}
