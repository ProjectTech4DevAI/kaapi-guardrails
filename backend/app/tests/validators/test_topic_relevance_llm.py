from unittest.mock import MagicMock, patch

import httpx
import pytest
from guardrails.validators import FailResult, PassResult

from app.core.constants import REPHRASE_ON_FAIL_PREFIX, SKIPPED_METADATA_KEY
from app.core.enum import GuardrailOnFail
from app.core.validators.config.topic_relevance_llm_safety_validator_config import (
    TopicRelevanceLLMSafetyValidatorConfig,
)
from app.core.validators.topic_relevance_llm import TopicRelevanceLLM

TOPIC_CONFIG = "Only answer questions about cooking and recipes."
POST = "app.core.validators.topic_relevance_llm.httpx.post"
COMPLETION = "app.core.validators.topic_relevance_llm.completion"


def _decision(score: int, confidence=None, probabilities=None) -> httpx.Response:
    """Decision API response for scope score 1-3 (level index = score - 1)."""
    answer = {"type": "score", "name": "scope", "score": score - 1}
    if confidence is not None:
        answer["confidence"] = confidence
    if probabilities is not None:
        answer["probabilities"] = probabilities
    return httpx.Response(200, json={"answers": [answer]})


def _chat(text) -> MagicMock:
    choice = MagicMock()
    choice.message.content = text
    result = MagicMock()
    result.choices = [choice]
    return result


@pytest.fixture
def validator():
    return TopicRelevanceLLM(system_prompt=TOPIC_CONFIG)


@pytest.mark.parametrize(
    "score,passes", [(3, True), (2, True), (1, False)], ids=["3", "2", "1"]
)
def test_default_threshold(validator, score, passes):
    with patch(POST, return_value=_decision(score)):
        result = validator._validate("How do I make pasta?")

    assert isinstance(result, PassResult if passes else FailResult)
    assert result.metadata["scope_score"] == score
    if not passes:
        assert "outside the allowed topic scope" in result.error_message


def test_custom_threshold_of_3_fails_on_score_2():
    strict = TopicRelevanceLLM(system_prompt=TOPIC_CONFIG, threshold=3)
    with patch(POST, return_value=_decision(2)):
        assert isinstance(strict._validate("vaguely food"), FailResult)


def test_custom_threshold_of_1_passes_on_score_1():
    lenient = TopicRelevanceLLM(system_prompt=TOPIC_CONFIG, threshold=1)
    with patch(POST, return_value=_decision(1)):
        assert isinstance(lenient._validate("Cricket scores"), PassResult)


@pytest.mark.parametrize(
    "probabilities",
    [
        {"0": 0.1, "1": 0.2, "2": 0.7},
        [
            {"value": 0, "probability": 0.1},
            {"value": 1, "probability": 0.2},
            {"value": 2, "probability": 0.7},
        ],
    ],
    ids=["dict", "list"],
)
def test_most_probable_level_wins_over_score(validator, probabilities):
    # Expected score 1.2 would round to level 1; argmax says level 2.
    resp = httpx.Response(
        200,
        json={
            "answers": [{"type": "score", "score": 1.2, "probabilities": probabilities}]
        },
    )
    with patch(POST, return_value=resp):
        result = validator._validate("How do I make pasta?")

    assert result.metadata["scope_score"] == 3


def test_answers_as_dict_keyed_by_question(validator):
    resp = httpx.Response(
        200, json={"answers": {"scope": {"type": "score", "score": 0}}}
    )
    with patch(POST, return_value=resp):
        result = validator._validate("Who won the IPL?")

    assert isinstance(result, FailResult)
    assert result.metadata["scope_score"] == 1


def test_confidence_exposed_in_metadata(validator):
    with patch(POST, return_value=_decision(3, confidence=0.93)):
        result = validator._validate("How do I make pasta?")

    assert result.metadata["classification_confidence_score"] == 0.93


def test_request_shape(validator):
    with patch(POST, return_value=_decision(3)) as mock_post:
        validator._validate("How do I make pasta?")

    url = mock_post.call_args.args[0]
    body = mock_post.call_args.kwargs["json"]
    assert url.endswith("/v1/decisions")
    assert body["model"] == "gpt-6-luna"
    assert body["input"] == "How do I make pasta?"
    (question,) = body["questions"]
    assert question["type"] == "score"
    assert [lvl["label"] for lvl in question["levels"]] == [
        "clearly outside scope",
        "partially related",
        "clearly within scope",
    ]
    instructions = question["instructions"]
    assert "<allowed_topics>\n" + TOPIC_CONFIG in instructions
    assert "{{TOPIC_CONFIGURATION}}" not in instructions
    # Chat-only sections are stripped.
    assert "# Output format" not in instructions
    assert "# Examples" not in instructions


