"""One bounded fresh attempt for retryable LLM judge failures."""

import re
import time
from typing import Any, Callable

ATTEMPTS = 2
LLM_JUDGE_TYPES = {"architecture", "security", "conventions", "performance", "testing", "planning", "review"}
WAIT_SECONDS = 2.0
sleep: Callable[[float], None] = time.sleep

_TRANSIENT_TYPES = {
    "APIConnectionError", "Timeout", "TimeoutError", "ConnectionError",
    "RateLimitError", "InternalServerError", "BadGatewayError",
    "ServiceUnavailableError",
}
_NON_TRANSIENT_TYPES = {
    "BadRequestError", "AuthenticationError", "PermissionDeniedError",
    "NotFoundError", "UnprocessableEntityError", "FreeAllowanceError",
}


def configure_validator_fallback(instance: Any, validator: Any, context: Any) -> None:
    """Attach configured alternatives and a sanitized switch notice to LLM judges."""
    from snodo.validators.llm_validator import LLMValidator
    if not isinstance(instance, LLMValidator):
        return
    alternatives = getattr(context, "model_alternatives", ())
    if alternatives:
        instance._alternatives = list(alternatives)
        progress = getattr(context, "progress_callback", None)
        if progress is not None:
            instance._on_model_switch = lambda failed, tried, reason: progress(
                f"    {validator.validator_id}: validator model switch {failed} -> {tried} ({reason})"
            )


def _worth_retrying(result: Any) -> bool:
    if not getattr(result, "error", False):
        return False
    reason = getattr(result, "justification", "")
    if any(marker in reason.lower() for marker in (
        "tool infrastructure unavailable", "verdict subject", "wrong subject",
        "missing subject", "missing task_id", "does not exactly match",
        "no completion_fn", "provider rejected",
        "structured output was rejected",
    )):
        return False
    if "did not return a verdict" in reason or "could not reach a verdict" in reason:
        return True
    match = re.search(r"\(([A-Za-z_][A-Za-z0-9_]*)\):", reason)
    return bool(match and match.group(1) in _TRANSIENT_TYPES
                and match.group(1) not in _NON_TRANSIENT_TYPES)


def retry_once(result: Any, run: Callable[[], Any], validator_id: str,
               progress: Any) -> Any:
    """Return the second fresh result only for transient/no-verdict LLM errors."""
    if not _worth_retrying(result):
        return result
    if progress is not None:
        progress(f"    {validator_id}: operational error; trying once more")
    sleep(WAIT_SECONDS)
    return run()
