from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

import litellm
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
    EMPTY_MESSAGE_ERROR,
    SKIPPED_METADATA_KEY,
    TOPIC_OUT_OF_SCOPE_ERROR,
)
from app.core.validators.llm_utils import (
    JSON_OBJECT_RESPONSE_FORMAT,
    supports_reasoning,
    supports_response_format,
    traced_completion as completion,
)

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts" / "topic_relevance_llm"
_CONFIG_PLACEHOLDER = "{{TOPIC_CONFIGURATION}}"


def _extract_first_json_object(text: str) -> dict:
    """Find and parse the first complete JSON object in *text*."""
    start = text.find("{")
    if start == -1:
        raise ValueError("no JSON object found in response")
    obj, _ = json.JSONDecoder().raw_decode(text, start)
    return obj


# Valid scope scores returned by the model; the highest means "clearly in scope".
_VALID_SCORES = (1, 2, 3)
# Extra fields the model may return alongside scope_violation.
_OPTIONAL_FIELDS = (
    "interpreted_meaning",
    "reasoning",
    "classification_confidence_score",
    "localized_fallback",
)
# Reasoning models (e.g. gpt-5.6-sol) accept reasoning_effort; non-reasoning models reject it.
_REASONING_EFFORT = "medium"
# Ceiling on output tokens, hidden reasoning included. Sized well above observed
# gpt-5.6-sol usage at medium effort (max ~260) so it only stops runaway calls;
# doubled when localized_fallback is requested.
_MAX_TOKENS = 1024
# LLM-call errors the end user can't cause (LLM unreachable, key/account broken):
# these skip the check. Anything else, e.g. context window, content policy, rate
# limit, still fails it, so a caller can't trigger a skip with crafted input.
_SKIP_ERRORS = (
    litellm.AuthenticationError,
    litellm.PermissionDeniedError,
    litellm.APIConnectionError,
    litellm.Timeout,  # subclasses openai's APIConnectionError, not litellm's
    litellm.ServiceUnavailableError,
    litellm.InternalServerError,
)


def _should_skip(e: Exception) -> bool:
    # OpenAI returns a plain BadRequestError for a revoked/wrong-project key. Its
    # subclasses (ContextWindowExceededError, ContentPolicyViolationError, ...)
    # are input-caused, so match the exact type rather than isinstance.
    return isinstance(e, _SKIP_ERRORS) or type(e) is litellm.BadRequestError


@lru_cache(maxsize=8)
def _load_prompt_template(prompt_schema_version: int) -> str:
    """Load and cache the scoring instruction block for the given schema version."""
    if prompt_schema_version < 1:
        raise ValueError("prompt_schema_version must be a positive integer")

    prompt_file = _PROMPTS_DIR / f"v{prompt_schema_version}.md"
    if not prompt_file.exists():
        raise ValueError(
            f"Topic relevance (LLM) prompt template for version {prompt_schema_version} not found"
        )

    template = prompt_file.read_text(encoding="utf-8")
    if _CONFIG_PLACEHOLDER not in template:
        raise ValueError(
            f"Topic relevance (LLM) prompt template v{prompt_schema_version} "
            f"is missing the {_CONFIG_PLACEHOLDER} placeholder"
        )
    return template


@lru_cache(maxsize=1)
def _load_fallback_template() -> str:
    return (_PROMPTS_DIR / "fallback_translation.md").read_text(encoding="utf-8")


@register_validator(name="topic-relevance-llm", data_type="string")
class TopicRelevanceLLM(Validator):
    """Validates topic scope via a direct LLM call, scored 1-3 against `threshold`.

    `prompt_schema_version` selects the scoring strategy: v1 = allowed topics
    only, v2 = forbidden topics only, v3 = combined (forbidden checked first).
    """

    def __init__(
        self,
        system_prompt: str,
        llm_callable: str = settings.DEFAULT_LLM_CALLABLE,
        threshold: int = settings.TOPIC_RELEVANCE_LLM_THRESHOLD,
        prompt_schema_version: int = 1,
        fallback_message: Optional[str] = None,
        on_fail: Optional[Callable] = OnFailAction.NOOP,
    ):
        super().__init__(on_fail=on_fail)

        self.llm_callable = llm_callable
        self.threshold = threshold
        self._invalid_config_reason: Optional[str] = None
        self._system_prompt: Optional[str] = None
        self._supports_response_format: bool = False
        self._max_tokens = _MAX_TOKENS * 2 if fallback_message else _MAX_TOKENS

        if not system_prompt or not system_prompt.strip():
            self._invalid_config_reason = "system_prompt is blank or missing"
            return

        try:
            scoring_rules = _load_prompt_template(prompt_schema_version)
        except ValueError as e:
            self._invalid_config_reason = str(e)
            return

        self._system_prompt = scoring_rules.replace(
            _CONFIG_PLACEHOLDER, system_prompt.strip()
        )
        if fallback_message:
            fallback_rules = _load_fallback_template().replace(
                "{{FALLBACK_MESSAGE}}", fallback_message
            )
            self._system_prompt = f"{self._system_prompt}\n\n{fallback_rules}"
        self._supports_response_format = supports_response_format(llm_callable)

    def _validate(
        self, value: str, metadata: Optional[dict] = None
    ) -> ValidationResult:
        if self._invalid_config_reason:
            return FailResult(error_message=self._invalid_config_reason)

        if not value or not value.strip():
            return FailResult(error_message=EMPTY_MESSAGE_ERROR)

        try:
            kwargs = {
                "model": self.llm_callable,
                "messages": [
                    {"role": "system", "content": self._system_prompt},
                    {"role": "user", "content": value},
                ],
                "max_tokens": self._max_tokens,
            }
            if supports_reasoning(self.llm_callable):
                kwargs["reasoning_effort"] = _REASONING_EFFORT
            if self._supports_response_format:
                kwargs["response_format"] = JSON_OBJECT_RESPONSE_FORMAT

            response = completion(**kwargs)
        except Exception as e:
            if not _should_skip(e):
                return FailResult(error_message=f"LLM call failed: {type(e).__name__}")
            # LLM unreachable (e.g. expired API key): skip this check rather than
            # block every message. The route reports it as outcome SKIPPED.
            logger.error(
                "topic_relevance_llm skipped: LLM call failed with %s", type(e).__name__
            )
            return PassResult(
                metadata={
                    SKIPPED_METADATA_KEY: f"Validator skipped: LLM call failed ({type(e).__name__})",
                    "skip_detail": str(e)[:500],
                }
            )

        content = ""
        try:
            content = (response.choices[0].message.content or "").strip()
            data = _extract_first_json_object(content)
            score = data.get("scope_violation")
            # `type(score) is not int` (not isinstance) deliberately rejects bool,
            # which is an int subclass, so `true`/`false` are treated as invalid.
            if type(score) is not int or score not in _VALID_SCORES:
                raise ValueError(f"unexpected score value: {score!r}")
        except Exception as e:
            return FailResult(
                error_message=f"LLM returned an unparseable response: {e}. Raw: {content!r}"
            )

        meta: dict = {"scope_score": score}
        for field in _OPTIONAL_FIELDS:
            if field in data:
                meta[field] = data[field]

        if score >= self.threshold:
            return PassResult(value=value, metadata=meta)

        return FailResult(
            error_message=TOPIC_OUT_OF_SCOPE_ERROR,
            metadata=meta,
        )
