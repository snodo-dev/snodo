"""Tests for the LLM Validator.

FILE: tests/validators/test_llm_validator.py (Task 6.1)

Tests cover: prompt construction, JSON parsing, fallback behavior,
severity validation, and integration with the engine loop.
"""

import json
from unittest.mock import MagicMock

import pytest
from snodo.compiler.models import Validator
from snodo.validators.context import ValidatorContext
from snodo.core.interfaces import Task
from snodo.validators.llm_validator import LLMValidator

# === Fixtures ===

@pytest.fixture
def security_validator():
    """A security validator spec from protocol YAML."""
    return Validator(
        validator_id="security",
        validator_type="security",
        evaluation_phase="pre_execute",
        criteria=[
            "Check for security vulnerabilities",
            "Validate input sanitization",
            "Check authentication/authorization",
        ],
    )


@pytest.fixture
def architecture_validator():
    """An architecture validator spec from protocol YAML."""
    return Validator(
        validator_id="architecture",
        validator_type="architecture",
        evaluation_phase="pre_execute",
        criteria=[
            "Check design patterns",
            "Validate separation of concerns",
        ],
    )


@pytest.fixture
def task():
    """A sample task."""
    return Task(id="task_abc123", spec="Implement user login with OAuth2")


def _make_llm_response(severity: str, justification: str) -> MagicMock:
    """Create a mock LLM response object."""
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = json.dumps({
        "severity": severity,
        "justification": justification,
    })
    return response


def _make_completion_fn(severity: str = "pass", justification: str = "All good"):
    """Create a mock completion function returning a fixed response."""
    mock_fn = MagicMock()
    mock_fn.return_value = _make_llm_response(severity, justification)
    return mock_fn


# === Prompt Construction Tests ===

class TestPromptConstruction:
    """Tests for _build_prompt()."""

    def test_includes_task_spec(self, security_validator, task):
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        assert task.spec in prompt

    def test_includes_all_criteria(self, security_validator, task):
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        for criterion in security_validator.criteria:
            assert criterion in prompt

    def test_includes_validator_type(self, security_validator, task):
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        assert "security" in prompt

    def test_includes_severity_options(self, security_validator, task):
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        assert '"pass"' in prompt
        assert '"warn"' in prompt
        assert '"blocker"' in prompt

    def test_includes_json_instruction(self, security_validator, task):
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        assert "JSON" in prompt

    def test_criteria_numbered(self, security_validator, task):
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        assert "1." in prompt
        assert "2." in prompt
        assert "3." in prompt


# === JSON Parsing Tests ===

