"""Interface 14 liveness shapes: per-agent progress for running recons.

The V12 shape in ``liveness_shapes_v12.py`` stays unchanged. This declaration
builds on it, adding an ``agents`` list to each running recon and an optional
``answer_hash`` on each agent. A V12 snapshot validates against the V14 shape.
"""

from __future__ import annotations

from typing import NotRequired, TypedDict

from snodo.infrastructure.liveness_recons import LivenessRecon
from snodo.infrastructure.liveness_shapes_v12 import LivenessSnapshotV12


class LivenessAgent(TypedDict):
    """One recon agent's progress; never carries arguments, paths or errors."""

    lane: int
    model: str | None
    turns: int
    last_event: str | None
    last_tool: str | None
    last_activity_at: str | None
    answer_hash: NotRequired[str]


class LivenessReconV14(LivenessRecon):
    """A running recon carrying its per-agent progress entries."""

    agents: list[LivenessAgent]


class LivenessSnapshotV14(LivenessSnapshotV12):
    """The V12 snapshot whose recon entries carry per-agent progress."""

    recons: NotRequired[list[LivenessReconV14]]
