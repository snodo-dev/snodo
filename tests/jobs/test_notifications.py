"""Notification delivery and monitor behavior."""

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from snodo.jobs import notifications


class StubHandler(BaseHTTPRequestHandler):
    requests = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.requests.append((self.path, self.headers, body))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_args):
        pass


def server():
    StubHandler.requests = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


def test_webhook_json_and_ntfy_plain_posts():
    httpd = server()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        event = {"event": "test", "message": "job finished"}
        notifications.send({"type": "webhook", "url": base + "/hook"}, event)
        notifications.send({"type": "ntfy", "url": base + "/topic"}, event)
        assert StubHandler.requests[0][0] == "/hook"
        assert json.loads(StubHandler.requests[0][2]) == event
        assert StubHandler.requests[1][0] == "/topic"
        assert StubHandler.requests[1][2] == b"job finished"
        assert StubHandler.requests[1][1]["Title"] == "Snodo job update"
    finally:
        httpd.shutdown()


def test_chat_platform_payloads_render_the_actionable_message():
    httpd = server()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        event = {
            "event": "job_finished",
            "message": "project: job j_123 — plan nightly — task t_456 — job completed — Inspect: snodo logs j_123",
            "project": "project",
            "job_id": "j_123",
            "plan": "nightly",
            "task": "t_456",
            "command": "snodo logs j_123",
        }
        for kind in ("slack", "discord", "teams"):
            notifications.send({"type": kind, "url": f"{base}/{kind}"}, event)

        requests = {path.removeprefix("/"): json.loads(body) for path, _headers, body in StubHandler.requests}
        assert requests["slack"]["text"].startswith("✅ ")
        assert requests["slack"]["text"].endswith(event["message"])
        assert requests["discord"]["content"] == f"✅ {event['message']}"
        teams = requests["teams"]
        assert teams["type"] == "message"
        attachment = teams["attachments"][0]
        assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
        assert attachment["contentUrl"] is None
        assert attachment["content"]["type"] == "AdaptiveCard"
        assert attachment["content"]["version"] == "1.2"
        assert attachment["content"]["body"] == [{"type": "TextBlock", "text": f"✅ {event['message']}", "wrap": True}]
    finally:
        httpd.shutdown()


def test_job_identity_is_stable_across_worktree_plan_queue_and_gate_roots(tmp_path):
    main = tmp_path / "project"
    main.mkdir()
    subprocess.run(["git", "init", str(main)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(main), "config", "user.name", "Tests"], check=True)
    subprocess.run(["git", "-C", str(main), "config", "user.email", "tests@example.invalid"], check=True)
    (main / "tracked.txt").write_text("project\n")
    subprocess.run(["git", "-C", str(main), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(main), "commit", "-m", "initial"], check=True, capture_output=True)
    project_json = main / ".snodo" / "project.json"
    project_json.parent.mkdir()
    project_json.write_text(json.dumps({
        "project.id": "github.com/snodo-dev/snodo-cloud",
        "scope": "override",
        "display_name": "Snodo Cloud",
    }))

    worktree = tmp_path / "gates" / "snodo-b"
    worktree.parent.mkdir()
    subprocess.run(["git", "-C", str(main), "worktree", "add", str(worktree), "-b", "agent-test"], check=True, capture_output=True)
    gate = tmp_path / "gate-checkout"
    gate.mkdir()
    gate_project_json = gate / ".snodo" / "project.json"
    gate_project_json.parent.mkdir()
    gate_project_json.write_text(project_json.read_text())
    starting_points = (
        (worktree, {"task_id": "t_worktree"}, "task t_worktree"),
        (main, {"plan_name": "nightly", "task_id": "t_plan"}, "plan nightly — task t_plan"),
        (main, {"queue_run": True, "queue": "overnight", "task_id": "t_queue"}, "task t_queue"),
        (gate, {"task_id": "t_gate"}, "task t_gate"),
    )
    for root, task, expected_context in starting_points:
        message, details = notifications._job_message(root, "j_123", task, "job completed")

        assert message.startswith(f"**Snodo Cloud** · {details['host']}\n")
        assert f"{expected_context} — job completed — Inspect: snodo logs j_123" in message
        assert details["project"] == "Snodo Cloud"
        assert details["host"]


