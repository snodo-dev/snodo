from datetime import datetime, timedelta, timezone
import json
import stat

from snodo.infrastructure import coder_rest


def test_named_and_default_rest_and_expiry(monkeypatch, tmp_path):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    # Based on the real clock: a time named more than 31 days from it is not believed.
    now = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(coder_rest, "_now", lambda: now)
    coder_rest.rest_after_failure("provider/a", Exception(f"The usage limit has been reached; resets at {now + timedelta(days=1):%Y-%m-%dT%H:%M:%SZ}"))
    coder_rest.rest_after_failure("provider/b", Exception("Your quota has been exhausted"))
    assert coder_rest.resting_models() == {"provider/a": now + timedelta(days=1), "provider/b": now + timedelta(hours=1)}
    path = tmp_path / "coder_rest.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    monkeypatch.setattr(coder_rest, "_now", lambda: now + timedelta(hours=2))
    coder_rest.rest_after_failure("other", Exception("credits exhausted"))
    assert "provider/b" not in json.loads(path.read_text())
    coder_rest.clear_rest("provider/a")
    assert set(coder_rest.resting_models()) == {"other"}


def test_broken_file_and_unwritable_home(monkeypatch, tmp_path):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    (tmp_path / "coder_rest.json").write_text("{")
    assert coder_rest.resting_models() == {}
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path / "coder_rest.json" / "invalid")
    coder_rest.rest_after_failure("a", Exception("credits exhausted"))
    coder_rest.clear_rest("a")
    assert coder_rest.resting_models() == {}


def test_transient_failure_does_not_rest(monkeypatch, tmp_path):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    coder_rest.rest_after_failure("a", Exception("service unavailable"))
    assert coder_rest.resting_models() == {}
