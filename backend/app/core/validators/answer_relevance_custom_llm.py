from __future__ import annotations

from collections.abc import Callable
from string import Formatter

from guardrails import OnFailAction
from guardrails.validators import (
    FailResult,
    PassResult,
    ValidationResult,
    Validator,
    register_validator,
)
from app.core.config import settings
from app.core.constants import (
    ANSWER_RELEVANCE_EMPTY_FIELDS_ERROR,
    ANSWER_RELEVANCE_LLM_CALL_FAILED_TEMPLATE,
    ANSWER_RELEVANCE_MISSING_PLACEHOLDER_TEMPLATE,
    ANSWER_RELEVANCE_NOT_RELEVANT_ERROR,
    ANSWER_RELEVANCE_UNEXPECTED_RESPONSE_TEMPLATE,
)
from app.core.validators.llm_utils import (
    supports_reasoning,
    traced_completion as completion,
)

DEFAULT_PROMPT_TEMPLATE = (
    "Query: {query}\n"
    "Answer: {answer}\n\n"
    "Does the answer fully satisfy the query and constraints?\n"
    "Answer only YES or NO."
)

# Room for a one-word YES/NO plus the hidden reasoning tokens that reasoning
# models (e.g. gpt-5.6-sol) count against the same completion budget.
_MAX_TOKENS = 512
_REASONING_EFFORT = "medium"


@register_validator(name="answer-relevance-custom-llm", data_type="string")
class AnswerRelevanceCustomLLM(Validator):
    """Validates whether an LLM answer (`value`) is relevant to the `input`/`output` query pair."""

    def __init__(
        self,
        prompt_template: str = DEFAULT_PROMPT_TEMPLATE,
        llm_callable: str = settings.ANSWER_RELEVANCE_LLM_MODEL,
        input: str = "",
        output: str = "",
        on_fail: Callable | None = OnFailAction.NOOP,
    ):
        super().__init__(on_fail=on_fail)
        self.prompt_template = prompt_template
        self.llm_callable = llm_callable
        self.input = input
        self.output = output

    def _validate(self, value: str, metadata: dict | None = None) -> ValidationResult:
        query = self.input
        answer = self.output

        if not query.strip() or not answer.strip():
            return FailResult(error_message=ANSWER_RELEVANCE_EMPTY_FIELDS_ERROR)

        try:
            # Bare {name} fields only: a format spec such as {query:>4000000000}
            # would allocate gigabytes, and {query.attr} walks object internals.
            for _, field, spec, conversion in Formatter().parse(self.prompt_template):
                if field is not None and (
                    spec or conversion or not field.isidentifier()
                ):
                    raise KeyError(field)
            prompt = self.prompt_template.format(query=query, answer=answer)
        except (KeyError, ValueError) as e:
            return FailResult(
                error_message=ANSWER_RELEVANCE_MISSING_PLACEHOLDER_TEMPLATE.format(
                    placeholder=e
                )
            )

        completion_kwargs = {
            "model": self.llm_callable,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": _MAX_TOKENS,
        }
        if supports_reasoning(self.llm_callable):
            completion_kwargs["reasoning_effort"] = _REASONING_EFFORT

        try:
            response = completion(**completion_kwargs)
            response_text = (response.choices[0].message.content or "").strip().upper()
        except Exception as e:
            return FailResult(
                error_message=ANSWER_RELEVANCE_LLM_CALL_FAILED_TEMPLATE.format(error=e)
            )

        if response_text.startswith("YES"):
            return PassResult(value=value)

        if response_text.startswith("NO"):
            return FailResult(error_message=ANSWER_RELEVANCE_NOT_RELEVANT_ERROR)

        return FailResult(
            error_message=ANSWER_RELEVANCE_UNEXPECTED_RESPONSE_TEMPLATE.format(
                response=response_text
            )
        )
