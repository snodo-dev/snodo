"""Machine payload helpers for benchmarking several models in one run."""

from snodo.cli.commands.models_support import _benchmark_json_payload


def multi_json_payload(entries: list) -> dict:
    """Build one payload holding each model's single-model result, in order."""
    return {
        "models": [
            _benchmark_json_payload(model, prompt, samples, attempted_runs)
            for model, prompt, samples, attempted_runs in entries
        ]
    }


def multi_exit_code(payload: dict) -> int:
    """Return 0 when at least one model succeeded, otherwise 1."""
    return 0 if any(model.get("ok") for model in payload.get("models", [])) else 1
