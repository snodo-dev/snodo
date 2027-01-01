"""Protocol syntax models for the Snodo compiler.

Pydantic models representing the abstract syntax from Section 4.1 of the paper.
All models are immutable and include validation logic.
"""

from enum import Enum
import posixpath
import re
import unicodedata
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Literal, Optional, Set, Union
from pydantic import BaseModel, Field, field_validator, field_serializer, model_validator, ConfigDict

from snodo.infrastructure.config import ReasoningEffort


class ExecutionConfig(BaseModel):
    """Branch execution configuration for task isolation."""

    model_config = ConfigDict(frozen=True)

    max_retries: int = Field(default=3, ge=0, le=10)
    branch_ttl_days: int = Field(default=7, ge=1, le=30)
    branch_prefix: str = Field(default="task")
    max_recovery_depth: int = Field(
        default=3,
        ge=0,
        le=20,
        description=(
            "Maximum recovery depth per branch (default 3). Bounded against "
            "non-converging loops by recovery-stall detection and max_total_fix_attempts."
        ),
    )
    max_total_fix_attempts: int = Field(default=10, ge=1, le=100)
    delivery: Optional[Literal["local_merge", "push_branch", "change_request"]] = Field(
        default=None,
        description="How completed work is delivered.",
    )
    delivery_remote: str = Field(default="origin", min_length=1, description="Remote used for push_branch delivery.")
    base_branch: Optional[str] = Field(
        default=None,
        description=(
            "Branch name, commit sha, or the reserved word 'current' where task "
            "work starts and returns. Unset uses today's resolution. A launch "
            "option overrides this value."
        ),
    )
    auto_merge: Optional[bool] = Field(
        default=None,
        description=(
            "Whether a successfully completed task's branch is merged into the "
            "base branch automatically. Default off; a mode may override it."
        ),
    )
    prepare_command: Optional[str] = Field(
        default=None,
        description=(
            "Explicit environment preparation command executed after worktree "
            "setup and before task execution/validation. None = auto-detect "
            "from lockfiles."
        ),
    )

    @field_validator("base_branch")
    @classmethod
    def validate_base_branch(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        accepted = "a branch name, 'current', or a commit sha"
        if not value or any(ch.isspace() for ch in value):
            raise ValueError(f"base_branch must be {accepted} without whitespace")
        if value.startswith("-"):
            raise ValueError(f"base_branch must be {accepted}; it cannot start with a dash")
        return value


class QueueConfig(BaseModel):
    """Default behaviour for runs started from a queue (ADR 053)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    non_blocking: bool = Field(
        default=False,
        strict=True,
        description=(
            "Whether a failed plan is passed over instead of stopping the queue."
        ),
    )
    parallel_runs: int = Field(
        default=1,
        strict=True,
        ge=1,
        description=(
            "Maximum plans to run concurrently in a non-blocking queue run. "
            "Read only when non_blocking is true."
        ),
    )


class ModelSelectionConfig(BaseModel):
    """Accepted configuration for the future model selector."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    selector: Literal["jev"] = Field(description="Selector responsible for choosing a model")
    objective: Literal["quality", "success_rate", "cost", "speed", "balanced"] = Field(
        default="balanced", description="Objective used to compare candidate models"
    )
    applied_to: List[Literal["recon", "adr", "acceptance", "coder", "validators"]] = Field(
        default_factory=list, description="Activities for which the selector may choose a model"
    )
    scorer: Literal["off", "shadow"] = Field(default="off", description="Whether to score selections in shadow mode")
    temperature: float = Field(
        default=0.0,
        ge=0.0,
        le=2.0,
        description=(
            "Sampling temperature for candidate selection, from 0 to 2. "
            "Zero always takes Jev's top pick."
        ),
    )
    min_share: float = Field(
        default=0.0,
        ge=0.0,
        le=0.5,
        description=(
            "Share a candidate with little recent data keeps when temperature "
            "is above 0, from 0 to 0.5."
        ),
    )
    evidence_window_hours: int = Field(
        default=3,
        ge=0,
        le=168,
        description=(
            "Recent hours of measured numbers shown to Jev for each candidate, "
            "from 0 to 168; 0 turns the evidence off."
        ),
    )
    model: Optional[str] = Field(
        default=None,
        description=(
            "Provider and model that answers the selection questions, written "
            "as <provider>/<model id>. Unset asks the typesafe or jev provider "
            "for jev-latest."
        ),
    )

    @field_validator("model")
    @classmethod
    def validate_model(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        expected = "<provider>/<model id>"
        if any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in value):
            raise ValueError(f"model must be written as {expected} without spaces or control characters")
        provider, slash, model_id = value.partition("/")
        if not slash or not provider or not model_id:
            raise ValueError(f"model must be written as {expected}")
        return value


class DisagreementPolicy(str, Enum):
    """Policy for resolving validator disagreements."""
    UNANIMOUS = "unanimous"  # All validators must pass
    MAJORITY = "majority"    # >50% must pass
    QUORUM = "quorum"        # Configurable threshold
    ANY = "any"              # At least one must pass


# Tools that confer approval/integration authority.  These are the only tools
# that WF1 requires be exclusive to a single mode (see ADR 017); a protocol may
# extend this set but may not shrink it — dropping an approval-conferring tool
# from the set would silently weaken the no-self-approval guarantee.
DEFAULT_EXCLUSIVE_TOOLS = frozenset({"approve", "merge"})


class Severity(str, Enum):
    """Validator result severity levels.

    Ordered: PASS < WARN < BLOCKER.  Explicit comparison operators
    override the str-inherited lexicographic ordering.
    """
    PASS = "pass"  # noqa: S105 - the validators' PASS severity enum value ("Pass"), not a password; tripped by the uppercase "PASS" name
    WARN = "warn"
    BLOCKER = "blocker"

    # Intentional LSP violation: we override str's comparison operators
    # to provide semantic ordering (pass < warn < blocker) rather than
    # lexicographic ordering. This is required for policy evaluation.
    def __lt__(self, other: "Severity") -> bool:  # type: ignore[override]
        _order = {"pass": 0, "warn": 1, "blocker": 2}
        return _order[self.value] < _order[other.value]

    def __le__(self, other: "Severity") -> bool:  # type: ignore[override]
        _order = {"pass": 0, "warn": 1, "blocker": 2}
        return _order[self.value] <= _order[other.value]

    def __gt__(self, other: "Severity") -> bool:  # type: ignore[override]
        _order = {"pass": 0, "warn": 1, "blocker": 2}
        return _order[self.value] > _order[other.value]

    def __ge__(self, other: "Severity") -> bool:  # type: ignore[override]
        _order = {"pass": 0, "warn": 1, "blocker": 2}
        return _order[self.value] >= _order[other.value]


EVALUATION_PHASES = {"pre_execute", "post_execute", "mode_transition"}

# Fixed read-only tool names that validators may be granted.
# No write/exec/mutating tool is ever accepted here.
_READ_ONLY_TOOL_NAMES = {
    "read_file",
    "read_file_lines",
    "list_files",
    "git_show",
    "git_log",
    "read_diff_between_refs",
    "summarize_directory",
}


class Constraint(BaseModel):
    """A rule or limitation on protocol execution."""
    
    model_config = ConfigDict(frozen=True)
    
    constraint_id: str = Field(..., description="Unique constraint identifier")
    description: str = Field(..., description="Human-readable constraint description")
    expression: str = Field(default="", description="Boolean expression string (legacy; summary when predicate is set)")
    predicate: str = Field(default="", description="Predicate name to evaluate this constraint")
    params: Dict[str, Any] = Field(default_factory=dict, description="Parameters passed to the predicate")
    severity: Severity = Field(default=Severity.BLOCKER, description="Impact if violated")
    
    @field_validator('constraint_id')
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("constraint_id cannot be empty")
        if not v.replace('_', '').replace('-', '').isalnum():
            raise ValueError("constraint_id must be alphanumeric with - or _")
        return v


class ValidatorToolConfig(BaseModel):
    """Plugin-provided validator tool declaration with optional settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(..., min_length=1, description="Registered validator tool name")
    options: Dict[str, Any] = Field(
        default_factory=dict,
        description="Options passed to this validator tool",
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("validator tool name cannot be empty")
        return value


class Validator(BaseModel):
    """Evaluation criteria and judging scope for a validator."""

    model_config = ConfigDict(frozen=True)

    validator_id: str = Field(..., description="Unique validator identifier")
    validator_type: str = Field(..., description="Type of validation (e.g., security, architecture)")
    criteria: List[str] = Field(default_factory=list, description="Evaluation criteria")
    constraints: List[Constraint] = Field(default_factory=list, description="Additional constraints")
    evaluation_phase: str = Field(
        default="pre_execute",
        description="When to run this validator (e.g., pre_execute, post_execute)"
    )
    scope: Literal["task", "wave"] = Field(
        default="task",
        description="Whether this validator is evaluated for each task or once per wave",
    )
    tooling: Dict[str, Any] = Field(
        default_factory=dict,
        description="Tooling configuration (e.g., test_command, timeout)"
    )
    severity_cap: Optional[Severity] = Field(
        default=None,
        description="Maximum severity this validator can emit.  Useful for "
                    "validators under evaluation: blocker capped to warn "
                    "prevents blocking the workflow.  None = no cap."
    )
    tools: List[str] = Field(
        default_factory=list,
        description="Read-only tool allowlist for this validator. "
                    "Empty means no tool access (single-completion path). "
                    f"Allowed: {sorted(_READ_ONLY_TOOL_NAMES)}"
    )
    judges_spec: bool = Field(
        default=False,
        description="Whether this validator's critique is about the spec's "
                    "wording (intent, constraints, scope) rather than about the "
                    "work. Only judges_spec validators' critique feeds the "
                    "spec-authoring rewriter; a non-spec objection must not "
                     "silently reshape the spec (Fixes #35)."
    )
    check_tool_access: bool = Field(
        default=False,
        description="When True, if a criterion demands verification by a tool "
                    "outside this validator's own declared tools list, refuse "
                    "rather than silently pass.",
    )
    scope: Literal["task", "wave"] = Field(
        default="task",
        description=(
            "Unit this validator judges. A wave-scoped validator judges the "
            "wave containing the task; outside a plan, the task is its own wave."
        ),
    )
    reasoning_effort: Optional[ReasoningEffort] = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optional provider reasoning effort for this validator (none, low, medium, high, max).",
    )
    model: Optional[str] = Field(
        default=None,
        description="Optional LLM model override for this validator. "
                    "Falls back to coder model / default_model if not set."
    )
    max_tool_turns: Optional[int] = Field(
        default=None,
        ge=1,
        le=200,
        description="Optional read-tool-loop turn budget override for this "
                    "validator. Falls back to the configured llm.validator "
                    "max_tool_turns if not set."
    )
    decision_shortlist_path: Optional[str] = Field(default=None, exclude_if=lambda value: value is None, min_length=1, description="Optional directory of decision records to rank for this validator.")
    decision_shortlist_limit: Optional[int] = Field(default=None, exclude_if=lambda value: value is None, ge=1, le=100, description="Optional maximum number of decision records in this validator's shortlist (1–100).")
    validator_tools: List[Union[str, ValidatorToolConfig]] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
        description=(
            "Optional plugin-provided tools available to this LLM validator. "
            "Entries are tool names or mappings with name and options."
        ),
    )

    @field_validator('validator_id')
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("validator_id cannot be empty")
        return v

    @field_validator('validator_type')
    @classmethod
    def validate_type(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("validator_type cannot be empty")
        return v

    @field_validator('evaluation_phase')
    @classmethod
    def validate_phase(cls, v: str) -> str:
        if v not in EVALUATION_PHASES:
            raise ValueError(
                f"evaluation_phase must be one of {sorted(EVALUATION_PHASES)}, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def validate_scope(self) -> "Validator":
        if self.scope == "wave" and self.evaluation_phase != "pre_execute":
            raise ValueError(
                "wave-scoped validators are only valid for pre_execute"
            )
        return self

    @field_validator('tools')
    @classmethod
    def validate_tools(cls, v: List[str]) -> List[str]:
        """Reject any tool name not in the fixed read-only set."""
        for tool_name in v:
            if tool_name not in _READ_ONLY_TOOL_NAMES:
                raise ValueError(
                    f"Validator tool '{tool_name}' is not a read-only tool. "
                    f"Allowed tools: {sorted(_READ_ONLY_TOOL_NAMES)}. "
                    f"Validators may never use write/exec/mutating tools."
                )
        return v

    @field_validator("decision_shortlist_path")
    @classmethod
    def validate_decision_shortlist_path(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("decision_shortlist_path cannot be empty")
        return value

    @field_validator("validator_tools")
    @classmethod
    def validate_validator_tools(
        cls, entries: List[Union[str, ValidatorToolConfig]]
    ) -> List[Union[str, ValidatorToolConfig]]:
        """Validate the structural shape of plugin-tool declarations."""
        for entry in entries:
            if isinstance(entry, str) and not entry.strip():
                raise ValueError("validator_tools entries must have a non-empty tool name")
        return entries


class Role(BaseModel):
    """Participant role in the protocol."""
    
    model_config = ConfigDict(frozen=True)
    
    role_id: str = Field(..., description="Unique role identifier")
    name: str = Field(..., description="Human-readable role name")
    permissions: List[str] = Field(default_factory=list, description="Allowed actions")
    responsibilities: List[str] = Field(default_factory=list, description="Expected duties")
    
    @field_validator('role_id')
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("role_id cannot be empty")
        return v


class Module(BaseModel):
    """A module — a scope that partitions the repository into named regions.

    Implements ADR 041: a module is a structural concept, not an operational
    stage. It declares which paths it owns, where its decision records live,
    what tooling it uses, and which validators apply within its scope.

    A protocol that declares no modules must compile and behave exactly as it
    does today; the field is additive and backward-compatible.
    """

    model_config = ConfigDict(frozen=True)

    module_id: str = Field(
        ...,
        description="Unique module identifier (slug-safe alphanumeric with - and _)",
    )
    paths: List[str] = Field(
        ...,
        min_length=1,
        description="One or more root paths this module owns. At least one is required.",
    )
    decisions_path: Optional[str] = Field(
        default=None,
        description=(
            "Directory where this module's decision records live. "
            "When absent, ADR tooling falls back to the protocol-level setting."
        ),
    )
    tooling: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Per-module tooling map (same shape as the tooling field on Validator). "
            "When empty, tooling falls back to the protocol-level setting."
        ),
    )
    validators: List[str] = Field(
        default_factory=list,
        description=(
            "Validator IDs that apply within this module. "
            "Every ID must name a validator already declared in the protocol."
        ),
    )

    @field_validator("module_id")
    @classmethod
    def validate_module_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("module_id cannot be empty")
        if not v.replace("_", "").replace("-", "").isalnum():
            raise ValueError("module_id must be alphanumeric with - or _")
        return v

    @field_validator("paths")
    @classmethod
    def validate_paths_non_empty_items(cls, v: List[str]) -> List[str]:
        for p in v:
            if not p or not p.strip():
                raise ValueError("module paths must not contain empty strings")
        return v


class Mode(BaseModel):
    """Operational stage with defined permissions and transitions.

    Transitions are DECLARATIVE only — they document the protocol's
    intended mode handoffs but are NOT executed by the engine at
    runtime.  The engine runs single-mode per invocation; cross-mode
    handoffs are explicit user actions (snodo mode change <m>).

    Transitions ARE read by ProtocolAdherenceValidator to provide
    mode-profile context to the LLM.
    """
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode_id: str = Field(..., description="Unique mode identifier")
    name: str = Field(..., description="Human-readable mode name")
    description: Optional[str] = Field(default=None, description="Human-readable mode description")
    tools: List[str] = Field(default_factory=list, description="Available tools in this mode")
    transitions: Dict[str, str] = Field(default_factory=dict, description="Declarative event → target mode mappings (not engine-executed)")
    validators: List[str] = Field(default_factory=list, description="Active validator IDs")
    constraints: List[Constraint] = Field(default_factory=list, description="Mode-specific constraints")
    coder: Optional[str] = Field(default=None, description="Coder backend name (e.g., 'litellm', 'mock')")
    coder_config: Dict[str, Any] = Field(default_factory=dict, description="Coder backend configuration")
    delivery: Optional[Literal["local_merge", "push_branch", "change_request"]] = Field(
        default=None,
        description="Override protocol delivery for this mode.",
    )
    auto_merge: Optional[bool] = Field(
        default=None,
        description=(
            "Override the protocol-level auto_merge for this mode. None = inherit "
            "the protocol's execution.auto_merge setting."
        ),
    )
    max_recovery_depth: Optional[int] = Field(
        default=None,
        ge=0,
        le=20,
        description=(
            "Override the protocol-level max_recovery_depth for this mode. None = inherit "
            "the protocol's execution.max_recovery_depth setting."
        ),
    )
    concurrency: Optional[int] = Field(
        default=None,
        ge=1,
        description=(
            "Concurrency ceiling for this mode. None = use coder_config.concurrency "
            "when set, otherwise 1."
        ),
    )
    
    @field_validator('mode_id')
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("mode_id cannot be empty")
        return v
    
    @field_validator('transitions')
    @classmethod
    def validate_transitions(cls, v: Dict[str, str]) -> Dict[str, str]:
        for event, target in v.items():
            if not event or not target:
                raise ValueError("transitions must have non-empty event and target")
        return v


class IntegrationTarget(BaseModel):
    """A named use of an integration plugin for this project."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    category: str = Field(..., min_length=1, description="Integration category, such as trackers")
    plugin: str = Field(..., min_length=1, description="Integration plugin entry-point name")
    name: str = Field(default="default", min_length=1, description="Safe instance name")
    enabled: bool = Field(default=True, strict=True, description="Whether this target is enabled")
    settings: Dict[str, Any] = Field(default_factory=dict, description="Project-specific integration settings; credentials belong in user config or the environment")

    @field_validator("category", "plugin")
    @classmethod
    def validate_identifier(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("integration category and plugin must be non-empty")
        return value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if re.fullmatch(r"[A-Za-z0-9_-]+", value) is None:
            raise ValueError("integration name must contain only letters, digits, '-' or '_'")
        return value


class Protocol(BaseModel):
    """Top-level protocol definition."""
    
    model_config = ConfigDict(frozen=True)
    
    protocol_id: str = Field(..., description="Unique protocol identifier")
    name: str = Field(..., description="Human-readable protocol name")
    version: str = Field(default="1.0.0", description="Protocol version")
    modes: List[Mode] = Field(..., description="Available operational modes", min_length=1)
    roles: List[Role] = Field(default_factory=list, description="Participant roles")
    validators: List[Validator] = Field(..., description="Validation agents", min_length=1)
    disagreement_policy: DisagreementPolicy = Field(
        default=DisagreementPolicy.UNANIMOUS,
        description="How to resolve validator conflicts"
    )
    initial_mode: str = Field(..., description="Starting mode ID")
    global_constraints: List[Constraint] = Field(
        default_factory=list,
        description="Protocol-wide constraints"
    )
    protected_paths: List[str] = Field(
        default_factory=list,
        description=(
            "Repository-relative paths that a task may not change. The engine "
            "checks the task branch diff after execution."
        ),
    )
    write_allowed_prefixes: List[str] = Field(
        default_factory=lambda: [".snodo/"],
        description=(
            "Project-relative path prefixes writable through the MCP write "
            "capability. Defaults to .snodo/."
        ),
    )
    execution: ExecutionConfig = Field(
        default_factory=ExecutionConfig,
        description="Branch isolation and retry configuration"
    )
    queue: QueueConfig = Field(
        default_factory=QueueConfig,
        description="Default queue run behaviour (ADR 053)"
    )
    model_selection: Optional[ModelSelectionConfig] = Field(
        default=None, description="Optional model selection configuration (currently accepted but unused)"
    )
    decision_rules: Optional[str] = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Project-relative path to the decision rules file, for example "
            "docs/decisions/adr_protocol_rules.yml. Its folder is the folder "
            "of the decision records. Unset preserves the previous behaviour."
        ),
    )
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Additional metadata")
    exclusive_tools: Set[str] = Field(
        default_factory=lambda: set(DEFAULT_EXCLUSIVE_TOOLS),
        description=(
            "Tools that must be exclusive to a single mode (approval-conferring). "
            "Default: approve + merge. A protocol may extend, but not shrink, this "
            "set — the defaults are always enforced."
        ),
    )
    integrations: List[IntegrationTarget] = Field(
        default_factory=list,
        description="Optional named integration targets; credentials must be configured outside the protocol.",
    )
    modules: List[Module] = Field(
        default_factory=list,
        description=(
            "Optional list of modules (ADR 041). A module is a scope — a named "
            "partition of the repository — not an operational stage. A protocol "
            "that declares no modules compiles and behaves exactly as it does today."
        ),
    )

    @field_validator("integrations")
    @classmethod
    def validate_unique_integrations(cls, targets: List[IntegrationTarget]) -> List[IntegrationTarget]:
        identities = [(target.category, target.plugin, target.name) for target in targets]
        if len(identities) != len(set(identities)):
            raise ValueError("integration targets must have unique category, plugin, and name combinations")
        return targets

    @model_validator(mode="after")
    def validate_delivery_configuration(self):
        if self.execution.delivery is not None and self.execution.auto_merge is not None:
            raise ValueError("execution.delivery and execution.auto_merge cannot both be set; use execution.delivery")
        for mode in self.modes:
            if mode.delivery is not None and mode.auto_merge is not None:
                raise ValueError(f"mode '{mode.mode_id}' cannot set both delivery and auto_merge; use delivery")
        return self
    
    @field_validator('protocol_id')
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("protocol_id cannot be empty")
        return v

    @field_validator('exclusive_tools')
    @classmethod
    def validate_exclusive_tools(cls, v: Set[str]) -> Set[str]:
        """The defaults are always enforced: a protocol may extend the
        exclusive set but never shrink it."""
        return set(v) | set(DEFAULT_EXCLUSIVE_TOOLS)

    @field_serializer('exclusive_tools')
    @classmethod
    def serialize_exclusive_tools(cls, v: Set[str]):
        """Deterministic serialization (sets have no stable order)."""
        return sorted(v)
    
    @field_validator('initial_mode')
    @classmethod
    def validate_initial_mode(cls, v: str, info) -> str:
        """Ensure initial_mode references a valid mode."""
        # Note: Cross-field validation happens in model_validator
        if not v or not v.strip():
            raise ValueError("initial_mode cannot be empty")
        return v

    @field_validator('decision_rules')
    @classmethod
    def validate_decision_rules(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        message = (
            "decision_rules must be a relative path inside the project "
            "ending with .yml or .yaml"
        )
        if not value.strip():
            raise ValueError(f"{message}; it cannot be empty")
        if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute():
            raise ValueError(f"{message}; it cannot be absolute")
        if not value.endswith((".yml", ".yaml")):
            raise ValueError(f"{message}; got '{value}'")
        normalized = posixpath.normpath(value.replace("\\", "/"))
        if normalized == ".." or normalized.startswith("../") or normalized.startswith("/"):
            raise ValueError(f"{message}; it cannot leave the project")
        return value

    @field_validator('protected_paths')
    @classmethod
    def validate_protected_paths(cls, v: List[str]) -> List[str]:
        if any(not path.strip() for path in v):
            raise ValueError("protected_paths must not contain empty strings")
        return v
    
    @field_validator('modes')
    @classmethod
    def validate_unique_mode_ids(cls, v: List[Mode]) -> List[Mode]:
        """Ensure all mode IDs are unique."""
        ids = [m.mode_id for m in v]
        if len(ids) != len(set(ids)):
            raise ValueError("mode IDs must be unique")
        return v
    
    @field_validator('validators')
    @classmethod
    def validate_unique_validator_ids(cls, v: List[Validator]) -> List[Validator]:
        """Ensure all validator IDs are unique."""
        ids = [val.validator_id for val in v]
        if len(ids) != len(set(ids)):
            raise ValueError("validator IDs must be unique")
        return v
    
    def get_mode(self, mode_id: str) -> Optional[Mode]:
        """Retrieve a mode by ID."""
        for mode in self.modes:
            if mode.mode_id == mode_id:
                return mode
        return None

    def resolve_module(self, module_id: Optional[str]) -> Optional[Module]:
        """Resolve an optional task module, refusing unknown identifiers.

        An unscoped task remains unscoped, including for protocols without any
        module declarations. A supplied identifier must name a declaration.
        """
        if module_id is None:
            return None
        module = next(
            (module for module in self.modules if module.module_id == module_id),
            None,
        )
        if module is None:
            available = sorted(module.module_id for module in self.modules)
            available_names = ", ".join(available) if available else "none"
            raise ValueError(
                f"Unknown module '{module_id}'. Available modules: {available_names}"
            )
        return module

    def resolve_mode_setting(self, mode_id: str, field_name: str) -> Any:
        """Resolve a setting for *mode_id*, falling back to protocol execution default.

        Checks mode.*field_name* (if mode exists and setting is not None), otherwise
        falls back to protocol.execution.*field_name*.
        """
        mode = self.get_mode(mode_id)
        if mode is not None:
            val = getattr(mode, field_name, None)
            if val is not None:
                return val
        return getattr(self.execution, field_name)

    def auto_merge_enabled(self, mode_id: str) -> bool:
        """Whether a successfully completed task in *mode_id* auto-merges.

        The mode's ``auto_merge`` (if set) overrides the protocol-level
        ``execution.auto_merge``; otherwise the protocol setting applies.
        """
        return self.delivery_for(mode_id) in {"local_merge", "push_branch", "change_request"}

    def delivery_for(self, mode_id: str) -> str:
        """Resolve delivery, translating legacy auto_merge values exactly."""
        mode = self.get_mode(mode_id)
        if mode is not None and mode.delivery is not None:
            return mode.delivery
        if self.execution.delivery is not None:
            return self.execution.delivery
        if mode is not None and mode.auto_merge is not None:
            return "local_merge" if mode.auto_merge else "leave_unmerged"
        if self.execution.auto_merge is not None:
            return "local_merge" if self.execution.auto_merge else "leave_unmerged"
        return "leave_unmerged"

    def max_recovery_depth_for(self, mode_id: str) -> int:
        """Resolve max recovery depth for *mode_id*.

        The mode's ``max_recovery_depth`` (if set) overrides the protocol-level
        ``execution.max_recovery_depth``; otherwise the protocol setting applies.
        """
        return int(self.resolve_mode_setting(mode_id, "max_recovery_depth"))

    def concurrency_for(self, mode_id: str) -> int:
        """Resolve maximum concurrency ceiling for *mode_id*.

        The mode's ``concurrency`` (if set) overrides the default (1);
        ``mode.coder_config['concurrency']`` is also checked as a fallback.
        """
        mode = self.get_mode(mode_id)
        if mode is not None:
            if mode.concurrency is not None:
                return mode.concurrency
            if isinstance(mode.coder_config, dict) and "concurrency" in mode.coder_config:
                try:
                    return int(mode.coder_config["concurrency"])
                except (ValueError, TypeError):
                    pass
        return 1
    
    def get_validator(self, validator_id: str) -> Optional[Validator]:
        """Retrieve a validator by ID."""
        for validator in self.validators:
            if validator.validator_id == validator_id:
                return validator
        return None
    
    def get_role(self, role_id: str) -> Optional[Role]:
        """Retrieve a role by ID."""
        for role in self.roles:
            if role.role_id == role_id:
                return role
        return None

    def get_validators_by_phase(self, phase: str) -> List[Validator]:
        """Retrieve all validators for a given evaluation phase.

        Args:
            phase: Evaluation phase (e.g., "pre_execute", "post_execute")

        Returns:
            List of validators matching the phase.
        """
        return [v for v in self.validators if v.evaluation_phase == phase]


# ---------------------------------------------------------------------------
# Plan models (Pydantic view over plan.yml and status.json)
# ---------------------------------------------------------------------------

class PlanTask(BaseModel):
    """A task entry within a plan."""

    id: str
    status: str = Field(default="pending")
    module_id: Optional[str] = Field(default=None)
    parent_task_ref: Optional[str] = Field(default=None)
    depth: int = Field(default=0, ge=0)
    spec_hash: Optional[str] = Field(default=None)
    completed_by: Optional[str] = Field(default=None)
    completed_at: Optional[str] = Field(default=None)
    judged: Optional[bool] = Field(default=None)

    def __getitem__(self, item: str) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        raise KeyError(item)

    def get(self, item: str, default: Any = None) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        return default


class PlanWave(BaseModel):
    """A wave entry within a plan."""

    id: int
    depends_on: List[int] = Field(default_factory=list)
    tasks: List[str] = Field(default_factory=list)

    def __getitem__(self, item: str) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        raise KeyError(item)

    def get(self, item: str, default: Any = None) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        return default


class Plan(BaseModel):
    """Pydantic model representing a plan structure.

    Provides a typed view over plan.yml and status.json without altering
    the on-disk format.
    """

    name: str
    intent: str
    intent_ref: Optional[str] = None
    waves: List[PlanWave] = Field(default_factory=list)
    tasks: Dict[str, PlanTask] = Field(default_factory=dict)
    parse_errors: List[str] = Field(default_factory=list)

    def __getitem__(self, item: str) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        raise KeyError(item)

    def get(self, item: str, default: Any = None) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        return default

    def to_dict(self) -> Dict[str, Any]:
        """Return dict representation matching plan.yml on-disk format."""
        data = {
            "name": self.name,
            "intent": self.intent,
            "waves": [
                {
                    "id": w.id,
                    "depends_on": list(w.depends_on),
                    "tasks": list(w.tasks),
                }
                for w in self.waves
            ],
        }
        if self.intent_ref is not None:
            data["intent_ref"] = self.intent_ref
        return data

    @classmethod
    def from_dict(
        cls,
        plan_data: Dict[str, Any],
        status_data: Optional[Dict[str, Any]] = None,
    ) -> "Plan":
        """Construct a Plan model from raw plan_data dict and optional status_data dict.

        Handles legacy string entries and dict task entries in status_data.
        """
        name = str(plan_data.get("name") or "")
        intent = str(plan_data.get("intent") or "")
        intent_ref = plan_data.get("intent_ref")
        raw_waves = plan_data.get("waves") or []

        waves: List[PlanWave] = []
        wave_task_ids: List[str] = []
        parse_errors: List[str] = []
        if intent_ref is not None and (
            not isinstance(intent_ref, str)
            or re.fullmatch(r"int_[0-9a-f]{6}", intent_ref) is None
        ):
            parse_errors.append(f"Invalid intent_ref {intent_ref!r}; expected int_<6-hex>")
            intent_ref = None

        def _is_int(val: Any) -> bool:
            if val is None or isinstance(val, bool):
                return False
            if isinstance(val, int):
                return True
            if isinstance(val, str):
                s = val.strip()
                if not s:
                    return False
                if s.startswith("-"):
                    return s[1:].isdigit()
                return s.isdigit()
            return False

        for w in raw_waves:
            if isinstance(w, PlanWave):
                waves.append(w)
                wave_task_ids.extend([str(t) for t in w.tasks])
            elif isinstance(w, dict):
                wid = w.get("id")
                deps = w.get("depends_on") or []
                tasks = w.get("tasks") or []

                if _is_int(wid):
                    wid_int = int(wid)
                else:
                    parse_errors.append(f"Wave id '{wid}' is not an integer")
                    wid_int = 0

                deps_int: List[int] = []
                for d in deps:
                    if _is_int(d):
                        deps_int.append(int(d))
                    else:
                        wave_label = wid if wid is not None else wid_int
                        parse_errors.append(f"Wave {wave_label} depends on non-integer wave '{d}'")

                str_tasks = [str(t) for t in tasks]
                waves.append(PlanWave(id=wid_int, depends_on=deps_int, tasks=str_tasks))
                wave_task_ids.extend(str_tasks)

        status_tasks = (status_data or {}).get("tasks", {})
        if not isinstance(status_tasks, dict):
            status_tasks = {}

        tasks_map: Dict[str, PlanTask] = {}

        # Populate tasks from waves first
        for tid in wave_task_ids:
            tasks_map[tid] = PlanTask(id=tid, status="pending")

        # Merge status_tasks
        for tid, entry in status_tasks.items():
            tid_str = str(tid)
            completed_by_val = None
            completed_at_val = None
            judged_val = None
            module_id_val = None
            if isinstance(entry, str):
                status_str = entry
                parent_ref = None
                depth_val = 0
                hash_val = None
            elif isinstance(entry, dict):
                status_str = str(entry.get("status", "pending"))
                module_id_val = entry.get("module_id")
                if module_id_val is not None:
                    module_id_val = str(module_id_val)
                parent_ref = entry.get("parent_task_ref")
                if parent_ref is not None:
                    parent_ref = str(parent_ref)
                try:
                    depth_val = int(entry.get("depth", 0))
                except (ValueError, TypeError):
                    depth_val = 0
                hash_val = entry.get("spec_hash")
                if hash_val is not None:
                    hash_val = str(hash_val)
                completed_by_val = entry.get("completed_by")
                if completed_by_val is not None:
                    completed_by_val = str(completed_by_val)
                completed_at_val = entry.get("completed_at")
                if completed_at_val is not None:
                    completed_at_val = str(completed_at_val)
                judged_val = entry.get("judged")
                if judged_val is not None:
                    judged_val = bool(judged_val)
            else:
                status_str = "pending"
                parent_ref = None
                depth_val = 0
                hash_val = None

            tasks_map[tid_str] = PlanTask(
                id=tid_str,
                status=status_str,
                module_id=module_id_val,
                parent_task_ref=parent_ref,
                depth=depth_val,
                spec_hash=hash_val,
                completed_by=completed_by_val,
                completed_at=completed_at_val,
                judged=judged_val,
            )

        return cls(
            name=name,
            intent=intent,
            intent_ref=intent_ref,
            waves=waves,
            tasks=tasks_map,
            parse_errors=parse_errors,
        )
