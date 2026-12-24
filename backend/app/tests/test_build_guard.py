import pytest
from unittest.mock import Mock, patch

from app.core.guardrail_controller import build_guard


def test_build_guard_with_validators():
    # mock validator instances returned by .build()
    v1 = Mock(name="validator1")
    v2 = Mock(name="validator2")

    # mock validator config objects
    cfg1 = Mock()
    cfg1.build.return_value = v1

    cfg2 = Mock()
    cfg2.build.return_value = v2

    mock_guard = Mock()

    with patch(
        "app.core.guardrail_controller.Guard",
        return_value=mock_guard,
    ) as GuardMock:
        result = build_guard([cfg1, cfg2])

    # .build() called on each config
    cfg1.build.assert_called_once()
    cfg2.build.assert_called_once()

    # Guard instantiated
    GuardMock.assert_called_once()

    # use called with correct validators
    mock_guard.use.assert_called_once_with(v1, v2)

    # return value is whatever Guard().use returns
    assert result == mock_guard.use.return_value


def test_build_guard_with_no_validators():
    mock_guard = Mock()

    with patch(
        "app.core.guardrail_controller.Guard",
        return_value=mock_guard,
    ):
        result = build_guard([])

    mock_guard.use.assert_called_once_with()
    assert result == mock_guard.use.return_value


def test_build_guard_build_failure_propagates():
    cfg = Mock()
    cfg.build.side_effect = RuntimeError("invalid config")

    with patch("app.core.guardrail_controller.Guard"):
        with pytest.raises(RuntimeError, match="invalid config"):
            build_guard([cfg])


def test_build_guard_use_failure():
    cfg = Mock()
    cfg.build.return_value = Mock()

    mock_guard = Mock()
    mock_guard.use.side_effect = RuntimeError("guard failure")

    with patch(
        "app.core.guardrail_controller.Guard",
        return_value=mock_guard,
    ):
        with pytest.raises(RuntimeError, match="guard failure"):
            build_guard([cfg])


# ---------------------------------------------------------------------------
# Request size limits
# ---------------------------------------------------------------------------


def test_guardrail_request_rejects_oversized_input_and_validator_list():
    from pydantic import ValidationError

    from app.schemas.guardrail_config import (
        MAX_TEXT_LENGTH,
        MAX_VALIDATORS,
        GuardrailRequest,
    )

    slur = {"type": "uli_slur_match"}
    ok = GuardrailRequest(
        request_id="r", input="a" * MAX_TEXT_LENGTH, validators=[slur] * MAX_VALIDATORS
    )
    assert len(ok.validators) == MAX_VALIDATORS

    with pytest.raises(ValidationError):
        GuardrailRequest(
            request_id="r", input="a" * (MAX_TEXT_LENGTH + 1), validators=[slur]
        )
    with pytest.raises(ValidationError):
        GuardrailRequest(
            request_id="r",
            input="a",
            output="a" * (MAX_TEXT_LENGTH + 1),
            validators=[slur],
        )
    with pytest.raises(ValidationError):
        GuardrailRequest(
            request_id="r", input="a", validators=[slur] * (MAX_VALIDATORS + 1)
        )


def test_inline_banned_words_share_the_stored_list_limits():
    from pydantic import ValidationError

    from app.core.validators.config.ban_list_safety_validator_config import (
        BanListSafetyValidatorConfig,
    )
    from app.schemas.ban_list import MAX_BANNED_WORD_LENGTH, MAX_BANNED_WORDS_ITEMS

    with pytest.raises(ValidationError):
        BanListSafetyValidatorConfig(
            type="ban_list", banned_words=["x"] * (MAX_BANNED_WORDS_ITEMS + 1)
        )
    with pytest.raises(ValidationError):
        BanListSafetyValidatorConfig(
            type="ban_list", banned_words=["x" * (MAX_BANNED_WORD_LENGTH + 1)]
        )


# ---------------------------------------------------------------------------
# Pinned Hugging Face model revisions
# ---------------------------------------------------------------------------


def test_dockerfile_bakes_the_pinned_model_revisions():
    from pathlib import Path

    from app.core.constants import HF_MODEL_REVISIONS
    from app.core.validators.content_safety import DEFAULT_MODEL_NAME
    from app.core.validators.pii_remover import DEFAULT_TRANSFORMERS_MODEL

    assert {DEFAULT_MODEL_NAME, DEFAULT_TRANSFORMERS_MODEL} <= set(HF_MODEL_REVISIONS)

    dockerfile = (Path(__file__).parents[2] / "Dockerfile").read_text()
    for model, revision in HF_MODEL_REVISIONS.items():
        # tokenizer + model, each pinned to the commit the app loads
        assert dockerfile.count(f"'{model}', revision='{revision}'") == 2
    assert "ENV HF_HUB_OFFLINE=1" in dockerfile
