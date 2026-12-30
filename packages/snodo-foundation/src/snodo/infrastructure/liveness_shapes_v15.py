"""Interface 15 liveness shapes: fast reports while Now is open.

The V14 snapshot in ``liveness_shapes_v14.py`` stays unchanged. Under a
lease advertising interface 15 the ordinary snapshot is answered with an
optional ``now`` flag and interval, and snodo may also send a small fast
report to the same address. A body without ``report`` remains an ordinary
snapshot.
"""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

from snodo.infrastructure.liveness_shapes_v14 import LivenessSnapshotV14

LivenessSnapshotV15 = LivenessSnapshotV14


class LivenessNowCall(TypedDict):
    """One in-flight model call in a fast report."""

    id: str
    role: str
    model: str
    task_ref: str
    started_at: str


class LivenessNowAgent(TypedDict):
    """One running recon agent that has not answered or failed yet."""

    lane: int
    model: str | None


class LivenessNowRecon(TypedDict):
    """One running recon in a fast report."""

    id: str
    started_at: str | None
    agents: list[LivenessNowAgent]


class LivenessNowReport(TypedDict):
    """The small fast report sent while somebody has Now open."""

    report: Literal["now"]
    session_id: str
    snapshot_at: str
    calls: list[LivenessNowCall]
    recons: list[LivenessNowRecon]


class LivenessAnswer(TypedDict):
    """The cloud's optional answer to a snapshot or fast report."""

    now: NotRequired[bool]
    every_seconds: NotRequired[int | float]
