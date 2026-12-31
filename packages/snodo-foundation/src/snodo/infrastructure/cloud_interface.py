"""Versions of the engine-to-cloud wire interface and the v9/v10/v11 contract."""

from typing import Annotated, Any, Literal, Union

from pydantic import (
    BaseModel, ConfigDict, Field, StrictStr, create_model, field_validator,
)

CLOUD_INTERFACE_V5 = 5
CLOUD_INTERFACE_V6 = 6
CLOUD_INTERFACE_V7 = 7
CLOUD_INTERFACE_V8 = 8
CLOUD_INTERFACE_V9 = 9
CLOUD_INTERFACE_V10 = 10
CLOUD_INTERFACE_V11 = 11
CLOUD_INTERFACE_V12 = 12
CLOUD_INTERFACE_V13 = 13
CLOUD_INTERFACE_V14 = 14
CLOUD_INTERFACE_V15 = 15
CLOUD_INTERFACE_V16 = 16

# The current interface contract.
CLOUD_INTERFACE_VERSION = CLOUD_INTERFACE_V16

PLAN_GRAPH_DATA_KEYS = (
    "graph_version", "plan_name", "intent_ref", "intent", "queue",
    "integration_branch", "truncated", "waves",
)
PLAN_DETAIL_DATA_KEYS = (
    "detail_version", "plan_name", "intent_ref", "truncated", "detail",
)


def _shape_model(model_name: str, **fields: Any) -> type[BaseModel]:
    """Build a permissive nested shape; only the top-level graph fields are required."""
    return create_model(
        model_name,
        __config__=ConfigDict(extra="allow"),
        **{field: (annotation, None) for field, annotation in fields.items()},
    )


PlanGraphAttempt = _shape_model(
    "PlanGraphAttempt",
    started_at=str | int | float | None,
    completed_at=str | int | float | None,
    status=str | None,
    halt_type=str | None,
)
PlanGraphCoder = _shape_model(
    "PlanGraphCoder", name=str | None, model=str | None,
)
PlanGraphValidator = _shape_model(
    "PlanGraphValidator",
    id=str | None, category=str | None, model=str | None,
    decided_by=str | None, probability=float | None, outcome=str | None,
)
PlanGraphTask = _shape_model(
    "PlanGraphTask",
    task_ref=str | None, title=str | None, files=list[str] | None,
    status=str | None, attempts=list[PlanGraphAttempt] | None,
    job_id=str | None, merge_sha=str | None,
    coder=PlanGraphCoder | None, validators=list[PlanGraphValidator] | None,
)
PlanGraphWave = _shape_model(
    "PlanGraphWave",
    wave_id=str | int | None, depends_on=list[str | int] | None,
    tasks=list[PlanGraphTask] | None,
)
PlanGraphData = create_model(
    "PlanGraphData",
    __config__=ConfigDict(extra="allow"),
    graph_version=(int, ...),
    plan_name=(str, ...),
    intent_ref=(str | None, None),
    intent=(str | None, None),
    queue=(str | None, None),
    integration_branch=(str | None, None),
    truncated=(bool | None, None),
    waves=(list[PlanGraphWave] | None, None),
)
PlanDetailData = create_model(
    "PlanDetailData",
    __config__=ConfigDict(extra="allow"),
    detail_version=(int, ...),
    plan_name=(str, ...),
    intent_ref=(str | None, None),
    truncated=(bool | None, None),
    detail=(dict[str, Any], ...),
)


def requires_v10(event: Any) -> bool:
    """Whether transmitting this event requires interface v10."""
    return event.event_type == "plan_graph"


def requires_v10_payload(event: dict) -> bool:
    """Whether a projected wire event is the v10-only plan graph."""
    return event.get("event_type") == "plan_graph"


def hold_at_plan_graph(payload: dict, interface_version: int) -> dict | None:
    """Keep a plan_graph event and its chain suffix off older interfaces."""
    if interface_version >= CLOUD_INTERFACE_V10:
        return payload
    index = next(
        (index for index, event in enumerate(payload["events"])
         if requires_v10_payload(event)),
        None,
    )
    if index is None:
        return payload
    return {**payload, "events": payload["events"][:index]} if index else None


def requires_v11(event: Any) -> bool:
    """Whether transmitting this event requires interface v11."""
    return event.event_type == "plan_detail"


def requires_v11_payload(event: dict) -> bool:
    """Whether a projected wire event is the v11-only plan detail."""
    return event.get("event_type") == "plan_detail"


def hold_at_plan_detail(payload: dict, interface_version: int) -> dict | None:
    """Keep a plan_detail event and its chain suffix off older interfaces."""
    if interface_version < CLOUD_INTERFACE_V11:
        index = next(
            (index for index, event in enumerate(payload["events"])
             if requires_v11_payload(event)),
            None,
        )
        if index is not None:
            if not index:
                return None
            payload = {**payload, "events": payload["events"][:index]}
    return hold_at_plan_graph(payload, interface_version)


def opaque_envelope(version: int, keys: dict[str, tuple[str, ...]]) -> type[BaseModel]:
    """Build an open envelope for undeclared tags at one interface version."""
    def check(cls: Any, value: str) -> str:
        if value in keys:
            raise ValueError("declared event types must match their declared schema")
        return value

    validator = field_validator("event_type")(classmethod(check))
    return create_model(
        f"OpaqueAuditEventV{version}",
        __config__=ConfigDict(extra="forbid"),
        __validators__={"event_type_must_be_undeclared": validator},
        sequence=(int, ...),
        timestamp=(Annotated[StrictStr, Field(json_schema_extra={"format": "date-time"})], ...),
        event_type=(
            Annotated[StrictStr, Field(json_schema_extra={"not": {"enum": list(keys)}})],
            ...,
        ),
        project_id=(str, ...),
        scope=(Literal["", "local", "remote"], ...),
        data=(Any, ...),
        previous_hash=(str, ...),
        event_hash=(str, ...),
    )


