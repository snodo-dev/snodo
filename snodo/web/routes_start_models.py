"""Getting-started write routes for model access and the Models step.

The module offers three POST routes in :data:`routes`: turning a stored key
into working models, checking the configured roles, and saving another model
for chosen roles.  Every route needs the per-process ``page_token`` in its
JSON body.  Longer work runs through the shared ``StartWork`` kept in
``request.app.state.start_work``.  No route accepts a key, and no answer, line
or result ever carries one.
"""

from __future__ import annotations

import hmac
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from snodo.start import models_step, stored_key
from snodo.web.routes_config import _INVALID_JSON, _TOO_LARGE, _read_json_body

__all__ = [
    "CHECK_PATH",
    "CHOOSE_PATH",
    "TOKEN_ERROR_BODY",
    "USE_KEY_PATH",
    "routes",
]

USE_KEY_PATH = "/api/start/models/use-key"
CHECK_PATH = "/api/start/models/check"
CHOOSE_PATH = "/api/start/models/choose"

TOKEN_ERROR_BODY = {"error": "Invalid page token."}
BUSY_SENTENCE = "Another getting-started action is still running."
_KEY_REFUSED_SENTENCE = (
    "This page does not accept a key; run `snodo config add <provider>` in a terminal."
)
_MAX_TEXT_CHARS = 300


def _safe_text(value: Any, *, fallback: str = "", secret: str = "") -> str:
    """Return one plain, redacted line without a newline."""
    try:
        text = models_step._redact(str(value or ""), secret)
    except Exception:
        text = str(value or "")
    text = " ".join(text.split())
    if not text:
        return fallback
    if len(text) > _MAX_TEXT_CHARS:
        text = text[: _MAX_TEXT_CHARS - 3] + "..."
    return text


def _error(value: Any, status_code: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": _safe_text(value, fallback="The request could not be completed.")},
        status_code=status_code,
    )


def _fixed_error(body: dict[str, str], status_code: int) -> JSONResponse:
    return JSONResponse(dict(body), status_code=status_code)


def _constant_time_text_equal(left: Any, right: Any) -> bool:
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def _valid_token(payload: dict[str, Any], request: Request) -> bool:
    expected = getattr(request.app.state, "page_token", None)
    return _constant_time_text_equal(payload.get("page_token"), expected)


def _has_key_field(value: Any) -> bool:
    """Whether a JSON value contains a field named ``key`` or ``api_key``."""
    if isinstance(value, dict):
        for name, item in value.items():
            if isinstance(name, str) and name.lower() in ("key", "api_key"):
                return True
            if _has_key_field(item):
                return True
    elif isinstance(value, list):
        return any(_has_key_field(item) for item in value)
    return False


async def _payload(request: Request) -> dict[str, Any] | JSONResponse:
    """Read a JSON object body, check its page token and refuse key fields."""
    body = await _read_json_body(request)
    if body is _TOO_LARGE:
        return _error("Request body is too large.", 413)
    if body is _INVALID_JSON:
        return _error("Invalid JSON body.", 400)
    if not isinstance(body, dict):
        return _error("Request body must be a JSON object.", 400)
    if not _valid_token(body, request):
        return _fixed_error(TOKEN_ERROR_BODY, 403)
    if _has_key_field(body):
        return _error(_KEY_REFUSED_SENTENCE, 400)
    return body


def has_stored_key(provider: str) -> bool:
    """Return whether a key is stored for *provider*."""
    return stored_key.has_stored_key(provider)


def prepare_models(provider: str, on_line: Callable[[str], None] | None = None) -> Any:
    """Try the provider's models with its stored key."""
    return stored_key.prepare_models(provider, on_line)


def check_models(*args: Any, **kwargs: Any) -> Any:
    """Check the configured role models."""
    return models_step.check_models(*args, **kwargs)


def configured_model_choices(*args: Any, **kwargs: Any) -> Any:
    """List the configured providers' models for a replacement choice."""
    return models_step.configured_model_choices(*args, **kwargs)


def set_role_models(*args: Any, **kwargs: Any) -> Any:
    """Save chosen models for the given roles."""
    return models_step.set_role_models(*args, **kwargs)


def config_findings(*args: Any, **kwargs: Any) -> Any:
    """Return the config validation findings."""
    return models_step.config_findings(*args, **kwargs)


def _value(result: Any, name: str, default: Any = None) -> Any:
    if isinstance(result, dict):
        return result.get(name, default)
    return getattr(result, name, default)


def _label(role: str) -> str:
    raw = models_step._ROLE_LABELS.get(role, role)
    text = str(raw or role)
    return text[:1].upper() + text[1:]


def _tries(result: Any, *, secret: str = "") -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for item in list(_value(result, "attempts", ()) or ()):
        rows.append(
            {
                "model": _safe_text(_value(item, "model", ""), secret=secret),
                "reason": _safe_text(_value(item, "reason", ""), secret=secret),
            }
        )
    return rows