def test_notification_targets_prominently_format_project_and_host():
    event = {
        "event": "job_finished",
        "message": "**Snodo Cloud** · gpu2\njob j_123 — plan nightly — task t_456 — job completed — Inspect: snodo logs j_123",
        "project": "Snodo Cloud",
        "host": "gpu2",
        "job_id": "j_123",
        "plan": "nightly",
        "task": "t_456",
        "command": "snodo logs j_123",
    }
    httpd = server()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        for kind in ("webhook", "ntfy", "slack", "discord", "teams"):
            notifications.send({"type": kind, "url": f"{base}/{kind}"}, event)

        requests = {path.removeprefix("/"): (headers, body) for path, headers, body in StubHandler.requests}
        assert requests["ntfy"][0]["Title"] == "Snodo Cloud - gpu2"
        assert requests["ntfy"][1].decode().startswith("✅ **Snodo Cloud** · gpu2\n")
        assert json.loads(requests["slack"][1])["text"].startswith("✅ *Snodo Cloud* · gpu2\n")
        assert json.loads(requests["discord"][1])["content"].startswith("✅ **Snodo Cloud** · gpu2\n")
        card = json.loads(requests["teams"][1])["attachments"][0]["content"]
        assert card["body"][0] == {
            "type": "TextBlock", "text": "✅ Snodo Cloud", "weight": "Bolder", "size": "Medium", "wrap": True,
        }
        assert card["body"][1]["text"] == "Runner: gpu2"
        assert card["body"][2]["text"].startswith("job j_123 — plan nightly")
        webhook = json.loads(requests["webhook"][1])
        assert webhook["project"] == "Snodo Cloud"
        assert webhook["host"] == "gpu2"
    finally:
        httpd.shutdown()


def test_job_finished_status_icons_are_distinct_and_shared_across_sinks():
    httpd = server()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        message = "**Snodo Cloud** · gpu2\njob j_123 — outcome — Inspect: snodo logs j_123"
        situations = (("success", "✅"), ("warn_recovered", "⚠️"), ("human_decision", "✋"),
                      ("blocked", "⛔"), ("engine_fault", "❌"))
        targets = ("slack", "discord", "teams", "webhook", "ntfy")
        for situation, _icon in situations:
            event = {"event": "job_finished", "situation": situation, "message": message, "reason": "reason",
                     "project": "Snodo Cloud", "host": "gpu2", "job_id": "j_123", "status": "completed",
                     "exit_code": 0, "command": "snodo logs j_123"}
            for kind in targets:
                notifications.send({"type": kind, "url": f"{base}/{kind}"}, event)

        for index, (situation, icon) in enumerate(situations):
            offset = index * len(targets)
            group = StubHandler.requests[offset:offset + len(targets)]
            bodies = {path.removeprefix("/"): body for path, _headers, body in group}
            assert json.loads(bodies["webhook"])["situation"] == situation
            assert json.loads(bodies["webhook"])["reason"] == "reason"
            webhook = json.loads(bodies["webhook"])
            assert webhook["message"] == f"{icon} {message}"
            assert {key: webhook[key] for key in ("project", "host", "job_id", "status", "exit_code", "command")} == {
                key: event[key] for key in ("project", "host", "job_id", "status", "exit_code", "command")
            }
            assert bodies["ntfy"] == f"{icon} {message}".encode()
            assert json.loads(bodies["discord"])["content"] == f"{icon} {message}"
            assert json.loads(bodies["slack"])["text"].startswith(f"{icon} ")
            card = json.loads(bodies["teams"])["attachments"][0]["content"]
            assert card["body"][0]["text"].startswith(f"{icon} ")
    finally:
        httpd.shutdown()


