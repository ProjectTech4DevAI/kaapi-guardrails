from unittest.mock import patch

import pytest
from guardrails import OnFailAction
from pydantic import ValidationError

from app.core.validators.config.nsfw_text_safety_validator_config import (
    NSFWTextSafetyValidatorConfig,
)

_NSFW_PATCH = "app.core.validators.config.nsfw_text_safety_validator_config.NSFWText"


# ---------------------------------------------------------------------------
# NSFWText
# ---------------------------------------------------------------------------


class TestNSFWTextSafetyValidatorConfig:
    def test_build_with_defaults(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text")

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        mock_validator.assert_called_once()
        _, kwargs = mock_validator.call_args
        assert kwargs["threshold"] == 0.8
        assert kwargs["validation_method"] == "sentence"
        assert kwargs["device"] == "cpu"
        assert kwargs["model_name"] == "michellejieli/NSFW_text_classifier"

    def test_build_with_custom_params(self):
        config = NSFWTextSafetyValidatorConfig(
            type="nsfw_text",
            threshold=0.6,
            validation_method="full",
            device="cuda",
            model_name="custom/model",
        )

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert kwargs["threshold"] == 0.6
        assert kwargs["validation_method"] == "full"
        assert kwargs["device"] == "cuda"
        assert kwargs["model_name"] == "custom/model"

    def test_build_with_threshold_at_zero(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", threshold=0.0)

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert kwargs["threshold"] == 0.0

    def test_build_with_threshold_at_one(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", threshold=1.0)

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert kwargs["threshold"] == 1.0

    def test_build_with_device_none(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", device=None)

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert kwargs["device"] is None

    def test_build_with_model_name_none(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", model_name=None)

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert kwargs["model_name"] is None

    def test_build_returns_validator_instance(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text")

        with patch(_NSFW_PATCH) as mock_validator:
            result = config.build()

        assert result == mock_validator.return_value

    def test_on_fail_fix_resolves_to_callable(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", on_fail="fix")

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert callable(kwargs["on_fail"])

    def test_on_fix_sets_validator_metadata_when_fix_value_empty(self):
        from unittest.mock import MagicMock
        from guardrails.validators import FailResult

        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", on_fail="fix")
        fail_result = MagicMock(spec=FailResult)
        fail_result.fix_value = ""

        config._on_fix("some input", fail_result)

        assert config._validator_metadata == {
            "reason": "Empty string has been returned since the validation failed for: nsfw_text"
        }

    def test_on_fix_does_not_set_metadata_when_fix_value_present(self):
        from unittest.mock import MagicMock
        from guardrails.validators import FailResult

        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", on_fail="fix")
        fail_result = MagicMock(spec=FailResult)
        fail_result.fix_value = "clean text"

        config._on_fix("some input", fail_result)

        assert config._validator_metadata is None

    def test_on_fail_exception_resolves_to_exception_action(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", on_fail="exception")

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert kwargs["on_fail"] == OnFailAction.EXCEPTION

    def test_on_fail_rephrase_resolves_to_callable(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text", on_fail="rephrase")

        with patch(_NSFW_PATCH) as mock_validator:
            config.build()

        _, kwargs = mock_validator.call_args
        assert callable(kwargs["on_fail"])

    def test_invalid_on_fail_raises(self):
        config = NSFWTextSafetyValidatorConfig(type="nsfw_text")
        config.on_fail = "not_a_valid_action"  # type: ignore[assignment]

        with patch(_NSFW_PATCH):
            with pytest.raises(ValueError, match="Invalid on_fail"):
                config.build()

    def test_wrong_type_literal_rejected(self):
        with pytest.raises(ValidationError):
            NSFWTextSafetyValidatorConfig(type="toxic_language")

    def test_extra_fields_rejected(self):
        with pytest.raises(ValidationError):
            NSFWTextSafetyValidatorConfig(type="nsfw_text", unknown_field="value")

    def test_threshold_must_be_numeric(self):
        with pytest.raises(ValidationError):
            NSFWTextSafetyValidatorConfig(type="nsfw_text", threshold="high")  # type: ignore[arg-type]
