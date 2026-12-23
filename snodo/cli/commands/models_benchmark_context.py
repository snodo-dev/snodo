"""Deterministic long-context prompt construction and reporting."""

from snodo.cli.commands.models_benchmark_table import print_benchmark_table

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
    rows = []
    for number, result in enumerate(results, 1):
        phase = result.get("context_pass", "cold" if number % 2 else "cache-warm")
        rows.append({
            "context_tokens": result.get("context_tokens"),
            "cache": "Cold" if phase == "cold" else "Warm",
            "time_to_first_token": result.get("time_to_first_token"),
            "decode_tok_per_sec": result.get("decode_tok_per_sec"),
            "overall_tok_per_sec": result.get("overall_tok_per_sec"),
        })
    print_benchmark_table(rows)
