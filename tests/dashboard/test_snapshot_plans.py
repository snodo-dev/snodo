import json

from snodo.dashboard import snapshot_plans


def test_plan_row_facts_and_isolated_fact_failure(tmp_path, monkeypatch):
    p = tmp_path / '.snodo/plans/demo'
    p.mkdir(parents=True)
    (p / 'status.json').write_text('{}')
    monkeypatch.setattr(snapshot_plans, 'plans_delivery', lambda root: {'demo': 'in_main'})
    row = snapshot_plans.build_plan_rows(tmp_path, [{'name': 'demo', 'intent': 'x', 'tasks': {'a': 'completed'}, 'waves': [{'id': 'w', 'depends_on': [], 'tasks': ['a']}]}])[0]
    assert row['delivery'] == 'in_main'
    assert row['updated_at'] is not None
    assert row['tasks'] == {'a': 'completed'}
    assert row['waves'][0]['id'] == 'w'
    assert row['queue'] is None


def test_current_queue_is_read(tmp_path, monkeypatch):
    d = tmp_path / '.snodo'
    d.mkdir()
    (d / 'queues.json').write_text(json.dumps({'queues': {'urgent': ['demo']}}))
    monkeypatch.setattr(snapshot_plans, 'plans_delivery', lambda root: {})
    assert snapshot_plans.build_plan_rows(tmp_path, [{'name': 'demo'}])[0]['queue'] == 'urgent'


def test_fact_failure_does_not_fail_row(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot_plans, 'plans_delivery', lambda root: (_ for _ in ()).throw(OSError()))
    assert snapshot_plans.build_plan_rows(tmp_path, [{'name': 'missing'}])[0]['delivery'] is None


def test_cache_expires_after_fifteen_seconds(tmp_path, monkeypatch):
    snapshot_plans._CACHE.clear()
    calls = []
    monkeypatch.setattr(snapshot_plans, 'plans_delivery', lambda root: calls.append(1) or {})
    now = [0]
    def clock():
        return now[0]
    plans = [{'name': 'x'}]
    snapshot_plans.build_plan_rows(tmp_path, plans, clock)
    snapshot_plans.build_plan_rows(tmp_path, plans, clock)
    assert len(calls) == 1
    now[0] = 16
    snapshot_plans.build_plan_rows(tmp_path, plans, clock)
    assert len(calls) == 2
