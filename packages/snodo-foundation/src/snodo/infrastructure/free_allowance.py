"""Recognise snodo cloud's used-up free allowance answer.

The cloud answers a model call with HTTP 429 and a structured error object
whose ``type`` is ``free_allowance_reached`` (one account's allowance) or
``free_allowance_paused`` (the total across all accounts).  Recognition trusts
only that structured type field; message wording is never matched.  Malformed
bodies and every other error are simply not recognised.
"""

from dataclasses import dataclass
from typing import Any, Optional

FREE_ALLOWANCE_TYPES = frozenset({
    "free_allowance_reached",
    "free_allowance_paused",
})


@dataclass(frozen=True)
class FreeAllowance:
    """The cloud's own message and renewal time for a used-up allowance."""

    error_type: str
    message: str
    renews_at: str


def free_allowance_of(error: Any) -> Optional[FreeAllowance]:
    """Return the free-allowance notice carried by *error*, if any.

    Reads ``error.body`` directly.  An absent or non-mapping body, an unknown
    type, missing fields, or any other shape returns ``None`` and never raises.
    """
    try:
        body = getattr(error, "body", None)
        if not isinstance(body, dict):
            return None
        error_type = body.get("type")
        if error_type not in FREE_ALLOWANCE_TYPES:
            return None
        message = body.get("message")
        renews_at = body.get("renews_at")
        if not isinstance(message, str) or not isinstance(renews_at, str):
            return None
        return FreeAllowance(
            error_type=error_type, message=message, renews_at=renews_at,
        )
    except Exception:
        return None


def is_free_allowance_error(error: Any) -> bool:
    """Return True when *error* carries a recognised free-allowance answer."""
    return free_allowance_of(error) is not None


class FreeAllowanceError(RuntimeError):
    """Operational failure for a model whose free allowance is used up.

    The provider's own message is the error text, so it travels into the
    validator's operational-error justification.  Its type is deliberately
    not a retryable provider exception, so ``attempt_retry.retry_once`` does
    not run the validator a second time.
    """

    def __init__(self, allowance: FreeAllowance) -> None:
        super().__init__(allowance.message)
        self.allowance = allowance
        self.body = {
            "type": allowance.error_type,
            "message": allowance.message,
            "renews_at": allowance.renews_at,
        }


def as_free_allowance_error(error: Exception) -> Exception:
    """Wrap a recognised allowance error, or return *error* unchanged."""
    if isinstance(error, FreeAllowanceError):
        return error
    allowance = free_allowance_of(error)
    if allowance is None:
        return error
    return FreeAllowanceError(allowance)
