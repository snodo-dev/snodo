from concurrent.futures import ThreadPoolExecutor

from snodo.infrastructure.tracker_mapping import TrackerMappingStore


def put(store, tracker="jira", identity="site/project", plan="plan-a", kind="task", item="1", key="J-1"):
    return store.put_entry(tracker, identity, plan, kind, item, key, f"https://tracker/{key}", "in_progress")


def test_put_get_and_update_preserve_other_entries(tmp_path):
    store = TrackerMappingStore(tmp_path)
    put(store)
    put(store, item="2", key="J-2")
    updated = put(store, item="1", key="J-10")
    assert store.get_entry("jira", "site/project", "plan-a", "task", "1") == updated
    assert store.get_entry("jira", "site/project", "plan-a", "task", "2")["key"] == "J-2"


def test_tracker_identity_name_and_plan_are_isolated(tmp_path):
    store = TrackerMappingStore(tmp_path)
    put(store)
    put(store, tracker="linear", identity="site/team", plan="plan-b", key="L-1")
    assert store.get_entry("jira", "other/project", "plan-a", "task", "1") is None
    assert store.get_entry("jira", "site/project", "plan-b", "task", "1") is None
    assert store.get_entry("linear", "site/team", "plan-b", "task", "1")["key"] == "L-1"


def test_corrupt_file_reads_as_empty(tmp_path):
    store = TrackerMappingStore(tmp_path)
    store._directory.mkdir()
    store._path.write_text("not json")
    assert store.list_plan_entries("jira", "site", "plan") == {}


def test_concurrent_puts_do_not_lose_entries(tmp_path):
    store = TrackerMappingStore(tmp_path)
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(lambda i: put(store, item=str(i), key=f"J-{i}"), range(60)))
    assert len(store.list_plan_entries("jira", "site/project", "plan-a")) == 60