def test_every_emitted_event_has_a_unique_icon_and_silence_starts_with_hourglass():
    assert set(notifications.EVENT_ICONS) == notifications.EVENTS
    assert len(set(notifications.EVENT_ICONS.values())) == len(notifications.EVENTS)
    assert notifications._event_icon("job_silent") == "⏳"
    for event_type, icon in notifications.EVENT_ICONS.items():
        assert notifications._event_icon(event_type) == icon

    httpd = server()
    try:
        event = {"event": "job_silent", "message": "job j_1 — no log activity for 900s — Inspect: snodo logs j_1"}
        for kind in ("webhook", "ntfy", "slack", "discord", "teams"):
            notifications.send({"type": kind, "url": f"http://127.0.0.1:{httpd.server_port}/{kind}"}, event)
        messages = {path.removeprefix("/"): body for path, _headers, body in StubHandler.requests}
        assert json.loads(messages["webhook"])["message"].startswith("⏳ ")
        assert messages["ntfy"].decode().startswith("⏳ ")
        assert json.loads(messages["slack"])["text"].startswith("⏳ ")
        assert json.loads(messages["discord"])["content"].startswith("⏳ ")
        teams = json.loads(messages["teams"])["attachments"][0]["content"]
        assert teams["body"][0]["text"].startswith("⏳ ")
    finally:
        httpd.shutdown()


def test_job_identity_falls_back_to_project_id_then_folder(tmp_path, monkeypatch):
    root = tmp_path / "checkout-name"
    root.mkdir()
    monkeypatch.setattr("socket.gethostname", lambda: "runner-a")
    monkeypatch.setattr("snodo.project.get_project_id", lambda _root: ("github.com/org/project", "remote"))
    message, details = notifications._job_message(root, "j_1", {}, "job failed")
    assert message.startswith("**github.com/org/project** · runner-a\n")
    assert details["project"] == "github.com/org/project"

    monkeypatch.setattr("snodo.project.get_project_id", lambda _root: ("", "local"))
    message, details = notifications._job_message(root, "j_1", {}, "job failed")
    assert message.startswith("**checkout-name** · runner-a\n")
    assert details["project"] == "checkout-name"


def test_notify_test_sends_to_every_configured_target_type(monkeypatch):
    httpd = server()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        kinds = ("webhook", "ntfy", "slack", "discord", "teams")
        monkeypatch.setattr(notifications, "_settings", lambda: {
            "targets": [{"type": kind, "name": kind, "url": f"{base}/{kind}"} for kind in kinds],
        })

        results = notifications.test_targets()

        assert results == [(kind, True) for kind in kinds]
        assert [request[0] for request in StubHandler.requests] == [f"/{kind}" for kind in kinds]
        bodies = [json.loads(body) if path != "/ntfy" else body.decode() for path, _headers, body in StubHandler.requests]
        assert bodies[0]["event"] == "test"
        assert bodies[1] == "Snodo notification test — notifications are configured."
        assert bodies[2] == {"text": "Snodo notification test — notifications are configured."}
        assert bodies[3]["content"] == "Snodo notification test — notifications are configured."
        assert bodies[4]["attachments"][0]["content"]["type"] == "AdaptiveCard"
    finally:
        httpd.shutdown()


def test_notification_url_and_token_resolve_environment_references(monkeypatch):
    monkeypatch.setenv("SNODO_TEST_HOOK", "http://127.0.0.1/hook")
    monkeypatch.setenv("SNODO_TEST_TOKEN", "secret-token")
    targets = notifications._targets({"targets": [{
        "type": "slack", "url": "env:SNODO_TEST_HOOK", "token": "env:SNODO_TEST_TOKEN",
    }]})
    assert targets == [{"type": "slack", "url": "http://127.0.0.1/hook", "token": "secret-token"}]


def test_missing_environment_reference_warns_once_and_does_not_affect_job(tmp_path, monkeypatch, caplog):
    root = tmp_path
    job = root / ".snodo" / "jobs" / "j_missing-reference"
    job.mkdir(parents=True)
    state = {"status": "completed", "exit_code": 0, "started_at": 1}
    (job / "task.json").write_text(json.dumps({"description": "Completed work"}))
    (job / "state.json").write_text(json.dumps(state))
    monkeypatch.delenv("SNODO_MISSING_HOOK", raising=False)
    monkeypatch.setattr(notifications, "_settings", lambda: {
        "targets": [{"type": "slack", "url": "env:SNODO_MISSING_HOOK"}],
        "events": ["job_finished"],
    })

    notifications.monitor(str(root), job.name)
    notifications.monitor(str(root), job.name)

    assert json.loads((job / "state.json").read_text()) == state
    assert sum("Unable to resolve notification url reference" in record.message for record in caplog.records) == 1


