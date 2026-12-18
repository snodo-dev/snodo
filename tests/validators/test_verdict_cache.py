"""Verdict caching against what a judge actually judged (Fixes #246).

A verdict is bought once for a given question.  These tests pin the contract:

- an unchanged spec with unchanged criteria is not re-judged, and the reuse is
  visible (``reused`` on the result and in its canonical record);
- editing one criterion invalidates that validator's entry and no other's;
- changing the model invalidates;
- a tool-using/post-execute judge re-judges when the tree it judged changed,
  even though the spec did not;
- an abstention, an error and a skipped pass are never stored;
- an emptied/corrupt cache produces the same verdicts and outcome as a cold
  run.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from snodo.compiler.models import DisagreementPolicy, Mode, Protocol, Validator
from snodo.core.interfaces import Task, ValidatorResult, result_record
from snodo.engine.policy import PolicyAction, PolicyEvaluator
from snodo.validators.registry import _default_registry
from snodo.validators.runner import (
    _is_cacheable_verdict,
    run_validators,
)
from snodo.validators.verdict_cache import (
    SCHEMA_VERSION,
    VerdictCache,
    cache_for_project,
    compute_verdict_question,
    default_cache_path,
    question_key,
)


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


def _protocol(validators, mode_id="producer", version="1.0.0"):
    return Protocol(
        protocol_id="p_cache",
        name="Verdict Cache Protocol",
        version=version,
        modes=[
            Mode(
                mode_id=mode_id,
                name="Producer",
                tools=["edit"],
                validators=[v.validator_id for v in validators],
            )
        ],
        validators=list(validators),
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode=mode_id,
    )


def _validator(vid="security", criteria=("No secret in code",), **kwargs):
    return Validator(
        validator_id=vid,
        validator_type=kwargs.pop("validator_type", "security"),
        criteria=list(criteria),
        **kwargs,
    )


def _response(content):
    resp = MagicMock()
    resp.choices = [MagicMock()]
    resp.choices[0].message.content = content
    return resp


class _Completion:
    """A free-text completion double that records which judge called it."""

    def __init__(self, severity="pass", justification="ok"):
        self.severity = severity
        self.justification = justification
        self.calls = []

    def __call__(self, **kwargs):
        role = (kwargs.get("metadata") or {}).get("role", "")
        self.calls.append(role)
        return _response(
            json.dumps(
                {"severity": self.severity, "justification": self.justification}
            )
        )

    def count(self, role=None):
        if role is None:
            return len(self.calls)
        return sum(1 for call in self.calls if call == role)


class _ToolCompletion:
    """A tool-loop completion double that immediately submits a verdict.

    Like a real judge, read the subject from the prompt, not telemetry metadata
    or a fixed fixture ID. This also works when a caller supplies another task.
    A missing subject is a broken request and should fail the test, not mint an
    apparently favourable verdict that the real engine will rightly reject.
    """

    def __init__(self, severity="pass", justification="ok", read_before_submit=False):
        self.severity = severity
        self.justification = justification
        self.read_before_submit = read_before_submit
        self.calls = 0

    def __call__(self, **kwargs):
        self.calls += 1
        from snodo.validators.verdict_subject import subject_id_from_instruction

        prompt = next(
            message["content"] for message in kwargs["messages"]
            if isinstance(message.get("content"), str)
            and subject_id_from_instruction(message["content"]) is not None
        )
        task_id = subject_id_from_instruction(prompt)
        if self.read_before_submit and self.calls == 1:
            resp = MagicMock()
            msg = MagicMock()
            msg.content = ""
            tool_call = MagicMock()
            tool_call.id = "read-1"
            tool_call.function.name = "read_file"
            tool_call.function.arguments = json.dumps({"path": "src/feature.py"})
            msg.tool_calls = [tool_call]
            resp.choices = [MagicMock()]
            resp.choices[0].message = msg
            resp.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
            return resp
        resp = MagicMock()
        msg = MagicMock()
        msg.content = ""
        tool_call = MagicMock()
        tool_call.function.name = "submit_verdict"
        tool_call.function.arguments = json.dumps(
            {"task_id": task_id, "severity": self.severity, "justification": self.justification}
        )
        msg.tool_calls = [tool_call]
        resp.choices = [MagicMock()]
        resp.choices[0].message = msg
        resp.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
        return resp


@pytest.fixture(autouse=True)
def _force_free_text_path():
    """Force the legacy completion path so the LLM double is deterministic."""
    with patch(
        "snodo.validators.llm_validator.supports_response_schema",
        return_value=False,
    ):
        yield


def _run(
    protocol,
    validators,
    cache,
    completion,
    *,
    default_model="test-model",
    phase="pre_execute",
    workspace_mcp=None,
    git_mcp=None,
    task=None,
    audit_log=None,
    wave_specs=None,
):
    return run_validators(
        protocol=protocol,
        validators=validators,
        task=task or Task(id="t1", spec="Implement feature X"),
        phase=phase,
        completion_fn=completion,
        default_model=default_model,
        validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
        workspace_mcp=workspace_mcp,
        git_mcp=git_mcp,
        current_mode=protocol.initial_mode,
        audit_log=audit_log,
        verdict_cache=cache,
        wave_specs=wave_specs,
    )


def _cache(tmp_path):
    return VerdictCache(
        tmp_path / "verdict_cache.json", project_root=str(tmp_path)
    )


def _stored_question(validator_id="v", subject="fixture"):
    """A complete safe question for tests exercising storage, not dispatch."""
    return compute_verdict_question(
        validator_id=validator_id, validator_type="security", criteria=["safe"],
        tools=[], model="test-model", protocol_id="p_cache", protocol_version="1",
        mode_id="producer", phase="pre_execute", subject=subject,
        subject_kind="spec", subject_id="t1", max_tokens=1500, max_tool_turns=6,
    )


# ---------------------------------------------------------------------------
# The key protects the question
# ---------------------------------------------------------------------------


def test_unchanged_spec_and_criteria_reuse_verdict_and_mark_it(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()

    first, _ = _run(protocol, [validator], cache, completion)
    second, _ = _run(protocol, [validator], cache, completion)

    assert first[0].severity == "pass"
    assert first[0].reused is False
    assert second[0].severity == "pass"
    assert second[0].reused is True
    assert completion.count() == 1, "the judge was asked the same question twice"
    # The canonical record — and therefore every audit surface built on it —
    # says the judgement was reused.
    assert result_record(second[0])["reused"] is True
    assert "reused" not in result_record(first[0])



def test_retry_with_changed_evidence_reuses_prior_pass(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()
    original = Task(id="t1", spec="Implement feature X")
    retries = [Task(id="t1", spec=e, root_spec=original.spec, composed_input_source="operator_retry") for e in ("Evidence A", "Evidence B")]
    first, _ = _run(protocol, [validator], cache, completion, task=original)
    results = [_run(protocol, [validator], cache, completion, task=retry)[0][0] for retry in retries]
    assert not first[0].reused and all(result.reused for result in results)
    assert completion.count() == 1


def test_judge_still_receives_retry_evidence_on_reuse_miss(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    prompts = []
    def completion(**kwargs):
        prompts.extend(m.get("content", "") for m in kwargs.get("messages", []))
        return _response(json.dumps({"severity": "warn", "justification": "retry checked"}))
    original = Task(id="t1", spec="Implement feature X")
    retry = Task(id="t1", spec="Prior failure evidence", root_spec=original.spec, composed_input_source="operator_retry")
    _run(protocol, [validator], cache, completion, task=original)
    changed = _validator(criteria=("Changed criterion",))
    result, _ = _run(_protocol([changed]), [changed], cache, completion, task=retry)
    assert not result[0].reused and any("Prior failure evidence" in prompt for prompt in prompts)


def test_identical_evidence_still_reuses_prior_pass(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()
    retry = Task(id="t1", spec="Same evidence", root_spec="Implement feature X", composed_input_source="operator_retry")
    first, _ = _run(protocol, [validator], cache, completion, task=retry)
    second, _ = _run(protocol, [validator], cache, completion, task=retry)
    assert not first[0].reused and second[0].reused and completion.count() == 1


def test_retry_reuses_prior_warn_on_identical_spec(tmp_path):
    _assert_retry_severity_reused(tmp_path, "warn")


def test_retry_reuses_prior_blocker_on_identical_spec(tmp_path):
    _assert_retry_severity_reused(tmp_path, "blocker")


def _assert_retry_severity_reused(tmp_path, severity):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion(severity=severity)
    original = Task(id="t1", spec="Implement feature X")
    retry = Task(id="t1", spec="Different retry evidence", root_spec=original.spec, composed_input_source="operator_retry")
    first, _ = _run(protocol, [validator], cache, completion, task=original)
    second, _ = _run(protocol, [validator], cache, completion, task=retry)
    assert first[0].severity == second[0].severity == severity
    assert not first[0].reused and second[0].reused and completion.count() == 1


def test_retry_rejudges_when_spec_changed(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()
    first, _ = _run(protocol, [validator], cache, completion, task=Task(id="t1", spec="Original"))
    second, _ = _run(protocol, [validator], cache, completion, task=Task(id="t1", spec="Changed", root_spec="Changed", composed_input_source="operator_retry"))
    assert not first[0].reused and not second[0].reused and completion.count() == 2


def test_wave_scoped_judge_uses_one_stable_subject_for_siblings(tmp_path):
    validator = _validator(tooling={"scope": "wave"})
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()
    wave_one = ["Implement the API", "Add the API tests"]
    wave_two = ["Implement the UI"]

    first, _ = _run(
        protocol,
        [validator],
        cache,
        completion,
        task=Task(id="1.1_api", spec=wave_one[0], wave_id="wave-1"),
        wave_specs=wave_one,
    )
    sibling, _ = _run(
        protocol,
        [validator],
        cache,
        completion,
        task=Task(id="1.2_tests", spec=wave_one[1], wave_id="wave-1"),
        wave_specs=wave_one,
    )
    other_wave, _ = _run(
        protocol,
        [validator],
        cache,
        completion,
        task=Task(id="2.1_ui", spec=wave_two[0], wave_id="wave-2"),
        wave_specs=wave_two,
    )

    assert first[0].reused is False
    assert sibling[0].reused is True
    assert other_wave[0].reused is False
    assert completion.count() == 2


def test_editing_one_criterion_invalidates_only_that_validator(tmp_path):
    a = _validator(vid="sec_a", criteria=("criterion a",))
    b = _validator(vid="sec_b", criteria=("criterion b",))
    cache = _cache(tmp_path)
    completion = _Completion()

    _run(_protocol([a, b]), [a, b], cache, completion)
    assert completion.count() == 2

    a_edited = _validator(vid="sec_a", criteria=("criterion a edited",))
    results, _ = _run(
        _protocol([a_edited, b]), [a_edited, b], cache, completion
    )
    by_id = {r.validator_id: r for r in results}

    assert completion.count() == 3, "only the edited criterion's judge re-ran"
    assert by_id["sec_a"].reused is False
    assert by_id["sec_b"].reused is True


def test_changing_the_model_invalidates(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()

    _run(protocol, [validator], cache, completion, default_model="model-a")
    second, _ = _run(
        protocol, [validator], cache, completion, default_model="model-b"
    )

    assert completion.count() == 2
    assert second[0].reused is False


def test_decision_shortlist_settings_key_only_when_configured():
    args = dict(validator_id="v", validator_type="security", criteria=["safe"], tools=[], model="m", protocol_id="p", protocol_version="1", mode_id="mode", phase="pre_execute", subject="subject", max_tokens=100, max_tool_turns=2)
    unset = compute_verdict_question(**args)
    # This fixed pre-shortlist digest guards compatibility with existing cache entries.
    assert question_key(unset) == "419cdcbabd0bbcbb8c46034f415cbaeb15b75725f5f202697630c16c4d8810d5"
    assert "decision_shortlist_path" not in unset
    assert "decision_shortlist_limit" not in unset
    one = compute_verdict_question(**args, decision_shortlist_path="docs/decisions", decision_shortlist_limit=5)
    two = compute_verdict_question(**args, decision_shortlist_path="docs/decisions", decision_shortlist_limit=6)
    assert question_key(one) != question_key(two)


def test_changing_the_validator_max_tool_turns_invalidates(tmp_path):
    """A validator's own reading-budget override participates in the key
    exactly like the engine-configured default did before it existed."""
    cache = _cache(tmp_path)
    completion = _Completion()

    narrow = _validator(max_tool_turns=3)
    first, _ = _run(_protocol([narrow]), [narrow], cache, completion)

    wide = _validator(max_tool_turns=10)
    second, _ = _run(_protocol([wide]), [wide], cache, completion)

    assert completion.count() == 2
    assert first[0].reused is False
    assert second[0].reused is False


def test_changing_the_protocol_version_invalidates(tmp_path):
    validator = _validator()
    cache = _cache(tmp_path)
    completion = _Completion()

    _run(_protocol([validator], version="1.0.0"), [validator], cache, completion)
    second, _ = _run(
        _protocol([validator], version="2.0.0"), [validator], cache, completion
    )

    assert completion.count() == 2
    assert second[0].reused is False


def test_tree_subject_is_computed_once_per_validate_pass(tmp_path):
    """The tree is digested once per pass, not once per tree-reading judge."""
    a = Validator(
        validator_id="acc_a",
        validator_type="acceptance",
        evaluation_phase="post_execute",
        criteria=["a"],
        tools=["read_file"],
    )
    b = Validator(
        validator_id="acc_b",
        validator_type="acceptance",
        evaluation_phase="post_execute",
        criteria=["b"],
        tools=["read_file"],
    )
    protocol = _protocol([a, b])
    cache = _cache(tmp_path)
    completion = _ToolCompletion()

    workspace = MagicMock()
    workspace.project_root = "/tmp/project"
    workspace.read_file.return_value = "code"
    git = MagicMock()
    git.get_head_sha.return_value = "sha"
    git.read_diff.return_value = "diff"
    git.get_status.return_value = "clean"

    _run(
        protocol,
        [a, b],
        cache,
        completion,
        phase="post_execute",
        workspace_mcp=workspace,
        git_mcp=git,
    )

    assert git.get_head_sha.call_count == 1
    assert git.read_diff.call_count == 1
    assert git.get_status.call_count == 1


def test_tool_reading_validator_rejudges_when_the_tree_changes(tmp_path):
    validator = Validator(
        validator_id="acceptance",
        validator_type="acceptance",
        evaluation_phase="post_execute",
        criteria=["artifacts complete"],
        tools=["read_file"],
    )
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _ToolCompletion()

    workspace = MagicMock()
    workspace.project_root = "/tmp/project"
    workspace.read_file.return_value = "code"
    git = MagicMock()
    git.get_head_sha.side_effect = ["sha1", "sha2", "sha2"]
    git.read_diff.return_value = "diff"
    git.get_status.return_value = "clean"

    def run():
        return _run(
            protocol,
            [validator],
            cache,
            completion,
            phase="post_execute",
            workspace_mcp=workspace,
            git_mcp=git,
        )

    first, _ = run()
    second, _ = run()
    third, _ = run()

    assert first[0].reused is False
    assert second[0].reused is False, "the tree changed, so the judge re-ran"
    assert third[0].reused is True, "the same tree, so the verdict was reused"
    assert completion.calls == 2


def _tool_validator(phase, vid="security", validator_type="security"):
    return Validator(
        validator_id=vid,
        validator_type=validator_type,
        evaluation_phase=phase,
        criteria=["the proposal introduces no secret"],
        tools=["read_file"],
    )


def _git_double(heads=None):
    workspace = MagicMock()
    workspace.project_root = "/tmp/project"
    workspace.read_file.return_value = "code"
    git = MagicMock()
    git.get_head_sha.side_effect = heads or ["sha1"]
    git.read_diff.return_value = "diff"
    git.get_status.return_value = "clean"
    return workspace, git


def test_pre_execute_tool_judge_rejudges_when_only_the_spec_changes(tmp_path):
    """A rewritten proposal is a new question, even on an untouched tree.

    The pre-execute tool judge reads the spec in its prompt *and* the tree
    through its tools, so its subject is the composite of both (#295):
    keying it on the tree alone reused the previous verdict word-for-word
    about text the ticket no longer contains.
    """
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _ToolCompletion(read_before_submit=True)
    workspace, git = _git_double(["sha1", "sha1", "sha1"])

    def run(spec):
        return _run(
            protocol,
            [validator],
            cache,
            completion,
            phase="pre_execute",
            workspace_mcp=workspace,
            git_mcp=git,
            task=Task(id="t1", spec=spec),
        )

    first, _ = run("Implement feature X")
    same, _ = run("Implement feature X")
    rewritten, _ = run("Implement feature Y, entirely different")

    assert first[0].reused is False
    assert same[0].reused is True, "same spec and same tree must reuse"
    assert rewritten[0].reused is False, "the proposal changed; the tree did not"
    assert completion.calls == 3


def test_pre_execute_tool_judge_reuses_when_reads_are_unchanged_across_tree_changes(tmp_path):
    """Replayable workspace reads, rather than the moved tree, define reuse."""
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _ToolCompletion(read_before_submit=True)
    workspace, git = _git_double(["sha1", "sha1", "sha2"])

    def run():
        return _run(
            protocol,
            [validator],
            cache,
            completion,
            phase="pre_execute",
            workspace_mcp=workspace,
            git_mcp=git,
        )

    first, _ = run()
    same, _ = run()
    moved, _ = run()

    assert first[0].reused is False
    assert same[0].reused is True, "neither spec nor tree moved; reuse"
    assert moved[0].reused is True, "unchanged read observations survive tree movement"
    assert completion.calls == 2



def test_pre_execute_spec_tree_warn_reused_when_tree_unchanged(tmp_path):
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _ToolCompletion(severity="warn", read_before_submit=True)
    workspace, git = _git_double(["sha1", "sha1"])
    task = Task(id="t1", spec="Implement feature X")
    first, _ = _run(protocol, [validator], cache, completion, phase="pre_execute", workspace_mcp=workspace, git_mcp=git, task=task)
    retry = Task(id="t1", spec="Prior evidence", root_spec=task.spec, composed_input_source="operator_retry")
    second, _ = _run(protocol, [validator], cache, completion, phase="pre_execute", workspace_mcp=workspace, git_mcp=git, task=retry)
    assert first[0].severity == second[0].severity == "warn"
    assert not first[0].reused and second[0].reused and completion.calls == 2


def test_pre_execute_spec_tree_rejudged_when_tree_changed(tmp_path):
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _ToolCompletion(severity="warn")
    workspace, git = _git_double(["sha1", "sha2"])
    task = Task(id="t1", spec="Implement feature X")
    first, _ = _run(protocol, [validator], cache, completion, phase="pre_execute", workspace_mcp=workspace, git_mcp=git, task=task)
    retry = Task(id="t1", spec="Prior evidence", root_spec=task.spec, composed_input_source="operator_retry")
    second, _ = _run(protocol, [validator], cache, completion, phase="pre_execute", workspace_mcp=workspace, git_mcp=git, task=retry)
    assert not first[0].reused and not second[0].reused and completion.calls == 2

def test_post_execute_tool_judge_rejudges_when_spec_changes(tmp_path):
    """Both the produced tree and its acceptance criteria define the verdict."""
    validator = _tool_validator("post_execute", vid="acceptance", validator_type="acceptance")
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _ToolCompletion()
    workspace, git = _git_double(["sha1", "sha1", "sha1"])

    def run(spec):
        return _run(
            protocol,
            [validator],
            cache,
            completion,
            phase="post_execute",
            workspace_mcp=workspace,
            git_mcp=git,
            task=Task(id="t1", spec=spec),
        )

    first, _ = run("Implement feature X")
    same, _ = run("Implement feature X")
    changed, _ = run("Implement feature Y, entirely different")
    assert first[0].reused is False
    assert same[0].reused is True, "same spec and same tree must reuse"
    assert changed[0].reused is False, "changed spec on the same tree must re-judge"
    assert completion.calls == 2


@pytest.mark.parametrize("validator_type", ["security", "acceptance"])
def test_post_execute_judge_without_tools_rejudges_on_tree_change(
    tmp_path, validator_type
):
    """A post-execute judge is keyed on both the spec and the work.

    This is the inheritance trap: ``AcceptanceValidator`` inherits
    ``cache_subject = "spec"`` from ``LLMValidator``, and a post-execute judge
    declared without tools would otherwise reuse attempt one's verdict about
    code attempt two rewrote.  Because the reused prose is byte-identical, the
    recovery loop would then read it as a repeated verdict and halt as
    ``recovery_stalled`` — a task blocked because a judge was never asked.
    """
    validator = Validator(
        validator_id="work_judge",
        validator_type=validator_type,
        evaluation_phase="post_execute",
        criteria=["the produced work is correct"],
    )
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()

    workspace = MagicMock()
    workspace.project_root = "/tmp/project"
    git = MagicMock()
    git.get_head_sha.side_effect = ["sha1", "sha2"]
    git.read_diff.return_value = "diff"
    git.get_status.return_value = "clean"

    def run():
        return _run(
            protocol,
            [validator],
            cache,
            completion,
            phase="post_execute",
            workspace_mcp=workspace,
            git_mcp=git,
        )

    first, _ = run()
    second, _ = run()

    assert first[0].reused is False
    assert second[0].reused is False, "same spec but a different tree must re-judge"
    assert completion.count() == 2


# ---------------------------------------------------------------------------
# What must never be stored
# ---------------------------------------------------------------------------


class _SentinelValidator:
    """Registered judge returning a caller-supplied sentinel result."""

    cache_subject = "spec"
    calls = 0
    _result = None

    @classmethod
    def registered_type(cls):
        return "sentinel_test"

    def __init__(self, validator_spec=None, **kwargs):
        self.validator_spec = validator_spec

    def evaluate(self, context):
        type(self).calls += 1
        return type(self)._result


@pytest.fixture
def sentinel_registry():
    _default_registry.register("sentinel_test", _SentinelValidator)
    yield _SentinelValidator
    _default_registry._registry.pop("sentinel_test", None)
    _SentinelValidator.calls = 0
    _SentinelValidator._result = None


@pytest.mark.parametrize(
    "result",
    [
        ValidatorResult(
            validator_id="sentinel",
            severity="blocker",
            justification="operational fault",
            error=True,
        ),
        ValidatorResult(
            validator_id="sentinel",
            severity="pass",
            justification="gate skipped",
            skipped=True,
        ),
    ],
    ids=["error", "skipped_pass"],
)
def test_non_verdicts_are_never_stored(tmp_path, sentinel_registry, result):
    sentinel_registry._result = result
    validator = _validator(vid="sentinel", validator_type="sentinel_test")
    protocol = _protocol([validator])
    cache = _cache(tmp_path)

    first, _ = _run(protocol, [validator], cache, completion=None)
    second, _ = _run(protocol, [validator], cache, completion=None)

    assert len(cache) == 0, "a non-verdict must not be persisted"
    assert sentinel_registry.calls == 2, "the sentinel was re-judged, not reused"
    assert first[0].reused is False and second[0].reused is False


@pytest.mark.parametrize(
    "result, cacheable",
    [
        (
            ValidatorResult(
                validator_id="v", severity="pass", justification="ok"
            ),
            True,
        ),
        (
            ValidatorResult(
                validator_id="v", severity="warn", justification="hmm"
            ),
            True,
        ),
        (
            ValidatorResult(
                validator_id="v", severity="blocker", justification="no"
            ),
            True,
        ),
        (
            ValidatorResult(
                validator_id="v",
                severity="blocker",
                justification="fault",
                error=True,
            ),
            False,
        ),
        (
            ValidatorResult(
                validator_id="v",
                severity="pass",
                justification="skipped",
                skipped=True,
            ),
            False,
        ),
    ],
)
def test_cacheable_verdict_classification(result, cacheable):
    assert _is_cacheable_verdict(result) is cacheable


# ---------------------------------------------------------------------------
# Cache failures are a miss, never a halt
# ---------------------------------------------------------------------------


def test_corrupt_cache_loads_empty_and_judges_fresh(tmp_path):
    path = tmp_path / "verdict_cache.json"
    path.write_text("{not valid json", encoding="utf-8")

    validator = _validator()
    protocol = _protocol([validator])
    cache = VerdictCache(path, project_root=str(tmp_path))
    assert len(cache) == 0

    completion = _Completion()
    results, _ = _run(protocol, [validator], cache, completion)
    assert results[0].severity == "pass"
    assert results[0].reused is False
    assert completion.count() == 1


def test_unwritable_cache_is_a_debug_line_not_a_halt(tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("i am a file", encoding="utf-8")
    cache = VerdictCache(blocker / "verdict_cache.json", project_root=str(tmp_path))

    validator = _validator()
    protocol = _protocol([validator])
    completion = _Completion()
    results, _ = _run(protocol, [validator], cache, completion)

    assert results[0].severity == "pass"
    assert results[0].reused is False
    assert completion.count() == 1


def test_cache_does_not_cross_projects(tmp_path):
    project_a = tmp_path / "a"
    project_b = tmp_path / "b"
    project_a.mkdir()
    project_b.mkdir()
    shared = tmp_path / "verdict_cache.json"

    validator = _validator()
    protocol = _protocol([validator])
    completion = _Completion()

    _run(protocol, [validator], VerdictCache(shared, project_root=str(project_a)), completion)
    second, _ = _run(
        protocol,
        [validator],
        VerdictCache(shared, project_root=str(project_b)),
        completion,
    )

    assert completion.count() == 2
    assert second[0].reused is False


# ---------------------------------------------------------------------------
# Cold cache == today
# ---------------------------------------------------------------------------


def test_emptied_cache_produces_same_verdicts_and_outcome(tmp_path):
    warn = _validator(vid="meta", criteria=("spec is clear",))
    blocker = _validator(vid="security", criteria=("no secrets",))
    protocol = _protocol([warn, blocker])

    def completion(**kwargs):
        role = (kwargs.get("metadata") or {}).get("role", "")
        severity = "warn" if "meta" in role else "blocker"
        return _response(
            json.dumps(
                {"severity": severity, "justification": f"{role}:{severity}"}
            )
        )

    # Cold: no cache at all.
    cold_results, cold_caps = _run(protocol, [warn, blocker], None, completion)

    # A real cache, then the same run with it emptied.
    cache = _cache(tmp_path)
    warm_results, warm_caps = _run(protocol, [warn, blocker], cache, completion)
    cache.clear()
    emptied_results, emptied_caps = _run(
        protocol, [warn, blocker], cache, completion
    )

    def shape(results):
        return [(r.validator_id, r.severity) for r in results]

    assert shape(cold_results) == shape(warm_results) == shape(emptied_results)
    assert cold_caps == warm_caps == emptied_caps

    policy = PolicyEvaluator()
    cold_decision = policy.evaluate(
        cold_results, protocol.disagreement_policy, "pre_execute"
    )
    empty_decision = policy.evaluate(
        emptied_results, protocol.disagreement_policy, "pre_execute"
    )
    assert cold_decision.action == empty_decision.action


def test_reused_verdict_is_still_the_verdict_for_the_quorum(tmp_path):
    validator = _validator()
    protocol = _protocol([validator])
    cache = _cache(tmp_path)
    completion = _Completion()

    _run(protocol, [validator], cache, completion)
    reused, _ = _run(protocol, [validator], cache, completion)

    assert reused[0].severity == "pass"
    decision = PolicyEvaluator().evaluate(
        reused, protocol.disagreement_policy, "pre_execute"
    )
    assert decision.action == PolicyAction.PROCEED


# ---------------------------------------------------------------------------
# Storage hygiene
# ---------------------------------------------------------------------------


def test_cache_for_project_lives_under_the_project_snodo(tmp_path):
    cache = cache_for_project(tmp_path)

    assert cache is not None
    assert cache.path == default_cache_path(tmp_path)
    assert cache.path.parent.name == ".snodo"


def test_clear_deletes_the_file_and_is_idempotent(tmp_path):
    cache = _cache(tmp_path)
    question = _stored_question()
    cache.put(
        question_key(question),
        ValidatorResult(validator_id="v", severity="pass", justification="ok"),
        question=question,
    )
    assert cache.path.exists()

    cache.clear()
    assert not cache.path.exists()
    assert len(cache) == 0

    cache.clear()  # a second clear must not raise


def test_cache_evicts_least_recently_used(tmp_path):
    cache = VerdictCache(
        tmp_path / "c.json", project_root=str(tmp_path), max_entries=2
    )
    keys = {}
    for label in ("a", "b", "c"):
        question = _stored_question(validator_id=label)
        keys[label] = question_key(question)
        cache.put(
            keys[label],
            ValidatorResult(
                validator_id=label, severity="pass", justification="ok"
            ),
            question=question,
        )

    assert len(cache) == 2
    assert cache.get(keys["a"]) is None
    assert cache.get(keys["c"]) is not None


def test_cache_ignores_schema_mismatch(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(
        json.dumps(
            {
                "schema": 999,
                "project": str(tmp_path),
                "entries": {"k": {"severity": "pass"}},
            }
        ),
        encoding="utf-8",
    )

    assert len(VerdictCache(path, project_root=str(tmp_path))) == 0


def test_cache_ignores_a_foreign_project(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(
        json.dumps(
            {
                "schema": SCHEMA_VERSION,
                "project": "/some/other/project",
                "entries": {"k": {"severity": "pass"}},
            }
        ),
        encoding="utf-8",
    )

    assert len(VerdictCache(path, project_root=str(tmp_path))) == 0


def test_cache_drops_malformed_entries(tmp_path):
    path = tmp_path / "c.json"
    question = _stored_question()
    key = question_key(question)
    cache = VerdictCache(path, project_root=str(tmp_path))
    cache.put(
        key, ValidatorResult(validator_id="v", severity="pass", justification="ok"),
        question=question,
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"]["bad"] = "not a dict"
    path.write_text(json.dumps(payload), encoding="utf-8")
    cache = VerdictCache(path, project_root=str(tmp_path))

    assert len(cache) == 1
    assert cache.get(key) is not None
    assert cache.get("bad") is None


# ---------------------------------------------------------------------------
# Batched writes and process-local parse reuse
# ---------------------------------------------------------------------------


def _put_verdict(cache, *, validator_id="v", subject="fixture", severity="pass"):
    question = _stored_question(validator_id=validator_id, subject=subject)
    key = question_key(question)
    cache.put(
        key,
        ValidatorResult(
            validator_id=validator_id,
            severity=severity,
            justification="ok",
        ),
        question=question,
    )
    return key


def test_many_puts_replace_the_file_far_fewer_times_than_puts(tmp_path):
    import snodo.validators.verdict_cache as verdict_cache_module

    cache = VerdictCache(tmp_path / "verdict_cache.json", project_root=str(tmp_path))
    real_replace = verdict_cache_module.os.replace
    replaces = []

    def counting_replace(src, dst):
        replaces.append((src, dst))
        return real_replace(src, dst)

    with patch.object(
        verdict_cache_module.os, "replace", side_effect=counting_replace
    ):
        for index in range(100):
            _put_verdict(
                cache,
                validator_id=f"v{index}",
                subject=f"subject-{index}",
            )
        assert len(replaces) < 20
        assert len(replaces) <= 10
        cache.flush()

    payload = json.loads(cache.path.read_text(encoding="utf-8"))
    assert payload["schema"] == SCHEMA_VERSION
    assert payload["project"] == str(tmp_path)
    assert len(payload["entries"]) == 100
    assert len(replaces) <= 10


def test_entries_are_persisted_by_the_flush_hook(tmp_path):
    path = tmp_path / "verdict_cache.json"
    cache = VerdictCache(path, project_root=str(tmp_path))
    keys = [_put_verdict(cache, validator_id=f"v{i}", subject=f"s{i}") for i in range(4)]

    cache.flush()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload["entries"]) == set(keys)

    cache.close()
    assert json.loads(path.read_text(encoding="utf-8"))["entries"].keys() == (
        payload["entries"].keys()
    )


def test_entries_are_persisted_when_a_run_ends_with_an_error(tmp_path):
    path = tmp_path / "verdict_cache.json"
    try:
        with VerdictCache(path, project_root=str(tmp_path)) as cache:
            for i in range(4):
                _put_verdict(cache, validator_id=f"v{i}", subject=f"s{i}")
            raise RuntimeError("run failed")
    except RuntimeError:
        pass

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 4


@pytest.mark.parametrize("exit_kind", ["normal", "error"])
def test_process_exit_persists_stored_verdicts(tmp_path, exit_kind):
    import subprocess
    import sys

    path = tmp_path / "verdict_cache.json"
    script = """
import sys
from snodo.core.interfaces import ValidatorResult
from snodo.validators.verdict_cache import (
    VerdictCache, compute_verdict_question, question_key,
)
path, root, exit_kind = sys.argv[1], sys.argv[2], sys.argv[3]
cache = VerdictCache(path, project_root=root)
for i in range(2):
    question = compute_verdict_question(
        validator_id=f"v{i}", validator_type="security", criteria=["safe"],
        tools=[], model="test-model", protocol_id="p_cache",
        protocol_version="1", mode_id="producer", phase="pre_execute",
        subject=f"subject-{i}", subject_kind="spec", subject_id="t1",
        max_tokens=1500, max_tool_turns=6,
    )
    cache.put(
        question_key(question),
        ValidatorResult(
            validator_id=f"v{i}", severity="pass", justification="ok"
        ),
        question=question,
    )
if exit_kind == "error":
    raise RuntimeError("error exit")
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(path), str(tmp_path), exit_kind],
        capture_output=True,
        text=True,
    )
    if exit_kind == "error":
        assert result.returncode != 0
    else:
        assert result.returncode == 0, result.stderr

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2


