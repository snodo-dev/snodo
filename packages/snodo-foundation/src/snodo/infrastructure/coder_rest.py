"""Best-effort, machine-wide rest periods for exhausted coder models."""

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

from snodo.infrastructure.paths import resolve_home
from snodo.infrastructure.provider_errors import (
    _ALLOWANCE, _matches_message, _provider_message, allowance_returns_at,
)

_FILENAME = "coder_rest.json"


def _now():
    return datetime.now(timezone.utc)


def resting_models():
    """Return unexpired model-to-time mappings; unreadable state is ignored."""
    try:
        with (resolve_home() / _FILENAME).open(encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            return {}
        result = {}
        for model, value in data.items():
            try:
                until = datetime.fromisoformat(value)
                if isinstance(model, str) and until.tzinfo and until > _now():
                    result[model] = until
            except (ValueError, TypeError):
                continue
        return result
    except (OSError, ValueError, TypeError):
        return {}


def _write(entries):
    temporary = None
    try:
        home = resolve_home()
        home.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".coder-rest-", dir=home)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({model: until.isoformat() for model, until in entries.items() if until > _now()}, file)
        os.replace(temporary, home / _FILENAME)
        temporary = None
    except (OSError, ValueError, TypeError):
        pass
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def rest_after_failure(model, error):
    """Remember an allowance failure in an exception chain, if present."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if _matches_message(_ALLOWANCE, _provider_message(error)):
            entries = resting_models()
            entries[model] = allowance_returns_at(error) or (_now() + timedelta(hours=1))
            _write(entries)
            return
        error = error.__cause__ or error.__context__


def clear_rest(model):
    """Forget a model after it successfully works."""
    entries = resting_models()
    if model in entries:
        del entries[model]
        _write(entries)
