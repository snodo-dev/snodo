"""JSON recovery helpers for legacy single-completion validator replies."""

import json
import logging
import re
from typing import Optional

_logger = logging.getLogger("snodo.validators.llm_validator")


def try_json_parse(text: str, validator_id: str) -> Optional[dict]:
    """Try the whole response first, retaining the parse failure in debug logs."""
    try:
        return json.loads(text.strip())
    except (json.JSONDecodeError, ValueError) as e:
        _logger.debug(
            "Validator %s: direct JSON parse failed: %s: %s",
            validator_id, type(e).__name__, e,
        )
        return None


def try_extract_json(text: str, validator_id: str) -> Optional[dict]:
    """Recover legacy JSON wrapped in markdown or surrounding explanation."""
    match = re.search(r'```(?:json)?\s*\n?(.*?)```', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1).strip())
        except (json.JSONDecodeError, ValueError) as e:
            _logger.debug(
                "Validator %s: code-block JSON parse failed: %s: %s",
                validator_id, type(e).__name__, e,
            )
    match = re.search(r'\{[^{}]*"severity"[^{}]*\}', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except (json.JSONDecodeError, ValueError) as e:
            _logger.debug(
                "Validator %s: embedded-object JSON parse failed: %s: %s",
                validator_id, type(e).__name__, e,
            )
    return None
