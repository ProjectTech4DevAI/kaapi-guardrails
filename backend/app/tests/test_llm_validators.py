from unittest.mock import patch

import pytest
from guardrails.validators import FailResult

from app.core.validators.config.answer_relevance_custom_llm_safety_validator_config import (
    AnswerRelevanceCustomLLMSafetyValidatorConfig,
)
from app.core.validators.config.topic_relevance_safety_validator_config import (
    TopicRelevanceSafetyValidatorConfig,
)
from app.core.validators.config.topic_relevance_llm_safety_validator_config import (
    TopicRelevanceLLMSafetyValidatorConfig,
)
from app.core.validators.config.llm_critic_safety_validator_config import (
    LLMCriticSafetyValidatorConfig,
)
from app.api.routes.guardrails import _normalize_llm_critic_error

_SAMPLE_TOPIC_CONFIG = dict(
    type="topic_relevance",
    configuration="Only answer about cooking.",
    llm_callable="gpt-6-luna",
)

_TOPIC_RELEVANCE_SETTINGS_PATH = (
    "app.core.validators.config.topic_relevance_safety_validator_config.settings"
)


def test_topic_relevance_build_raises_when_openai_key_missing():
    config = TopicRelevanceSafetyValidatorConfig(**_SAMPLE_TOPIC_CONFIG)

    with patch(_TOPIC_RELEVANCE_SETTINGS_PATH) as mock_settings:
        mock_settings.OPENAI_API_KEY = None

        with pytest.raises(ValueError) as exc:
            config.build()

    assert "OPENAI_API_KEY" in str(exc.value)
    assert "not configured" in str(exc.value)


