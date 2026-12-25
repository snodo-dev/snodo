"""Tests for infrastructure plan job usage totals."""

import json
import os

from snodo.infrastructure.plan_usage import plan_usage


EMPTY = {'input_tokens': None, 'output_tokens': None, 'generation_seconds': None, 'calls': 0}


def job(root, name, usage, plan='example', task='a'):
    directory = root / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_plan': plan, 'task_id': task}))
    (directory / 'state.json').write_text(json.dumps({'usage': usage}))
    return directory


def test_plan_usage_retries_and_filtering(tmp_path):
    job(tmp_path, 'first', [
        {'timestamp': 99, 'input_tokens': 100, 'output_tokens': 100, 'duration_ms': 500},
        {'timestamp': 100, 'input_tokens': 10, 'output_tokens': 4, 'duration_ms': 2000},
        {'timestamp': 101, 'input_tokens': 3, 'output_tokens': None, 'duration_ms': 9000},
    ])
    job(tmp_path, 'retry', [{'timestamp': '1970-01-01T00:01:41Z', 'input_tokens': 2,
                             'output_tokens': 6, 'duration_ms': 1000}])
    job(tmp_path, 'other-plan', [{'input_tokens': 999}], plan='other')
    job(tmp_path, 'other-task', [{'input_tokens': 999}], task='b')
    result = plan_usage(tmp_path, 'example', ['a'], since=100)
    assert result == {'input_tokens': 15, 'output_tokens': 10, 'generation_seconds': 3, 'calls': 3}
    assert set(result) == set(EMPTY)


def test_plan_usage_totals_per_task(tmp_path):
    job(tmp_path, 'a-one', [{'input_tokens': 5, 'output_tokens': 7, 'duration_ms': 1500}], task='a')
    job(tmp_path, 'a-two', [{'input_tokens': 10, 'output_tokens': 20}], task='a')
    job(tmp_path, 'b-one', [{'input_tokens': 100, 'output_tokens': 200}], task='b')
    assert plan_usage(tmp_path, 'example', ['a']) == {
        'input_tokens': 15, 'output_tokens': 27, 'generation_seconds': 1.5, 'calls': 2}
    assert plan_usage(tmp_path, 'example', ['b']) == {
        'input_tokens': 100, 'output_tokens': 200, 'generation_seconds': None, 'calls': 1}
    assert plan_usage(tmp_path, 'example', ['a', 'b']) == {
        'input_tokens': 115, 'output_tokens': 227, 'generation_seconds': 1.5, 'calls': 3}


def test_plan_usage_unknown_values_and_malformed_state(tmp_path):
    job(tmp_path, 'null', [{'input_tokens': None, 'output_tokens': True, 'duration_ms': 100},
                           {'input_tokens': False, 'output_tokens': None, 'duration_ms': 100}])
    broken = job(tmp_path, 'broken', [])
    (broken / 'state.json').write_text('{')
    assert plan_usage(tmp_path, 'example', ['a']) == EMPTY
    job(tmp_path, 'zero', [{'input_tokens': 0, 'output_tokens': 0, 'duration_ms': 100}])
    assert plan_usage(tmp_path, 'example', ['a']) == {
        'input_tokens': 0, 'output_tokens': 0, 'generation_seconds': None, 'calls': 1}


def test_plan_usage_includes_old_jobs(tmp_path):
    old = job(tmp_path, 'old', [{'output_tokens': 5, 'duration_ms': 500}])
    os.utime(old, (1, 1))
    for i in range(501):
        job(tmp_path, f'new-{i}', [], task='unrelated')
    assert plan_usage(tmp_path, 'example', ['a']) == {
        'input_tokens': None, 'output_tokens': 5, 'generation_seconds': 0.5, 'calls': 1}


def test_plan_usage_rejects_external_job(tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'task.json').write_text(json.dumps({'task_plan': 'example', 'task_id': 'a'}))
    (outside / 'state.json').write_text(json.dumps({'usage': [{'input_tokens': 10}]}))
    jobs = tmp_path / '.snodo' / 'jobs'
    jobs.mkdir(parents=True)
    (jobs / 'external').symlink_to(outside, target_is_directory=True)
    assert plan_usage(tmp_path, 'example', ['a']) == EMPTY
