"""Protocol-adherence validator model calls carry validator usage metadata.

FILE: tests/validators/test_protocol_adherence_metadata.py
"""

from unittest.mock import MagicMock, patch

import pytest
from snodo.compiler.models import Mode, Protocol, Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.context import ValidatorContext
from snodo.validators.protocol_adherence import ProtocolAdherenceValidator


@pytest.fixture
def protocol():
    return Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit"],
                validators=["protocol_adherence"],
            )
        ],
        validators=[
            Validator(
                validator_id="protocol_adherence",
                validator_type="protocol",
                evaluation_phase="pre_execute",
            )
        ],
        initial_mode="producer",
    )


def _context(protocol, *, job_id="", task_id=""):
    return ValidatorContext(
        task=Task(id="t1", spec="Implement OAuth2 login flow"),
        current_mode=protocol.get_mode("producer"),
        protocol=protocol,
        mode_name="Producer",
        mode_tools=["edit"],
        mode_transitions={},
        mode_validator_refs=[],
        job_id=job_id,
        task_id=task_id,
    )


def _validator(validator_id):
    return Validator(
        validator_id=validator_id,
        validator_type="protocol",
        evaluation_phase="pre_execute",
        criteria=["Examine the task spec against the current mode's profile."],
    )


def _plain_response():
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = (
        '{"severity":"pass","justification":"ok"}'
    )
    return response


def _structured_response(validator_id):
    result = ValidatorResult(
        validator_id=validator_id, severity="pass", justification="ok"
    )
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = result.model_dump_json()
    return response


@pytest.mark.parametrize("validator_id", ["protocol_adherence", "custom_guard"])
@pytest.mark.parametrize("structured", [False, True])
def test_metadata_role_uses_configured_validator_id(
    protocol, validator_id, structured
):
    completion_fn = MagicMock(
        return_value=(
            _structured_response(validator_id)
            if structured
            else _plain_response()
        )
    )
    validator = ProtocolAdherenceValidator(
        _validator(validator_id), completion_fn, model="gpt-4o"
    )

    with patch(
        "snodo.validators.protocol_adherence.supports_response_schema",
        return_value=structured,
    ):
        result = validator.evaluate(_context(protocol))

    assert result.severity == "pass"
    metadata = completion_fn.call_args.kwargs["metadata"]
    assert metadata["role"] == f"validator:{validator_id}"
    assert metadata["job_id"] == "unknown"
    assert metadata["task_id"] == "unknown"


@pytest.mark.parametrize("structured", [False, True])
def test_metadata_carries_job_and_task_ids(protocol, structured):
    completion_fn = MagicMock(
        return_value=(
            _structured_response("protocol_adherence")
            if structured
            else _plain_response()
        )
    )
    validator = ProtocolAdherenceValidator(
        _validator("protocol_adherence"), completion_fn, model="gpt-4o"
    )

    with patch(
        "snodo.validators.protocol_adherence.supports_response_schema",
        return_value=structured,
    ):
        result = validator.evaluate(
            _context(protocol, job_id="job-42", task_id="task-7")
        )

    assert result.severity == "pass"
    metadata = completion_fn.call_args.kwargs["metadata"]
    assert metadata == {
        "job_id": "job-42",
        "task_id": "task-7",
        "role": "validator:protocol_adherence",
    }


@pytest.mark.parametrize("structured", [False, True])
def test_metadata_does_not_add_model_kwarg(protocol, structured):
    completion_fn = MagicMock(
        return_value=(
            _structured_response("protocol_adherence")
            if structured
            else _plain_response()
        )
    )
    validator = ProtocolAdherenceValidator(
        _validator("protocol_adherence"), completion_fn, model="gpt-4o"
    )

    with patch(
        "snodo.validators.protocol_adherence.supports_response_schema",
        return_value=structured,
    ):
        validator.evaluate(_context(protocol))

    call_kwargs = completion_fn.call_args.kwargs
    assert "model" not in call_kwargs
    assert call_kwargs["temperature"] == 0.0
    assert call_kwargs["_configured_model"] == "gpt-4o"
