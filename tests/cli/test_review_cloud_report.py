"""Tests for reporting `snodo review` to snodo cloud under interface 16."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from snodo.cli.commands import review_cmd
from snodo.infrastructure import cloud_live_answers, cloud_live_specs, cloud_liveness
from snodo.infrastructure import cloud_sync, liveness_now_sender
from snodo.infrastructure.audit import AuditLog, reset_global_audit_log
from snodo.infrastructure.cloud_lease import CloudLease

CLOUD_CONFIG = {
    "cloud": {
        "sync_enabled": True,
        "api_key": "sndo_live_testkey",
        "api_url": "https://api.snodo.test",
    },
}


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _repository(tmp_path: Path, *, project_id: bool = True) -> tuple[Path, str, str]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(root, "config", "user.email", "t@t.co")
    _git(root, "config", "user.name", "Test")
    (root / "secret_file.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-qb", "feature")
    (root / "secret_file.py").write_text("x = 2\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "head")
    head = _git(root, "rev-parse", "HEAD")
    if project_id:
        (root / ".snodo").mkdir()
        (root / ".snodo" / "project.json").write_text(json.dumps({
            "id": "local:test123",
            "project.id": "local:test123",
            "scope": "local",
        }), encoding="utf-8")
    return root, base, head


def _answer(text: str, *, input_tokens: int = 10, output_tokens: int = 5):
    return SimpleNamespace(
        result=text,
        error=None,
        usage=[{"input_tokens": input_tokens, "output_tokens": output_tokens}],
        trace={},
    )


def _findings_json() -> str:
    return json.dumps({
        "findings": [{
            "file": "SECRET_FILE_NAME.py",
            "line": 1,
            "wrong": "SECRET_FINDING_TEXT",
            "effect": "SECRET_EFFECT_TEXT",
        }],
    })


def _fake_models(*, fail: bool = False):
    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            numbers = [int(n) for n in re.findall(r"^(\d+)\. model:", query, re.M)]
            return _answer(json.dumps({"groups": [numbers]} if numbers else {"groups": []}))
        model = models[0]
        if fail:
            return SimpleNamespace(
                result="",
                error="SECRET_ERROR_TEXT",
                usage=[{"input_tokens": 12, "output_tokens": 3}],
                trace={},
            )
        if model == "openai/alpha":
            return _answer(_findings_json(), input_tokens=100, output_tokens=20)
        return _answer(_findings_json(), input_tokens=50, output_tokens=10)

    return fake


def _args(**values):
    defaults = {
        "base": None,
        "head": None,
        "pr": None,
        "model": ["openai/alpha", "openai/beta"],
        "output": None,
        "json": False,
    }
    defaults.update(values)
    return SimpleNamespace(**defaults)


class _Response:
    def __init__(self, status_code: int = 200, body: dict | None = None) -> None:
        self.status_code = status_code
        self.text = "ok"
        self.headers: dict[str, str] = {}
        self._body = body if body is not None else {"now": False}

    def json(self):
        return self._body


class _Cloud:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict, bytes]] = []
        self.lock = threading.Lock()

    def __call__(self, url: str, **kwargs):
        raw = kwargs.get("content")
        if isinstance(raw, bytes):
            body = json.loads(raw)
        else:
            body = json.loads(raw or b"{}")
        with self.lock:
            self.posts.append((url, body, raw or b""))
        return _Response(200)

    def liveness(self) -> list[dict]:
        return [body for url, body, _ in self.posts if "/i/" in url and "events" not in body]

    def ingest_events(self) -> list[dict]:
        events: list[dict] = []
        for url, body, _ in self.posts:
            if "events" in body:
                events.extend(body["events"])
        return events

    def wire_bytes(self) -> bytes:
        return b"".join(raw for _, _, raw in self.posts)


@pytest.fixture(autouse=True)
def _clean_cloud_state(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-review-cloud-test")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    monkeypatch.delenv("SNODO_CODER_SUBPROCESS", raising=False)
    monkeypatch.setattr(cloud_liveness, "resolve_home", lambda: home)
    monkeypatch.setattr(cloud_sync, "resolve_home", lambda: home)
    monkeypatch.setattr(cloud_live_answers, "resolve_home", lambda: home)
    monkeypatch.setattr(cloud_live_specs, "resolve_home", lambda: home)
    from snodo.infrastructure import cloud_lease

    cloud_lease.reset_admission_state()
    cloud_liveness.reset_liveness_state()
    liveness_now_sender.reset_now_sender()
    cloud_sync._pending_syncs.clear()
    cloud_sync._active_push_passes.clear()
    reset_global_audit_log()
    yield
    cloud_sync._pending_syncs.clear()
    cloud_sync._active_push_passes.clear()
    cloud_liveness.reset_liveness_state()
    liveness_now_sender.reset_now_sender()
    cloud_lease.reset_admission_state()
    reset_global_audit_log()


def _use_cloud(monkeypatch, version: int | None = 16, *, cloud: _Cloud | None = None):
    fake = cloud or _Cloud()
    lease = None
    if version is not None:
        lease = CloudLease(
            "jti-review", "lease-token", time.time() + 3600,
            interface_version=version,
        )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_lease.get_admission_lease",
        lambda *args, **kwargs: lease,
    )
    monkeypatch.setattr("httpx.post", fake)
    return fake


def test_under_16_two_events_and_live_reports_are_sent_without_the_change(
    tmp_path, monkeypatch, capsys,
):
    root, base, head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", _fake_models())
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(
        _args(model=["openai/alpha", "openai/beta"]), config=CLOUD_CONFIG,
    ) == 0
    captured = capsys.readouterr()
    assert "SECRET_FINDING_TEXT" in captured.out

    events = cloud.ingest_events()
    assert [event["event_type"] for event in events] == [
        "recon_started", "recon_completed",
    ]
    started, completed = events[0]["data"], events[1]["data"]
    assert started["kind"] == "review"
    assert started["recon_id"] == completed["recon_id"]
    assert started["recon_id"].startswith("review_")
    assert started["query"] == ""
    assert started["paths"] == []
    assert started["agent_count"] == 2
    assert started["agent_models"] == [["openai/alpha"], ["openai/beta"]]
    assert started["base"] == base[:7]
    assert started["head"] == head[:7]
    assert started["origin"] == "local"
    assert started["session_id"] == ""
    assert completed["kind"] == "review"
    assert completed["status"] == "complete"
    assert completed["finding_count"] == 1
    assert completed["summary"] == ""
    assert "answers" not in completed
    usage = {row["model"]: row for row in completed["usage"]}
    assert set(usage) == {"openai/alpha", "openai/beta"}
    assert usage["openai/alpha"]["role"] == "recon"
    assert usage["openai/alpha"]["outcome"] == "succeeded"
    assert usage["openai/beta"]["outcome"] == "succeeded"
    # One of the two models also compared the findings (10 in, 5 out).
    differences = {
        model: (
            usage[model]["input_tokens"] - base_in,
            usage[model]["output_tokens"] - base_out,
        )
        for model, base_in, base_out in (
            ("openai/alpha", 100, 20),
            ("openai/beta", 50, 10),
        )
    }
    assert sorted(differences.values()) == [(0, 0), (10, 5)]
    assert sum(row["input_tokens"] for row in completed["usage"]) == 160
    assert sum(row["output_tokens"] for row in completed["usage"]) == 35
    assert all(row["cost_usd"] is None for row in completed["usage"])

    reports = cloud.liveness()
    assert reports, "no live report was sent"
    running = [report for report in reports if report["recons"]]
    assert running
    review_id = started["recon_id"]
    assert review_id in json.dumps(running)
    review_entry = next(
        entry for report in running for entry in report["recons"]
        if entry.get("id") == review_id
    )
    assert review_entry["kind"] == "review"
    assert review_entry["agent_count"] == 2
    assert review_entry["base"] == base[:7]
    assert review_entry["head"] == head[:7]
    assert review_entry["origin"] == "local"
    assert review_entry["agents"][0]["model"] == "openai/alpha"
    # The final report is after the end and no longer carries the review.
    assert review_id not in json.dumps(reports[-1]["recons"])
    assert reports[-1]["recons"] == []
    assert review_id not in json.dumps(reports[-1])

    wire = cloud.wire_bytes().decode("utf-8")
    for secret in (
        "SECRET_FINDING_TEXT", "SECRET_EFFECT_TEXT", "SECRET_FILE_NAME.py",
        "secret_file.py", "SECRET_ERROR_TEXT",
    ):
        assert secret not in wire
    assert cloud_sync._pending_syncs == []


def test_two_models_and_the_comparison_sum_to_the_report_tokens_and_cost(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    def fake(
        project_root, models, query, paths, agent_label, max_turns, max_tokens,
        observer=None,
    ):
        model = models[0]
        if query.startswith("Below are findings"):
            return SimpleNamespace(
                result=json.dumps({"groups": [[1, 2]]}),
                error=None,
                usage=[{
                    "input_tokens": 30,
                    "output_tokens": 10,
                    "cost_usd": 0.02,
                }],
                trace={},
            )
        if model == "openai/alpha":
            return SimpleNamespace(
                result=_findings_json(),
                error=None,
                usage=[{
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "cost_usd": 0.05,
                }],
                trace={},
            )
        # Make the slower answer deterministic so alpha compares the findings.
        time.sleep(0.04)
        return SimpleNamespace(
            result=_findings_json(),
            error=None,
            usage=[{
                "input_tokens": 50,
                "output_tokens": 10,
                "cost_usd": 0.01,
            }],
            trace={},
        )

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(_args(json=True), config=CLOUD_CONFIG) == 0
    data = json.loads(capsys.readouterr().out)

    completed = [
        event["data"] for event in cloud.ingest_events()
        if event["event_type"] == "recon_completed"
    ][0]
    rows = {row["model"]: row for row in completed["usage"]}
    assert list(rows) == ["openai/alpha", "openai/beta"]
    assert sum(row["input_tokens"] for row in rows.values()) == data["input_tokens"] == 180
    assert sum(row["output_tokens"] for row in rows.values()) == data["output_tokens"] == 40
    assert data["tokens"] == 220
    assert sum(row["cost_usd"] for row in rows.values()) == pytest.approx(data["cost_usd"])
    assert data["cost_usd"] == pytest.approx(0.08)
    assert sorted(
        (row["input_tokens"], row["output_tokens"], row["cost_usd"])
        for row in rows.values()
    ) == [(50, 10, 0.01), (130, 30, 0.07)]
    assert all(row["outcome"] == "succeeded" for row in rows.values())


def test_without_a_comparison_the_usage_rows_stay_as_today(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", _fake_models())
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(
        _args(model=["openai/alpha"], json=True), config=CLOUD_CONFIG,
    ) == 0
    data = json.loads(capsys.readouterr().out)

    completed = [
        event["data"] for event in cloud.ingest_events()
        if event["event_type"] == "recon_completed"
    ][0]
    assert len(completed["usage"]) == 1
    row = completed["usage"][0]
    assert row["model"] == "openai/alpha"
    assert row["agent"] == "openai/alpha"
    assert row["role"] == "recon"
    assert row["input_tokens"] == 100
    assert row["output_tokens"] == 20
    assert row["cost_usd"] is None
    assert row["outcome"] == "succeeded"
    assert data["comparison"]["input_tokens"] == 0
    assert data["comparison"]["output_tokens"] == 0
    assert sum(row["input_tokens"] for row in completed["usage"]) == data["input_tokens"]
    assert sum(row["output_tokens"] for row in completed["usage"]) == data["output_tokens"]


def test_each_comparison_model_gets_its_part_and_a_failed_model_stays_failed(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    comparison_calls: list[str] = []

    def fake(
        project_root, models, query, paths, agent_label, max_turns, max_tokens,
        observer=None,
    ):
        model = models[0]
        if model == "openai/gamma":
            return SimpleNamespace(
                result="",
                error="no answer",
                usage=[{"input_tokens": 5, "output_tokens": 1}],
                trace={},
            )
        if model == "openai/alpha":
            time.sleep(0.04)
        return SimpleNamespace(
            result=_findings_json(),
            error=None,
            usage=[{"input_tokens": 100, "output_tokens": 20}],
            trace={},
        )

    def compare(
        project_root, models, query, paths, agent_label, max_turns, max_tokens,
    ):
        model = models[0]
        comparison_calls.append(model)
        if model == "openai/beta":
            return SimpleNamespace(
                result="",
                error="comparison failed",
                usage=[{
                    "input_tokens": 40,
                    "output_tokens": 5,
                    "cost_usd": 0.01,
                }],
                trace={},
            )
        return SimpleNamespace(
            result=json.dumps({"groups": [[1, 2]]}),
            error=None,
            usage=[{
                "input_tokens": 20,
                "output_tokens": 3,
                "cost_usd": 0.02,
            }],
            trace={},
        )

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(
        _args(
            model=["openai/alpha", "openai/beta", "openai/gamma"],
            json=True,
        ),
        config=CLOUD_CONFIG,
        agreement_call=compare,
    ) == 0
    data = json.loads(capsys.readouterr().out)

    assert comparison_calls == ["openai/beta", "openai/alpha"]
    completed = [
        event["data"] for event in cloud.ingest_events()
        if event["event_type"] == "recon_completed"
    ][0]
    rows = {row["model"]: row for row in completed["usage"]}
    assert list(rows) == ["openai/alpha", "openai/beta", "openai/gamma"]
    assert rows["openai/alpha"]["input_tokens"] == 120
    assert rows["openai/alpha"]["output_tokens"] == 23
    assert rows["openai/alpha"]["cost_usd"] == 0.02
    assert rows["openai/alpha"]["outcome"] == "succeeded"
    assert rows["openai/beta"]["input_tokens"] == 140
    assert rows["openai/beta"]["output_tokens"] == 25
    assert rows["openai/beta"]["cost_usd"] == 0.01
    assert rows["openai/beta"]["outcome"] == "succeeded"
    assert rows["openai/gamma"]["input_tokens"] == 5
    assert rows["openai/gamma"]["output_tokens"] == 1
    assert rows["openai/gamma"]["cost_usd"] is None
    assert rows["openai/gamma"]["outcome"] == "failed"
    assert sum(row["input_tokens"] for row in rows.values()) == data["input_tokens"] == 265
    assert sum(row["output_tokens"] for row in rows.values()) == data["output_tokens"] == 49


def test_under_16_without_a_session_uses_the_project_session(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", _fake_models())
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(_args(), config=CLOUD_CONFIG) == 0
    capsys.readouterr()

    assert cloud.liveness()[0]["session_id"] == "project:local:test123"
    ingest_bodies = [
        body for _url, body, _raw in cloud.posts if "events" in body
    ]
    assert ingest_bodies
    assert ingest_bodies[0]["session_id"] == "project:local:test123"


@pytest.mark.parametrize("case", ["version_15", "sync_off", "no_project_id"])
def test_nothing_at_all_when_a_gate_is_missing(tmp_path, monkeypatch, capsys, case):
    root, _base, _head = _repository(tmp_path, project_id=(case != "no_project_id"))
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", _fake_models())
    if case == "sync_off":
        config = {"cloud": {"sync_enabled": False, "api_key": "sndo_live_testkey"}}
        monkeypatch.setattr(
            "snodo.infrastructure.cloud_lease.get_admission_lease",
            lambda *a, **k: pytest.fail("lease asked with sync off"),
        )
        cloud = _Cloud()
        monkeypatch.setattr("httpx.post", cloud)
    else:
        config = CLOUD_CONFIG
        cloud = _use_cloud(monkeypatch, 15 if case == "version_15" else 16)

    assert review_cmd.review_command(_args(), config=config) == 0
    capsys.readouterr()

    assert cloud.posts == []
    assert not (root / ".snodo" / "audit.log").exists()
    assert not (root / ".snodo" / "audit.log.lock").exists()
    if case == "no_project_id":
        assert not (root / ".snodo").exists()


def test_a_pull_request_reports_its_number_and_not_the_title(
    tmp_path, monkeypatch, capsys,
):
    root, base, head = _repository(tmp_path)
    monkeypatch.chdir(root)
    provider = SimpleNamespace(
        resolve_change_request_refs=lambda number: (base, head),
        read_change_request_discussion=lambda number: json.dumps({
            "title": "SECRET_PR_TITLE",
            "description": "SECRET_PR_DESCRIPTION",
            "comments": [],
        }),
    )
    monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *a, **k: provider)
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", _fake_models())
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(_args(pr=42), config=CLOUD_CONFIG) == 0
    capsys.readouterr()

    started = cloud.ingest_events()[0]["data"]
    assert started["pull_request"] == 42
    assert "base" not in started and "head" not in started
    assert b"SECRET_PR_TITLE" not in cloud.wire_bytes()
    assert b"SECRET_PR_DESCRIPTION" not in cloud.wire_bytes()


def test_ctrl_c_ends_as_failed_with_every_models_usage_row(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    cloud = _use_cloud(monkeypatch, 16)

    def interrupted(question, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(review_cmd, "ask_models", interrupted)

    with pytest.raises(KeyboardInterrupt):
        review_cmd.review_command(_args(), config=CLOUD_CONFIG)
    capsys.readouterr()

    events = cloud.ingest_events()
    assert [event["event_type"] for event in events] == [
        "recon_started", "recon_completed",
    ]
    completed = events[1]["data"]
    assert completed["status"] == "failed"
    assert completed["finding_count"] == 0
    assert [row["model"] for row in completed["usage"]] == [
        "openai/alpha", "openai/beta",
    ]
    assert all(row["outcome"] == "failed" for row in completed["usage"])
    assert cloud.liveness()[-1]["recons"] == []


def test_no_model_answered_ends_as_failed(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr(
        "snodo.review.ask.call_agent_chain", _fake_models(fail=True),
    )
    cloud = _use_cloud(monkeypatch, 16)

    assert review_cmd.review_command(_args(), config=CLOUD_CONFIG) == 4
    captured = capsys.readouterr()
    assert "SECRET_ERROR_TEXT" not in captured.out
    assert "SECRET_ERROR_TEXT" not in captured.err

    events = cloud.ingest_events()
    completed = [event for event in events if event["event_type"] == "recon_completed"][0]["data"]
    assert completed["status"] == "failed"
    assert completed["finding_count"] == 0
    assert all(row["outcome"] == "failed" for row in completed["usage"])
    assert b"SECRET_ERROR_TEXT" not in cloud.wire_bytes()


def test_a_cloud_that_hangs_slows_the_review_by_less_than_two_seconds_and_changes_nothing(
    tmp_path, monkeypatch, capsys,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", _fake_models())
    lease = CloudLease(
        "jti-review", "lease-token", time.time() + 3600, interface_version=16,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_lease.get_admission_lease",
        lambda *args, **kwargs: lease,
    )
    release = threading.Event()
    calls: list[str] = []

    def hanging(url, **kwargs):
        calls.append(url)
        release.wait(timeout=10)
        return _Response(200)

    monkeypatch.setattr("httpx.post", hanging)

    # The limit is for the wait on the cloud, so the review's own time on this
    # machine is measured without a cloud and taken off.
    started = time.monotonic()
    assert review_cmd.review_command(_args(), config={}) == 0
    own_time = time.monotonic() - started
    assert calls == []
    capsys.readouterr()

    started = time.monotonic()
    code = review_cmd.review_command(_args(), config=CLOUD_CONFIG)
    elapsed = time.monotonic() - started - own_time
    release.set()
    captured = capsys.readouterr()

    assert code == 0
    assert elapsed < 2.0, elapsed
    assert "SECRET_FINDING_TEXT" in captured.out
    assert "SECRET_ERROR_TEXT" not in captured.err
    # Both local events were still written, in order, before the cloud answered.
    audit = AuditLog(
        str(root / ".snodo" / "audit.log"), project_id="local:test123",
    )
    assert [event.event_type for event in audit.get_history()] == [
        "recon_started", "recon_completed",
    ]
    assert audit.verify_chain()
    assert cloud_sync._pending_syncs == []