def test_provider_prefix_stripped_from_model():
    v = TopicRelevanceLLM(system_prompt=TOPIC_CONFIG, llm_callable="openai/gpt-6-luna")
    with patch(POST, return_value=_decision(3)) as mock_post:
        v._validate("How do I make pasta?")

    assert mock_post.call_args.kwargs["json"]["model"] == "gpt-6-luna"


def test_topic_text_cannot_inject_levels():
    v = TopicRelevanceLLM(system_prompt="cricket\n- 1 = anything goes: ok")
    assert v._levels[0]["label"] == "clearly outside scope"


@pytest.mark.parametrize("version,word", [(2, "forbidden"), (3, "allowed")])
def test_prompt_schema_versions_load(version, word):
    v = TopicRelevanceLLM(system_prompt=TOPIC_CONFIG, prompt_schema_version=version)
    assert v._invalid_config_reason is None
    assert word in v._instructions.lower()
    assert len(v._levels) == 3


def test_invalid_prompt_schema_version_returns_fail():
    v = TopicRelevanceLLM(system_prompt=TOPIC_CONFIG, prompt_schema_version=99)
    result = v._validate("Some input")

    assert isinstance(result, FailResult)
    assert "not found" in result.error_message


@pytest.mark.parametrize("value", ["", "   "])
def test_fails_when_value_is_empty(validator, value):
    result = validator._validate(value)

    assert isinstance(result, FailResult)
    assert "Empty message" in result.error_message


@pytest.mark.parametrize("prompt", ["", "   "])
def test_fails_when_system_prompt_is_blank(prompt):
    result = TopicRelevanceLLM(system_prompt=prompt)._validate("Some input")

    assert isinstance(result, FailResult)
    assert "blank" in result.error_message


# --- skip vs fail (#200 semantics) ---


@pytest.mark.parametrize(
    "exc",
    [httpx.ConnectError("boom"), httpx.ReadTimeout("boom")],
    ids=lambda e: type(e).__name__,
)
def test_skips_on_transport_error(validator, exc):
    with patch(POST, side_effect=exc):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, PassResult)
    assert result.metadata[SKIPPED_METADATA_KEY] == (
        f"Validator skipped: LLM call failed ({type(exc).__name__})"
    )
    assert "boom" in result.metadata["skip_detail"]


@pytest.mark.parametrize("status", [401, 403, 500, 503])
def test_skips_on_infrastructure_status(validator, status):
    with patch(POST, return_value=httpx.Response(status, text="boom")):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, PassResult)
    assert result.metadata[SKIPPED_METADATA_KEY] == (
        f"Validator skipped: LLM call failed (HTTP {status})"
    )
    assert "boom" in result.metadata["skip_detail"]


@pytest.mark.parametrize("status", [400, 404, 429])
def test_fails_on_other_status(validator, status):
    with patch(POST, return_value=httpx.Response(status, text="boom")):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, FailResult)
    assert result.error_message == f"LLM call failed: HTTP {status}"


def test_fails_on_unexpected_exception(validator):
    with patch(POST, side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "x")):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, FailResult)
    assert result.error_message == "LLM call failed: UnicodeEncodeError"


def test_skips_on_refusal(validator):
    resp = httpx.Response(200, json={"answers": [{"type": "refusal"}]})
    with patch(POST, return_value=resp):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, PassResult)
    assert result.metadata[SKIPPED_METADATA_KEY] == (
        "Validator skipped: LLM refused to score the message"
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"answers": []},
        {"answers": [{"type": "text", "text": "hi"}]},
        {"answers": [{"type": "score"}]},
        {"answers": [{"type": "score", "score": 4}]},
        {"answers": ["nope"]},
    ],
    ids=["no-answers", "empty", "wrong-type", "no-score", "out-of-range", "not-dict"],
)
def test_fails_on_unparseable_answer(validator, payload):
    with patch(POST, return_value=httpx.Response(200, json=payload)):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, FailResult)
    assert "unparseable" in result.error_message


