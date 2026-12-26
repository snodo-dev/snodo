"""Tests for validator models reaching jobs older than the previous job window."""

import json
import os

import snodo.infrastructure.plan_models as plan_models
from snodo.infrastructure.plan_models import validator_models


def job(tmp_path, name, task, usage=None, plan='plan', timestamp=1):
    directory = tmp_path / '.snodo' / 'jobs' / name
    directory.mkdir(parents=True)
    (directory / 'task.json').write_text(json.dumps({'task_id': task, 'task_plan': plan}))
    (directory / 'state.json').write_text(json.dumps({'usage': usage}))
    os.utime(directory, (timestamp, timestamp))
    return directory


def entry(role, model, timestamp=1):
    return {'role': role, 'model': model, 'timestamp': timestamp}


def test_matching_job_600th_newest_is_found(tmp_path):
    job(tmp_path, 'target', 'a', [entry('validator:adr', 'old-model')], timestamp=1)
    for index in range(2, 601):
        job(tmp_path, f'newer-{index:03d}', 'b', [entry('validator:adr', 'other')], timestamp=index)
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'old-model'}}


def test_stops_reading_metadata_once_all_tasks_have_models(tmp_path, monkeypatch):
    job(tmp_path, 'newest', 'a', [entry('validator:adr', 'new')], timestamp=100)
    for index in range(1, 6):
        job(tmp_path, f'older-{index}', 'a', [entry('validator:adr', 'old')], timestamp=index)
    reads = []
    original = plan_models._metadata

    def counting_metadata(job_dir, root):
        reads.append(job_dir.name)
        return original(job_dir, root)

    monkeypatch.setattr(plan_models, '_metadata', counting_metadata)
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'new'}}
    assert reads == ['newest']


def test_newest_empty_job_falls_back_to_older_job(tmp_path):
    job(tmp_path, 'older', 'a', [entry('validator:adr', 'old-model')], timestamp=1)
    job(tmp_path, 'newer', 'a', [entry('coder', 'coder-model')], timestamp=2)
    assert validator_models(tmp_path, 'plan', ['a']) == {'a': {'adr': 'old-model'}}
