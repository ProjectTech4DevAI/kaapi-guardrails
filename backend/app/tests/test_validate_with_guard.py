import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from guardrails.validators import FailResult as GRFailResult
from guardrails.validators import PassResult as GRPassResult

from app.api.deps import TenantContext
from app.api.routes.guardrails import (
    _resolve_validator_configs,
    _validate_with_guard,
)
from app.core.enum import LLMValidatorName
from app.schemas.guardrail_config import (
    MAX_TEXT_LENGTH,
    MAX_VALIDATORS,
    GuardrailRequest,
    ValidatorResult,
)
from app.tests.guardrails_mocks import MockResult
from app.tests.seed_data import (
    VALIDATOR_TEST_ORGANIZATION_ID,
    VALIDATOR_TEST_PROJECT_ID,
)
from app.utils import APIResponse

mock_request_log_crud = MagicMock()
mock_validator_log_crud = MagicMock()
mock_request_log_id = uuid4()

# The tenant now comes from the auth context (X-ORGANIZATION-ID / X-PROJECT-ID
# headers) instead of the request body, so unit tests supply it explicitly.
mock_auth = TenantContext(
    organization_id=VALIDATOR_TEST_ORGANIZATION_ID,
    project_id=VALIDATOR_TEST_PROJECT_ID,
)


def _build_payload(input_text: str) -> GuardrailRequest:
    return GuardrailRequest(
        request_id=str(uuid4()),
        input=input_text,
        validators=[],
    )


def test_request_accepts_text_at_the_limit():
    text = "a" * MAX_TEXT_LENGTH
    payload = GuardrailRequest(
        request_id=str(uuid4()), input=text, output=text, validators=[]
    )
    assert len(payload.input) == MAX_TEXT_LENGTH


@pytest.mark.parametrize("field", ["input", "output"])
def test_request_rejects_text_over_the_limit(field):
    body = {"request_id": str(uuid4()), "input": "hi", "validators": []}
    body[field] = "a" * (MAX_TEXT_LENGTH + 1)
    with pytest.raises(ValidationError, match="string_too_long"):
        GuardrailRequest(**body)


def test_request_rejects_too_many_validators():
    validators = [{"type": "uli_slur_match"}] * (MAX_VALIDATORS + 1)
    with pytest.raises(ValidationError, match="too_long"):
        GuardrailRequest(request_id=str(uuid4()), input="hi", validators=validators)
    GuardrailRequest(
        request_id=str(uuid4()), input="hi", validators=validators[:MAX_VALIDATORS]
    )


def test_validate_with_guard_success():
    class MockGuard:
        def validate(self, data):
            return MockResult(validated_output="clean text")

    payload = _build_payload("hello")
    with patch(
        "app.api.routes.guardrails.build_guard",
        return_value=MockGuard(),
    ):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert isinstance(response, APIResponse)
    assert response.success is True
    assert response.data.safe_text == "clean text"
    assert response.data.response_id is not None


def test_validate_with_guard_translated_fallback_sets_rephrase_needed():
    class MockGuard:
        def validate(self, data):
            return MockResult(validated_output="मैं केवल खेती में मदद कर सकता हूँ।")

    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="मैच किसने जीता?",
        validators=[
            {
                "type": "topic_relevance_llm",
                "configuration": "Sports",
                "on_fail": "rephrase",
                "fallback_message": "I can only help with farming.",
            }
        ],
    )
    failed = ValidatorResult(
        name="topic-relevance-llm", type="topic_relevance_llm", order=1, outcome="FAIL"
    )
    with (
        patch("app.api.routes.guardrails.build_guard", return_value=MockGuard()),
        patch(
            "app.api.routes.guardrails._summarize_validator_results",
            return_value=[failed],
        ),
    ):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.data.rephrase_needed is True