class TestResponseParsing:
    """Tests for _parse_response()."""

    def test_parse_clean_json(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '{"severity": "pass", "justification": "Task is secure."}'
        )
        assert result.severity == "pass"
        assert result.justification == "Task is secure."
        assert result.validator_id == "security"

    def test_parse_blocker(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '{"severity": "blocker", "justification": "SQL injection risk."}'
        )
        assert result.severity == "blocker"
        assert "SQL injection" in result.justification

    def test_parse_warn(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '{"severity": "warn", "justification": "Minor concern."}'
        )
        assert result.severity == "warn"

    def test_parse_json_in_code_block(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '```json\n{"severity": "pass", "justification": "OK"}\n```'
        )
        assert result.severity == "pass"

    def test_parse_json_with_surrounding_text(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            'Here is my evaluation:\n{"severity": "warn", "justification": "Minor issue"}\nDone.'
        )
        assert result.severity == "warn"

    def test_parse_json_with_whitespace(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '  \n  {"severity": "pass", "justification": "Clean"}  \n  '
        )
        assert result.severity == "pass"

    def test_parse_invalid_json_returns_warn(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response("This is not JSON at all")
        assert result.severity == "warn"
        assert "Could not parse" in result.justification

    def test_parse_invalid_severity_returns_warn(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '{"severity": "critical", "justification": "Bad stuff"}'
        )
        assert result.severity == "warn"
        assert "Invalid severity" in result.justification

    def test_parse_empty_response_returns_warn(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response("")
        assert result.severity == "warn"

    def test_parse_case_insensitive_severity(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response(
            '{"severity": "PASS", "justification": "OK"}'
        )
        assert result.severity == "pass"

    def test_parse_missing_justification_has_default(self, security_validator):
        validator = LLMValidator(security_validator, _make_completion_fn())
        result = validator._parse_response('{"severity": "pass"}')
        assert result.severity == "pass"
        assert result.justification == "No justification provided"


# === LLM Call Tests ===

class TestEvaluate:
    """Tests for the full evaluate() flow."""

    def test_evaluate_pass(self, security_validator, task):
        completion_fn = _make_completion_fn("pass", "All criteria satisfied")
        validator = LLMValidator(security_validator, completion_fn, model="gpt-4")

        result = validator.evaluate(task)

        assert result.severity == "pass"
        assert result.justification == "All criteria satisfied"
        assert result.validator_id == "security"

        # Verify LLM was called
        completion_fn.assert_called_once()
        call_kwargs = completion_fn.call_args[1]
        assert call_kwargs["temperature"] == 0.0

    def test_provider_unsupported_temperature_is_dropped(self, security_validator, task):
        """A provider can reject unsupported params without losing the verdict."""
        import litellm

        def completion_fn(**kwargs):
            if "temperature" in kwargs and not litellm.drop_params:
                raise ValueError("temperature is not supported by this model")
            kwargs.pop("temperature", None)
            return _make_llm_response("pass", "All criteria satisfied")

        validator = LLMValidator(security_validator, completion_fn, model="gpt-4")

        result = validator.evaluate(task)

        assert result.error is False
        assert result.severity == "pass"

    def test_provider_named_parameter_rejection_retries_without_it(self, security_validator, task):
        """Unknown LiteLLM parameter metadata still gets a provider fallback."""
        from litellm.exceptions import BadRequestError

        calls = []

        def completion_fn(**kwargs):
            calls.append(kwargs)
            if "temperature" in kwargs:
                raise BadRequestError(
                    message="Unsupported parameter: 'temperature' is not supported with this model",
                    model="custom/model",
                    llm_provider="custom",
                    response=None,
                )
            return _make_llm_response("pass", "All criteria satisfied")

        validator = LLMValidator(security_validator, completion_fn, model="custom/model")
        result = validator.evaluate(task)

        assert result.error is False
        assert result.severity == "pass"
        assert len(calls) == 2
        assert calls[0]["temperature"] == 0.0
        assert "temperature" not in calls[1]
        assert result.cacheable is False

    def test_evaluate_blocker(self, security_validator, task):
        completion_fn = _make_completion_fn("blocker", "XSS vulnerability detected")
        validator = LLMValidator(security_validator, completion_fn)

        result = validator.evaluate(task)
        assert result.severity == "blocker"
        assert "XSS" in result.justification

    def test_evaluate_uses_model_from_init(self, security_validator, task):
        completion_fn = _make_completion_fn()
        validator = LLMValidator(
            security_validator, completion_fn, model="claude-sonnet-4-20250514"
        )
        validator.evaluate(task)

        call_kwargs = completion_fn.call_args[1]
        assert "messages" in call_kwargs

    def test_evaluate_sends_prompt_in_messages(self, security_validator, task):
        completion_fn = _make_completion_fn()
        validator = LLMValidator(security_validator, completion_fn)
        validator.evaluate(task)

        call_kwargs = completion_fn.call_args[1]
        messages = call_kwargs["messages"]
        assert len(messages) == 1
        assert messages[0]["role"] == "user"
        assert task.spec in messages[0]["content"]


# === Fallback Tests ===

class TestFallback:
    """Tests for fallback behavior when LLM fails."""

    def test_llm_exception_returns_error(self, security_validator, task):
        completion_fn = MagicMock(side_effect=Exception("API rate limit"))
        validator = LLMValidator(security_validator, completion_fn)

        result = validator.evaluate(task)

        assert result.error is True
        assert result.severity == "blocker"
        assert "operational error" in result.justification
        assert result.validator_id == "security"

    def test_llm_timeout_returns_error(self, security_validator, task):
        completion_fn = MagicMock(side_effect=TimeoutError("Connection timed out"))
        validator = LLMValidator(security_validator, completion_fn)

        result = validator.evaluate(task)
        assert result.error is True
        assert result.severity == "blocker"
        assert "timed out" in result.justification

    def test_llm_transient_dns_error_retries_and_succeeds(self, security_validator, task, monkeypatch):
        monkeypatch.setattr("snodo.validators.llm_validator.supports_response_schema", lambda model: False)
        monkeypatch.setattr("snodo.validators.llm_validator.time.sleep", lambda _: None)
        import socket
        dns_err = socket.gaierror(8, "nodename nor servname provided, or not known")
        ok_resp = _make_llm_response("pass", "all secure")
        completion_fn = MagicMock(side_effect=[dns_err, dns_err, ok_resp])

        validator = LLMValidator(security_validator, completion_fn)
        result = validator.evaluate(task)

        assert result.error is False
        assert result.severity == "pass"
        assert completion_fn.call_count == 3

    def test_non_retryable_400_is_not_retried(self, security_validator, task, monkeypatch):
        """A 4xx (other than 429) is a client error — retrying it is not honest.

        The old predicate substring-matched error prose, so a 400 whose message
        contained '500' or '502' was retried. Classification is now by exception
        type and status code (Fixes #84).
        """
        from litellm.exceptions import BadRequestError

        monkeypatch.setattr("snodo.validators.llm_validator.supports_response_schema", lambda model: False)
        err = BadRequestError(
            message="This response_format type is unavailable now",
            model="deepseek/deepseek-chat",
            llm_provider="deepseek",
            response=None,
        )
        completion_fn = MagicMock(side_effect=err)

        validator = LLMValidator(security_validator, completion_fn)
        result = validator.evaluate(task)

        assert result.error is True
        assert result.severity == "blocker"
        # Exactly one call — a non-retryable error is not retried.
        assert completion_fn.call_count == 1

    def test_retryable_500_is_retried(self, security_validator, task, monkeypatch):
        """A 5xx is transient and is retried (the retry rescued the incident)."""
        from litellm.exceptions import InternalServerError

        monkeypatch.setattr("snodo.validators.llm_validator.supports_response_schema", lambda model: False)
        monkeypatch.setattr("snodo.validators.llm_validator.time.sleep", lambda _: None)
        err = InternalServerError(
            message="boom", model="deepseek/deepseek-chat",
            llm_provider="deepseek", response=None,
        )
        ok_resp = _make_llm_response("pass", "all secure")
        completion_fn = MagicMock(side_effect=[err, err, ok_resp])

        validator = LLMValidator(security_validator, completion_fn)
        result = validator.evaluate(task)

        assert result.error is False
        assert result.severity == "pass"
        assert completion_fn.call_count == 3

    def test_transient_retry_wait_is_long_enough(self, security_validator, task, monkeypatch):
        """Retries leave enough time for a brief provider fault to clear."""
        from litellm.exceptions import InternalServerError

        monkeypatch.setattr(
            "snodo.validators.llm_validator.supports_response_schema", lambda model: False,
        )
        monkeypatch.setattr(
            "snodo.validators.llm_validator.random.uniform",
            lambda lower, upper: upper,
        )
        sleep = MagicMock()
        monkeypatch.setattr("snodo.validators.llm_validator.time.sleep", sleep)
        err = InternalServerError(
            message="brief outage", model="test", llm_provider="test", response=None,
        )
        completion_fn = MagicMock(side_effect=[err, err, _make_llm_response("pass", "ok")])

        result = LLMValidator(security_validator, completion_fn).evaluate(task)

        assert result.severity == "pass"
        assert [call.args[0] for call in sleep.call_args_list] == [1.0, 2.0]

    def test_provider_retry_after_delay_is_honored(self, security_validator, task, monkeypatch):
        """A provider's Retry-After instruction overrides the local schedule."""
        from litellm.exceptions import RateLimitError

        monkeypatch.setattr(
            "snodo.validators.llm_validator.supports_response_schema", lambda model: False,
        )
        sleep = MagicMock()
        monkeypatch.setattr("snodo.validators.llm_validator.time.sleep", sleep)
        err = RateLimitError(
            message="slow down", model="test", llm_provider="test",
            response=None, headers={"Retry-After": "7"},
        )
        completion_fn = MagicMock(side_effect=[err, _make_llm_response("pass", "ok")])

        result = LLMValidator(security_validator, completion_fn).evaluate(task)

        assert result.severity == "pass"
        sleep.assert_called_once_with(7.0)

    def test_structured_rejection_degrades_to_unstructured(self, security_validator, task, monkeypatch):
        """A provider rejecting response_format must not take the validator down.

        Structured output degrades to an unstructured call; the verdict is
        parsed from the content (Fixes #84).
        """
        from litellm.exceptions import BadRequestError

        monkeypatch.setattr("snodo.validators.llm_validator.supports_response_schema", lambda model: True)
        reject = BadRequestError(
            message="This response_format type is unavailable now",
            model="deepseek/deepseek-chat",
            llm_provider="deepseek",
            response=None,
        )
        ok_resp = _make_llm_response("pass", "all secure")
        completion_fn = MagicMock(side_effect=[reject, ok_resp])

        validator = LLMValidator(security_validator, completion_fn, model="deepseek/deepseek-chat")
        result = validator.evaluate(task)

        assert result.error is False
        assert result.severity == "pass"
        assert completion_fn.call_count == 2
        # The fallback call must NOT carry response_format.
        assert "response_format" not in completion_fn.call_args_list[1][1]

    def test_structured_rejection_with_unparseable_fallback_is_operational(self, security_validator, task, monkeypatch):
        """If the provider rejects structured output AND the fallback does not
        parse, that is an operational fault, not a warn verdict (Fixes #84)."""
        from litellm.exceptions import BadRequestError

        monkeypatch.setattr("snodo.validators.llm_validator.supports_response_schema", lambda model: True)
        reject = BadRequestError(
            message="This response_format type is unavailable now",
            model="deepseek/deepseek-chat",
            llm_provider="deepseek",
            response=None,
        )
        garbage = MagicMock()
        garbage.choices = [MagicMock()]
        garbage.choices[0].message.content = "I don't understand the question"
        completion_fn = MagicMock(side_effect=[reject, garbage])

        validator = LLMValidator(security_validator, completion_fn, model="deepseek/deepseek-chat")
        result = validator.evaluate(task)

        assert result.error is True
        assert result.severity == "blocker"
        assert "Structured output was rejected" in result.justification

    @pytest.mark.parametrize("content", [None, ""])
    def test_empty_single_completion_is_named_operational_fault(
        self, security_validator, task, monkeypatch, content,
    ):
        monkeypatch.setattr(
            "snodo.validators.llm_validator.supports_response_schema", lambda model: False,
        )
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = content
        response.choices[0].finish_reason = "length"
        completion_fn = MagicMock(return_value=response)

        result = LLMValidator(
            security_validator, completion_fn, model="bailian/deepseek-v4.1-flash",
        ).evaluate(task)

        assert result.error is True
        assert result.severity == "blocker"
        assert "model returned no text" in result.justification
        assert "finish_reason=length" in result.justification
        assert "model=bailian/deepseek-v4.1-flash" in result.justification
        assert "AttributeError" not in result.justification

    def test_empty_single_completion_without_finish_reason_is_named_fault(
        self, security_validator, task, monkeypatch,
    ):
        monkeypatch.setattr(
            "snodo.validators.llm_validator.supports_response_schema", lambda model: False,
        )
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = None
        del response.choices[0].finish_reason
        completion_fn = MagicMock(return_value=response)

        result = LLMValidator(
            security_validator, completion_fn, model="custom/judge",
        ).evaluate(task)

        assert result.error is True
        assert "model returned no text" in result.justification
        assert "model=custom/judge" in result.justification
        assert "AttributeError" not in result.justification

    def test_llm_returns_garbage_returns_warn(self, security_validator, task):
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = "I don't understand the question"
        completion_fn = MagicMock(return_value=response)

        validator = LLMValidator(security_validator, completion_fn)
        result = validator.evaluate(task)

        assert result.severity == "warn"
        assert "Could not parse" in result.justification

    def test_never_returns_pass_on_failure(self, security_validator, task):
        """Fallback must be warn or error, never pass."""
        completion_fn = MagicMock(side_effect=Exception("fail"))
        validator = LLMValidator(security_validator, completion_fn)

        result = validator.evaluate(task)
        assert result.severity != "pass"


# === Engine Loop Integration Tests ===

class TestEngineLoopIntegration:
    """Tests for LLMValidator wiring in the engine loop."""

    def _build_protocol(self):
        """Build a minimal protocol with pre_execute validators."""
        from snodo.compiler.models import Mode, Protocol
        return Protocol(
            protocol_id="test",
            name="Test Protocol",
            version="1.0.0",
            modes=[
                Mode(
                    mode_id="producer",
                    name="Producer",
                    tools=["edit"],
                    validators=["security", "architecture"],
                    transitions={},
                ),
            ],
            validators=[
                Validator(
                    validator_id="security",
                    validator_type="security",
                    evaluation_phase="pre_execute",
                    criteria=["Check for vulnerabilities", "Validate input sanitization"],
                ),
                Validator(
                    validator_id="architecture",
                    validator_type="architecture",
                    evaluation_phase="pre_execute",
                    criteria=["Check design patterns"],
                ),
            ],
            disagreement_policy="unanimous",
            initial_mode="producer",
            global_constraints=[],
        )

    def test_llm_validator_used_when_completion_fn_available(self):
        """When coder has _completion_fn, LLM validators should be used."""
        from snodo.coders.mock import MockAdapter
        from snodo.engine.loop import GraphBuilder

        protocol = self._build_protocol()

        # Create a coder with _completion_fn
        coder = MockAdapter()
        coder._completion_fn = _make_completion_fn("pass", "Security checks pass")

        builder = GraphBuilder(protocol, coder=coder)
        task = Task(id="t1", spec="Build login page")

        validators = [protocol.get_validator("security")]
        results = builder._default_validator(task, validators, None)

        # Should have 1 result from LLM validator (no shell_mcp)
        assert len(results) == 1
        assert results[0].validator_id == "security"
        assert results[0].severity == "pass"
        assert results[0].justification == "Security checks pass"

    def test_error_when_no_completion_fn_but_has_criteria(self):
        """When coder has no _completion_fn but validator has criteria, should return operational error."""
        from snodo.coders.mock import MockAdapter
        from snodo.engine.loop import GraphBuilder

        protocol = self._build_protocol()
        coder = MockAdapter()
        coder._completion_fn = None  # Explicitly remove completion_fn to test no-fn fallback

        builder = GraphBuilder(protocol, coder=coder)
        task = Task(id="t1", spec="Build login page")

        validators = [protocol.get_validator("security")]
        results = builder._default_validator(task, validators, None)

        assert len(results) == 1
        assert results[0].validator_id == "security"
        assert results[0].error is True
        assert results[0].severity == "blocker"
        assert "completion_fn" in results[0].justification.lower()

    def test_stub_used_for_empty_criteria(self):
        """Validators without criteria should use stub even if LLM available."""
        from snodo.coders.mock import MockAdapter
        from snodo.compiler.models import Mode, Protocol
        from snodo.engine.loop import GraphBuilder

        protocol = Protocol(
            protocol_id="test",
            name="Test",
            version="1.0.0",
            modes=[
                Mode(
                    mode_id="producer",
                    name="Producer",
                    tools=["edit"],
                    validators=["empty_val"],
                    transitions={},
                ),
            ],
            validators=[
                Validator(
                    validator_id="empty_val",
                    validator_type="security",
                    evaluation_phase="pre_execute",
                    criteria=[],  # No criteria
                ),
            ],
            disagreement_policy="unanimous",
            initial_mode="producer",
            global_constraints=[],
        )

        coder = MockAdapter()
        coder._completion_fn = _make_completion_fn()

        builder = GraphBuilder(protocol, coder=coder)
        task = Task(id="t1", spec="Task")

        validators = [protocol.get_validator("empty_val")]
        results = builder._default_validator(task, validators, None)

        assert len(results) == 1
        assert results[0].severity == "warn"
        assert "No criteria" in results[0].justification

    def test_llm_failure_returns_error_in_loop(self):
        """LLM failure in loop should return error (operational fault), not crash."""
        from snodo.coders.mock import MockAdapter
        from snodo.engine.loop import GraphBuilder

        protocol = self._build_protocol()

        coder = MockAdapter()
        coder._completion_fn = MagicMock(side_effect=Exception("LLM down"))

        builder = GraphBuilder(protocol, coder=coder)
        task = Task(id="t1", spec="Build feature")

        validators = [protocol.get_validator("security")]
        results = builder._default_validator(task, validators, None)

        assert len(results) == 1
        assert results[0].error is True
        assert results[0].severity == "blocker"
        assert "LLM validation failed" in results[0].justification

    def test_multiple_validators_all_evaluated(self):
        """Multiple validators should each get their own LLM call."""
        from snodo.coders.mock import MockAdapter
        from snodo.engine.loop import GraphBuilder

        protocol = self._build_protocol()

        coder = MockAdapter()
        coder._completion_fn = _make_completion_fn("pass", "OK")

        builder = GraphBuilder(protocol, coder=coder)
        task = Task(id="t1", spec="Build feature")

        validators = [
            protocol.get_validator("security"),
            protocol.get_validator("architecture"),
        ]
        results = builder._default_validator(task, validators, None)

        assert len(results) == 2
        assert results[0].validator_id == "security"
        assert results[1].validator_id == "architecture"
        # claude-sonnet-4-20250514 supports response_format, so each validator
        # gets a structured-output attempt (fails on mock) + a legacy call = 4
        assert coder._completion_fn.call_count == 4

    def test_model_passed_from_coder(self):
        """LLMValidator should use the coder's model."""
        from snodo.coders.mock import MockAdapter
        from snodo.engine.loop import GraphBuilder

        protocol = self._build_protocol()

        coder = MockAdapter()
        coder._completion_fn = _make_completion_fn("pass", "OK")
        coder.model = "claude-sonnet-4-20250514"

        builder = GraphBuilder(protocol, coder=coder)
        task = Task(id="t1", spec="Build feature")

        validators = [protocol.get_validator("security")]
        builder._default_validator(task, validators, None)

        call_kwargs = coder._completion_fn.call_args[1]
        assert "messages" in call_kwargs


# === Import Tests ===

class TestImports:
    """Tests that validator modules import correctly."""

    def test_import_llm_validator(self):
        from snodo.validators.llm_validator import LLMValidator
        assert LLMValidator is not None

    def test_llm_validator_has_evaluate(self):
        from snodo.validators.llm_validator import LLMValidator
        assert hasattr(LLMValidator, "evaluate")
        assert callable(getattr(LLMValidator, "evaluate"))


# === Post-Execute Tool Loop Tests ===

class TestPostExecuteToolLoop:
    """Tests for the bounded read-only tool-use loop used in post-execute."""

    def _make_post_context(self, completion_fn, workspace_mcp=None, git_mcp=None):
        """Build a ValidatorContext for post-execute phase."""
        from snodo.validators.context import ValidatorContext
        task = Task(id="t1", spec="Add user authentication")
        return ValidatorContext(
            task=task,
            completion_fn=completion_fn,
            model="gpt-4",
            workspace_mcp=workspace_mcp,
            git_mcp=git_mcp,
            phase="post_execute",
        )

    def test_configured_plugin_tool_is_offered_dispatched_and_returns_text(self, security_validator, monkeypatch):
        from snodo.validators.tool_registry import ValidatorTool, _default_registry

        seen = []
        tool = ValidatorTool(
            definition={"type": "function", "function": {"name": "plugin_probe", "parameters": {"type": "object"}}},
            handler=lambda args, ctx: seen.append((args, ctx)) or "plugin answer",
        )
        _default_registry.register(tool)
        validator_spec = Validator(
            validator_id="plugin-judge", validator_type="security", validator_tools=[{"name": "plugin_probe", "options": {"mode": "strict"}}]
        )
        calls = []

        def scripted(**kwargs):
            calls.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = f"tc{len(calls)}"
            if len(calls) == 1:
                tc.function.name = "plugin_probe"
                tc.function.arguments = '{"question":"check"}'
                response.choices[0].message.tool_calls = [tc]
            else:
                tc.function.name = "submit_verdict"
                tc.function.arguments = '{"severity":"pass","justification":"checked"}'
                response.choices[0].message.tool_calls = [tc]
            response.choices[0].message.content = None
            return response

        completion = MagicMock(side_effect=scripted)
        workspace = MagicMock()
        validator = LLMValidator(validator_spec, completion)
        result = validator.evaluate(self._make_post_context(completion, workspace, MagicMock()))
        assert "plugin_probe" in {d["function"]["name"] for d in calls[0]["tools"]}
        assert calls[1]["messages"][-1]["content"] == "plugin answer"
        assert seen[0][1].validator_id == "plugin-judge"
        assert seen[0][1].spec_text == "Add user authentication"
        assert seen[0][1].tool_options == {"mode": "strict"}
        assert result.severity == "pass"
        _default_registry._tools.pop("plugin_probe", None)

    def test_missing_and_raising_plugin_tools_are_model_visible(self, monkeypatch):
        from snodo.validators.tool_registry import ValidatorTool, _default_registry

        broken = ValidatorTool(
            definition={"type": "function", "function": {"name": "plugin_broken", "parameters": {"type": "object"}}},
            handler=lambda args, ctx: (_ for _ in ()).throw(RuntimeError("plugin exploded")),
        )
        _default_registry.register(broken)
        spec = Validator(validator_id="plugins", validator_type="security", validator_tools=["plugin_broken", "plugin_missing"])
        outputs = []

        def scripted(**kwargs):
            outputs.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = f"tc{len(outputs)}"
            if len(outputs) == 1:
                tc.function.name = "plugin_broken"
                tc.function.arguments = "{}"
            else:
                tc.function.name = "submit_verdict"
                tc.function.arguments = '{"severity":"warn","justification":"plugin unavailable"}'
            response.choices[0].message.tool_calls = [tc]
            response.choices[0].message.content = None
            return response

        completion = MagicMock(side_effect=scripted)
        validator = LLMValidator(spec, completion)
        result = validator.evaluate(self._make_post_context(completion, MagicMock(), MagicMock()))
        assert result.severity == "warn"
        assert "plugin_missing" in outputs[0]["messages"][0]["content"]
        assert "plugin exploded" in outputs[1]["messages"][-1]["content"]
        _default_registry._tools.pop("plugin_broken", None)

    def test_unlisted_plugin_is_never_offered(self):
        from snodo.validators.tool_registry import ValidatorTool, _default_registry

        tool = ValidatorTool(
            definition={"type": "function", "function": {"name": "unlisted_probe", "parameters": {"type": "object"}}},
            handler=lambda args, ctx: "unused",
        )
        _default_registry.register(tool)
        completion = _make_completion_fn()
        validator = LLMValidator(Validator(validator_id="plain", validator_type="security"), completion)
        validator.evaluate(self._make_post_context(completion, MagicMock(), MagicMock()))
        assert completion.call_count == 1
        assert "tools" not in completion.call_args.kwargs
        _default_registry._tools.pop("unlisted_probe", None)

    def _make_post_validator(self, security_validator):
        """Clone the fixture validator with tools for the tool-loop."""
        return Validator(
            validator_id=security_validator.validator_id,
            validator_type=security_validator.validator_type,
            evaluation_phase="post_execute",
            criteria=list(security_validator.criteria),
            tools=["read_file", "read_file_lines", "list_files",
                   "git_show", "git_log", "read_diff_between_refs"],
        )

    def test_decision_shortlist_is_in_first_prompt_and_examined(self, security_validator, monkeypatch):
        records = [{"path": "docs/decisions/ADR-1.md", "title": "# Session design",
                    "status": "Accepted", "excerpt": "Use short-lived sessions."}]
        rank = MagicMock(return_value=records)
        monkeypatch.setattr("snodo.validators.decision_shortlist.rank_decision_records", rank)
        completion = MagicMock()
        response = MagicMock()
        response.choices = [MagicMock()]
        call = MagicMock()
        call.id = "verdict"
        call.function.name = "submit_verdict"
        call.function.arguments = '{"task_id":"t1","severity":"pass","justification":"checked"}'
        response.choices[0].message.content = None
        response.choices[0].message.tool_calls = [call]
        completion.return_value = response
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        workspace = MagicMock()
        workspace.list_files.return_value = []
        context = self._make_post_context(completion, workspace, MagicMock())
        context.decision_shortlist_path = "docs/decisions"
        context.decision_shortlist_limit = 3

        result = validator.evaluate(context)

        first_message = completion.call_args.kwargs["messages"][0]["content"]
        assert "## Suggested Decision Records" in first_message
        assert "docs/decisions/ADR-1.md" in first_message
        assert "Use short-lived sessions." in first_message
        assert "full set" not in first_message
        assert any("preloaded decision record docs/decisions/ADR-1.md" in item for item in result.examined)
        rank.assert_called_once_with(context.task.spec, context.workspace_mcp, "docs/decisions")

    def test_tool_loop_records_fresh_reads_and_shortlist(self, security_validator, monkeypatch, tmp_path):
        from snodo.validators.read_set import build_observation, build_shortlist_entry

        records = [{"path": "docs/ADR-1.md", "title": "Decision", "status": "Accepted", "excerpt": "Use it."}]
        monkeypatch.setattr("snodo.validators.decision_shortlist.rank_decision_records", lambda *args: records)
        outputs = {("read_file", "a.py"): "alpha", ("read_file", "b.py"): "beta", ("list_files", "."): "a.py\nb.py"}
        monkeypatch.setattr("snodo.validators.llm_validator.execute_builtin_tool",
                            lambda name, args, workspace, git: outputs[(name, args.get("path", args.get("directory", ".")))])
        calls = []
        requested = [
            [("read_file", {"path": "a.py"}), ("read_file", {"path": "b.py"})],
            [("read_file", {"path": "a.py"}), ("list_files", {"directory": "."})],
            [("submit_verdict", {"task_id": "t1", "severity": "pass", "justification": "checked"})],
        ]
        def respond(**kwargs):
            calls.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            tool_calls = []
            for i, (name, args) in enumerate(requested[len(calls) - 1]):
                tc = MagicMock()
                tc.id = f"{len(calls)}-{i}"
                tc.function.name = name
                tc.function.arguments = json.dumps(args)
                tool_calls.append(tc)
            response.choices[0].message.content = None
            response.choices[0].message.tool_calls = tool_calls
            return response
        completion = MagicMock(side_effect=respond)
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        workspace = MagicMock()
        workspace.project_root = str(tmp_path)
        workspace.list_files.return_value = []
        context = self._make_post_context(completion, workspace, MagicMock())
        context.decision_shortlist_path = "docs/decisions"
        context.decision_shortlist_limit = 3

        result = validator.evaluate(context)

        expected = [build_shortlist_entry("docs/decisions", 3, records, [])]
        expected.extend(build_observation(tool, args, outputs[(tool, args.get("path", args.get("directory", ".")))], tmp_path)
                        for tool, args in [("read_file", {"path": "a.py"}), ("read_file", {"path": "b.py"}), ("list_files", {"directory": "."})])
        assert result.read_set == expected
        assert completion.call_count == 3
        assert result.severity == "pass"

    def test_tool_loop_records_missing_file_and_disables_unrepresentable_error(
        self, security_validator, monkeypatch, tmp_path
    ):
        def run_with_error(error):
            completion = MagicMock()
            responses = []
            for name, args in (("read_file", {"path": "absent.py"}), ("submit_verdict", {
                "task_id": "t1", "severity": "pass", "justification": "checked",
            })):
                response = MagicMock()
                response.choices = [MagicMock()]
                call = MagicMock()
                call.id = name
                call.function.name = name
                call.function.arguments = json.dumps(args)
                response.choices[0].message.content = None
                response.choices[0].message.tool_calls = [call]
                responses.append(response)
            completion.side_effect = responses
            monkeypatch.setattr(
                "snodo.validators.llm_validator.execute_builtin_tool",
                lambda *args: (_ for _ in ()).throw(error),
            )
            validator = LLMValidator(self._make_post_validator(security_validator), completion)
            workspace = MagicMock()
            workspace.project_root = str(tmp_path)
            return validator.evaluate(self._make_post_context(completion, workspace, MagicMock()))

        missing = run_with_error(FileNotFoundError("not found"))
        assert missing.read_set == [{
            "tool": "read_file", "arguments": {"path": "absent.py"}, "outcome": "missing",
        }]
        unrepresentable = run_with_error(ValueError("bad path"))
        assert unrepresentable.read_set is None

    def test_tool_loop_read_set_is_none_without_workspace_or_on_unsupported_tool(self, security_validator):
        for tool_name, workspace in (("git_log", MagicMock()), ("submit_verdict", None)):
            completion = MagicMock()
            response = MagicMock()
            response.choices = [MagicMock()]
            call = MagicMock()
            call.id = "call"
            call.function.name = tool_name
            call.function.arguments = '{"task_id":"t1","severity":"pass","justification":"ok"}' if tool_name == "submit_verdict" else "{}"
            response.choices[0].message.content = None
            response.choices[0].message.tool_calls = [call]
            final = MagicMock()
            final.choices = [MagicMock()]
            verdict_call = MagicMock()
            verdict_call.id = "verdict"
            verdict_call.function.name = "submit_verdict"
            verdict_call.function.arguments = '{"task_id":"t1","severity":"pass","justification":"ok"}'
            final.choices[0].message.content = None
            final.choices[0].message.tool_calls = [verdict_call]
            completion.side_effect = [response, final]
            validator = LLMValidator(self._make_post_validator(security_validator), completion)
            result = validator.evaluate(self._make_post_context(completion, workspace, MagicMock()))
            assert result.read_set is None

    def test_tool_loop_prompt_invites_batched_independent_reads(self, security_validator):
        validator = LLMValidator(self._make_post_validator(security_validator), _make_completion_fn())
        context = self._make_post_context(validator._completion_fn, MagicMock(), MagicMock())

        prompt = validator._build_tool_loop_prompt(context, {"read_file"})
        instruction = (
            "When several reads are independent, request them together in one turn; "
            "read one at a time only when the next read depends on the last result."
        )

        assert instruction in prompt
        assert prompt.count(instruction) == 1
        assert prompt.index(instruction) > prompt.index("## Instructions")

    def test_shortlist_disabled_or_empty_preserves_prompt(self, security_validator, monkeypatch):
        validator = LLMValidator(self._make_post_validator(security_validator), _make_completion_fn())
        context = self._make_post_context(validator._completion_fn, MagicMock(), MagicMock())
        baseline = validator._build_tool_loop_prompt(context, {"read_file"})
        context.decision_shortlist_path = "docs/decisions"
        context.decision_shortlist_limit = 3
        monkeypatch.setattr("snodo.validators.decision_shortlist.rank_decision_records", lambda *args: [])
        validator._completion_fn.side_effect = lambda **kwargs: _make_llm_response("pass", "ok")
        # Capture the actual first user message via a tool-loop request.
        result = validator.evaluate(context)
        actual = validator._completion_fn.call_args.kwargs["messages"][0]["content"]
        assert "Suggested Decision Records" not in actual
        assert not any(entry.get("kind") == "shortlist" for entry in result.read_set or [])
        # Ranking empty does not modify the ordinary prompt builder's bytes.
        assert baseline == validator._build_tool_loop_prompt(context, {"read_file"})

    def test_shortlist_ranking_failure_does_not_fail_validator(self, security_validator, monkeypatch):
        monkeypatch.setattr(
            "snodo.validators.decision_shortlist.rank_decision_records",
            lambda *args: (_ for _ in ()).throw(RuntimeError("ranking failed")),
        )
        completion = MagicMock()
        response = MagicMock()
        response.choices = [MagicMock()]
        call = MagicMock()
        call.id = "verdict"
        call.function.name = "submit_verdict"
        call.function.arguments = '{"task_id":"t1","severity":"pass","justification":"ok"}'
        response.choices[0].message.content = None
        response.choices[0].message.tool_calls = [call]
        completion.return_value = response
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        context = self._make_post_context(completion, MagicMock(), MagicMock())
        context.decision_shortlist_path = "docs/decisions"
        context.decision_shortlist_limit = 3

        result = validator.evaluate(context)

        assert result.error is False
        assert result.severity == "pass"
        assert "Suggested Decision Records" not in completion.call_args.kwargs["messages"][0]["content"]

    def test_declared_tool_failure_is_validator_error_not_model_verdict(self, security_validator):
        completion_fn = MagicMock()
        resp = MagicMock()
        resp.choices = [MagicMock()]
        call = MagicMock()
        call.id = "tc_read"
        call.function.name = "read_file"
        call.function.arguments = '{"path": "src/auth.py"}'
        resp.choices[0].message.content = None
        resp.choices[0].message.tool_calls = [call]
        completion_fn.return_value = resp

        workspace = MagicMock()
        workspace.read_file.side_effect = OSError("workspace unavailable")
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn, model="gpt-4")
        result = validator.evaluate(self._make_post_context(completion_fn, workspace, MagicMock()))

        assert result.error is True
        assert "Validator declared tool 'read_file' failed" in result.justification
        assert "workspace unavailable" in result.justification
        completion_fn.assert_called_once()

    def test_list_files_argument_error_returns_to_model_and_verdict_succeeds(self, security_validator):
        """Bad read-tool arguments are evidence for a retry, not an outage."""
        workspace = MagicMock()
        workspace.list_files.side_effect = ValueError("Path is not a directory: snodo/protocol_validation.py")
        git = MagicMock()
        git.diff_between_refs.return_value = "+change"
        calls = []

        def completion_side_effect(**kwargs):
            calls.append(kwargs["messages"])
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if len(calls) == 1:
                tc = MagicMock()
                tc.id = "tc_bad_path"
                tc.function.name = "list_files"
                tc.function.arguments = '{"directory":"snodo/protocol_validation.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            else:
                assert any(
                    m.get("role") == "tool" and "Path is not a directory" in m.get("content", "")
                    for m in kwargs["messages"]
                )
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = '{"severity":"pass","justification":"Reviewed"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        result = validator.evaluate(self._make_post_context(completion_fn, workspace, git))

        assert result.error is not True
        assert result.severity == "pass"
        assert any("list_files snodo/protocol_validation.py" in item for item in result.examined)

    def test_malformed_tool_arguments_can_be_corrected(self, security_validator):
        workspace = MagicMock()
        workspace.list_files.return_value = ["README.md"]
        calls = []

        def respond(**kwargs):
            calls.append(kwargs["messages"])
            resp = MagicMock()
            resp.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = f"tc_{len(calls)}"
            if len(calls) == 1:
                tc.function.name = "list_files"
                tc.function.arguments = '{"directory":}'
            elif len(calls) == 2:
                assert "expected a JSON object" in calls[-1][-1]["content"]
                tc.function.name = "list_files"
                tc.function.arguments = '{"directory":"."}'
            else:
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({"task_id": "t1", "severity": "pass", "justification": "Reviewed"})
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion = MagicMock(side_effect=respond)
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        result = validator.evaluate(self._make_post_context(completion, workspace, MagicMock()))
        assert result.error is False
        assert result.severity == "pass"
        assert len(calls) == 3

    def test_final_turn_no_tool_call_is_retried_once_then_succeeds(
        self, security_validator
    ):
        requests = []

        def respond(**kwargs):
            requests.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            response.choices[0].finish_reason = "stop"
            response.choices[0].message.content = None
            response.choices[0].message.tool_calls = []
            if len(requests) == 2:
                tc = MagicMock()
                tc.id = "verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps(
                    {
                        "task_id": "t1",
                        "severity": "pass",
                        "justification": "Reviewed",
                    }
                )
                response.choices[0].message.tool_calls = [tc]
            return response

        completion = MagicMock(side_effect=respond)
        validator = LLMValidator(
            self._make_post_validator(security_validator), completion
        )
        context = self._make_post_context(completion, MagicMock(), MagicMock())
        context.max_tool_turns = 1
        result = validator.evaluate(context)

        assert result.error is False
        assert result.severity == "pass"
        assert len(requests) == 2

    def test_final_turn_two_misses_fail_closed_and_say_why(
        self, security_validator
    ):
        requests = []

        def respond(**kwargs):
            requests.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            response.choices[0].finish_reason = "length"
            response.choices[0].message.content = None
            response.choices[0].message.tool_calls = []
            response.usage.completion_tokens = 12 + len(requests)
            return response

        completion = MagicMock(side_effect=respond)
        validator = LLMValidator(
            self._make_post_validator(security_validator), completion
        )
        context = self._make_post_context(completion, MagicMock(), MagicMock())
        context.max_tool_turns = 1
        result = validator.evaluate(context)

        assert result.error is True
        assert result.severity == "blocker"
        diagnostics = " ".join([result.justification, *(result.examined or [])])
        assert "finish_reason='length'" in diagnostics
        assert "completion_tokens=13/1500" in diagnostics
        assert "completion_tokens=14/3000" in diagnostics
        assert len(requests) == 2

    def test_final_turn_retry_keeps_read_tools_withdrawn(self, security_validator):
        requests = []

        def respond(**kwargs):
            requests.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            response.choices[0].message.content = None
            response.choices[0].message.tool_calls = []
            return response

        completion = MagicMock(side_effect=respond)
        validator = LLMValidator(
            self._make_post_validator(security_validator), completion
        )
        context = self._make_post_context(completion, MagicMock(), MagicMock())
        context.max_tool_turns = 1
        validator.evaluate(context)

        for request in requests[-2:]:
            assert [tool["function"]["name"] for tool in request["tools"]] == [
                "submit_verdict"
            ]
            assert request["tool_choice"] == {
                "type": "function",
                "function": {"name": "submit_verdict"},
            }

    def test_repeated_malformed_tool_arguments_fail_closed(self, security_validator):
        completion = MagicMock()
        responses = []
        for index in range(21):
            resp = MagicMock()
            resp.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = f"tc_{index}"
            tc.function.name = "list_files"
            tc.function.arguments = "[]"
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = [tc]
            responses.append(resp)
        completion.side_effect = responses
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        result = validator.evaluate(self._make_post_context(completion, MagicMock(), MagicMock()))
        assert result.error is True
        assert "did not return a verdict" in result.justification
        assert completion.call_count == 21

    def test_unexpected_value_error_from_tool_implementation_fails_closed(self, security_validator):
        completion_fn = MagicMock()
        resp = MagicMock()
        resp.choices = [MagicMock()]
        tc = MagicMock()
        tc.id = "tc_bug"
        tc.function.name = "list_files"
        tc.function.arguments = '{"directory":"."}'
        resp.choices[0].message.content = None
        resp.choices[0].message.tool_calls = [tc]
        completion_fn.return_value = resp
        workspace = MagicMock()
        workspace.list_files.side_effect = ValueError("internal invariant broken")
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)

        result = validator.evaluate(self._make_post_context(completion_fn, workspace, MagicMock()))

        assert result.error is True
        assert "internal invariant broken" in result.justification

    def test_missing_declared_tool_infrastructure_is_validator_error(self, security_validator):
        completion_fn = MagicMock()
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn, model="gpt-4")
        result = validator.evaluate(self._make_post_context(completion_fn, None, MagicMock()))

        assert result.error is True
        assert "workspace MCP" in result.justification
        completion_fn.assert_not_called()

    def test_tool_loop_uses_diff_head_minus_1_to_head(self, security_validator):
        """Without base_ref, post-execute loop falls back to
        diff_between_refs(HEAD~1, HEAD) and labels it as a fallback in the
        prompt the judge sees (Fixes #109)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "diff --git a/src/auth.py\n+def login():"
        mock_workspace = MagicMock()
        mock_workspace.list_files.return_value = []

        # First call: tool call for diff, second call: verdict
        call_count = [0]

        def completion_side_effect(**kwargs):
            messages = kwargs.get("messages", [])
            call_count[0] += 1
            # Check that the first message contains the diff
            if call_count[0] == 1:
                assert "HEAD~1..HEAD" in messages[0]["content"]
                assert "diff --git a/src/auth.py" in messages[0]["content"]
                # The judge is told this is a fallback range, not the
                # execute-node anchor (Fixes #109).
                assert "no execute-node HEAD anchor was available" in messages[0]["content"]
            # First call returns a read tool call
            if call_count[0] == 1:
                resp = MagicMock()
                resp.choices = [MagicMock()]
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "read_file"
                tool_call.function.arguments = '{"path": "src/auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
                return resp
            # Second call returns verdict via submit_verdict
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            tc = MagicMock()
            tc.id = "tc_verdict"
            tc.function.name = "submit_verdict"
            tc.function.arguments = json.dumps({
                "severity": "pass",
                "justification": "Auth implementation looks good",
            })
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn, model="gpt-4")
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        assert "Auth implementation" in result.justification
        # diff_between_refs was called with HEAD~1, HEAD (the fallback range)
        mock_git.diff_between_refs.assert_called_once_with("HEAD~1", "HEAD")

    def test_tool_loop_uses_base_ref_when_present(self, security_validator):
        """With base_ref present, post-execute loop diffs base_ref..HEAD and
        does NOT label it as a fallback (Fixes #109)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "diff --git a/src/auth.py\n+def login():"
        mock_workspace = MagicMock()
        mock_workspace.list_files.return_value = []

        base_ref = "a" * 40
        call_count = [0]

        def completion_side_effect(**kwargs):
            messages = kwargs.get("messages", [])
            call_count[0] += 1
            if call_count[0] == 1:
                assert f"{base_ref}..HEAD" in messages[0]["content"]
                assert "diff --git a/src/auth.py" in messages[0]["content"]
                assert "no execute-node HEAD anchor was available" not in messages[0]["content"]
            if call_count[0] == 1:
                resp = MagicMock()
                resp.choices = [MagicMock()]
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "read_file"
                tool_call.function.arguments = '{"path": "src/auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
                return resp
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            tc = MagicMock()
            tc.id = "tc_verdict"
            tc.function.name = "submit_verdict"
            tc.function.arguments = json.dumps({
                "severity": "pass",
                "justification": "Auth implementation looks good",
            })
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn, model="gpt-4")
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        ctx.base_ref = base_ref

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        mock_git.diff_between_refs.assert_called_once_with(base_ref, "HEAD")

    def test_tool_loop_executes_read_file_via_workspace(self, security_validator):
        """Tool loop should call workspace.read_file for read_file tool."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()
        mock_workspace.read_file.return_value = "def login():\n    pass"

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] == 1:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "read_file"
                tool_call.function.arguments = '{"path": "src/auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                resp.choices[0].message.content = None
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        mock_workspace.read_file.assert_called_once_with("src/auth.py")

    def test_tool_loop_executes_read_file_lines(self, security_validator):
        """Tool loop should call workspace.read_file_lines."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()
        mock_workspace.read_file_lines.return_value = "def login():\n    pass"

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] == 1:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "read_file_lines"
                tool_call.function.arguments = '{"path": "src/auth.py", "start": 1, "end": 10}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                resp.choices[0].message.content = None
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        mock_workspace.read_file_lines.assert_called_once_with("src/auth.py", 1, 10)

    def test_tool_loop_executes_git_show(self, security_validator):
        """Tool loop should call git.show for git_show tool."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_git.show.return_value = "def old_login(): pass"
        mock_workspace = MagicMock()

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] == 1:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "git_show"
                tool_call.function.arguments = '{"ref": "HEAD~1", "path": "src/auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                resp.choices[0].message.content = None
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        mock_git.show.assert_called_once_with("HEAD~1", "src/auth.py")

    def test_git_show_missing_path_is_result_and_verdict_completes(self, security_validator):
        git = MagicMock()
        git.show.return_value = "not found at HEAD"
        calls = []

        def completion_side_effect(**kwargs):
            calls.append(kwargs["messages"])
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if len(calls) == 1:
                tc = MagicMock()
                tc.id = "tc_missing_path"
                tc.function.name = "git_show"
                tc.function.arguments = '{"ref":"HEAD","path":"src/misguessed.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            else:
                assert any(
                    m.get("role") == "tool" and "not found at HEAD" in m.get("content", "")
                    for m in kwargs["messages"]
                )
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = '{"severity":"pass","justification":"inspected"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        result = validator.evaluate(self._make_post_context(completion, MagicMock(), git))

        assert result.severity == "pass"
        assert result.error is False
        assert len(calls) == 2

    def test_git_show_unknown_ref_returns_feedback_and_verdict_succeeds(self, security_validator):
        from snodo.tools.git import GitError

        git = MagicMock()
        git.show.side_effect = GitError("Git command failed: Ref 'no-such-ref' did not resolve to an object")
        calls = []

        def completion_side_effect(**kwargs):
            calls.append(kwargs["messages"])
            resp = MagicMock()
            resp.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = f"tc_{len(calls)}"
            if len(calls) == 1:
                tc.function.name = "git_show"
                tc.function.arguments = '{"ref":"no-such-ref","path":"README.md"}'
            else:
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "task_id": "t1", "severity": "pass", "justification": "Reviewed",
                })
                assert any(
                    m.get("role") == "tool" and "did not resolve to an object" in m.get("content", "")
                    for m in kwargs["messages"]
                )
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion)
        result = validator.evaluate(self._make_post_context(completion, MagicMock(), git))

        assert result.severity == "pass"
        assert result.error is False
        assert len(calls) == 2

    def test_tool_loop_executes_git_log(self, security_validator):
        """Tool loop should call git.log for git_log tool."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_git.log.return_value = "abc1234 feat: add login"
        mock_workspace = MagicMock()

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] == 1:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "git_log"
                tool_call.function.arguments = '{"n": 3}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                resp.choices[0].message.content = None
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        mock_git.log.assert_called_once_with(3)

    def test_tool_loop_executes_list_files(self, security_validator):
        """Tool loop should call workspace.list_files."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()
        mock_workspace.list_files.return_value = ["auth.py", "models.py"]

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] == 1:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "list_files"
                tool_call.function.arguments = '{"directory": "src"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                resp.choices[0].message.content = None
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        mock_workspace.list_files.assert_called_once_with("src")

    def test_judge_asking_for_vcs_internals_gets_a_reasoned_refusal(
        self, security_validator, tmp_path
    ):
        """A judge's read of version-control internals is refused in the tool
        response, and the refusal names the reason rather than returning the
        reflog or an empty result (Fixes #273)."""
        import subprocess
        from snodo.tools.workspace import WorkspaceMCP

        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
        (repo / "app.py").write_text("print('ok')\n")
        subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        workspace = WorkspaceMCP(str(repo))

        # The tool loop needs a git view for the preloaded diff; a mock is fine
        # because the point under test is the workspace read, not the diff.
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+print('ok')"

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            if call_count[0] == 1:
                tc = MagicMock()
                tc.id = "tc_read_git"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": ".git/logs/HEAD"}'
                resp.choices[0].message.tool_calls = [tc]
            else:
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        # The next request carries the tool response for the refused read.
        messages = completion_fn.call_args_list[-1].kwargs["messages"]
        tool_msgs = [m["content"] for m in messages if m.get("role") == "tool"]
        refusals = [m for m in tool_msgs if "version-control bookkeeping" in m]
        assert refusals, tool_msgs
        # The reflog itself never reached the judge.
        assert not any("0000000000000000000000000000000000000000" in m for m in tool_msgs)

    def test_judge_asking_for_derived_output_gets_a_reasoned_refusal(
        self, security_validator, tmp_path
    ):
        """A judge's read of ignored, untracked build output is refused in the
        tool response, naming the reason (Fixes #273)."""
        import subprocess
        from snodo.tools.workspace import WorkspaceMCP

        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
        (repo / ".gitignore").write_text("dist/\n")
        (repo / "app.py").write_text("print('ok')\n")
        subprocess.run(["git", "add", ".gitignore", "app.py"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        (repo / "dist").mkdir()
        (repo / "dist" / "bundle.js").write_text("canary_bundle_contents\n")
        workspace = WorkspaceMCP(str(repo))

        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+print('ok')"

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            if call_count[0] == 1:
                tc = MagicMock()
                tc.id = "tc_read_dist"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "dist/bundle.js"}'
                resp.choices[0].message.tool_calls = [tc]
            else:
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, workspace, mock_git)

        validator.evaluate(ctx)

        messages = completion_fn.call_args_list[-1].kwargs["messages"]
        tool_msgs = [m["content"] for m in messages if m.get("role") == "tool"]
        assert any("derived build output" in m for m in tool_msgs), tool_msgs
        assert not any("canary_bundle_contents" in m for m in tool_msgs)

    def test_tool_loop_never_submitting_is_an_error_that_fails_closed(self, security_validator):
        """A judge that never calls submit_verdict produces an error, not a
        fabricated verdict, and the engine fails closed on it.

        This judge only ever repeats the same read, so it never spends its
        turn budget (Fixes #360): it is stopped by the stall streak well
        short of the full turn allowance, rather than looping through it and
        halting only when the cap is reached."""
        from snodo.validators.llm_validator import (
            _DEFAULT_MAX_TOOL_TURNS,
            _MAX_STALL_TURNS,
        )

        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        # Always return a tool call, never a verdict
        def completion_side_effect(**kwargs):
            resp = MagicMock()
            resp.choices = [MagicMock()]
            tool_call = MagicMock()
            tool_call.id = "tc_1"
            tool_call.function.name = "read_file"
            tool_call.function.arguments = '{"path": "x.py"}'
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = [tool_call]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.error is True
        assert result.severity == "blocker"
        assert "did not return a verdict" in result.justification
        # The record of what the judge examined travels on the error result.
        assert any("preloaded diff" in e for e in result.examined)
        assert any("read_file x.py" in e for e in result.examined)
        # One fresh read, _MAX_STALL_TURNS consecutive repeat-read stalls,
        # then the forced verdict-only turn and its one retry — nowhere near
        # the full turn cap, because repeating bought it no extra turns.
        assert completion_fn.call_count == 1 + _MAX_STALL_TURNS + 2
        assert completion_fn.call_count < _DEFAULT_MAX_TOOL_TURNS

    def test_repeat_reads_do_not_consume_the_turn_budget(self, security_validator):
        """A judge that repeats a read a few times before reading something
        new still has budget left to reach a real verdict (Fixes #360).

        max_tool_turns is set to 3 here — far fewer real turns than the five
        calls this exchange needs. Under the old accounting each of those
        calls burned a budget slot and the judge would have been forced onto
        a verdict-only turn (and failed closed) well before ever reading
        y.py. Repeat-read turns are free, so the budget is only spent on the
        two turns that actually examined something."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()
        mock_workspace.read_file.side_effect = lambda path: f"contents of {path}"

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            tc = MagicMock()
            if call_count[0] in (1, 2, 3):
                # Turn 1: a fresh read of x.py. Turns 2-3: the SAME read,
                # repeated — intercepted, and free.
                tc.id = f"tc_{call_count[0]}"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "x.py"}'
            elif call_count[0] == 4:
                # A different file: real progress, charges the second (and
                # last, given max_tool_turns=3) budget slot.
                tc.id = "tc_4"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "y.py"}'
            else:
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "Checked x.py and y.py",
                })
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        ctx.max_tool_turns = 3

        result = validator.evaluate(ctx)

        assert result.error is False
        assert result.severity == "pass"
        # Five calls were needed — more than max_tool_turns=3 — because the
        # two repeats of x.py were never charged against the budget.
        assert completion_fn.call_count == 5
        # Only the genuinely new reads reached the workspace.
        assert mock_workspace.read_file.call_count == 2
        mock_workspace.read_file.assert_any_call("x.py")
        mock_workspace.read_file.assert_any_call("y.py")

    def test_final_turn_offers_no_read_tool(self, security_validator):
        """At the boundary of its budget the judge is asked for a verdict and
        given no way to keep reading: the final request offers submit_verdict
        only (Fixes #278)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        offered_per_turn = []

        def completion_side_effect(**kwargs):
            offered_per_turn.append(
                {t["function"]["name"] for t in kwargs.get("tools", [])}
            )
            resp = MagicMock()
            resp.choices = [MagicMock()]
            tool_call = MagicMock()
            tool_call.id = "tc_1"
            tool_call.function.name = "read_file"
            tool_call.function.arguments = '{"path": "x.py"}'
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = [tool_call]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        validator.evaluate(ctx)

        assert "read_file" in offered_per_turn[0]
        assert offered_per_turn[-1] == {"submit_verdict"}

    def test_nudge_turn_offers_no_read_tool(self, security_validator):
        """The turn after a prose answer is asked for a verdict only: the read
        tools are withdrawn, so the judge cannot resume reading (Fixes #285).

        Before the fix the nudge said "do not narrate" while still offering the
        full read-only set, and a judge that had been asked to decide read for
        twelve more turns. Here it calls read_file on the nudge turn: the call
        is refused and the loop fails closed rather than reading."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        offered_per_turn = []

        def completion_side_effect(**kwargs):
            offered_per_turn.append(
                {t["function"]["name"] for t in kwargs.get("tools", [])}
            )
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if len(offered_per_turn) == 1:
                resp.choices[0].message.content = "The change looks reasonable."
                resp.choices[0].message.tool_calls = []
            else:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "read_file"
                tool_call.function.arguments = '{"path": "x.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert "read_file" in offered_per_turn[0]
        assert offered_per_turn[1] == {"submit_verdict"}
        # The refused read was never executed.
        mock_workspace.read_file.assert_not_called()
        # A judge that will not decide when asked fails closed.
        assert result.error is True
        assert result.severity == "blocker"

    def test_judge_that_decides_at_the_nudge_returns_a_real_verdict(self, security_validator):
        """A judge that narrated but then decides on the verdict-only turn
        returns a real verdict on its partial view — warn is what it is for
        (Fixes #285)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            if call_count[0] == 1:
                resp.choices[0].message.content = "I have not finished reading."
                resp.choices[0].message.tool_calls = []
            else:
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "warn",
                    "justification": "Partial reading; criterion 2 may not hold.",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "warn"
        assert result.error is False
        assert "Partial reading" in result.justification
        assert completion_fn.call_count == 2

    def test_judge_that_decides_late_returns_a_real_verdict(self, security_validator):
        """A judge that reads for many turns and then decides still returns a
        real verdict — a verdict on partial reading is a real verdict."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] < 5:
                tool_call = MagicMock()
                tool_call.id = f"tc_{call_count[0]}"
                tool_call.function.name = "read_file"
                tool_call.function.arguments = json.dumps({"path": f"f{call_count[0]}.py"})
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "warn",
                    "justification": "Partial reading; criterion 2 may not hold.",
                })
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "warn"
        assert result.error is False
        assert "Partial reading" in result.justification

    def test_tool_loop_invalid_submit_verdict_gets_tool_response(self, security_validator):
        """A submit_verdict with an invalid severity is answered with a tool
        response, so every tool_call_id is answered before the next request
        (Fixes #53)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            if call_count[0] == 1:
                tc = MagicMock()
                tc.id = "tc_bad_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "not-a-severity",
                    "justification": "bad",
                })
                resp.choices[0].message.tool_calls = [tc]
            else:
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        # The invalid submit_verdict got a tool response before the next request.
        messages = completion_fn.call_args_list[-1].kwargs["messages"]
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        assert any("severity must be one of" in m["content"] for m in tool_msgs)
        pending = set()
        for m in messages:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    pending.add(tc["id"])
            elif m.get("role") == "tool":
                pending.discard(m.get("tool_call_id"))
        assert not pending

    def test_tool_loop_returns_verdict_on_first_response(self, security_validator):
        """If model calls submit_verdict immediately, no read tools needed."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = None
        tc = MagicMock()
        tc.id = "tc_verdict"
        tc.function.name = "submit_verdict"
        tc.function.arguments = json.dumps({
            "severity": "pass",
            "justification": "Change is fine",
        })
        resp.choices[0].message.tool_calls = [tc]
        completion_fn = MagicMock(return_value=resp)

        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        assert "Change is fine" in result.justification
        # Only one LLM call
        assert completion_fn.call_count == 1

    def test_tool_loop_handles_tool_error_gracefully(self, security_validator):
        """If a tool call fails, error is fed back and loop continues."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()
        mock_workspace.read_file.side_effect = FileNotFoundError("not found")

        call_count = [0]

        def completion_side_effect(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if call_count[0] == 1:
                tool_call = MagicMock()
                tool_call.id = "tc_1"
                tool_call.function.name = "read_file"
                tool_call.function.arguments = '{"path": "missing.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tool_call]
            else:
                resp.choices[0].message.content = None
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "warn",
                    "justification": "File not found but diff looks OK",
                })
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "warn"
        assert "diff looks OK" in result.justification

    def test_tool_loop_llm_exception_returns_error(self, security_validator):
        """If LLM call throws, return error (operational fault)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        completion_fn = MagicMock(side_effect=Exception("API down"))
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.error is True
        assert result.severity == "blocker"
        assert "tool-loop operational error" in result.justification

    def test_tool_loop_no_content_no_tool_calls_is_an_error(self, security_validator):
        """Neither content nor tool_calls, twice over, is no verdict: the judge
        that never calls submit_verdict produces an error, not a fabricated
        verdict it never issued."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        # First call: empty response — triggers the nudge
        # Second call: same empty response — no verdict, so an error
        def completion_side_effect(**kwargs):
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = []
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.error is True
        assert result.severity == "blocker"
        assert "submit_verdict" in result.justification

    def test_tool_loop_prose_twice_is_an_error(self, security_validator):
        """A judge that narrates instead of calling submit_verdict, asked again
        and narrating again, reached no verdict: an error that fails closed."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        def completion_side_effect(**kwargs):
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = "The change looks reasonable overall."
            resp.choices[0].message.tool_calls = []
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.error is True
        assert result.severity == "blocker"
        assert "did not return a verdict" in result.justification
        # The prose exchange itself is part of what the judge did.
        assert any("free-text" in e for e in result.examined)

    def test_prose_is_never_derived_into_a_verdict(self, security_validator):
        """Prose is not a verdict: a judge that wrote the word "blocker" but
        never called submit_verdict gets an operational error, and no finding
        is read out of its text."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        prose = (
            "This is a blocker: there is a critical vulnerability in the auth "
            "path and it must not pass. Severity: blocker. Criterion 1 fails."
        )

        def completion_side_effect(**kwargs):
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = prose
            resp.choices[0].message.tool_calls = []
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        # The error severity is the fail-closed error, not a finding mined
        # from the prose; no criterion is cited from it.
        assert result.error is True
        assert result.severity == "blocker"
        assert result.cited_criteria is None

    def test_tool_loop_malformed_verdict_is_corrected(self, security_validator):
        """A malformed/out-of-range submit_verdict is answered with correction
        (#53); a self-corrected judge records its verdict unchanged."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        call_count = [0]

        def completing(**kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            tc = MagicMock()
            tc.id = f"tc_{call_count[0]}"
            tc.function.name = "submit_verdict"
            if call_count[0] == 1:
                tc.function.arguments = json.dumps(
                    {"severity": "catastrophic", "justification": "out of range"}
                )
            else:
                tc.function.arguments = json.dumps(
                    {"severity": "warn", "justification": "minor issue"}
                )
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completing)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        result = validator.evaluate(ctx)

        assert result.severity == "warn"
        assert result.error is False

    def test_genuinely_malformed_verdict_stays_an_error(
        self, security_validator, task, monkeypatch
    ):
        """The guardrail: a provider-rejected structured call whose prose
        fallback parses to nothing is error=True, not a fabricated verdict."""
        from litellm.exceptions import BadRequestError

        monkeypatch.setattr(
            "snodo.validators.llm_validator.supports_response_schema", lambda model: True
        )
        reject = BadRequestError(
            message="This response_format type is unavailable now",
            model="deepseek/deepseek-chat",
            llm_provider="deepseek",
            response=None,
        )
        garbage = MagicMock()
        garbage.choices = [MagicMock()]
        garbage.choices[0].message.content = "I don't understand the question"
        completion_fn = MagicMock(side_effect=[reject, garbage])

        validator = LLMValidator(security_validator, completion_fn, model="deepseek/deepseek-chat")
        result = validator.evaluate(task)

        assert result.error is True
        assert result.severity == "blocker"

    def test_tool_loop_uses_tools_kwarg_in_completion_call(self, security_validator):
        """Tool loop must pass tools=[...] to completion_fn."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = None
        tc = MagicMock()
        tc.id = "tc_verdict"
        tc.function.name = "submit_verdict"
        tc.function.arguments = json.dumps({"severity": "pass", "justification": "OK"})
        resp.choices[0].message.tool_calls = [tc]
        completion_fn = MagicMock(return_value=resp)

        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        validator.evaluate(ctx)

        call_kwargs = completion_fn.call_args[1]
        assert "tools" in call_kwargs
        assert isinstance(call_kwargs["tools"], list)
        # Verify tool definitions have expected names
        tool_names = [t["function"]["name"] for t in call_kwargs["tools"]]
        assert "read_file" in tool_names
        assert "read_file_lines" in tool_names
        assert "read_diff_between_refs" in tool_names
        assert "git_show" in tool_names
        assert "git_log" in tool_names
        assert "list_files" in tool_names

    def test_verdict_only_turn_sends_tool_choice_naming_submit_verdict(self, security_validator):
        """The verdict-only turn sends tool_choice naming submit_verdict while
        an ordinary reading turn sends none (Fixes #296)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        tool_choice_per_turn = []

        def completion_side_effect(**kwargs):
            tool_choice_per_turn.append(kwargs.get("tool_choice"))
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if len(tool_choice_per_turn) == 1:
                # Ordinary reading turn
                tc = MagicMock()
                tc.id = "tc_read"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            else:
                # Final turn
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({"severity": "pass", "justification": "Checked auth.py"})
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        ctx.max_tool_turns = 2

        result = validator.evaluate(ctx)

        assert result.error is False
        assert result.severity == "pass"
        assert len(tool_choice_per_turn) == 2
        assert all("model" not in call.kwargs for call in completion_fn.call_args_list)
        assert all(call.kwargs["_configured_model"] == validator.model
                   for call in completion_fn.call_args_list)
        # Reading turn must NOT require submit_verdict
        assert tool_choice_per_turn[0] is None
        # Final verdict-only turn MUST require submit_verdict
        assert tool_choice_per_turn[1] == {
            "type": "function",
            "function": {"name": "submit_verdict"},
        }

    def test_nudge_turn_sends_tool_choice_naming_submit_verdict(self, security_validator):
        """The turn after prose narration is a verdict-only turn and sends
        tool_choice naming submit_verdict (Fixes #296)."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        tool_choice_per_turn = []

        def completion_side_effect(**kwargs):
            tool_choice_per_turn.append(kwargs.get("tool_choice"))
            resp = MagicMock()
            resp.choices = [MagicMock()]
            if len(tool_choice_per_turn) == 1:
                # Narrates in prose instead of calling submit_verdict
                resp.choices[0].message.content = "Everything looks fine."
                resp.choices[0].message.tool_calls = []
            else:
                # Second turn: forced submit_verdict
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({"severity": "pass", "justification": "Confirmed"})
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.error is False
        assert result.severity == "pass"
        assert len(tool_choice_per_turn) == 2
        # Turn 1: reading turn, no tool_choice
        assert tool_choice_per_turn[0] is None
        # Turn 2: nudge turn, tool_choice required
        assert tool_choice_per_turn[1] == {
            "type": "function",
            "function": {"name": "submit_verdict"},
        }

    def test_provider_rejecting_tool_choice_falls_back_to_unforced_and_produces_verdict(self, security_validator):
        """If a provider rejects forced tool_choice (4xx client error), the
        validator falls back to an unforced request on the same turn and
        produces a verdict rather than failing with an operational error (Fixes #296)."""
        from litellm.exceptions import BadRequestError

        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        calls = []

        def completion_side_effect(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                # Turn 1: ordinary read
                resp = MagicMock()
                resp.choices = [MagicMock()]
                tc = MagicMock()
                tc.id = "tc_read"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
                return resp
            elif len(calls) == 2:
                # Turn 2: forced tool_choice rejected by provider
                assert kwargs.get("tool_choice") == {
                    "type": "function",
                    "function": {"name": "submit_verdict"},
                }
                raise BadRequestError(
                    message="tool_choice is not supported by this provider",
                    model="custom/model",
                    llm_provider="custom",
                    response=None,
                )
            else:
                # Turn 2 retry: unforced call succeeds
                assert "tool_choice" not in kwargs or kwargs.get("tool_choice") is None
                resp = MagicMock()
                resp.choices = [MagicMock()]
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({"severity": "pass", "justification": "All clear"})
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
                return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        ctx.max_tool_turns = 2

        result = validator.evaluate(ctx)

        assert result.error is False
        assert result.severity == "pass"
        assert result.justification == "All clear"
        assert len(calls) == 3
        # First call on turn 2 had tool_choice, fallback retry did not
        assert "tool_choice" in calls[1]
        assert "tool_choice" not in calls[2]

    def test_final_turn_tool_choice_rejection_retries_with_verdict_instruction(self, security_validator):
        """A final-turn provider rejection preserves the prompt requirement
        and still obtains a real verdict without inventing one (Fixes #349)."""
        from litellm.exceptions import BadRequestError

        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()
        calls = []

        def completion_side_effect(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                resp = MagicMock()
                resp.choices = [MagicMock()]
                tc = MagicMock()
                tc.id = "tc_read"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "auth.py"}'
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
                return resp
            if len(calls) == 2:
                assert kwargs["tool_choice"]["function"]["name"] == "submit_verdict"
                raise BadRequestError(
                    message="tool_choice is not supported by this provider",
                    model="custom/model",
                    llm_provider="custom",
                    response=None,
                )

            assert "tool_choice" not in kwargs
            assert any(
                "provider could not enforce" in (message.get("content") or "")
                for message in kwargs["messages"]
            )
            resp = MagicMock()
            resp.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = "tc_verdict"
            tc.function.name = "submit_verdict"
            tc.function.arguments = json.dumps({
                "severity": "warn",
                "justification": "Partial reading; provider accepted the prompt requirement.",
            })
            resp.choices[0].message.content = None
            resp.choices[0].message.tool_calls = [tc]
            return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        ctx.max_tool_turns = 2

        result = validator.evaluate(ctx)

        assert result.error is False
        assert result.severity == "warn"
        assert "Partial reading" in result.justification
        assert len(calls) == 3

    def test_provider_rejecting_tool_choice_with_status_code_falls_back(self, security_validator):
        """A generic 4xx exception with status_code falls back to unforced request."""
        mock_git = MagicMock()
        mock_git.diff_between_refs.return_value = "+def login():"
        mock_workspace = MagicMock()

        calls = []

        def completion_side_effect(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                tc = MagicMock()
                tc.id = "tc_read"
                tc.function.name = "read_file"
                tc.function.arguments = '{"path": "auth.py"}'
                resp = MagicMock()
                resp.choices = [MagicMock()]
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
                return resp
            elif len(calls) == 2:
                err = Exception("tool_choice invalid parameter")
                err.status_code = 400
                raise err
            else:
                resp = MagicMock()
                resp.choices = [MagicMock()]
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({"severity": "warn", "justification": "Careful"})
                resp.choices[0].message.content = None
                resp.choices[0].message.tool_calls = [tc]
                return resp

        completion_fn = MagicMock(side_effect=completion_side_effect)
        validator = LLMValidator(self._make_post_validator(security_validator), completion_fn)
        ctx = self._make_post_context(completion_fn, mock_workspace, mock_git)
        ctx.max_tool_turns = 2

        result = validator.evaluate(ctx)

        assert result.error is False
        assert result.severity == "warn"
        assert len(calls) == 3


class TestPreExecuteRegression:
    """Ensure pre-execute validators still use single-completion path."""

    def test_pre_execute_uses_single_completion(self, security_validator, task):
        """Pre-execute phase should NOT use tool loop, just single completion."""
        mock_workspace = MagicMock()
        mock_git = MagicMock()

        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = json.dumps({
            "severity": "pass",
            "justification": "Pre-execute OK",
        })
        completion_fn = MagicMock(return_value=resp)

        ctx = ValidatorContext(
            task=task,
            completion_fn=completion_fn,
            model="gpt-4",
            workspace_mcp=mock_workspace,
            git_mcp=mock_git,
            phase="pre_execute",
        )

        validator = LLMValidator(security_validator, completion_fn)
        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        # Should NOT have called tools
        call_kwargs = completion_fn.call_args[1]
        assert "tools" not in call_kwargs
        # Workspace and git should NOT have been used
        mock_workspace.read_file.assert_not_called()
        mock_git.diff_between_refs.assert_not_called()

    def test_no_mcp_falls_back_to_single_completion(self, security_validator, task):
        """If workspace_mcp or git_mcp is None, fall back to single-completion."""
        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = json.dumps({
            "severity": "pass",
            "justification": "Fallback OK",
        })
        completion_fn = MagicMock(return_value=resp)

        ctx = ValidatorContext(
            task=task,
            completion_fn=completion_fn,
            model="gpt-4",
            workspace_mcp=None,
            git_mcp=None,
            phase="post_execute",
        )

        validator = LLMValidator(security_validator, completion_fn)
        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        call_kwargs = completion_fn.call_args[1]
        assert "tools" not in call_kwargs

    def test_backward_compat_task_direct_still_works(self, security_validator, task):
        """Passing Task directly (old API) should still work."""
        completion_fn = _make_completion_fn("pass", "Backward compat OK")
        validator = LLMValidator(security_validator, completion_fn)

        result = validator.evaluate(task)

        assert result.severity == "pass"
        assert "Backward compat" in result.justification


# === Phase-Aware Prompt Tests ===

class TestPhaseAwarePrompt:
    """The judge prompt must state the phase, so a tool-enabled pre-execute
    validator cannot read "evaluate the task" as "check whether this was done".

    Regression: on a real project, two tool-enabled pre-execute judges returned
    blocker on an empty repository because the code did not exist yet — which is
    the definition of pre-execute.  The prompt now carries a phase frame.
    """

    def _make_tool_validator(self, security_validator, phase):
        return Validator(
            validator_id=security_validator.validator_id,
            validator_type=security_validator.validator_type,
            evaluation_phase=phase,
            criteria=list(security_validator.criteria),
            tools=["read_file", "list_files"],
        )

    def _make_context(self, completion_fn, phase, workspace_mcp, git_mcp):
        from snodo.validators.context import ValidatorContext
        task = Task(id="t1", spec="Implement user login with OAuth2")
        return ValidatorContext(
            task=task,
            completion_fn=completion_fn,
            model="gpt-4",
            workspace_mcp=workspace_mcp,
            git_mcp=git_mcp,
            phase=phase,
        )

    def _first_prompt(self, completion_fn):
        """Return the first user message content sent to the completion fn."""
        return completion_fn.call_args_list[0][1]["messages"][0]["content"]

    def test_pre_execute_tool_loop_states_proposal_frame(self, security_validator):
        """A pre-execute validator with tools is told it is reviewing a proposal.

        This is the case that previously produced a blocker: an empty repository
        (list_files returns []) plus a tool-enabled pre-execute judge.  The
        prompt must now state that absence of implementation is never a finding.
        """
        mock_workspace = MagicMock()
        mock_workspace.list_files.return_value = []
        mock_git = MagicMock()

        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = None
        tc = MagicMock()
        tc.id = "tc_verdict"
        tc.function.name = "submit_verdict"
        tc.function.arguments = json.dumps({
            "severity": "pass",
            "justification": "Proposal does not violate any criterion",
        })
        resp.choices[0].message.tool_calls = [tc]
        completion_fn = MagicMock(return_value=resp)

        validator = LLMValidator(
            self._make_tool_validator(security_validator, "pre_execute"),
            completion_fn,
        )
        ctx = self._make_context(completion_fn, "pre_execute", mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        prompt = self._first_prompt(completion_fn)
        assert "PROPOSAL" in prompt
        assert "never a finding" in prompt
        assert "COMPLETED work" not in prompt

    def test_post_execute_tool_loop_states_result_frame(self, security_validator):
        """A post-execute validator is told it is inspecting completed work."""
        mock_workspace = MagicMock()
        mock_workspace.list_files.return_value = ["src/auth.py"]
        mock_git = MagicMock()

        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = None
        tc = MagicMock()
        tc.id = "tc_verdict"
        tc.function.name = "submit_verdict"
        tc.function.arguments = json.dumps({
            "severity": "pass",
            "justification": "Result satisfies the criteria",
        })
        resp.choices[0].message.tool_calls = [tc]
        completion_fn = MagicMock(return_value=resp)

        validator = LLMValidator(
            self._make_tool_validator(security_validator, "post_execute"),
            completion_fn,
        )
        ctx = self._make_context(completion_fn, "post_execute", mock_workspace, mock_git)

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        prompt = self._first_prompt(completion_fn)
        assert "COMPLETED work" in prompt
        assert "IS a finding" in prompt
        assert "PROPOSAL" not in prompt

    def test_single_completion_prompt_includes_phase(self, security_validator, task):
        """The single-completion path also states the phase when one is known."""
        completion_fn = _make_completion_fn("pass", "OK")
        validator = LLMValidator(security_validator, completion_fn)

        ctx = ValidatorContext(
            task=task,
            completion_fn=completion_fn,
            model="gpt-4",
            phase="pre_execute",
        )
        validator.evaluate(ctx)

        prompt = completion_fn.call_args[1]["messages"][0]["content"]
        assert "PROPOSAL" in prompt
        assert "never a finding" in prompt

    def test_backward_compat_task_direct_has_no_phase_section(self, security_validator, task):
        """Passing a bare Task (no phase) omits the phase section entirely."""
        validator = LLMValidator(security_validator, _make_completion_fn())
        prompt = validator._build_prompt(task)
        assert "## Phase" not in prompt


# === Structured Output Tests ===

class TestStructuredOutput:
    """Tests for the response_format=ValidatorResult structured output path."""

    def _make_structured_response(self, severity: str = "pass", justification: str = "all good"):
        """Mock a LiteLLM response for structured output (content is JSON string)."""
        from snodo.core.interfaces import ValidatorResult
        vr = ValidatorResult(validator_id="security", severity=severity, justification=justification)
        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = vr.model_dump_json()
        return resp

    def test_structured_output_bypasses_parse(self, security_validator, task):
        """When model supports response_format, structured output is used, not _parse_response."""
        from unittest.mock import patch

        completion_fn = MagicMock()
        completion_fn.return_value = self._make_structured_response("pass", "All criteria met")

        validator = LLMValidator(security_validator, completion_fn, model="gpt-4o")

        with patch("snodo.validators.llm_validator.supports_response_schema", return_value=True):
            result = validator.evaluate(task)

        assert result.severity == "pass"
        assert result.justification == "All criteria met"
        # Structured path passes response_format=ValidatorResult
        call_kwargs = completion_fn.call_args[1]
        assert call_kwargs["response_format"] is not None

    @pytest.mark.parametrize("model_validator_id", ["another_validator", None])
    def test_structured_result_uses_configured_validator_id(
        self, security_validator, task, model_validator_id,
    ):
        from unittest.mock import patch

        payload = {
            "severity": "pass",
            "justification": "All criteria met",
        }
        if model_validator_id is not None:
            payload["validator_id"] = model_validator_id
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = json.dumps(payload)
        completion_fn = MagicMock(return_value=response)
        validator = LLMValidator(security_validator, completion_fn, model="gpt-4o")

        with patch("snodo.validators.llm_validator.supports_response_schema", return_value=True):
            result = validator.evaluate(task)

        assert result.validator_id == "security"
        assert result.severity == "pass"
        assert result.justification == "All criteria met"

    def test_markdown_prose_still_works_via_structured(self, security_validator, task):
        """Markdown prose in LLM response doesn't break structured output — schema enforces JSON."""
        from unittest.mock import patch

        completion_fn = MagicMock()
        # Even if the model would have returned markdown, structured output
        # guarantees valid JSON matching the schema at the API level
        completion_fn.return_value = self._make_structured_response("blocker", "SQL injection risk")

        validator = LLMValidator(security_validator, completion_fn, model="gpt-4o")

        with patch("snodo.validators.llm_validator.supports_response_schema", return_value=True):
            result = validator.evaluate(task)

        assert result.severity == "blocker"
        assert "SQL injection" in result.justification

    def test_unsupported_model_falls_back_to_parse(self, security_validator, task):
        """When supports_response_schema returns False, legacy _parse_response is used."""
        from unittest.mock import patch

        completion_fn = _make_completion_fn("warn", "Minor concern")
        validator = LLMValidator(security_validator, completion_fn, model="gpt-4")

        with patch("snodo.validators.llm_validator.supports_response_schema", return_value=False):
            result = validator.evaluate(task)

        assert result.severity == "warn"
        assert result.justification == "Minor concern"
        # Legacy path does NOT pass response_format
        call_kwargs = completion_fn.call_args[1]
        assert "response_format" not in call_kwargs

    def test_structured_uses_config_max_tokens(self, security_validator, task):
        """Structured path uses self.completion_tokens, not hardcoded 500."""
        from unittest.mock import patch

        completion_fn = MagicMock()
        completion_fn.return_value = self._make_structured_response("pass", "ok")

        validator = LLMValidator(security_validator, completion_fn, model="gpt-4o")

        with patch("snodo.validators.llm_validator.supports_response_schema", return_value=True):
            validator.evaluate(task)

        call_kwargs = completion_fn.call_args[1]
        assert call_kwargs["max_tokens"] > 500


# === summarize_directory Tool Tests ===

class TestSummarizeDirectoryTool:
    """The directory-index tool is part of the fixed read-only set, granted
    only to validators that declare it explicitly."""

    def _context(self, completion_fn):
        from snodo.validators.context import ValidatorContext
        return ValidatorContext(
            task=Task(id="t1", spec="Record the architecture decisions"),
            completion_fn=completion_fn,
            model="gpt-4",
            workspace_mcp=MagicMock(),
            git_mcp=MagicMock(),
            phase="pre_execute",
        )

    def _tool_validator(self, tools):
        return Validator(
            validator_id="architecture",
            validator_type="architecture",
            evaluation_phase="pre_execute",
            criteria=["Must not contradict a recorded decision"],
            tools=tools,
        )

    @staticmethod
    def _summarize_then_verdict():
        call_count = [0]

        def completion_side_effect(**kwargs):
            resp = MagicMock()
            resp.choices = [MagicMock()]
            resp.choices[0].message.content = None
            if call_count[0] == 0:
                tc = MagicMock()
                tc.id = "tc_index"
                tc.function.name = "summarize_directory"
                tc.function.arguments = json.dumps({"directory": "docs/decisions"})
                resp.choices[0].message.tool_calls = [tc]
            else:
                tc = MagicMock()
                tc.id = "tc_verdict"
                tc.function.name = "submit_verdict"
                tc.function.arguments = json.dumps({
                    "severity": "pass",
                    "justification": "Grounded in the records",
                })
                resp.choices[0].message.tool_calls = [tc]
            call_count[0] += 1
            return resp

        return completion_side_effect

    def test_declared_tool_is_offered_and_dispatched(self):
        mock_workspace = MagicMock()
        mock_workspace.summarize_directory.return_value = "docs/decisions/0068.md\n  # Title"
        validator_spec = self._tool_validator(["summarize_directory"])
        completion_fn = MagicMock(side_effect=self._summarize_then_verdict())
        validator = LLMValidator(validator_spec, completion_fn, model="gpt-4")
        ctx = self._context(completion_fn)
        ctx.workspace_mcp = mock_workspace

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        tool_names = [t["function"]["name"] for t in completion_fn.call_args_list[0][1]["tools"]]
        assert "summarize_directory" in tool_names
        mock_workspace.summarize_directory.assert_called_once_with("docs/decisions")

    def test_undeclared_tool_is_not_offered_and_cannot_run(self):
        """A validator that did not declare the tool is neither offered it nor
        permitted to execute a call to it."""
        mock_workspace = MagicMock()
        validator_spec = self._tool_validator(["read_file"])
        completion_fn = MagicMock(side_effect=self._summarize_then_verdict())
        validator = LLMValidator(validator_spec, completion_fn, model="gpt-4")
        ctx = self._context(completion_fn)
        ctx.workspace_mcp = mock_workspace

        result = validator.evaluate(ctx)

        assert result.severity == "pass"
        tool_names = [t["function"]["name"] for t in completion_fn.call_args_list[0][1]["tools"]]
        assert "summarize_directory" not in tool_names
        mock_workspace.summarize_directory.assert_not_called()
        # The refused call is answered so the tool_call_id is not left dangling.
        tool_msgs = [
            m for m in completion_fn.call_args_list[-1][1]["messages"]
            if m.get("role") == "tool"
        ]
        assert any("not available" in m["content"] for m in tool_msgs)

    def test_tool_definition_excludes_undeclared_names(self):
        defs = LLMValidator._build_tool_definitions({"read_file"})
        names = {d["function"]["name"] for d in defs}
        assert names == {"read_file"}

    def test_summarize_directory_is_not_post_execute_only(self):
        from snodo.validators.llm_validator import _POST_EXECUTE_ONLY_TOOLS
        assert "summarize_directory" not in _POST_EXECUTE_ONLY_TOOLS

    @pytest.mark.parametrize("oversized", [True, False], ids=["oversized", "small"])
    def test_tool_loop_bounds_results_before_model_message(self, oversized):
        from snodo.coders.tool_result_text import MAX_TOOL_RESULT_CHARS

        tool_result = "x" * 100_500 if oversized else "small result"
        calls = []

        def scripted(**kwargs):
            calls.append(kwargs)
            response = MagicMock()
            response.choices = [MagicMock()]
            tc = MagicMock()
            tc.id = f"tc{len(calls)}"
            if len(calls) == 1:
                tc.function.name = "list_files"
                tc.function.arguments = '{"directory":"."}'
            else:
                tc.function.name = "submit_verdict"
                tc.function.arguments = '{"severity":"pass","justification":"checked"}'
            response.choices[0].message.tool_calls = [tc]
            response.choices[0].message.content = None
            return response

        completion = MagicMock(side_effect=scripted)
        ctx = self._context(completion)
        ctx.workspace_mcp.list_files.return_value = [tool_result]
        spec = self._tool_validator(["list_files"])
        result = LLMValidator(spec, completion).evaluate(ctx)

        assert result.severity == "pass"
        tool_message = next(m for m in calls[1]["messages"] if m.get("role") == "tool")
        if len(tool_result) > MAX_TOOL_RESULT_CHARS:
            assert len(tool_message["content"]) <= MAX_TOOL_RESULT_CHARS
            assert "[TRUNCATED:" in tool_message["content"]
        else:
            assert tool_message["content"] == tool_result


def test_completion_fallback_uses_alternative_model_and_safe_switch_callback(
    security_validator, monkeypatch,
):
    from snodo.validators import llm_validator as module

    from litellm.exceptions import RateLimitError

    monkeypatch.setattr(module, "_RETRY_BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(module, "_RETRY_JITTER_RATIO", 0)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    calls = []
    notifications = []

    def first(**kwargs):
        calls.append(("first", kwargs))
        raise RateLimitError(
            message="secret provider response", model="provider-a",
            llm_provider="test", response=None,
        )

    def second(**kwargs):
        calls.append(("second", kwargs))
        return "answer"

    validator = LLMValidator(
        security_validator, first, model="provider-a",
        alternatives=[("provider-b", second)],
        on_model_switch=lambda *args: notifications.append(args),
    )
    assert validator._call_completion_with_retry(messages=[{"role": "user", "content": "x"}]) == "answer"
    assert [name for name, _ in calls] == ["first", "first", "first", "second"]
    assert calls[-1][1]["_configured_model"] == "provider-b"
    assert notifications == [("provider-a", "provider-b", "RateLimitError")]
    assert "secret provider response" not in repr(notifications)
    assert validator.model == "provider-b"


def test_completion_fallback_raises_last_operational_error(security_validator, monkeypatch):
    from snodo.validators import llm_validator as module

    monkeypatch.setattr(module, "_RETRY_ATTEMPTS", 1)
    error = ConnectionError("last provider failure")
    validator = LLMValidator(
        security_validator, lambda **kwargs: (_ for _ in ()).throw(ConnectionError("first")),
        model="provider-a",
        alternatives=[("provider-b", lambda **kwargs: (_ for _ in ()).throw(error))],
    )
    with pytest.raises(ConnectionError) as raised:
        validator._call_completion_with_retry(messages=[])
    assert raised.value is error


@pytest.mark.parametrize("severity", ["pass", "warn", "blocker"])
def test_completion_fallback_does_not_retry_a_verdict(
    security_validator, severity,
):
    calls = []

    def first(**kwargs):
        calls.append("first")
        return _make_llm_response(severity, "final verdict")

    def alternative(**kwargs):
        calls.append("alternative")
        return _make_llm_response("pass", "should not run")

    validator = LLMValidator(
        security_validator, first, model="provider-a",
        alternatives=[("provider-b", alternative)],
    )
    result = validator._parse_response(validator._call_llm("review"))

    assert result.severity == severity
    assert calls == ["first"]


def test_completion_fallback_does_not_retry_an_unusable_verdict(security_validator):
    calls = []

    def first(**kwargs):
        calls.append("first")
        return _make_llm_response("unusable", "not a supported severity")

    def alternative(**kwargs):
        calls.append("alternative")
        return _make_llm_response("pass", "should not run")

    validator = LLMValidator(
        security_validator, first, model="provider-a",
        alternatives=[("provider-b", alternative)],
    )
    result = validator._parse_response(validator._call_llm("review"))

    assert result.severity == "warn"
    assert "Invalid severity" in result.justification
    assert calls == ["first"]


def test_runner_fallback_switch_emits_one_sanitized_validator_progress_line():
    from types import SimpleNamespace

    from snodo.validators.runner import _configure_validator_fallback

    validator = Validator(validator_id="security", validator_type="security")
    instance = LLMValidator(validator_spec=validator)
    lines = []
    context = SimpleNamespace(
        model_alternatives=[("backup", MagicMock())],
        progress_callback=lines.append,
    )

    _configure_validator_fallback(instance, validator, context)
    instance._on_model_switch("primary", "backup", "RateLimitError")

    assert lines == ["    security: validator model switch primary -> backup (RateLimitError)"]


def test_plan_validator_turn_telemetry_uses_existing_task_state(tmp_path, monkeypatch):
    task_id = "1.1_queue-release-guidance"
    task_state = tmp_path / ".snodo" / "tasks" / task_id / "state.json"
    task_state.parent.mkdir(parents=True)
    task_state.write_text("{}")
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))

    validator = LLMValidator(Validator(
        validator_id="adr", validator_type="architecture", criteria=[],
    ))
    validator._job_id = "sess_20261011_prod_6eb59b"
    validator._task_id = task_id
    validator._emit_turn_telemetry(
        turn_index=1, tool="read_file", target_path="docs/decisions/034.md",
        read_hit=False, tokens_in=12, tokens_out=4, elapsed_ms=25,
    )

    import json
    state = json.loads(task_state.read_text())
    record = state["tool_telemetry"][0]
    assert record["validator_id"] == "adr"
    assert record["task_ref"] == task_id
    assert record["turn_index"] == 1
    assert record["tool"] == "read_file"
    assert record["target_path"] == "docs/decisions/034.md"
    assert record["tokens_in"] == 12
    assert record["tokens_out"] == 4
    assert record["elapsed_ms"] == 25


class TestNotApplicableInstruction:
    def test_shared_wording_appears_once_in_both_prompts(self, security_validator, task):
        from snodo.validators.plugin_tool_support import NOT_APPLICABLE_INSTRUCTION

        validator = LLMValidator(security_validator, _make_completion_fn())
        context = ValidatorContext(
            task=task,
            completion_fn=validator._completion_fn,
            model="gpt-4",
            phase="post_execute",
        )
        single_shot_prompt = validator._build_prompt(task)
        tool_loop_prompt = validator._build_tool_loop_prompt(context, {"read_file"})

        for prompt in (single_shot_prompt, tool_loop_prompt):
            assert prompt.count(NOT_APPLICABLE_INSTRUCTION) == 1

    def test_wording_separates_not_applicable_from_unverifiable(self):
        from snodo.validators.plugin_tool_support import NOT_APPLICABLE_INSTRUCTION

        wording = NOT_APPLICABLE_INSTRUCTION.lower()
        assert "not applicable" in wording
        assert "satisfied" in wording
        assert "surface the change does not touch" in wording
        assert "applies but cannot be checked" in wording
        assert "unreadable" in wording
        assert "tool is missing" in wording
        assert "never passed silently" in wording

    def test_tool_access_missing_submission_path_is_unchanged(self, security_validator):
        from snodo.validators.plugin_tool_support import (
            NOT_APPLICABLE_INSTRUCTION,
            tool_access_instruction,
        )

        spec = Validator(
            validator_id="security",
            validator_type="security",
            evaluation_phase="post_execute",
            criteria=["Validate request handling"],
            tools=["read_file"],
            check_tool_access=True,
        )
        missing_access = {
            "criterion": "Validate request handling",
            "capability": "runtime request inspection",
        }
        response = MagicMock()
        response.choices = [MagicMock()]
        call = MagicMock()
        call.id = "verdict"
        call.function.name = "submit_verdict"
        call.function.arguments = json.dumps({
            "task_id": "t1",
            "severity": "blocker",
            "justification": "Cannot verify request handling without runtime access.",
            "tool_access_missing": missing_access,
        })
        response.choices[0].message.content = None
        response.choices[0].message.tool_calls = [call]
        completion = MagicMock(return_value=response)
        validator = LLMValidator(spec, completion)
        context = ValidatorContext(
            task=Task(id="t1", spec="Update the README"),
            completion_fn=completion,
            model="gpt-4",
            workspace_mcp=MagicMock(),
            git_mcp=MagicMock(),
            phase="post_execute",
        )

        result = validator.evaluate(context)

        assert result.severity == "blocker"
        assert result.error is False
        assert result.tool_access_missing == missing_access
        prompt = completion.call_args.kwargs["messages"][0]["content"]
        assert NOT_APPLICABLE_INSTRUCTION in prompt
        assert tool_access_instruction(spec) in prompt