def test_topic_relevance_build_proceeds_when_openai_key_present():
    config = TopicRelevanceSafetyValidatorConfig(**_SAMPLE_TOPIC_CONFIG)

    with patch(_TOPIC_RELEVANCE_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config.topic_relevance_safety_validator_config.TopicRelevance"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    mock_validator.assert_called_once()


def test_topic_relevance_blank_config_returns_fail_result():
    config = TopicRelevanceSafetyValidatorConfig(
        **{**_SAMPLE_TOPIC_CONFIG, "configuration": None}
    )

    with patch(_TOPIC_RELEVANCE_SETTINGS_PATH) as mock_settings:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        validator = config.build()

    result = validator._validate("some input")
    assert isinstance(result, FailResult)
    assert "blank" in result.error_message


_SAMPLE_LLM_TOPIC_CONFIG = dict(
    type="topic_relevance_llm",
    configuration="Only answer about cooking.",
    llm_callable="gpt-6-luna",
)

_TOPIC_RELEVANCE_LLM_SETTINGS_PATH = (
    "app.core.validators.config.topic_relevance_llm_safety_validator_config.settings"
)


def test_topic_relevance_llm_build_raises_when_openai_key_missing():
    config = TopicRelevanceLLMSafetyValidatorConfig(**_SAMPLE_LLM_TOPIC_CONFIG)

    with patch(_TOPIC_RELEVANCE_LLM_SETTINGS_PATH) as mock_settings:
        mock_settings.OPENAI_API_KEY = None

        with pytest.raises(ValueError) as exc:
            config.build()

    assert "OPENAI_API_KEY" in str(exc.value)
    assert "not configured" in str(exc.value)


def test_topic_relevance_llm_build_proceeds_when_openai_key_present():
    config = TopicRelevanceLLMSafetyValidatorConfig(**_SAMPLE_LLM_TOPIC_CONFIG)

    with patch(_TOPIC_RELEVANCE_LLM_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config.topic_relevance_llm_safety_validator_config.TopicRelevanceLLM"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    mock_validator.assert_called_once()


def test_topic_relevance_llm_blank_config_returns_fail_result():
    config = TopicRelevanceLLMSafetyValidatorConfig(
        **{**_SAMPLE_LLM_TOPIC_CONFIG, "configuration": None}
    )

    with patch(_TOPIC_RELEVANCE_LLM_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.llm_utils.get_supported_openai_params",
        return_value=[],
    ):
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        validator = config.build()

    result = validator._validate("some input")
    assert isinstance(result, FailResult)
    assert "blank" in result.error_message


def test_topic_relevance_llm_default_threshold_is_2():
    config = TopicRelevanceLLMSafetyValidatorConfig(**_SAMPLE_LLM_TOPIC_CONFIG)
    assert config.threshold == 2


def test_topic_relevance_llm_custom_threshold_forwarded_to_validator():
    config = TopicRelevanceLLMSafetyValidatorConfig(
        **{**_SAMPLE_LLM_TOPIC_CONFIG, "threshold": 3}
    )

    with patch(_TOPIC_RELEVANCE_LLM_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config.topic_relevance_llm_safety_validator_config.TopicRelevanceLLM"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    call_kwargs = mock_validator.call_args[1]
    assert call_kwargs["threshold"] == 3


_SAMPLE_CONFIG = dict(
    type="llm_critic",
    metrics={
        "quality": {"description": "Is the response high quality?", "threshold": 2}
    },
    max_score=3,
    llm_callable="gpt-6-luna",
)


def test_llm_critic_build_raises_when_openai_key_missing():
    config = LLMCriticSafetyValidatorConfig(**_SAMPLE_CONFIG)

    with patch(
        "app.core.validators.config.llm_critic_safety_validator_config.settings"
    ) as mock_settings:
        mock_settings.OPENAI_API_KEY = None

        with pytest.raises(ValueError) as exc:
            config.build()

    assert "OPENAI_API_KEY" in str(exc.value)
    assert "not configured" in str(exc.value)


def test_llm_critic_build_proceeds_when_openai_key_present():
    config = LLMCriticSafetyValidatorConfig(**_SAMPLE_CONFIG)

    with patch(
        "app.core.validators.config.llm_critic_safety_validator_config.settings"
    ) as mock_settings, patch(
        "app.core.validators.config.llm_critic_safety_validator_config.LLMCritic"
    ) as mock_llm_critic:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    mock_llm_critic.assert_called_once()


def test__normalize_llm_critic_error_maps_failed_metrics():
    raw = "The response failed the following metrics: ['quality']."
    result = _normalize_llm_critic_error(raw)
    assert result == "The query did not meet the required quality criteria."


def test__normalize_llm_critic_error_maps_missing_invalid_metrics():
    raw = "The response is missing or has invalid evaluations for the following metrics: ['quality']."
    result = _normalize_llm_critic_error(raw)
    assert result == "The query did not meet the required quality criteria."


def test__normalize_llm_critic_error_passes_through_unknown_messages():
    raw = "Some other validator error."
    assert _normalize_llm_critic_error(raw) == raw


# ---------------------------------------------------------------------------
# AnswerRelevanceCustomLLMSafetyValidatorConfig
# ---------------------------------------------------------------------------

_ANSWER_RELEVANCE_SETTINGS_PATH = (
    "app.core.validators.config"
    ".answer_relevance_custom_llm_safety_validator_config.settings"
)

_SAMPLE_ANSWER_RELEVANCE_CONFIG = dict(type="answer_relevance_custom_llm")


def test_answer_relevance_build_raises_when_openai_key_missing():
    config = AnswerRelevanceCustomLLMSafetyValidatorConfig(
        **_SAMPLE_ANSWER_RELEVANCE_CONFIG
    )

    with patch(_ANSWER_RELEVANCE_SETTINGS_PATH) as mock_settings:
        mock_settings.OPENAI_API_KEY = None

        with pytest.raises(ValueError) as exc:
            config.build()

    assert "OPENAI_API_KEY" in str(exc.value)
    assert "not configured" in str(exc.value)


def test_answer_relevance_build_proceeds_when_openai_key_present():
    config = AnswerRelevanceCustomLLMSafetyValidatorConfig(
        **_SAMPLE_ANSWER_RELEVANCE_CONFIG
    )

    with patch(_ANSWER_RELEVANCE_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config"
        ".answer_relevance_custom_llm_safety_validator_config.AnswerRelevanceCustomLLM"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    mock_validator.assert_called_once()


def test_answer_relevance_build_uses_default_prompt_when_none():
    config = AnswerRelevanceCustomLLMSafetyValidatorConfig(
        **_SAMPLE_ANSWER_RELEVANCE_CONFIG
    )

    with patch(_ANSWER_RELEVANCE_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config"
        ".answer_relevance_custom_llm_safety_validator_config.AnswerRelevanceCustomLLM"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    _, kwargs = mock_validator.call_args
    assert "prompt_template" not in kwargs


def test_answer_relevance_build_passes_inline_prompt_template():
    custom = "Q: {query}\nA: {answer}\nYES or NO."
    config = AnswerRelevanceCustomLLMSafetyValidatorConfig(
        **{**_SAMPLE_ANSWER_RELEVANCE_CONFIG, "prompt_template": custom}
    )

    with patch(_ANSWER_RELEVANCE_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config"
        ".answer_relevance_custom_llm_safety_validator_config.AnswerRelevanceCustomLLM"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    _, kwargs = mock_validator.call_args
    assert kwargs["prompt_template"] == custom


def test_answer_relevance_build_passes_llm_callable():
    config = AnswerRelevanceCustomLLMSafetyValidatorConfig(
        **{**_SAMPLE_ANSWER_RELEVANCE_CONFIG, "llm_callable": "openai/gpt-6-luna"}
    )

    with patch(_ANSWER_RELEVANCE_SETTINGS_PATH) as mock_settings, patch(
        "app.core.validators.config"
        ".answer_relevance_custom_llm_safety_validator_config.AnswerRelevanceCustomLLM"
    ) as mock_validator:
        mock_settings.OPENAI_API_KEY = "sk-test-key"
        config.build()

    _, kwargs = mock_validator.call_args
    assert kwargs["llm_callable"] == "openai/gpt-6-luna"


def test_traced_completion_maps_params_for_gpt6():
    from app.core.validators.llm_utils import traced_completion

    with patch("app.core.validators.llm_utils.completion") as mock_completion:
        traced_completion(
            model="gpt-6-luna", messages=[], max_tokens=512, reasoning_effort="medium"
        )

    kwargs = mock_completion.call_args.kwargs
    assert "max_tokens" not in kwargs
    assert kwargs["max_completion_tokens"] == 512
    assert kwargs["allowed_openai_params"] == ["reasoning_effort"]


# ---------------------------------------------------------------------------
# llm_callable: OpenAI model ids only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", ["gpt-6-luna", "openai/gpt-6-luna"])
def test_llm_callable_accepts_openai_model_ids(model):
    config = TopicRelevanceLLMSafetyValidatorConfig(
        type="topic_relevance_llm", llm_callable=model
    )
    assert config.llm_callable == model


@pytest.mark.parametrize(
    "model",
    [
        "huggingface/https://attacker.example",
        "http://169.254.169.254/latest",
        "huggingface/together/some-model",
        "",
    ],
)
def test_llm_callable_rejects_urls_and_other_providers(model):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        TopicRelevanceLLMSafetyValidatorConfig(
            type="topic_relevance_llm", llm_callable=model
        )
    with pytest.raises(ValidationError):
        TopicRelevanceSafetyValidatorConfig(type="topic_relevance", llm_callable=model)
    with pytest.raises(ValidationError):
        LLMCriticSafetyValidatorConfig(
            type="llm_critic", metrics={}, max_score=1, llm_callable=model
        )
    with pytest.raises(ValidationError):
        AnswerRelevanceCustomLLMSafetyValidatorConfig(
            type="answer_relevance_custom_llm", llm_callable=model
        )