@pytest.mark.parametrize(
    ("error", "safe_text", "expected"),
    [
        (
            "Toxic content detected (score 0.94)",
            "Please rephrase your message without abusive language.",
            True,
        ),
        ("Mentioned toxic words: randi", "woh ladki [REDACTED_SLUR] hai", False),
    ],
    ids=["toxic_hit_returns_fallback_directly", "slur_only_forwards_redacted_text"],
)
def test_validate_with_guard_content_safety_fix_rephrase_needed(
    error, safe_text, expected
):
    class MockGuard:
        def validate(self, data):
            return MockResult(validated_output=safe_text)

    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="some input",
        validators=[{"type": "content_safety", "on_fail": "fix"}],
    )
    failed = ValidatorResult(
        name="content-safety",
        type="content_safety",
        order=1,
        outcome="FAIL",
        error=error,
    )
    with (
        patch("app.api.routes.guardrails.build_guard", return_value=MockGuard()),
        patch(
            "app.api.routes.guardrails._summarize_validator_results",
            return_value=[failed],
        ),
    ):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.data.rephrase_needed is expected
    assert response.data.safe_text == safe_text


def test_validate_with_guard_validation_error():
    class MockGuard:
        def validate(self, data):
            return MockResult(validated_output=None)

    payload = _build_payload("bad text")
    with patch(
        "app.api.routes.guardrails.build_guard",
        return_value=MockGuard(),
    ):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert isinstance(response, APIResponse)
    assert response.success is False
    assert response.data.safe_text is None
    assert response.error


def test_validate_with_guard_exception():
    payload = _build_payload("text")
    with patch(
        "app.api.routes.guardrails.build_guard",
        side_effect=Exception("Invalid config"),
    ):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert isinstance(response, APIResponse)
    assert response.success is False
    assert response.data.safe_text is None
    assert response.error == "Invalid config"


def test_validate_with_guard_uses_fail_result_error_message():
    """Case 2: when guard returns no validated_output, the error message should
    be extracted from the first FailResult in the last iteration's validator logs."""
    mock_log = MagicMock()
    mock_log.validator_name = "some_validator"
    mock_log.validation_result = GRFailResult(error_message="specific validator error")

    mock_outputs = MagicMock()
    mock_outputs.validator_logs = [mock_log]

    mock_iteration = MagicMock()
    mock_iteration.outputs = mock_outputs

    mock_last = MagicMock()
    mock_last.iterations = [mock_iteration]

    mock_history = MagicMock()
    mock_history.last = mock_last

    class MockGuard:
        history = mock_history

        def validate(self, data):
            return MockResult(validated_output=None)

    payload = _build_payload("bad text")
    with patch(
        "app.api.routes.guardrails.build_guard", return_value=MockGuard()
    ), patch("app.api.routes.guardrails.add_validator_logs"):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.success is False
    assert response.error == "specific validator error"


