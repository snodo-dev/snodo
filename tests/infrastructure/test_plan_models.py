"""Tests for infrastructure validator model names from job usage."""

import json
import os

from snodo.infrastructure.plan_models import validator_models


def job(tmp_path, name, task, usage=None, plan='plan', timestamp=1, padding=0):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': task, 'task_plan': plan}))
    (directory / 'state.json').write_text(json.dumps({'usage': usage, 'padding': 'x' * padding}))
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


def test_numeric_timestamp_uses_served_model(tmp_path):
    job(tmp_path, 'one', 'a', [entry('validator:adr', 'requested', 1700000000.5, 'served')])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'served'}}


def test_newest_numeric_timestamp_wins(tmp_path):
    job(tmp_path, 'one', 'a', [entry('validator:adr', 'new', 100.5), entry('validator:adr', 'old', 99)])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'new'}}


def test_bool_timestamp_is_ignored(tmp_path):
    job(tmp_path, 'one', 'a', [
        entry('validator:adr', 'valid', 0),
        entry('validator:adr', 'invalid', True),
        entry('validator:adr', 'also-invalid', False),
    ])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'valid'}}


def test_mixed_timestamps_prefer_numeric(tmp_path):
    job(tmp_path, 'one', 'a', [
        entry('validator:adr', 'string-first', '9999'),
        entry('validator:adr', 'numeric', 1),
        entry('validator:adr', 'string-last', 'zzzz'),
    ])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'numeric'}}


def test_nonfinite_timestamps_are_ignored(tmp_path):
    job(tmp_path, 'one', 'a', [
        entry('validator:adr', 'valid', 1),
        entry('validator:adr', 'nan', float('nan')),
        entry('validator:adr', 'infinity', float('inf')),
    ])
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'valid'}}


def large_entry(model, timestamp=1):
    return {'role': 'validator:review', 'model': model, 'timestamp': timestamp}


def test_large_state_retains_models(tmp_path):
    directory = job(tmp_path, 'large', 'a', [large_entry('old'), large_entry('new', 2)], padding=300 * 1024)
    assert 300 * 1024 < (directory / 'state.json').stat().st_size < 301 * 1024
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'review': 'new'}}


def test_above_limit_is_skipped_and_older_job_is_used(tmp_path):
    job(tmp_path, 'old', 'a', [large_entry('old')], timestamp=1)
    job(tmp_path, 'large', 'a', [large_entry('too-large')], timestamp=2, padding=16 * 1024 * 1024)
    job(tmp_path, 'only-large', 'b', [large_entry('too-large')], padding=16 * 1024 * 1024)
    assert validator_models(tmp_path, 'plan', ['a', 'b']) == {'a': {'review': 'old'}, 'b': {}}


def test_empty_newer_job_falls_back_only_to_same_task_and_plan(tmp_path):
    job(tmp_path, 'old', 'a', [large_entry('right')], timestamp=1)
    job(tmp_path, 'other-task', 'b', [large_entry('wrong-task')], timestamp=2)
    job(tmp_path, 'other-plan', 'a', [large_entry('wrong-plan')], plan='other', timestamp=3)
    job(tmp_path, 'new', 'a', [{'role': 'coder', 'model': 'coder', 'timestamp': 4}], timestamp=4)
    job(tmp_path, 'empty', 'c', [], timestamp=5)
    assert validator_models(tmp_path, 'plan', ['a', 'c']) == {'a': {'review': 'right'}, 'c': {}}


def test_newest_job_with_models_wins_without_merging(tmp_path):
    job(tmp_path, 'old', 'a', [large_entry('old'), {'role': 'validator:other', 'model': 'older', 'timestamp': 1}], timestamp=1)
    job(tmp_path, 'new', 'a', [large_entry('new')], timestamp=2)
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'review': 'new'}}
