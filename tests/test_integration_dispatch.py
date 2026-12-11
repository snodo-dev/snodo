import pytest

from snodo.integrations.dispatch import IntegrationDispatchError, dispatch_operation


def targets():
    return [
        {"category": "trackers", "plugin": "github", "name": "one", "enabled": True, "settings": {}, "operations": ["sync"]},
        {"category": "trackers", "plugin": "gitlab", "name": "two", "enabled": True, "settings": {}, "operations": ["sync"]},
        {"category": "trackers", "plugin": "github", "name": "off", "enabled": False, "settings": {}, "operations": ["sync"]},
    ]


def test_dispatches_all_enabled_and_plugin_and_instance_selectors():
    def perform(target):
        return target["name"]
    assert [r["name"] for r in dispatch_operation("trackers", "sync", targets(), None, perform)["results"]] == ["one", "two"]
    assert [r["name"] for r in dispatch_operation("trackers", "sync", targets(), "github", perform)["results"]] == ["one"]
    assert [r["name"] for r in dispatch_operation("trackers", "sync", targets(), "github:off", perform)["results"]] == ["off"]


def test_unknown_selector_and_no_enabled_targets():
    with pytest.raises(IntegrationDispatchError, match="configured targets"):
        dispatch_operation("trackers", "sync", targets(), "missing", lambda _: None)
    with pytest.raises(IntegrationDispatchError, match="protocol section"):
        dispatch_operation("trackers", "sync", [{**targets()[0], "enabled": False}], None, lambda _: None)


def test_failure_does_not_stop_other_targets_and_secret_is_redacted():
    configured = targets()[:2]
    configured[0]["settings"] = {"token": "shh-secret"}

    def perform(target):
        if target["plugin"] == "github":
            raise RuntimeError("failed shh-secret")
        return "ok"

    result = dispatch_operation("trackers", "sync", configured, None, perform)
    assert result["ok"] is False
    assert result["results"][0]["ok"] is False
    assert "shh-secret" not in result["results"][0]["error"]
    assert result["results"][1]["result"] == "ok"


def test_undeclared_operation_is_a_target_failure():
    target = {**targets()[0], "operations": []}
    result = dispatch_operation("trackers", "sync", [target], None, lambda _: None)
    assert not result["ok"]
    assert "does not declare" in result["results"][0]["error"]