def test_filtering_deduplication_and_delivery_failure_are_best_effort(tmp_path, monkeypatch):
    httpd = server()
    try:
        root = tmp_path
        monkeypatch.setattr(notifications, "_settings", lambda: {
            "targets": [{"type": "webhook", "url": f"http://127.0.0.1:{httpd.server_port}/hook"}],
            "events": ["job_finished"],
        })
        notifications._notify(root, "ignored", "task_halted", "halt", {})
        assert StubHandler.requests == []
        notifications._notify(root, "one", "job_finished", "finished", {})
        notifications._notify(root, "one", "job_finished", "finished", {})
        assert len(StubHandler.requests) == 1

        monkeypatch.setattr(notifications, "_settings", lambda: {
            "targets": [{"type": "webhook", "url": "http://127.0.0.1:1/unreachable"}],
            "events": ["job_finished"],
        })
        # A target failure is swallowed and still claimed once.
        notifications._notify(root, "failure", "job_finished", "finished", {})
        notifications._notify(root, "failure", "job_finished", "finished", {})
    finally:
        httpd.shutdown()



def test_notify_delivery_strategies(tmp_path, monkeypatch, caplog):
    targets = [{"type": "webhook", "url": f"https://target-{index}.invalid"} for index in range(3)]
    sent = []

    def exercise(strategy, failures=()):
        sent.clear()
        monkeypatch.setattr(notifications, "_settings", lambda: {
            "targets": targets, "events": ["job_finished"], "delivery_strategy": strategy,
        })
        monkeypatch.setattr(notifications, "_claim", lambda *_args: True)

        def deliver(target, _payload):
            index = targets.index(target)
            sent.append(index)
            if index in failures:
                raise RuntimeError("private endpoint detail")

        monkeypatch.setattr(notifications, "send", deliver)
        notifications._notify(tmp_path, f"event-{strategy}-{failures}", "job_finished", "done", {})
        return sent.copy()

    assert exercise("all", failures=(1,)) == [0, 1, 2]
    assert exercise("first") == [0]
    assert exercise("first", failures=(0,)) == [0, 1]
    assert exercise("first", failures=(0, 1, 2)) == [0, 1, 2]
    assert exercise("none") == []
    assert exercise("unknown", failures=(1,)) == [0, 1, 2]
    assert exercise("backoff", failures=(0,)) == [0, 0, 0, 1]
    assert all("private endpoint detail" not in record.message for record in caplog.records)


def test_backoff_retries_target_until_success_then_stops(tmp_path, monkeypatch):
    targets = [
        {"type": "webhook", "url": "https://private.example/first", "token": "private-token"},
        {"type": "webhook", "url": "https://later.example/hook"},
    ]
    attempts = []
    waits = []
    monkeypatch.setattr(notifications, "_settings", lambda: {
        "targets": targets, "events": ["job_finished"], "delivery_strategy": "backoff",
    })
    monkeypatch.setattr(notifications, "_targets", lambda _settings: targets)
    monkeypatch.setattr(notifications, "_claim", lambda *_args: True)

    def deliver(target, _payload):
        attempts.append(target)
        if target is targets[0] and attempts.count(targets[0]) < 3:
            raise RuntimeError("https://private.example/first private-token")

    monkeypatch.setattr(notifications, "send", deliver)
    monkeypatch.setattr(notifications, "_sleep", waits.append)
    notifications._notify(tmp_path, "backoff-success", "job_finished", "done", {})

    assert attempts == [targets[0]] * 3
    assert waits == [1, 2]


