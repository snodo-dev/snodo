"""Classification and retry hints for provider completion failures."""

import json
import re

MAX_PROVIDER_RETRY_DELAY_SECONDS = 30.0


def provider_retry_delay(error: Exception | str) -> float | None:
    """Return a provider-suggested delay, capped to keep retries bounded."""
    text = str(error)
    match = re.search(r'"retryDelay"\s*:\s*"?([0-9.]+)s?"?', text)
    if match:
        return min(float(match.group(1)), MAX_PROVIDER_RETRY_DELAY_SECONDS)
    retry_after = getattr(error, "retry_after", None)
    try:
        if retry_after is not None:
            return min(max(0.0, float(retry_after)), MAX_PROVIDER_RETRY_DELAY_SECONDS)
    except (TypeError, ValueError):
        pass
    return None


def is_transient_provider_error(error: Exception | str) -> bool:
    """Recognize retryable throttling, server, and transport failures."""
    status = getattr(error, "status_code", None)
    text = str(error).lower()
    if any(term in text for term in (
        "credit balance exhausted", "credits exhausted", "credit exhausted",
        "billing", "insufficient_quota", "payment required",
    )):
        return False
    if status == 429 or (isinstance(status, int) and status >= 500):
        return True
    if any(term in text for term in (
        "resource_exhausted", "rate limit", "too many requests",
        "failed to read request body", "connection reset", "connection aborted",
        "connection error", "connection dropped", "broken pipe", "timed out",
    )):
        return True
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        payload = None
    if isinstance(payload, dict):
        code = payload.get("code") or payload.get("status")
        return code == 429 or (isinstance(code, int) and code >= 500)
    return False


# Anchor free-form messages so examples in code, tickets, or prose are not
# mistaken for an actual provider failure.
_ALLOWANCE = re.compile(
    r"(?:(?:opencode )?go )?(?:the )?usage limit (?:has been reached|reached|exceeded)\b"
    r"|you have reached your (?:weekly |daily |monthly )?usage limit\b"
    r"|you have used today's free allowance\b"
    r"|(?:your )?(?:quota|allowance) (?:has been )?(?:exceeded|exhausted|used up)\b"
    r"|insufficient_quota\b|(?:credit balance|credits|credit) exhausted\b"
    r"|payment required\b",
    re.IGNORECASE,
)
_UNAVAILABLE = re.compile(
    r"(?:http\s+)?(?:429|5\d\d)\b|too many requests\b|rate limit (?:exceeded|reached)\b"
    r"|(?:internal server error|bad gateway|service unavailable|gateway timeout)\b"
    r"|(?:connection (?:error|reset|aborted|dropped|failed|refused)"
    r"|failed to connect|unable to connect|broken pipe)\b",
    re.IGNORECASE,
)
_RESET = re.compile(
    r"\b(?:resets?|resetting|renews?|returns?|available again)\s+(?:at|on)\s+"
    r"(\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:[Zz]|[+-]\d{2}:\d{2}))",
    re.IGNORECASE,
)


def _provider_message(error: Exception | str) -> str:
    """Extract a message from a JSON error response, otherwise use the text."""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(error)).strip()
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return text
    if not isinstance(payload, dict):
        return text
    nested = payload.get("error", payload)
    if isinstance(nested, dict):
        parts = [nested.get(key) for key in ("code", "type", "message")]
        return "\n".join(part for part in parts if isinstance(part, str))
    return nested if isinstance(nested, str) else text


def _matches_message(pattern: re.Pattern[str], text: str) -> bool:
    # A JSON response may have separate code, type and message fields.
    prefix = re.compile(r"^(?:(?:\[error\]\s*)|(?:[\w.]+(?:Error|Exception)\s*:\s*)|(?:OpenAIException\s*-\s*))*", re.IGNORECASE)
    return any(pattern.match(prefix.sub("", line.strip())) for line in text.splitlines())


def provider_cannot_work(error: Exception | str) -> bool:
    """Whether a provider failure prevents work, independent of retryability.

    Plain text must begin with a recognized error statement; incidental mentions
    in prose or quoted source code are deliberately not classified.
    """
    status = getattr(error, "status_code", None)
    if status == 429 or (isinstance(status, int) and 500 <= status <= 599):
        return True
    if isinstance(error, ConnectionError):
        return True
    text = _provider_message(error)
    return _matches_message(_ALLOWANCE, text) or _matches_message(_UNAVAILABLE, text)


def allowance_returns_at(error: Exception | str):
    """Return an explicitly stated, timezone-aware ISO 8601 reset time, if any."""
    from datetime import datetime, timedelta, timezone

    text = _provider_message(error)
    if not _matches_message(_ALLOWANCE, text):
        return None
    match = _RESET.search(text)
    if not match:
        return None
    try:
        result = datetime.fromisoformat(match.group(1).replace("Z", "+00:00").replace("z", "+00:00"))
        return result if result <= datetime.now(timezone.utc) + timedelta(days=31) else None
    except ValueError:
        return None