def test_validate_with_guard_handles_empty_iterations():
    """Case 2: when guard history exists but iterations is empty, falls back
    to the default 'Validation failed' message without raising."""

    class MockGuard:
        class history:
            class last:
                iterations = []

        def validate(self, data):
            return MockResult(validated_output=None)

    payload = _build_payload("bad text")
    with patch(
        "app.api.routes.guardrails.build_guard",
        return_value=MockGuard(),
    ):
        response = _validate_with_guard(
            payload=payload,
            data=payload.input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.success is False
    assert response.error == "Validation failed"


def test_resolve_validator_configs_ban_list_from_id():
    ban_list_id = str(uuid4())
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[{"type": "ban_list", "ban_list_id": ban_list_id}],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.ban_list_crud.get") as mock_get:
        mock_get.return_value = MagicMock(banned_words=["foo", "bar"])
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    assert payload.validators[0].banned_words == ["foo", "bar"]
    mock_get.assert_called_once_with(
        mock_session,
        id=payload.validators[0].ban_list_id,
        organization_id=VALIDATOR_TEST_ORGANIZATION_ID,
        project_id=VALIDATOR_TEST_PROJECT_ID,
    )


def test_resolve_validator_configs_skips_ban_list_lookup_when_words_provided():
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[
            {"type": "ban_list", "ban_list_id": str(uuid4()), "banned_words": ["foo"]}
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.ban_list_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    mock_get.assert_not_called()


def test_resolve_validator_configs_topic_relevance_from_config_id():
    topic_relevance_id = str(uuid4())
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[
            {"type": "topic_relevance", "topic_relevance_config_id": topic_relevance_id}
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        mock_get.return_value = MagicMock(
            validator_name=LLMValidatorName.TopicRelevance,
            llm_prompt="Topic scope prompt text",
            prompt_schema_version=2,
        )
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    validator = payload.validators[0]
    assert validator.configuration == "Topic scope prompt text"
    assert validator.prompt_schema_version == 2
    mock_get.assert_called_once_with(
        session=mock_session,
        id=validator.topic_relevance_config_id,
        organization_id=VALIDATOR_TEST_ORGANIZATION_ID,
        project_id=VALIDATOR_TEST_PROJECT_ID,
    )


def test_resolve_validator_configs_skips_topic_relevance_lookup_when_no_config_id():
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[{"type": "topic_relevance"}],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    mock_get.assert_not_called()


def test_resolve_validator_configs_uses_inline_topic_relevance_without_lookup():
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[
            {
                "type": "topic_relevance",
                "configuration": "inline config",
            }
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    validator = payload.validators[0]
    assert validator.configuration == "inline config"
    mock_get.assert_not_called()


def test_resolve_validator_configs_answer_relevance_from_custom_prompt_id():
    custom_prompt_id = str(uuid4())
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="{}",
        validators=[
            {
                "type": "answer_relevance_custom_llm",
                "custom_prompt_id": custom_prompt_id,
            }
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        mock_get.return_value = MagicMock(
            validator_name=LLMValidatorName.AnswerRelevanceCustomLLM,
            llm_prompt="Q: {query}\nA: {answer}\nYES or NO.",
        )
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    validator = payload.validators[0]
    assert validator.prompt_template == "Q: {query}\nA: {answer}\nYES or NO."
    mock_get.assert_called_once_with(
        session=mock_session,
        id=validator.custom_prompt_id,
        organization_id=VALIDATOR_TEST_ORGANIZATION_ID,
        project_id=VALIDATOR_TEST_PROJECT_ID,
    )


def test_resolve_validator_configs_topic_relevance_llm_from_config_id():
    topic_relevance_id = str(uuid4())
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[
            {
                "type": "topic_relevance_llm",
                "topic_relevance_config_id": topic_relevance_id,
            }
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        mock_get.return_value = MagicMock(
            validator_name=LLMValidatorName.TopicRelevance,
            llm_prompt="Healthcare topic scope text",
            prompt_schema_version=3,
        )
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    validator = payload.validators[0]
    assert validator.configuration == "Healthcare topic scope text"
    assert validator.prompt_schema_version == 3
    mock_get.assert_called_once_with(
        session=mock_session,
        id=validator.topic_relevance_config_id,
        organization_id=VALIDATOR_TEST_ORGANIZATION_ID,
        project_id=VALIDATOR_TEST_PROJECT_ID,
    )


def test_resolve_validator_configs_skips_answer_relevance_lookup_when_no_prompt_id():
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="{}",
        validators=[{"type": "answer_relevance_custom_llm"}],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    mock_get.assert_not_called()


def test_resolve_validator_configs_skips_topic_relevance_llm_lookup_when_no_config_id():
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[{"type": "topic_relevance_llm"}],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    mock_get.assert_not_called()


def test_resolve_validator_configs_uses_inline_answer_relevance_prompt_without_lookup():
    inline_template = "Query: {query}\nAnswer: {answer}\nYES or NO."
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="{}",
        validators=[
            {
                "type": "answer_relevance_custom_llm",
                "prompt_template": inline_template,
            }
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    validator = payload.validators[0]
    assert validator.prompt_template == inline_template
    mock_get.assert_not_called()


def test_resolve_validator_configs_uses_inline_topic_relevance_llm_without_lookup():
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[
            {
                "type": "topic_relevance_llm",
                "configuration": "inline llm config",
            }
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    validator = payload.validators[0]
    assert validator.configuration == "inline llm config"
    mock_get.assert_not_called()


def _build_mock_guard_with_fail_result(validator_name: str, error_message: str):
    mock_log = MagicMock()
    mock_log.validator_name = validator_name
    mock_log.validation_result = GRFailResult(error_message=error_message)

    mock_outputs = MagicMock()
    mock_outputs.validator_logs = [mock_log]

    mock_iteration = MagicMock()
    mock_iteration.outputs = mock_outputs

    mock_last = MagicMock()
    mock_last.iterations = [mock_iteration]

    mock_history = MagicMock()
    mock_history.last = mock_last

    class MockGuard:
        history = mock_history

        def validate(self, data):
            return MockResult(validated_output=None)

    return MockGuard()


def test_slur_match_error_message_redacts_input():
    """Case 2: when the failing validator is uli_slur_match, the original input should
    be stripped from the error response."""
    unsafe_input = "this is some unsafe content"
    error_msg = f"Mentioned toxic words:\n\n- {unsafe_input}"

    with patch(
        "app.api.routes.guardrails.build_guard",
        return_value=_build_mock_guard_with_fail_result("uli_slur_match", error_msg),
    ), patch("app.api.routes.guardrails.add_validator_logs"):
        response = _validate_with_guard(
            payload=_build_payload(unsafe_input),
            data=unsafe_input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.success is False
    assert unsafe_input not in response.error


def test_all_validators_redact_input_from_error_message():
    """Case 2: input text should be stripped from the error message for any validator,
    not just uli_slur_match (everything after the first colon is dropped)."""
    input_text = "some input text"
    error_msg = f"Found banned word in: {input_text}"

    with patch(
        "app.api.routes.guardrails.build_guard",
        return_value=_build_mock_guard_with_fail_result("ban_list", error_msg),
    ), patch("app.api.routes.guardrails.add_validator_logs"):
        response = _validate_with_guard(
            payload=_build_payload(input_text),
            data=input_text,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.success is False
    assert input_text not in response.error


def test_validator_exception_redacts_input():
    """Case 3: when a validator exception message contains the input, the original
    input should be stripped from the error response (everything after the first colon is dropped).
    """
    unsafe_input = "this is some unsafe content"

    with patch(
        "app.api.routes.guardrails.build_guard",
        side_effect=Exception(
            f"Validation failed for field with errors: Mentioned toxic words:\n\n- {unsafe_input}"
        ),
    ):
        response = _validate_with_guard(
            payload=_build_payload(unsafe_input),
            data=unsafe_input,
            request_log_crud=mock_request_log_crud,
            request_log_id=mock_request_log_id,
            validator_log_crud=mock_validator_log_crud,
            auth=mock_auth,
        )

    assert response.success is False
    assert unsafe_input not in response.error


def test_resolve_validator_configs_rejects_topic_relevance_config_used_for_answer_relevance():
    """Passing an answer_relevance_custom_llm config ID to the topic_relevance validator
    must raise a 400 — validator_name mismatch."""
    config_id = str(uuid4())
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="test",
        validators=[
            {"type": "topic_relevance", "topic_relevance_config_id": config_id}
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        mock_get.return_value = MagicMock(
            id=config_id,
            validator_name=LLMValidatorName.AnswerRelevanceCustomLLM,
            llm_prompt="Q: {query}\nA: {answer}\nYES or NO.",
            prompt_schema_version=1,
        )
        with pytest.raises(HTTPException) as exc_info:
            _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    assert exc_info.value.status_code == 400
    assert "topic_relevance" in exc_info.value.detail


def test_resolve_validator_configs_rejects_topic_relevance_config_used_for_answer_relevance_prompt():
    """Passing a topic_relevance config ID to the answer_relevance_custom_llm validator
    must raise a 400 — validator_name mismatch."""
    config_id = str(uuid4())
    payload = GuardrailRequest(
        request_id=str(uuid4()),
        input="{}",
        validators=[
            {"type": "answer_relevance_custom_llm", "custom_prompt_id": config_id}
        ],
    )
    mock_session = MagicMock()

    with patch("app.api.routes.guardrails.llm_prompt_config_crud.get") as mock_get:
        mock_get.return_value = MagicMock(
            id=config_id,
            validator_name=LLMValidatorName.TopicRelevance,
            llm_prompt="A plain scope description.",
        )
        with pytest.raises(HTTPException) as exc_info:
            _resolve_validator_configs(payload, mock_session, auth=mock_auth)

    assert exc_info.value.status_code == 400
    assert "answer_relevance_custom_llm" in exc_info.value.detail


def test_erroring_validator_is_skipped_and_chain_continues():
    # Expired key: SKIPPED, text unchanged, next validator still runs.
    import httpx
    from guardrails import Guard

    from app.api.routes.guardrails import _summarize_validator_results
    from app.core.validators.lexical_slur import LexicalSlur
    from app.core.validators.topic_relevance_llm import TopicRelevanceLLM

    guard = Guard().use(
        TopicRelevanceLLM(system_prompt="Only cooking."),
        LexicalSlur(),
    )
    with patch(
        "app.core.validators.topic_relevance_llm._CLIENT.post",
        return_value=httpx.Response(401, text="Incorrect API key provided"),
    ):
        result = guard.validate("How do I bake bread?")

    assert result.validated_output == "How do I bake bread?"
    outcomes = [r.outcome for r in _summarize_validator_results(guard, None)]
    assert outcomes == ["SKIPPED", "PASS"]
    skipped = _summarize_validator_results(guard, None)[0]
    assert skipped.error == "Validator skipped: LLM call failed (HTTP 401)"


def test_user_text_never_reaches_logs(caplog):
    # Logs carry lengths only; the text lives in request_log / validator_log.
    secret = "My Aadhaar is 2345 6789 0123"
    step = SimpleNamespace(
        validator_name="pii_remover",
        validation_result=GRPassResult(),
        start_time=None,
        end_time=None,
        value_before_validation=secret,
        value_after_validation=secret,
    )
    outputs = SimpleNamespace(validator_logs=[step])
    last = SimpleNamespace(iterations=[SimpleNamespace(outputs=outputs)])

    class MockGuard:
        history = SimpleNamespace(last=last)

        def validate(self, data):
            return MockResult(validated_output=data)

    payload = _build_payload(secret)
    kwargs = {
        "payload": payload,
        "data": payload.input,
        "request_log_crud": mock_request_log_crud,
        "request_log_id": mock_request_log_id,
        "validator_log_crud": mock_validator_log_crud,
        "auth": mock_auth,
    }
    caplog.set_level(logging.INFO)
    with patch("app.api.routes.guardrails.build_guard", return_value=MockGuard()):
        _validate_with_guard(**kwargs)
    with patch(
        "app.api.routes.guardrails.build_guard",
        side_effect=Exception(f"boom: {secret}"),
    ):
        _validate_with_guard(**kwargs)

    # All four log lines fired, so the absence check below means something.
    for marker in ("input_len=28", "output_len=28", "step=1/1", "execution failed"):
        assert marker in caplog.text
    assert "2345 6789" not in caplog.text


def test_db_errors_never_carry_user_text():
    # DB errors are logged with logger.exception; without hide_parameters
    # their message includes the bound values, i.e. the user text.
    from app.core.db import engine

    assert engine.hide_parameters