def test_backoff_exhaustion_waits_then_tries_next_target(tmp_path, monkeypatch, caplog):
    targets = [
        {"type": "webhook", "url": "https://private.example/first", "token": "private-token"},
        {"type": "webhook", "url": "https://later.example/hook"},
    ]
    attempts = []
    waits = []
    monkeypatch.setattr(notifications, "_settings", lambda: {
        "targets": targets, "events": ["job_finished"], "delivery_strategy": "backoff",
    })
    monkeypatch.setattr(notifications, "_targets", lambda _settings: targets)
    monkeypatch.setattr(notifications, "_claim", lambda *_args: True)

    def fail_first(target, _payload):
        attempts.append(target)
        if target["url"] == targets[0]["url"]:
            raise RuntimeError("https://private.example/first private-token")

    monkeypatch.setattr(notifications, "send", fail_first)
    monkeypatch.setattr(notifications, "_sleep", waits.append)
    notifications._notify(tmp_path, "backoff-exhausted", "job_finished", "done", {})

    assert attempts == [targets[0]] * 3 + [targets[1]]
    assert waits == [1, 2]
    output = "\n".join(record.getMessage() for record in caplog.records)
    assert "https://private.example/first" not in output
    assert "private-token" not in output
    assert "target 1 on attempt 1" in output
    assert "target 1 on attempt 3" in output


def test_backoff_first_attempt_success_does_not_wait(tmp_path, monkeypatch):
    target = {"type": "webhook", "url": "https://target.example/hook"}
    attempts = []
    waits = []
    monkeypatch.setattr(notifications, "_settings", lambda: {
        "targets": [target], "events": ["job_finished"], "delivery_strategy": "backoff",
    })
    monkeypatch.setattr(notifications, "_targets", lambda _settings: [target])
    monkeypatch.setattr(notifications, "_claim", lambda *_args: True)
    monkeypatch.setattr(notifications, "send", lambda *_args: attempts.append(target))
    monkeypatch.setattr(notifications, "_sleep", waits.append)

    notifications._notify(tmp_path, "backoff-immediate-success", "job_finished", "done", {})

    assert attempts == [target]
    assert waits == []


def test_notify_test_targets_ignores_delivery_strategy(monkeypatch):
    for strategy in ("first", "none"):
        sent = []
        monkeypatch.setattr(notifications, "_settings", lambda strategy=strategy: {
            "delivery_strategy": strategy,
            "targets": [{"type": "webhook", "name": str(index), "url": f"https://target-{index}.invalid"}
                        for index in range(3)],
        })
        monkeypatch.setattr(notifications, "send", lambda target, _event: sent.append(target["name"]))
        assert notifications.test_targets() == [("0", True), ("1", True), ("2", True)]
        assert sent == ["0", "1", "2"]


def test_silence_threshold_fires_once_and_ends_on_completion(tmp_path, monkeypatch):
    root = tmp_path
    job_id = "j_test"
    job = root / ".snodo" / "jobs" / job_id
    job.mkdir(parents=True)
    (job / "task.json").write_text(json.dumps({"task_id": "t_test", "description": "Build feature"}))
    (job / "state.json").write_text(json.dumps({"status": "running", "started_at": 1, "created_at": 1}))
    (job / "stdout.log").write_text("")
    os.utime(job / "stdout.log", (1, 1))
    now = [10]
    sent = []
    monkeypatch.setattr(notifications, "_settings", lambda: {"events": ["job_silent"], "silence_threshold_seconds": 5})
    monkeypatch.setattr(notifications, "_notify", lambda *args: sent.append(args))
    monkeypatch.setattr(notifications.time, "time", lambda: now[0])

    def advance(_seconds):
        now[0] += 5
        (job / "state.json").write_text(json.dumps({"status": "completed", "started_at": 1, "created_at": 1}))

    monkeypatch.setattr(notifications.time, "sleep", advance)
    notifications.monitor(str(root), job_id)
    silence_events = [entry for entry in sent if entry[2] == "job_silent"]
    assert len(silence_events) == 1