def _prepare_payload(result: Any, *, secret: str = "") -> dict[str, Any]:
    model = _value(result, "model", None)
    return {
        "ok": bool(_value(result, "ok", False)),
        "model": _safe_text(model, secret=secret) if model else None,
        "sentence": _safe_text(
            _value(result, "message", ""),
            fallback="The models could not be checked.",
            secret=secret,
        ),
        "key_refused": bool(_value(result, "refused_key", False)),
        "tries": _tries(result, secret=secret),
    }


def _choice_payload(choice: Any) -> dict[str, Any]:
    context = _value(choice, "context_window", 0)
    if isinstance(context, bool) or not isinstance(context, int):
        context = 0
    return {
        "id": _safe_text(_value(choice, "id", "")),
        "model": _safe_text(_value(choice, "model", "")),
        "name": _safe_text(_value(choice, "name", "")),
        "provider": _safe_text(_value(choice, "provider", "")),
        "tools": bool(_value(choice, "tools", False)),
        "free": bool(_value(choice, "free", False)),
        "context_window": context,
    }


def _choices_payload() -> list[dict[str, Any]]:
    try:
        choices = list(configured_model_choices() or ())
    except Exception:
        return []
    return [_choice_payload(choice) for choice in choices]


def _known_secrets() -> tuple[str, ...]:
    try:
        from snodo.config import ConfigManager

        manager = ConfigManager()
        raw = manager.load()
        providers = raw.get("providers") if isinstance(raw, dict) else None
        if not isinstance(providers, dict):
            return ()
        found: list[str] = []
        for name in providers:
            if not isinstance(name, str) or not name:
                continue
            try:
                key = manager.get_key(name)
            except Exception:
                key = None
            if isinstance(key, str) and key.strip():
                found.append(key.strip())
        return tuple(dict.fromkeys(found))
    except Exception:
        return ()


def _reason_sentence(raw: Any, secrets: tuple[str, ...] = ()) -> str:
    """Turn one raw failure reason into a plain sentence of its own."""
    try:
        text = str(raw or "")
    except Exception:
        return ""
    if not text.strip():
        return ""
    if secrets:
        try:
            text = models_step._redact(text, *secrets)
        except Exception:
            text = str(raw or "")
    try:
        plain, _allowance, _renewal = models_step._plain_reason(text)
    except Exception:
        try:
            plain = models_step._redact(text, *secrets)
        except Exception:
            plain = text
    try:
        sentence = models_step._finish_reason_sentence(
            models_step._redact(plain, *secrets)
        )
    except Exception:
        sentence = plain
    sentence = _safe_text(sentence)
    if not sentence:
        return ""
    sentence = sentence[:1].upper() + sentence[1:]
    if sentence[-1] not in ".!?":
        sentence += "."
    return sentence


def _reason_from_sentence(item: Any, role: str, model: str) -> str:
    sentence = _safe_text(_value(item, "sentence", ""))
    if not sentence:
        return ""
    label = str(models_step._ROLE_LABELS.get(role, role) or role)
    names: list[str] = []
    for name in (label, _label(role).lower(), role):
        if name and name not in names:
            names.append(name)
    models: list[str] = []
    for value in (model, _safe_text(model)):
        if value and value not in models:
            models.append(value)
    for name in names:
        for shown in models:
            for ending in ("did not answer.", "could not be checked."):
                suffix = f"{name} ({shown}) {ending}"
                if sentence.endswith(suffix):
                    return sentence[: -len(suffix)].strip()
    return ""


def _role_reason(
    item: Any,
    role: str,
    model: str,
    answered: Any,
    secrets: tuple[str, ...] = (),
) -> str:
    if answered is True:
        return ""
    reason = _reason_sentence(_value(item, "reason", ""), secrets)
    if not reason:
        reason = _reason_sentence(
            _reason_from_sentence(item, role, model), secrets
        )
    return reason or "It did not answer."


