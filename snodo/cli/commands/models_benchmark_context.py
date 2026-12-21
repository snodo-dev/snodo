"""Deterministic long-context prompt construction and reporting."""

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


def print_context_results(model: str, results: list) -> None:
    """Print paired cold-prefill and cache-warm measurements."""
    print(f"Benchmark result: {model}")
    for number, result in enumerate(results, 1):
        phase = result.get("context_pass", "cold" if number % 2 else "cache-warm")
        ttft = result.get("time_to_first_token")
        ttft_text = f"{ttft:.2f}s" if ttft is not None else "n/a"
        rate = result.get("overall_tok_per_sec")
        rate_text = f"{rate:.1f}" if rate is not None else "n/a"
        decode = result.get("decode_tok_per_sec")
        decode_text = f"{decode:.1f}" if decode is not None else "n/a"
        print(
            f"  {phase}: first token {ttft_text}, total {result['wall_seconds']:.2f}s, "
            f"decode {decode_text} output tok/s, overall {rate_text} output tok/s, provider input tokens {result['prompt_tokens']}"
        )
