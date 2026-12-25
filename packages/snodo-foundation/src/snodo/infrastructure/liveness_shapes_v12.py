"""Interface 12 liveness shapes: join keys and in-flight model calls.

The V6 shapes in ``cloud_liveness.py`` stay unchanged. These declarations build
on them, adding only optional keys: a ``plan_name`` on plan nodes, a
``task_ref`` on task nodes and job rows, and a bounded ``calls`` list on the
snapshot. A body without the new keys remains valid at interface 12.
"""

from __future__ import annotations

from typing import NotRequired, TypedDict

from snodo.infrastructure.cloud_liveness import (
    LivenessJob,
    LivenessPlanV6,
    LivenessSnapshotV6,
    LivenessTask,
    LivenessWave,
)


class LivenessJobV12(LivenessJob, total=False):
    """A job row, optionally carrying the plan detail task id."""

    task_ref: str


class LivenessTaskV12(LivenessTask, total=False):
    """A plan task, optionally carrying the plan detail task id."""

    task_ref: str
    jobs: list[LivenessJobV12]


class LivenessWaveV12(LivenessWave, total=False):
    """A plan wave whose tasks use the V12 shape."""

    tasks: list[LivenessTaskV12]


class LivenessPlanV12(LivenessPlanV6, total=False):
    """A V6 plan with its folder name and V12 wave and task shapes."""

    plan_name: str
    waves: list[LivenessWaveV12]
    tasks: list[LivenessTaskV12]


class LivenessCall(TypedDict):
    """One in-flight model call; never carries prompts, logs or paths."""

    id: str
    role: str
    model: str
    task_ref: str
    started_at: str


class LivenessSnapshotV12(LivenessSnapshotV6):
    """The V6 snapshot with V12 plan/task shapes and optional calls."""

    plans: NotRequired[list[LivenessPlanV12]]
    tasks: list[LivenessTaskV12]
    jobs: list[LivenessJobV12]
    calls: NotRequired[list[LivenessCall]]