def batch_model(name: str, envelope: Any, max_batch_size: int) -> type[BaseModel]:
    """Build an ingest batch model for one interface version."""
    return create_model(
        name,
        __config__=ConfigDict(extra="forbid"),
        session_id=(str, ...),
        project_path=(str, ...),
        display_name=(str, ...),
        events=(list[envelope], Field(min_length=1, max_length=max_batch_size)),
    )


def plan_graph_event_model() -> type[BaseModel]:
    """Build the v10 event branch, keeping graph_version and plan_name required."""
    fields = {
        key: (
            PlanGraphData.model_fields[key].annotation,
            ... if PlanGraphData.model_fields[key].is_required() else None,
        )
        for key in PLAN_GRAPH_DATA_KEYS
    }
    data_model = create_model(
        "PlanGraphData", __config__=ConfigDict(extra="allow"), **fields,
    )
    return create_model(
        "PlanGraphEvent",
        __config__=ConfigDict(extra="forbid"),
        sequence=(int, ...),
        timestamp=(Annotated[StrictStr, Field(json_schema_extra={"format": "date-time"})], ...),
        event_type=(Literal["plan_graph"], ...),
        project_id=(str, ...),
        scope=(Literal["", "local", "remote"], ...),
        data=(data_model, ...),
        previous_hash=(str, ...),
        event_hash=(str, ...),
    )


def plan_detail_event_model() -> type[BaseModel]:
    """Build the v11 event branch, keeping detail_version, plan_name and detail required."""
    fields = {
        key: (
            PlanDetailData.model_fields[key].annotation,
            ... if PlanDetailData.model_fields[key].is_required() else None,
        )
        for key in PLAN_DETAIL_DATA_KEYS
    }
    data_model = create_model(
        "PlanDetailData", __config__=ConfigDict(extra="allow"), **fields,
    )
    return create_model(
        "PlanDetailEvent",
        __config__=ConfigDict(extra="forbid"),
        sequence=(int, ...),
        timestamp=(Annotated[StrictStr, Field(json_schema_extra={"format": "date-time"})], ...),
        event_type=(Literal["plan_detail"], ...),
        project_id=(str, ...),
        scope=(Literal["", "local", "remote"], ...),
        data=(data_model, ...),
        previous_hash=(str, ...),
        event_hash=(str, ...),
    )


def required_interface_version(event: Any, checks: tuple[tuple[int, Any], ...]) -> int:
    """Return the interface an event needs, or v5 when every check passes it."""
    return next((version for version, check in checks if check(event)), CLOUD_INTERFACE_V5)


def held_interface_version(
    batch: list, interface_version: int, checks: tuple[tuple[int, Any], ...],
    fallback: int = CLOUD_INTERFACE_V6,
) -> int:
    """Return the first interface above the lease that the held batch requires."""
    return next(
        (version for version, check in checks
         if version > interface_version and any(check(event) for event in batch)),
        fallback,
    )


def select_batch_model(
    interface_version: int, models: dict[int, type[BaseModel]],
) -> type[BaseModel]:
    """Return the newest published ingest model the interface can carry."""
    return models[max(version for version in models if version <= interface_version)]


def v9_v10_contract(
    v8_keys: dict[str, tuple[str, ...]],
    v8_models: tuple[type[BaseModel], ...],
    max_batch_size: int,
) -> tuple:
    """Derive the v9 placeholder and v10 plan_graph contract from v8."""
    keys_v9 = v8_keys
    keys_v10 = {**keys_v9, "plan_graph": PLAN_GRAPH_DATA_KEYS}
    opaque_v9 = opaque_envelope(CLOUD_INTERFACE_V9, keys_v9)
    opaque_v10 = opaque_envelope(CLOUD_INTERFACE_V10, keys_v10)
    models_v10 = (*v8_models, plan_graph_event_model())
    envelope_v9 = Union[*v8_models, opaque_v9]
    envelope_v10 = Union[*models_v10, opaque_v10]
    batch_v9 = batch_model("AuditIngestBatchV9", envelope_v9, max_batch_size)
    batch_v10 = batch_model("AuditIngestBatchV10", envelope_v10, max_batch_size)
    return (
        keys_v9, keys_v10, opaque_v9, opaque_v10,
        envelope_v9, envelope_v10, batch_v9, batch_v10,
        v8_models, models_v10,
    )


def v11_contract(
    v10_keys: dict[str, tuple[str, ...]],
    v10_models: tuple[type[BaseModel], ...],
    max_batch_size: int,
) -> tuple:
    """Derive the v11 plan_detail contract from v10."""
    keys_v11 = {**v10_keys, "plan_detail": PLAN_DETAIL_DATA_KEYS}
    opaque_v11 = opaque_envelope(CLOUD_INTERFACE_V11, keys_v11)
    models_v11 = (*v10_models, plan_detail_event_model())
    envelope_v11 = Union[*models_v11, opaque_v11]
    batch_v11 = batch_model("AuditIngestBatchV11", envelope_v11, max_batch_size)
    return keys_v11, opaque_v11, envelope_v11, batch_v11, models_v11