def test_monitor_reads_replaced_audit_log_without_repeating_event(tmp_path, monkeypatch):
    root = tmp_path
    job_id = "j_rotation"
    job = root / ".snodo" / "jobs" / job_id
    job.mkdir(parents=True)
    (job / "task.json").write_text(json.dumps({"task_id": "t_rotation", "description": "Rotate"}))
    (job / "state.json").write_text(json.dumps({"status": "running", "started_at": 1}))
    audit = root / ".snodo" / "audit.log"
    audit.parent.mkdir(parents=True, exist_ok=True)

    def event(event_hash):
        return json.dumps({
            "timestamp": "2026-01-01T00:00:00", "event_type": "halt",
            "task_ref": "t_rotation", "event_hash": event_hash, "halt_type": "blocked",
        }) + "\n"

    audit.write_text(event("already-sent"))
    sent = []
    monkeypatch.setattr(notifications, "_settings", lambda: {"events": ["task_halted"]})
    monkeypatch.setattr(notifications, "_targets", lambda _settings: [{"type": "webhook"}])
    monkeypatch.setattr(notifications, "send", lambda _target, payload: sent.append(payload))
    sleeps = [0]

    def rotate(_seconds):
        sleeps[0] += 1
        if sleeps[0] == 1:
            audit.rename(audit.with_suffix(".log.old"))
            audit.write_text(event("already-sent") + event("after-swap"))
        else:
            (job / "state.json").write_text(json.dumps({"status": "completed", "started_at": 1}))

    monkeypatch.setattr(notifications.time, "sleep", rotate)
    notifications.monitor(str(root), job_id)

    assert [payload["event"] for payload in sent] == ["task_halted", "task_halted"]
    assert len(list((root / ".snodo" / "notifications" / "sent").iterdir())) == 2


def test_config_redaction_hides_target_url_and_token():
    config = {"notifications": {"targets": [
        {"type": kind, "url": "https://secret.invalid/hook", "token": "top-secret"}
        for kind in ("webhook", "ntfy", "slack", "discord", "teams")
    ]}}
    redacted = notifications.redact_notifications(config)
    assert redacted["notifications"]["targets"][0]["url"] == "[redacted]"
    assert redacted["notifications"]["targets"][0]["token"] == "[redacted]"
    assert "secret.invalid" not in json.dumps(redacted)
    assert config["notifications"]["targets"][0]["token"] == "top-secret"


