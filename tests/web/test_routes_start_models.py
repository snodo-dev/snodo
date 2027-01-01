"""Tests for the getting-started model write routes."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import yaml
from starlette.applications import Starlette
from starlette.testclient import TestClient

from snodo.start import models_step, stored_key
from snodo.start.model_probe import ProbeResult
from snodo.start.models_step import CheckResult, ModelChoice, RoleCheck
from snodo.web import routes_start_models
from snodo.web.start_work import StartWork

TOKEN = "page-token-123"
PLANTED_KEY = "nvapi-planted-secret-value-123456"


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "snodo-home"
    fake_home = tmp_path / "user-home"
    fake_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    for variable in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


def write_config(home: Path, data: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yml").write_text(
        yaml.safe_dump(data, sort_keys=False),
        encoding="utf-8",
    )


def _client() -> tuple[TestClient, Starlette]:
    app = Starlette(routes=routes_start_models.routes)
    app.state.page_token = TOKEN
    app.state.start_work = StartWork()
    return TestClient(app, base_url="http://localhost"), app


def _post(
    client: TestClient,
    path: str,
    body: dict,
    *,
    token: str | None = TOKEN,
):
    payload = dict(body)
    if token is not None:
        payload["page_token"] = token
    return client.post(path, json=payload)


def _wait_done(work: StartWork, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = work.view()
        if view is not None and not view["running"]:
            return view
        time.sleep(0.01)
    raise AssertionError(f"Timed out after {timeout}s waiting for start work to finish: {work.view()!r}")


def _bodies() -> dict[str, dict]:
    return {
        routes_start_models.USE_KEY_PATH: {"provider": "openai"},
        routes_start_models.CHECK_PATH: {},
        routes_start_models.CHOOSE_PATH: {
            "model": "openai/new",
            "roles": ["validator"],
        },
    }


def nvidia_choice(short_name: str) -> ModelChoice:
    return ModelChoice(
        id=f"nvidia/{short_name}",
        model=f"nvidia/nvidia/{short_name}",
        name=short_name,
        provider="nvidia",
        tools=True,
    )


def test_each_route_refuses_missing_and_wrong_token() -> None:
    client, app = _client()
    called: list[str] = []
    originals = {
        "has_stored_key": routes_start_models.has_stored_key,
        "prepare_models": routes_start_models.prepare_models,
        "check_models": routes_start_models.check_models,
        "set_role_models": routes_start_models.set_role_models,
    }
    routes_start_models.has_stored_key = lambda provider: called.append("key") or True
    routes_start_models.prepare_models = lambda *a, **k: called.append("prepare")
    routes_start_models.check_models = lambda *a, **k: called.append("check")
    routes_start_models.set_role_models = lambda *a, **k: called.append("set")
    try:
        for path, body in _bodies().items():
            missing = _post(client, path, body, token=None)
            assert missing.status_code == 403
            assert missing.json() == routes_start_models.TOKEN_ERROR_BODY

            wrong = _post(client, path, body, token="wrong-token")
            assert wrong.status_code == 403
            assert wrong.json() == routes_start_models.TOKEN_ERROR_BODY

            not_string = _post(client, path, {**body, "page_token": 123}, token=None)
            assert not_string.status_code == 403
    finally:
        routes_start_models.has_stored_key = originals["has_stored_key"]
        routes_start_models.prepare_models = originals["prepare_models"]
        routes_start_models.check_models = originals["check_models"]
        routes_start_models.set_role_models = originals["set_role_models"]

    assert called == []
    assert app.state.start_work.view() is None


def test_bad_body_is_a_plain_error_with_a_status_from_400_to_499() -> None:
    client, app = _client()
    for path in _bodies():
        invalid = client.post(
            path,
            content=b"{broken",
            headers={"content-type": "application/json"},
        )
        assert 400 <= invalid.status_code < 500
        assert set(invalid.json()) == {"error"}
        assert "\n" not in invalid.json()["error"]

        listed = client.post(path, json=["not", "an", "object"])
        assert 400 <= listed.status_code < 500
        assert set(listed.json()) == {"error"}
    assert app.state.start_work.view() is None


def test_body_with_key_or_api_key_is_refused_and_the_key_is_not_echoed() -> None:
    client, app = _client()
    for path, body in _bodies().items():
        for field in ("key", "api_key"):
            response = _post(
                client,
                path,
                {**body, field: PLANTED_KEY},
            )
            assert 400 <= response.status_code < 500
            assert set(response.json()) == {"error"}
            assert "\n" not in response.json()["error"]
            assert PLANTED_KEY not in response.text
    assert app.state.start_work.view() is None


def test_use_key_waits_without_a_stored_key_and_starts_nothing(
    monkeypatch, env
) -> None:
    called: list[str] = []
    monkeypatch.setattr(
        routes_start_models,
        "prepare_models",
        lambda *a, **k: called.append("prepare"),
    )
    client, app = _client()

    response = _post(
        client,
        routes_start_models.USE_KEY_PATH,
        {"page_token": TOKEN, "provider": "openai"},
    )

    assert response.status_code == 200
    assert response.json()["waiting"] is True
    assert called == []
    assert app.state.start_work.view() is None


def test_use_key_finds_saves_and_returns_a_working_model(env, monkeypatch) -> None:
    secret = PLANTED_KEY
    write_config(env, {"providers": {"nvidia": {"api_key": secret}}})
    choices = [
        nvidia_choice("nemotron-3.5-lightning-30b-a3b"),
        nvidia_choice("nemotron-3.5-super-vl-120b-a12b"),
    ]
    monkeypatch.setattr(
        models_step,
        "configured_model_choices",
        lambda home=None: tuple(choices),
    )
    seen_keys: list[str] = []

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        seen_keys.append(key)
        return ProbeResult(model, True, 0.42, got_answer=True)

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    client, app = _client()

    response = _post(
        client,
        routes_start_models.USE_KEY_PATH,
        {"page_token": TOKEN, "provider": "nvidia"},
    )

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    expected = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert done["name"] == "use-key"
    assert done["running"] is False
    assert done["error"] is None
    result = done["result"]
    assert set(result) == {"ok", "model", "sentence", "key_refused", "tries"}
    assert result["ok"] is True
    assert result["model"] == expected
    assert result["key_refused"] is False
    assert expected in result["sentence"]
    assert result["tries"] == [{"model": expected, "reason": ""}]
    assert seen_keys == [secret]
    assert secret not in response.text
    assert secret not in repr(done)
    assert all(secret not in line for line in done["lines"])
    saved = yaml.safe_load((env / "config.yml").read_text(encoding="utf-8"))
    assert saved["llm"]["coder"]["model"] == expected
    assert saved["llm"]["validator"]["model"] == expected


def test_use_key_refusal_changes_nothing_and_reports_it(env, monkeypatch) -> None:
    secret = "sk-refused-stored-secret-998877"
    write_config(env, {"providers": {"nvidia": {"api_key": secret}}})
    before = (env / "config.yml").read_bytes()
    monkeypatch.setattr(
        models_step,
        "configured_model_choices",
        lambda home=None: (nvidia_choice("nemotron-3.5-super-vl-120b-a12b"),),
    )

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        return ProbeResult(
            model,
            False,
            0.2,
            "the key was refused",
            refused_key=True,
        )

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    client, app = _client()

    response = _post(
        client,
        routes_start_models.USE_KEY_PATH,
        {"page_token": TOKEN, "provider": "nvidia"},
    )

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    result = done["result"]
    assert result["ok"] is False
    assert result["model"] is None
    assert result["key_refused"] is True
    assert "refused the key" in result["sentence"]
    assert result["tries"] == [
        {
            "model": "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b",
            "reason": "the key was refused",
        }
    ]
    assert (env / "config.yml").read_bytes() == before
    assert secret not in repr(done)


def test_check_returns_roles_and_choices(env, monkeypatch) -> None:
    monkeypatch.setattr(routes_start_models, "config_findings", lambda: ())
    monkeypatch.setattr(
        routes_start_models,
        "check_models",
        lambda *a, **k: CheckResult(
            ok=True,
            remembered=True,
            roles=(
                RoleCheck(
                    role="coder",
                    model="openai/good",
                    answered=True,
                    sentence="writes the code (openai/good) answered.",
                    needed=True,
                ),
                RoleCheck(
                    role="validator",
                    model="openai/bad",
                    answered=False,
                    sentence="The key was refused. checks the work (openai/bad) did not answer.",
                    needed=True,
                ),
            ),
        ),
    )
    monkeypatch.setattr(
        routes_start_models,
        "configured_model_choices",
        lambda *a, **k: (
            ModelChoice(
                id="openai/other",
                model="openai/other",
                name="Other",
                provider="openai",
                tools=True,
                context_window=128000,
            ),
        ),
    )
    client, app = _client()

    response = _post(client, routes_start_models.CHECK_PATH, {"page_token": TOKEN})

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    assert done["name"] == "check"
    assert done["error"] is None
    result = done["result"]
    assert set(result) == {"ok", "roles", "choices"}
    assert result["ok"] is True
    assert result["roles"] == [
        {
            "role": "coder",
            "label": "Writes the code",
            "model": "openai/good",
            "answered": True,
            "sentence": "writes the code (openai/good) answered.",
            "reason": "",
            "needed": True,
        },
        {
            "role": "validator",
            "label": "Checks the work",
            "model": "openai/bad",
            "answered": False,
            "sentence": "The key was refused. checks the work (openai/bad) did not answer.",
            "reason": "The key was refused.",
            "needed": True,
        },
    ]
    assert result["choices"] == [
        {
            "id": "openai/other",
            "model": "openai/other",
            "name": "Other",
            "provider": "openai",
            "tools": True,
            "free": False,
            "context_window": 128000,
        }
    ]


def test_check_role_reason_is_a_plain_sentence_without_role_or_model(
    env, monkeypatch
) -> None:
    monkeypatch.setattr(routes_start_models, "config_findings", lambda: ())
    monkeypatch.setattr(
        routes_start_models,
        "check_models",
        lambda *a, **k: CheckResult(
            ok=False,
            remembered=False,
            roles=(
                RoleCheck(
                    role="coder",
                    model="openai/good",
                    answered=True,
                    sentence="writes the code (openai/good) answered.",
                    needed=True,
                ),
                RoleCheck(
                    role="validator",
                    model="openai/bad",
                    answered=False,
                    sentence="The key was refused. checks the work (openai/bad) did not answer.",
                    reason="the key was refused",
                    needed=True,
                ),
                RoleCheck(
                    role="classifier",
                    model="openai/bad",
                    answered=False,
                    sentence="sorts the work (openai/bad) did not answer.",
                    needed=True,
                ),
            ),
        ),
    )
    monkeypatch.setattr(
        routes_start_models, "configured_model_choices", lambda *a, **k: ()
    )
    client, app = _client()

    response = _post(client, routes_start_models.CHECK_PATH, {"page_token": TOKEN})

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    roles = {row["role"]: row for row in done["result"]["roles"]}
    assert roles["coder"]["reason"] == ""
    assert roles["validator"]["reason"] == "The key was refused."
    assert roles["classifier"]["reason"] == "It did not answer."


def test_choose_saves_another_model_for_a_failed_role_and_checks_it(
    env, monkeypatch
) -> None:
    write_config(
        env,
        {
            "providers": {"openai": {"api_key": "sk-valid-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/old"},
                "validator": {"model": "openai/old"},
                "classifier": {"model": "openai/old"},
            },
        },
    )
    calls: list[tuple[str, ...]] = []

    def fake_check(roles=None):
        calls.append(tuple(roles or ()))
        if roles is None:
            return CheckResult(
                ok=False,
                remembered=False,
                roles=(
                    RoleCheck(
                        role="coder",
                        model="openai/old",
                        answered=False,
                        sentence="writes the code (openai/old) did not answer.",
                        needed=True,
                    ),
                ),
            )
        return CheckResult(
            ok=True,
            remembered=True,
            roles=(
                RoleCheck(
                    role="coder",
                    model="openai/new",
                    answered=True,
                    sentence="writes the code (openai/new) answered.",
                    needed=True,
                ),
            ),
        )

    monkeypatch.setattr(routes_start_models, "check_models", fake_check)
    monkeypatch.setattr(
        routes_start_models, "configured_model_choices", lambda *a, **k: ()
    )
    client, app = _client()

    first = _post(client, routes_start_models.CHECK_PATH, {"page_token": TOKEN})
    assert first.status_code == 202
    before = _wait_done(app.state.start_work)
    assert before["result"]["ok"] is False
    assert before["result"]["roles"][0]["answered"] is False

    response = _post(
        client,
        routes_start_models.CHOOSE_PATH,
        {"page_token": TOKEN, "model": "openai/new", "roles": ["coder"]},
    )

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    assert done["name"] == "check"
    assert done["error"] is None
    result = done["result"]
    assert result["ok"] is True
    assert result["roles"][0]["role"] == "coder"
    assert result["roles"][0]["model"] == "openai/new"
    assert result["roles"][0]["answered"] is True
    assert calls == [(), ("coder",)]
    saved = yaml.safe_load((env / "config.yml").read_text(encoding="utf-8"))
    assert saved["llm"]["coder"]["model"] == "openai/new"
    assert saved["llm"]["validator"]["model"] == "openai/old"


def test_invalid_config_is_not_overwritten_and_the_sentence_says_what_is_wrong(
    env,
) -> None:
    write_config(
        env,
        {
            "unexpected": True,
            "providers": {"openai": {"api_key": "sk-valid-key-1234567890"}},
            "llm": {"validator": {"model": "openai/old"}},
        },
    )
    before = (env / "config.yml").read_bytes()
    client, app = _client()

    response = _post(
        client,
        routes_start_models.CHOOSE_PATH,
        {"page_token": TOKEN, "model": "openai/new", "roles": ["validator"]},
    )

    assert 400 <= response.status_code < 500
    assert set(response.json()) == {"error"}
    error = response.json()["error"]
    assert "not valid" in error
    assert "unexpected" in error
    assert "\n" not in error
    assert (env / "config.yml").read_bytes() == before
    assert app.state.start_work.view() is None


def test_each_route_refuses_while_other_work_is_going_on(env, monkeypatch) -> None:
    release = threading.Event()
    blocker_started = threading.Event()

    def blocker(progress):
        progress("busy")
        blocker_started.set()
        assert release.wait(30), "Timed out waiting for work to be released"
        return {"ok": True}

    monkeypatch.setattr(routes_start_models, "has_stored_key", lambda provider: True)
    monkeypatch.setattr(routes_start_models, "config_findings", lambda: ())
    calls: list[str] = []
    monkeypatch.setattr(
        routes_start_models,
        "prepare_models",
        lambda *a, **k: calls.append("prepare"),
    )
    monkeypatch.setattr(
        routes_start_models,
        "check_models",
        lambda *a, **k: calls.append("check"),
    )
    monkeypatch.setattr(
        routes_start_models,
        "set_role_models",
        lambda *a, **k: calls.append("set"),
    )
    client, app = _client()
    assert app.state.start_work.start("blocker", blocker) is True
    assert blocker_started.wait(30), "Timed out waiting for blocking work to start"

    try:
        for path, body in _bodies().items():
            response = _post(client, path, body)
            assert response.status_code == 409
            assert set(response.json()) == {"error"}
            assert "\n" not in response.json()["error"]
        assert calls == []
        view = app.state.start_work.view()
        assert view["name"] == "blocker"
        assert view["running"] is True
    finally:
        release.set()
        _wait_done(app.state.start_work)


def test_use_key_invalid_config_is_not_overwritten_and_says_what_is_wrong(
    env, monkeypatch
) -> None:
    secret = PLANTED_KEY
    write_config(
        env,
        {
            "unexpected": True,
            "providers": {"nvidia": {"api_key": secret}},
        },
    )
    before = (env / "config.yml").read_bytes()

    def fail_probe(*args, **kwargs):
        raise AssertionError("no model is tried with an invalid config")

    monkeypatch.setattr(stored_key, "probe_model", fail_probe)
    client, app = _client()

    response = _post(
        client,
        routes_start_models.USE_KEY_PATH,
        {"page_token": TOKEN, "provider": "nvidia"},
    )

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    result = done["result"]
    assert result["ok"] is False
    assert result["model"] is None
    assert "not valid" in result["sentence"]
    assert "unexpected" in result["sentence"]
    assert (env / "config.yml").read_bytes() == before
    assert secret not in repr(done)


def test_planted_key_appears_in_no_answer_line_or_result(env, monkeypatch) -> None:
    secret = PLANTED_KEY
    write_config(env, {"providers": {"openai": {"api_key": secret}}})
    monkeypatch.setattr(
        models_step,
        "configured_model_choices",
        lambda home=None: (
            ModelChoice(
                id="openai/model-a",
                model="openai/model-a",
                name="model-a",
                provider="openai",
                tools=True,
            ),
        ),
    )

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        return ProbeResult(
            model,
            False,
            0.1,
            f"provider said no and repeated {secret}",
        )

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    client, app = _client()

    response = _post(
        client,
        routes_start_models.USE_KEY_PATH,
        {"page_token": TOKEN, "provider": "openai"},
    )

    assert response.status_code == 202
    done = _wait_done(app.state.start_work)
    assert done["result"]["ok"] is False
    assert secret not in response.text
    assert secret not in repr(done)
    assert all(secret not in line for line in done["lines"])
    assert "[redacted]" in repr(done)