def _roles_payload(result: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    secrets = _known_secrets()
    for item in list(_value(result, "roles", ()) or ()):
        role = str(_value(item, "role", "") or "")
        model = str(_value(item, "model", "") or "")
        answered = _value(item, "answered", None)
        rows.append(
            {
                "role": role,
                "label": _label(role),
                "model": _safe_text(model),
                "answered": answered,
                "sentence": _safe_text(_value(item, "sentence", "")),
                "reason": _role_reason(item, role, model, answered, secrets),
                "needed": bool(_value(item, "needed", False)),
            }
        )
    return rows


def _check_payload(result: Any) -> dict[str, Any]:
    return {
        "ok": bool(_value(result, "ok", False)),
        "roles": _roles_payload(result),
        "choices": _choices_payload(),
    }


def _check_job(
    progress: Callable[[str], None],
    roles: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    if roles is None:
        progress("Checking the configured models.")
    else:
        progress("Checking the chosen roles.")
    findings = config_findings()
    if findings:
        raise ValueError(models_step.invalid_config_sentence(findings))
    if roles is None:
        result = check_models()
    else:
        result = check_models(roles=roles)
    return _check_payload(result)


def _previous_roles(request: Request) -> list[dict[str, Any]]:
    """Return the role rows of the last model check, when there are any."""
    work = getattr(request.app.state, "start_work", None)
    if work is None:
        return []
    try:
        current = work.view()
    except Exception:
        return []
    if not isinstance(current, dict):
        return []
    result = current.get("result")
    if not isinstance(result, dict):
        return []
    rows = result.get("roles")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _remember_combined_roles(
    previous: list[dict[str, Any]],
    changed: tuple[str, ...],
    updated: list[dict[str, Any]],
) -> None:
    """Remember a good check after merging the roles that answered before."""
    if not updated:
        return
    changed_names = {str(role) for role in changed}
    merged = [
        row for row in previous
        if str(row.get("role", "")) not in changed_names
    ]
    merged.extend(updated)
    needed = tuple(getattr(models_step, "_NEEDED_ROLES", ()))
    for role in needed:
        if not any(
            str(row.get("role", "")) == role and row.get("answered") is True
            for row in merged
        ):
            return
    try:
        models_step.remember_models_check()
    except Exception:
        return


def _use_key_job(
    provider: str,
    progress: Callable[[str], None],
) -> dict[str, Any]:
    try:
        secret = stored_key._stored_key(provider) or ""
    except Exception:
        secret = ""

    def on_line(line: str) -> None:
        progress(_safe_text(line, secret=secret))

    progress("Trying the provider's models with the stored key.")
    result = prepare_models(provider, on_line)
    return _prepare_payload(result, secret=secret)


def _launch(
    request: Request,
    name: str,
    job: Callable[[Callable[[str], None]], dict[str, Any]],
) -> JSONResponse:
    work = getattr(request.app.state, "start_work", None)
    if work is None:
        return _error("Background work is not available.", 400)
    try:
        current = work.view()
    except Exception:
        current = None
    if isinstance(current, dict) and current.get("running"):
        return _error(BUSY_SENTENCE, 409)
    try:
        started = work.start(name, job)
    except Exception:
        started = False
    if not started:
        return _error(BUSY_SENTENCE, 409)
    return JSONResponse({"ok": True}, status_code=202)


async def use_key_handler(request: Request) -> JSONResponse:
    """POST endpoint turning a stored key into working models."""
    payload = await _payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    provider_value = payload.get("provider")
    if not isinstance(provider_value, str) or not provider_value.strip():
        return _error("Request requires a provider.")
    provider = provider_value.strip()
    try:
        has_key = await run_in_threadpool(has_stored_key, provider)
    except Exception:
        has_key = False
    if not has_key:
        return JSONResponse({"waiting": True})
    return _launch(
        request,
        "use-key",
        lambda progress: _use_key_job(provider, progress),
    )


async def check_handler(request: Request) -> JSONResponse:
    """POST endpoint starting a check of the configured models."""
    payload = await _payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        findings = await run_in_threadpool(config_findings)
    except Exception:
        findings = ()
    if findings:
        return _error(models_step.invalid_config_sentence(findings))
    return _launch(request, "check", lambda progress: _check_job(progress))


async def choose_handler(request: Request) -> JSONResponse:
    """POST endpoint saving a model for roles and then checking those roles."""
    payload = await _payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    model_value = payload.get("model")
    if not isinstance(model_value, str) or not model_value.strip():
        return _error("Request requires a model.")
    model = model_value.strip()
    roles_value = payload.get("roles")
    if (
        not isinstance(roles_value, list)
        or not roles_value
        or not all(isinstance(role, str) and role.strip() for role in roles_value)
    ):
        return _error("Request requires roles as a list of strings.")
    roles = list(dict.fromkeys(role.strip() for role in roles_value))
    allowed = tuple(getattr(models_step, "_NEEDED_ROLES", ()))
    for role in roles:
        if allowed and role not in allowed:
            return _error(f"Unknown role: {role}")
    try:
        findings = await run_in_threadpool(config_findings)
    except Exception:
        findings = ()
    if findings:
        return _error(models_step.invalid_config_sentence(findings))

    previous = _previous_roles(request)
    changed = tuple(roles)

    def job(progress: Callable[[str], None]) -> dict[str, Any]:
        progress("Saving the chosen model and checking the roles.")
        update = set_role_models({role: model for role in roles})
        if not bool(_value(update, "ok", False)):
            message = _value(update, "message", "") or (
                "The chosen models could not be saved."
            )
            raise ValueError(_safe_text(message))
        payload = _check_job(progress, roles=changed)
        updated = payload.get("roles")
        _remember_combined_roles(
            previous,
            changed,
            updated if isinstance(updated, list) else [],
        )
        return payload

    return _launch(request, "check", job)


routes = [
    Route(USE_KEY_PATH, use_key_handler, methods=["POST"]),
    Route(CHECK_PATH, check_handler, methods=["POST"]),
    Route(CHOOSE_PATH, choose_handler, methods=["POST"]),
]