def test_second_cache_on_unchanged_file_does_not_reparse(tmp_path):
    path = tmp_path / "verdict_cache.json"
    first = VerdictCache(path, project_root=str(tmp_path))
    key = _put_verdict(first, validator_id="v", subject="fixture")
    first.flush()

    real_loads = json.loads
    with patch(
        "snodo.validators.verdict_cache.json.loads", side_effect=real_loads
    ) as loads:
        second = VerdictCache(path, project_root=str(tmp_path))
        assert len(second) == 1
        assert second.get(key) is not None
    assert loads.call_count == 0


def test_changed_cache_file_is_parsed_again(tmp_path):
    path = tmp_path / "verdict_cache.json"
    first = VerdictCache(path, project_root=str(tmp_path))
    _put_verdict(first, validator_id="v1", subject="one")
    first.flush()

    payload = json.loads(path.read_text(encoding="utf-8"))
    added_question = _stored_question(validator_id="v2", subject="two")
    added_key = question_key(added_question)
    payload["entries"][added_key] = {
        "validator_id": "v2",
        "severity": "pass",
        "justification": "ok",
        "cited_criteria": [],
        "tool_access_missing": None,
        "question": added_question,
        "stored_at": 1.0,
        "last_used": 1.0,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    second = VerdictCache(path, project_root=str(tmp_path))
    assert second.get(added_key) is not None


def test_eviction_survives_flush_and_reload(tmp_path):
    path = tmp_path / "verdict_cache.json"
    cache = VerdictCache(path, project_root=str(tmp_path), max_entries=2)
    keys = {}
    for label in ("a", "b", "c"):
        keys[label] = _put_verdict(cache, validator_id=label, subject=label)
    cache.flush()

    reloaded = VerdictCache(path, project_root=str(tmp_path), max_entries=2)
    assert len(reloaded) == 2
    assert reloaded.get(keys["a"]) is None
    assert reloaded.get(keys["c"]) is not None


def test_reads_still_deep_copy_served_entries(tmp_path):
    cache = _cache(tmp_path)
    key = _put_verdict(cache, validator_id="v", subject="fixture")

    served = cache.get(key)
    assert served is not None
    served["question"]["subject"]["id"] = "mutated"
    served["cited_criteria"].append("mutated")

    fresh = cache.get(key)
    assert fresh["question"]["subject"]["id"] == "t1"
    assert fresh["cited_criteria"] == []
