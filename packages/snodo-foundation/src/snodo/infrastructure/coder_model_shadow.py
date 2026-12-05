"""Best-effort shadow scoring for coder model decisions."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from snodo.infrastructure.model_scorer import ModelStats


def read_coder_history(
    project_root: str | Path, candidates: Sequence[str]
) -> list[ModelStats]:
    """Read coder history for candidates, returning no history on failure."""
    try:
        from snodo.infrastructure.model_history import get_model_history

        return get_model_history(project_root, activity="coder", models=list(candidates))
    except Exception:
        return []


def record_coder_shadow(
    project_root: str | Path,
    subject_id: str,
    objective: str,
    candidates: Sequence[str],
    jev_pick: str | None,
    decided_by: str,
    probability: float | None,
    history: Sequence[ModelStats],
    jev_probabilities: dict[str, float] | None = None,
    jev_confidence: float | None = None,
    task_text_length: int | None = None,
) -> bool:
    """Score coder candidates and append one local shadow record."""
    try:
        from snodo.infrastructure.model_scorer import score_models
        from snodo.infrastructure.model_selection_shadow import append_record

        scored = score_models(history, candidates, objective)
        return append_record(
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "activity": "coder",
                "subject_id": subject_id,
                "objective": objective,
                "candidates": list(candidates),
                "jev_pick": jev_pick,
                "jev_probability": probability,
                "jev_probabilities": jev_probabilities,
                "jev_confidence": jev_confidence,
                "task_text_length": task_text_length,
                "jev_decided_by": decided_by,
                "scorer_pick": scored.pick,
                "scorer_abstained": scored.abstained,
                "scorer_reason": scored.reason,
            },
            Path(project_root) / ".snodo" / "model_selection_shadow.jsonl",
        )
    except Exception:
        return False
