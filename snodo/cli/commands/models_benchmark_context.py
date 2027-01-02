"""Long-context prompt construction and reporting."""

from uuid import uuid4

PARAGRAPH = (
    "A careful review records the relevant facts, explains the reasoning, "
    "and distinguishes evidence from assumptions. The same information is "
    "provided consistently so that each measurement can be compared. "
)


def make_context_prefix(model: str, target_tokens: int, token_counter=None) -> str:
    """Build a repeatable filler prefix sized using LiteLLM's token estimator."""
    if token_counter is None:
        import litellm
        token_counter = litellm.token_counter

    def count(text):
        return int(token_counter(model=model, text=text))

    paragraph_tokens = max(1, count(PARAGRAPH))
    prefix = PARAGRAPH * max(1, target_tokens // paragraph_tokens)
    while count(prefix) < target_tokens:
        prefix += PARAGRAPH
    return prefix


def make_cold_prefix(model: str, target_tokens: int) -> str:
    """Replace the opening sentence with a fresh marker for each cold call.

    The marker replaces rather than adds to the filler, keeping the token count
    close to the original while making even the first cache block different.
    """
    prefix = make_context_prefix(model, target_tokens)
    sentence_end = prefix.find(". ")
    remainder = prefix[sentence_end + 2:] if sentence_end >= 0 else prefix
    return uuid4().hex + ". " + remainder


def context_result_row(result: dict) -> dict:
    """Map a tagged benchmark result to a table row."""
    phase = result["context_pass"]
    return {
        "context_tokens": result.get("context_tokens"),
        "cache": "Cold" if phase == "cold" else "Warm",
        "time_to_first_token": result.get("time_to_first_token"),
        "decode_tok_per_sec": result.get("decode_tok_per_sec"),
        "overall_tok_per_sec": result.get("overall_tok_per_sec"),
    }
