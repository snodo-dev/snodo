"""Provider unavailability is distinct from retryability and incidental text."""

from datetime import datetime, timezone

import pytest

from snodo.infrastructure.provider_errors import (
    allowance_returns_at,
    is_transient_provider_error,
    provider_cannot_work,
)


@pytest.mark.parametrize(("message", "expected"), [
    # Every provider/coder message listed in the task evidence.
    ("The usage limit has been reached", True),
    ("usage limit exceeded", True),
    ("you have reached your weekly usage limit, upgrade for higher limits", True),
    ("insufficient_quota", True),
    ("credits exhausted", True),
    ("payment required", True),
    # Additional allowance and provider-unavailability examples.
    ("You have used today's free allowance. It renews at 00:00 UTC...", True),
    ("HTTP 503 Service Unavailable", True),
    ("too many requests", True),
    ("connection failed", True),
    # Each excluded case from point 2, including code and ticket quotations.
    ("request refused", False),
    ("unknown model", False),
    ("coder program is not installed", False),
    ("snodo time limit exceeded", False),
    ("turn limit exceeded", False),
    ('message = "usage limit exceeded"', False),
    ('The ticket says "The usage limit has been reached".', False),
    ("Please handle payment required in the UI", False),
    ("usage limit", False),
])
def test_provider_cannot_work_messages(message, expected):
    assert provider_cannot_work(message) is expected
    assert provider_cannot_work(Exception(message)) is expected


def test_structured_errors_and_status():
    class ProviderError(Exception):
        status_code = 503

    assert provider_cannot_work(ProviderError("unavailable"))
    assert provider_cannot_work(ConnectionError("socket failure"))
    assert not provider_cannot_work(TimeoutError("snodo timed out"))
    assert provider_cannot_work('{"error": {"code": "insufficient_quota", "message": "Check billing"}}')
    assert not provider_cannot_work('{"message": "Ticket: credits exhausted"}')


def test_allowance_reset():
    assert allowance_returns_at("usage limit exceeded; resets at 2027-01-02T03:04:05Z") == datetime(
        2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc
    )
    assert allowance_returns_at(Exception("credits exhausted; resets at 2027-01-02T03:04+02:00")).utcoffset().total_seconds() == 7200
    assert allowance_returns_at("usage limit exceeded; resets at 2027-01-02T03:04") is None
    assert allowance_returns_at("usage limit exceeded; resets at 2027-99-02T03:04Z") is None
    assert allowance_returns_at("service unavailable; resets at 2027-01-02T03:04Z") is None
    assert allowance_returns_at('Ticket: "usage limit exceeded; resets at 2027-01-02T03:04Z"') is None
    assert allowance_returns_at("usage limit exceeded") is None


def test_existing_retry_classification_unchanged():
    assert not is_transient_provider_error("credits exhausted")
    assert is_transient_provider_error("too many requests")


@pytest.mark.parametrize("message", [
    "[error] The usage limit has been reached",
    "litellm.RateLimitError: RateLimitError: OpenAIException - Go usage limit exceeded",
    "OpenCode Go usage limit reached",
    "\x1b[31m[error] Too Many Requests\x1b[0m",
    "litellm.ServiceUnavailableError: Service Unavailable",
])
def test_real_provider_reports(message):
    assert provider_cannot_work(message)


def test_reset_too_far_away_is_ignored():
    assert allowance_returns_at("usage limit exceeded; resets at 2099-01-02T03:04Z") is None
