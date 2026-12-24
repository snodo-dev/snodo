"""Validator verdict records name the model that produced them.

Every fresh verdict carries the effective model bound to its validator call,
so warn and block rates per model can be computed from audit records. A reused
verdict keeps exactly the model information it had before (none today).
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult, result_record
from snodo.validators.context import ValidatorContext
from snodo.validators.runner import dispatch_validator, run_validators
from snodo.validators.verdict_cache import VerdictCache


def _config():
    return SimpleNamespace(max_tokens=100, max_tool_turns=2)


def test_result_record_shows_model_when_set_and_omits_it_when_unset():
    named = ValidatorResult(
        validator_id="security", severity="warn", justification="x",
        model="vendor/qwen4",
    )
    record = result_record(named)
    assert record["model"] == "vendor/qwen4"

    unnamed = ValidatorResult(
        validator_id="security", severity="warn", justification="x"
    )
    assert "model" not in result_record(unnamed)


def test_runner_dispatched_result_record_names_bound_model():
    seen = []

    def dispatch(v, ctx, reg):
        seen.append(ctx.model)
        return ValidatorResult(
            validator_id=v.validator_id, severity="pass", justification="ok"
        )

    results, _ = run_validators(
        MagicMock(),
        [Validator(validator_id="security", validator_type="security")],
        Task(id="t1", spec="do the thing"),
        completion_fn=None,
        default_model="vendor/nano",
        validator_config=_config(),
        dispatch_fn=dispatch,
    )

    assert seen == ["vendor/nano"]
    assert results[0].model == "vendor/nano"
    assert result_record(results[0])["model"] == "vendor/nano"


def test_error_result_names_model_when_known():
    class _Broken:
        def __init__(self, validator_spec=None):
            raise RuntimeError("provider refused")

    class _Registry:
        def lookup(self, validator_type):
            return _Broken

    v = Validator(
        validator_id="security", validator_type="security",
        criteria=["Check security"],
    )
    context = ValidatorContext(
        task=Task(id="t1", spec="do the thing"),
        model="vendor/qwen4",
        phase="pre_execute",
    )
    result = dispatch_validator(v, context, _Registry())

    assert result.error is True
    assert result.model == "vendor/qwen4"
    assert result_record(result)["model"] == "vendor/qwen4"


def test_binding_failure_result_names_model():
    def completion(**kwargs):
        raise AssertionError("must not be called")

    results, _ = run_validators(
        MagicMock(),
        [Validator(
            validator_id="security", validator_type="security",
            model="vendor/pinned",
        )],
        Task(id="t1", spec="do the thing"),
        completion_fn=completion,
        default_model="vendor/default",
        validator_config=_config(),
    )

    assert results[0].error is True
    assert results[0].model == "vendor/pinned"
    assert result_record(results[0])["model"] == "vendor/pinned"


class _FreshJudge:
    cache_subject = "spec"

    def __init__(self, validator_spec=None):
        self.validator_spec = validator_spec

    def evaluate(self, context):
        return ValidatorResult(
            validator_id=self.validator_spec.validator_id,
            severity="pass",
            justification="ok",
        )


class _Registry:
    def lookup(self, validator_type):
        return _FreshJudge


def _context(tmp_path, cache):
    return ValidatorContext(
        task=Task(id="t1", spec="do the thing"),
        current_mode=SimpleNamespace(mode_id="producer"),
        protocol=SimpleNamespace(protocol_id="p_model", version="1.0.0"),
        phase="pre_execute",
        model="vendor/qwen4",
        max_tokens=100,
        max_tool_turns=2,
        verdict_cache=cache,
    )


def test_reused_verdict_gains_no_model(tmp_path):
    cache = VerdictCache(tmp_path / "cache.json", project_root=str(tmp_path))
    v = Validator(
        validator_id="security", validator_type="security",
        criteria=["Check security"],
    )
    context = _context(tmp_path, cache)

    fresh = dispatch_validator(v, context, _Registry())
    reused = dispatch_validator(v, context, _Registry())

    assert fresh.reused is False
    assert fresh.model == "vendor/qwen4"
    assert reused.reused is True
    assert getattr(reused, "model", None) is None
    assert "model" not in result_record(reused)