def test_config_show_redacts_notification_credentials(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from snodo.cli.main import app

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text(
        "notifications:\n"
        "  targets:\n"
        "    - type: webhook\n"
        "      name: private-hook\n"
        "      url: https://secret.invalid/path?token=URLSECRET\n"
        "      token: TOKENSECRET\n"
    )
    result = CliRunner().invoke(app, ["config", "show"])
    assert result.exit_code == 0, result.output
    assert "private-hook" in result.output
    assert "secret.invalid" not in result.output
    assert "URLSECRET" not in result.output
    assert "TOKENSECRET" not in result.output


def test_notification_failure_does_not_change_terminal_job(tmp_path, monkeypatch):
    root = tmp_path
    job = root / ".snodo" / "jobs" / "j_failed-delivery"
    job.mkdir(parents=True)
    (job / "task.json").write_text(json.dumps({"description": "Completed work"}))
    state = {"status": "completed", "exit_code": 0, "started_at": 1}
    (job / "state.json").write_text(json.dumps(state))
    monkeypatch.setattr(notifications, "_settings", lambda: {
        "targets": [{"type": "ntfy", "url": "http://127.0.0.1:1/topic"}],
        "events": ["job_finished"],
    })
    notifications.monitor(str(root), job.name)
    assert json.loads((job / "state.json").read_text()) == state


def test_monitor_job_finished_situations_and_messages(tmp_path, monkeypatch):
    cases = [
        ("success", {"status": "completed", "exit_code": 0}, [], "✅", "Success", None),
        ("warn_recovered", {"status": "completed", "exit_code": 0, "halt": {"reason": "Recovered"}},
         [{"event_type": "subtask_spawned", "task_ref": "task-recovery"}], "⚠️", "Warn — recovered by task-recovery", "Recovered"),
        ("human_decision", {"status": "failed", "exit_code": 1,
         "halt": {"type": "disagreement", "adjudicable": True, "reason": "Choose a direction"}},
         [{"event_type": "disagreement_escalated"}], "✋", "Waiting for a human", "Choose a direction"),
        ("blocked", {"status": "failed", "exit_code": 1, "halt": {"reason": "Validator rejected result"}},
         [{"event_type": "recovery_exhausted"}], "⛔", "Blocked", "Validator rejected result"),
        ("engine_fault", {"status": "failed", "exit_code": 1,
         "halt": {"type": "internal_error", "reason": "Worker crashed"}},
         [], "❌", "Engine fault", "Worker crashed"),
    ]
    for index, (situation, state, events, icon, headline, reason) in enumerate(cases):
        root = tmp_path / str(index)
        job_id = f"j_{index}"
        job = root / ".snodo" / "jobs" / job_id
        job.mkdir(parents=True)
        (job / "task.json").write_text(json.dumps({"task_id": f"task-{index}"}))
        (job / "state.json").write_text(json.dumps({**state, "started_at": 1}))
        (root / ".snodo" / "audit.log").write_text("".join(json.dumps({
            "timestamp": "2026-01-01T00:00:00", "task_ref": f"task-{index}", **event,
        }) + "\n" for event in events))
        sent = []
        monkeypatch.setattr(notifications, "_settings", lambda: {"events": ["job_finished"]})
        monkeypatch.setattr(notifications, "_notify", lambda *args: sent.append(args))

        notifications.monitor(str(root), job_id)

        finished = [entry for entry in sent if entry[2] == "job_finished"]
        assert len(finished) == 1
        payload = finished[0]
        message, details = payload[3], payload[4]
        assert details["situation"] == situation
        assert details["reason"] == (reason or "")
        assert f"{headline}" in message
        assert f"Inspect: snodo logs {job_id}" in message
        if situation == "success":
            assert " — Success — Inspect:" in message
        else:
            assert reason in message
        assert notifications._event_icon("job_finished", details) == icon
        command = f"snodo authorize task-{index}"
        if situation == "human_decision":
            assert details["command"] == command
            assert f"Authorize: {command}" in message
        else:
            assert details["command"] == f"snodo logs {job_id}"
            assert "Authorize:" not in message


def test_monitor_task_halted_situations_reach_slack_and_webhook(tmp_path, monkeypatch):
    cases = [
        ("warn_recovered", {"status": "completed", "exit_code": 0, "halt": {"reason": "Recovered <now>"}},
         [{"event_type": "subtask_spawned", "task_ref": "task-recovery"}], "⚠️", "Warn — recovered by task-recovery", "Recovered \\<now\\>"),
        ("human_decision", {"status": "failed", "exit_code": 1,
         "halt": {"type": "disagreement", "adjudicable": True, "reason": "Choose *a* direction"}},
         [{"event_type": "disagreement_escalated"}], "✋", "Waiting for a human", "Choose \\*a\\* direction"),
        ("blocked", {"status": "failed", "exit_code": 1, "halt": {"reason": "Validator rejected result",
          "validator_results": [{"validator_id": "security-review", "severity": "blocker",
                                 "justification": "Unsafe input is accepted"}]}},
         [{"event_type": "recovery_exhausted"}], "⛔", "Blocked", "Validator rejected result"),
        ("engine_fault", {"status": "failed", "exit_code": 1,
         "halt": {"type": "internal_error", "reason": "Worker crashed"}},
         [], "❌", "Engine fault", "Worker crashed"),
    ]
    httpd = server()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        for index, (situation, state, ancillary, icon, headline, expected_reason) in enumerate(cases):
            root = tmp_path / str(index)
            job_id = f"j_halt_{index}"
            task_id = f"task-{index}"
            job = root / ".snodo" / "jobs" / job_id
            job.mkdir(parents=True)
            (job / "task.json").write_text(json.dumps({"task_id": task_id}))
            (job / "state.json").write_text(json.dumps({**state, "started_at": 1}))
            audit = root / ".snodo" / "audit.log"
            audit.parent.mkdir(parents=True, exist_ok=True)
            records = [
                {"timestamp": "2026-01-01T00:00:00", "task_ref": task_id, **item}
                for item in ancillary
            ]
            halt_fields = {"timestamp": "2026-01-01T00:00:00", "task_ref": task_id,
                           "halt_type": state.get("halt", {}).get("type", "blocked"),
                           "reason": state.get("halt", {}).get("reason", "")}
            records.append({**halt_fields, "event_type": "halt"})
            audit.write_text("".join(json.dumps(record) + "\n" for record in records))
            monkeypatch.setattr(notifications, "_settings", lambda: {
                "events": ["task_halted"],
                "targets": [
                    {"type": "slack", "url": f"{base}/slack-{index}"},
                    {"type": "webhook", "url": f"{base}/webhook-{index}"},
                ],
            })

            notifications.monitor(str(root), job_id)

            group = [request for request in StubHandler.requests
                     if request[0] in {f"/slack-{index}", f"/webhook-{index}"}]
            webhooks = [json.loads(body) for path, _headers, body in group if path == f"/webhook-{index}"]
            assert len([event for event in webhooks if event["event"] == "task_halted"]) == 1
            payload = next(event for event in webhooks if event["event"] == "task_halted")
            assert payload["situation"] == situation
            if situation == "blocked":
                expected_reason = expected_reason + "\nsecurity-review (blocker): Unsafe input is accepted"
            assert payload["reason"] == expected_reason
            assert f"{headline} — {expected_reason}" in payload["message"]
            slack = next(json.loads(body)["text"] for path, _headers, body in group if path == f"/slack-{index}")
            assert slack.startswith(f"{icon} ")
            assert f"{headline} — {expected_reason}" in slack
            command = f"snodo authorize {task_id}"
            if situation == "human_decision":
                assert payload["command"] == command
                assert f"Authorize: {command}" in payload["message"]
                assert f"Authorize: {command}" in slack
            else:
                assert payload["command"] == f"snodo logs {job_id}"
                assert "Authorize:" not in payload["message"]
            if situation == "warn_recovered":
                assert "task-recovery" in slack
    finally:
        httpd.shutdown()


def test_authorization_needed_message_has_reason_and_task_command_on_slack_and_webhook(tmp_path, monkeypatch):
    httpd = server()
    try:
        root = tmp_path
        job_id = "j_authorize"
        task_id = "task-1076"
        job = root / ".snodo" / "jobs" / job_id
        job.mkdir(parents=True)
        (job / "task.json").write_text(json.dumps({"task_id": task_id}))
        (job / "state.json").write_text(json.dumps({"status": "completed", "exit_code": 0, "started_at": 1}))
        audit = root / ".snodo" / "audit.log"
        audit.write_text(json.dumps({
            "timestamp": "2026-01-01T00:00:00", "task_ref": task_id,
            "event_type": "disagreement_escalated", "reason": "Choose *A* <B> @owner",
        }) + "\n")
        base = f"http://127.0.0.1:{httpd.server_port}"
        monkeypatch.setattr(notifications, "_settings", lambda: {
            "events": ["authorization_needed"],
            "targets": [
                {"type": "slack", "url": f"{base}/slack"},
                {"type": "webhook", "url": f"{base}/webhook"},
            ],
        })
        notifications.monitor(str(root), job_id)

        webhook = json.loads(next(body for path, _headers, body in StubHandler.requests if path == "/webhook"))
        slack = json.loads(next(body for path, _headers, body in StubHandler.requests if path == "/slack"))["text"]
        command = f"snodo authorize {task_id}"
        reason = r"Choose \*A\* \<B\> ＠owner"
        assert webhook["event"] == "authorization_needed"
        assert webhook["situation"] == "human_decision"
        assert webhook["reason"] == reason
        assert webhook["command"] == command
        assert "✋ **" in webhook["message"]
        assert f"Waiting for a human — {reason}" in webhook["message"]
        assert command in webhook["message"]
        assert slack.startswith("✋ ")
        assert f"Waiting for a human — {reason}" in slack
        assert command in slack
    finally:
        httpd.shutdown()


def test_halt_summary_bounds_long_validator_justification():
    from snodo.jobs.halt_summary import format_halt_summary

    summary = format_halt_summary({"validator_results": [{
        "validator_id": "security-review", "severity": "blocker", "justification": "x" * 1000,
    }]})
    assert len(summary) <= 600
    assert summary.startswith("security-review (blocker): ")
    assert summary.endswith("…")
