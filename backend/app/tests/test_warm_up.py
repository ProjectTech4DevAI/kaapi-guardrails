from unittest.mock import patch

import pytest

from app import main


@pytest.mark.parametrize("environment", ["development", "staging", "production"])
def test_warm_up_loads_default_models(environment):
    with (
        patch.object(main.settings, "ENVIRONMENT", environment),
        patch.object(main, "ContentSafety") as content_safety,
        patch.object(main, "PIIRemover") as pii_remover,
    ):
        main.warm_up_models()

    content_safety.assert_called_once_with()
    pii_remover.assert_called_once_with()


def test_warm_up_skipped_in_testing():
    with (
        patch.object(main.settings, "ENVIRONMENT", "testing"),
        patch.object(main, "ContentSafety") as content_safety,
        patch.object(main, "PIIRemover") as pii_remover,
    ):
        main.warm_up_models()

    content_safety.assert_not_called()
    pii_remover.assert_not_called()


def test_warm_up_failure_does_not_raise():
    with (
        patch.object(main.settings, "ENVIRONMENT", "production"),
        patch.object(main, "ContentSafety", side_effect=OSError("model missing")),
        patch.object(main, "PIIRemover") as pii_remover,
    ):
        main.warm_up_models()

    pii_remover.assert_not_called()