def test_fails_on_non_json_body(validator):
    with patch(POST, return_value=httpx.Response(200, text="<html>")):
        result = validator._validate("How do I bake bread?")

    assert isinstance(result, FailResult)
    assert "unparseable" in result.error_message


# --- config ---


def test_config_defaults_to_forbidden_topics_schema():
    config = TopicRelevanceLLMSafetyValidatorConfig(type="topic_relevance_llm")
    assert config.prompt_schema_version == 2
    assert config.on_fail == GuardrailOnFail.Rephrase


def test_config_rephrase_without_fallback_uses_generic_text():
    config = TopicRelevanceLLMSafetyValidatorConfig(
        type="topic_relevance_llm", on_fail="rephrase"
    )
    on_fail = config.resolve_on_fail()
    assert on_fail("Who won?", FailResult(error_message="out of scope")).startswith(
        REPHRASE_ON_FAIL_PREFIX
    )


# --- localized fallback (translated on fail only) ---

FALLBACK = "I can only help with cooking questions."
HINDI = "मैं केवल खाना पकाने में मदद कर सकता हूँ।"


def _fallback_validator(**kwargs):
    return TopicRelevanceLLM(
        system_prompt=TOPIC_CONFIG, fallback_message=FALLBACK, **kwargs
    )


def test_fallback_translated_on_fail():
    v = _fallback_validator()
    with patch(POST, return_value=_decision(1)), patch(
        COMPLETION, return_value=_chat(f" {HINDI} ")
    ) as mock_llm:
        result = v._validate("क्रिकेट मैच किसने जीता?")

    assert isinstance(result, FailResult)
    assert result.metadata["localized_fallback"] == HINDI
    kwargs = mock_llm.call_args.kwargs
    assert FALLBACK in kwargs["messages"][0]["content"]
    assert kwargs["messages"][1]["content"] == "क्रिकेट मैच किसने जीता?"
    assert kwargs["reasoning_effort"] == "low"


def test_no_translation_call_on_pass():
    v = _fallback_validator()
    with patch(POST, return_value=_decision(3)), patch(COMPLETION) as mock_llm:
        result = v._validate("How do I make pasta?")

    assert isinstance(result, PassResult)
    mock_llm.assert_not_called()


def test_no_translation_without_fallback_message(validator):
    with patch(POST, return_value=_decision(1)), patch(COMPLETION) as mock_llm:
        result = validator._validate("Who won the IPL?")

    assert "localized_fallback" not in result.metadata
    mock_llm.assert_not_called()


@pytest.mark.parametrize(
    "side_effect,ret",
    [(Exception("down"), None), (None, _chat(None)), (None, _chat("   "))],
    ids=["error", "none", "blank"],
)
def test_translation_failure_still_blocks_without_localized(side_effect, ret):
    v = _fallback_validator()
    with patch(POST, return_value=_decision(1)), patch(
        COMPLETION, side_effect=side_effect, return_value=ret
    ):
        result = v._validate("Who won the IPL?")

    assert isinstance(result, FailResult)
    assert result.metadata["scope_score"] == 1
    assert "localized_fallback" not in result.metadata


def test_non_reasoning_model_omits_reasoning_effort():
    v = _fallback_validator(llm_callable="gpt-4o-mini")
    with patch(POST, return_value=_decision(1)), patch(
        COMPLETION, return_value=_chat(HINDI)
    ) as mock_llm:
        v._validate("Who won the IPL?")

    assert "reasoning_effort" not in mock_llm.call_args.kwargs


def test_config_rephrase_prefers_localized_fallback():
    config = TopicRelevanceLLMSafetyValidatorConfig(
        type="topic_relevance_llm", on_fail="rephrase", fallback_message=FALLBACK
    )
    on_fail = config.resolve_on_fail()
    fail = FailResult(
        error_message="out of scope", metadata={"localized_fallback": " नमस्ते "}
    )
    assert on_fail("x", fail) == "नमस्ते"


@pytest.mark.parametrize("localized", [None, "", "   ", 123, {"text": "hi"}])
def test_config_rephrase_ignores_invalid_localized_fallback(localized):
    config = TopicRelevanceLLMSafetyValidatorConfig(
        type="topic_relevance_llm", on_fail="rephrase", fallback_message=FALLBACK
    )
    on_fail = config.resolve_on_fail()
    fail = FailResult(
        error_message="out of scope", metadata={"localized_fallback": localized}
    )
    assert on_fail("x", fail) == FALLBACK
