from typing import Literal
from uuid import UUID

from app.core.config import settings
from app.core.enum import Stage
from app.core.validators.answer_relevance_custom_llm import AnswerRelevanceCustomLLM
from app.core.validators.config.base_validator_config import (
    BaseValidatorConfig,
    LLMCallable,
)


class AnswerRelevanceCustomLLMSafetyValidatorConfig(BaseValidatorConfig):
    type: Literal["answer_relevance_custom_llm"]
    # This validator judges the LLM's answer, so it checks the output stage.
    stage: Stage | None = Stage.Output
    llm_callable: LLMCallable = settings.ANSWER_RELEVANCE_LLM_MODEL
    # Inline prompt template with {query} and {answer} placeholders.
    # If None, the validator uses its built-in default.
    prompt_template: str | None = None
    # Reference to a stored custom prompt; resolved to prompt_template before build().
    custom_prompt_id: UUID | None = None
    # Set by _resolve_validator_configs from payload.input / payload.output before build().
    input: str = ""
    output: str = ""

    def build(self):
        if not settings.OPENAI_API_KEY:
            raise ValueError(
                "OPENAI_API_KEY is not configured. "
                "Answer relevance validation requires an OpenAI API key."
            )
        kwargs = {
            "llm_callable": self.llm_callable,
            "input": self.input,
            "output": self.output,
            "on_fail": self.resolve_on_fail(),
        }
        if self.prompt_template:
            kwargs["prompt_template"] = self.prompt_template
        return AnswerRelevanceCustomLLM(**kwargs)
