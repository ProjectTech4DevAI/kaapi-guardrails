from typing import Annotated, Any, Dict, Optional

from guardrails import OnFailAction
from guardrails.validators import FailResult, Validator
from pydantic import ConfigDict, PrivateAttr, StringConstraints
from sqlmodel import SQLModel

from app.core.enum import GuardrailOnFail, Stage, ValidatorType
from app.core.on_fail_actions import rephrase_query_on_fail

# OpenAI model ids only. litellm reads any other shape as a provider or a URL:
# "huggingface/https://host" POSTs the prompt and HF_TOKEN to that host.
LLMCallable = Annotated[
    str, StringConstraints(pattern=r"^(openai/)?[A-Za-z0-9._:-]+$", max_length=100)
]


class BaseValidatorConfig(SQLModel):
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    on_fail: GuardrailOnFail = GuardrailOnFail.Fix
    # Which text this validator is meant to check; recorded in ValidatorLog.
    stage: Optional[Stage] = None
    _validator_metadata: Optional[Dict[str, Any]] = PrivateAttr(default=None)

    def _on_fix(self, value: str, fail_result: FailResult):
        fix_value = fail_result.fix_value if fail_result else None
        if not fix_value:
            self._validator_metadata = {
                "reason": f"Empty string has been returned since the validation failed for: {self.type}"  # type: ignore[attr-defined]
            }
            return ""
        return fix_value

    def resolve_on_fail(self):
        if self.on_fail == GuardrailOnFail.Fix:
            return self._on_fix
        elif self.on_fail == GuardrailOnFail.Exception:
            return OnFailAction.EXCEPTION
        elif self.on_fail == GuardrailOnFail.Rephrase:
            include_reason = True
            if self.type == ValidatorType.LLMCritic.value:
                include_reason = False  # For LLM critic, we don't want to include the reason in the rephrase to avoid confusion

            return lambda value, fail_result: rephrase_query_on_fail(
                value, fail_result, include_reason=include_reason
            )

        raise ValueError(
            f"Invalid on_fail value: {self.on_fail}. "
            "Expected one of: exception, fix, rephrase."
        )

    def build(self) -> Validator:
        raise NotImplementedError(f"{self.__class__.__name__} must implement build()")
