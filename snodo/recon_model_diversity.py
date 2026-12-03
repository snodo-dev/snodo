"""Choose diverse models from an already-ranked recon model list.

Model names follow the ``provider[/path...]/model`` convention. The last path
segment identifies the underlying model, and its leading alphabetic run
identifies its family (for example, ``gpt`` in ``gpt-6.2-sol``).
"""

import re


def underlying_model(model: str) -> str:
    """Return the final slash-delimited model segment."""
    return model.rsplit("/", 1)[-1]


def model_family(model: str) -> str:
    """Return the leading alphabetic run in the underlying model name."""
    underlying = underlying_model(model)
    match = re.match(r"[A-Za-z]+", underlying)
    return match.group(0).lower() if match else underlying.lower()


def pick_diverse_models(ranked_models: list[str], n: int) -> list[str]:
    """Pick up to *n* distinct underlying models, preferring new families.

    Input is ordered best first. Within each family, rank order is retained;
    after each family contributes at most one model, remaining models are
    appended in rank order. No underlying model is ever repeated.
    """
    if n <= 0:
        return []

    unique = []
    seen_models = set()
    for model in ranked_models:
        underlying = underlying_model(model)
        if underlying not in seen_models:
            seen_models.add(underlying)
            unique.append(model)

    families_seen = set()
    diverse = []
    remaining = []
    for model in unique:
        family = model_family(model)
        if family not in families_seen:
            families_seen.add(family)
            diverse.append(model)
        else:
            remaining.append(model)
    return (diverse + remaining)[:n]
