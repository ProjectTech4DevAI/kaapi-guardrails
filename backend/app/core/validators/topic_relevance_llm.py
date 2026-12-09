from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

import httpx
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
    supports_reasoning,
    traced_completion as completion,
)

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts" / "topic_relevance_llm"
_CONFIG_PLACEHOLDER = "{{TOPIC_CONFIGURATION}}"

# Scoring goes through OpenAI's Decision API: one score question with three
# levels (index 0/1/2 -> scope score 1/2/3). ~9x faster and ~4x cheaper than a
# chat call on the 7,200-message multisector benchmark at similar accuracy.
_DECISIONS_URL = "https://api.openai.com/v1/decisions"
_TIMEOUT_S = 30
# Shared client: keep-alive saves a TLS handshake per message (latency is the point).
_CLIENT = httpx.Client(timeout=_TIMEOUT_S)
_LEVEL_LINE = re.compile(r"^- ([123]) = (.+)$", re.MULTILINE)
_VALID_SCORES = (1, 2, 3)
# HTTP statuses the caller can't trigger: these skip, other errors fail.
_SKIP_STATUSES = (401, 403)

# Fail-path translation of fallback_message (chat call, blocked messages only).
_FALLBACK_REASONING_EFFORT = "low"
_FALLBACK_MAX_TOKENS = 1024


def _split_template(template: str, topics: str) -> tuple[str, list[dict]]:
    """Template -> (Decision API instructions with topics filled in, levels
    ordered score 1..3). Levels come from the raw template so topic text can't
    inject its own."""
    instructions = template.replace(_CONFIG_PLACEHOLDER, topics).strip()
    found = dict(_LEVEL_LINE.findall(template))
    if sorted(found) != ["1", "2", "3"]:
        raise ValueError("prompt template must define scores 1, 2 and 3")
    levels = []
    for score in ("1", "2", "3"):
        label, _, description = found[score].partition(":")
        levels.append(
            {"label": label.strip(), "description": (description or label).strip()}
        )
    return instructions, levels


def _skip(reason: str, detail: str = "") -> PassResult:
    logger.error("topic_relevance_llm skipped: %s", reason)
    return PassResult(
        metadata={
            SKIPPED_METADATA_KEY: f"Validator skipped: {reason}",
            "skip_detail": detail[:500],
        }
    )


def _first_answer(answers):
    if isinstance(answers, dict):
        return answers.get("scope") or next(iter(answers.values()), None)
    return answers[0] if answers else None


def _answer_level(ans: dict) -> int:
    """Most probable level index, else the rounded expected score."""
    raw = ans.get("probabilities")
    if isinstance(raw, dict):
        probs = {int(k): float(v) for k, v in raw.items()}
    elif isinstance(raw, list):
        probs = {int(p["value"]): float(p["probability"]) for p in raw}
    else:
        probs = {}
    if probs:
        return max(probs, key=probs.get)
    return round(float(ans["score"]))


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
    """Validates topic scope via OpenAI's Decision API, scored 1-3 against `threshold`.

    `prompt_schema_version` selects the scoring strategy: v1 = allowed topics
    only, v2 = forbidden topics only, v3 = combined (forbidden checked first).
    With `fallback_message`, a blocked message also gets the fallback translated
    into the user's language (`localized_fallback` metadata).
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
        # Decision API takes a bare OpenAI model id, e.g. "openai/gpt-6-luna" -> "gpt-6-luna".
        self._decision_model = llm_callable.split("/")[-1]
        self.threshold = threshold
        self._invalid_config_reason: Optional[str] = None
        self._instructions: Optional[str] = None
        self._levels: list[dict] = []
        self._fallback_prompt: Optional[str] = None

        if not system_prompt or not system_prompt.strip():
            self._invalid_config_reason = "system_prompt is blank or missing"
            return

        try:
            template = _load_prompt_template(prompt_schema_version)
            self._instructions, self._levels = _split_template(
                template, system_prompt.strip()
            )
        except ValueError as e:
            self._invalid_config_reason = str(e)
            return

        if fallback_message:
            self._fallback_prompt = _load_fallback_template().replace(
                "{{FALLBACK_MESSAGE}}", fallback_message
            )

    def _validate(
        self, value: str, metadata: Optional[dict] = None
    ) -> ValidationResult:
        if self._invalid_config_reason:
            return FailResult(error_message=self._invalid_config_reason)

        if not value or not value.strip():
            return FailResult(error_message=EMPTY_MESSAGE_ERROR)

        try:
            # Untraced on purpose (see llm_utils.traced_completion): httpx
            # auto-instrumentation records only method/URL/status, never bodies.
            response = _CLIENT.post(
                _DECISIONS_URL,
                headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}"},
                json={
                    "model": self._decision_model,
                    "input": value,
                    "questions": [
                        {
                            "type": "score",
                            "name": "scope",
                            "instructions": self._instructions,
                            "levels": self._levels,
                        }
                    ],
                },
            )
        except httpx.TransportError as e:  # connect errors, timeouts
            return _skip(f"LLM call failed ({type(e).__name__})", str(e))
        except Exception as e:
            return FailResult(error_message=f"LLM call failed: {type(e).__name__}")

        status = response.status_code
        if status != 200:
            reason = f"LLM call failed (HTTP {status})"
            # Bad key / no access / OpenAI outage: skip. Rate limits and
            # input-caused 4xx fail, as with the old chat path (#200).
            if status in _SKIP_STATUSES or status >= 500:
                return _skip(reason, response.text)
            return FailResult(error_message=f"LLM call failed: HTTP {status}")

        try:
            answer = _first_answer(response.json().get("answers"))
            if isinstance(answer, dict) and answer.get("type") == "refusal":
                return _skip("LLM refused to score the message", str(answer))
            if not isinstance(answer, dict) or answer.get("type") != "score":
                raise ValueError(f"no score in answer: {answer!r}")
            score = _answer_level(answer) + 1
            if score not in _VALID_SCORES:
                raise ValueError(f"unexpected score value: {score!r}")
        except Exception as e:
            return FailResult(
                error_message=f"LLM returned an unparseable response: {e}. "
                f"Raw: {response.text[:500]!r}"
            )

        meta: dict = {"scope_score": score}
        if answer.get("confidence") is not None:
            # Numeric, unlike the chat-era "low|medium|high"
            # classification_confidence_score, so it gets its own key.
            meta["decision_confidence"] = answer["confidence"]

        if score >= self.threshold:
            return PassResult(value=value, metadata=meta)

        if self._fallback_prompt:
            localized = self._translate_fallback(value)
            if localized:
                meta["localized_fallback"] = localized

        return FailResult(
            error_message=TOPIC_OUT_OF_SCOPE_ERROR,
            metadata=meta,
        )

    def _translate_fallback(self, value: str) -> Optional[str]:
        """Fallback message in the user's language; None on any error (caller
        then returns the untranslated fallback_message)."""
        kwargs = {
            "model": self.llm_callable,
            "messages": [
                {"role": "system", "content": self._fallback_prompt},
                {"role": "user", "content": value},
            ],
            "max_tokens": _FALLBACK_MAX_TOKENS,
        }
        if supports_reasoning(self.llm_callable):
            kwargs["reasoning_effort"] = _FALLBACK_REASONING_EFFORT
        try:
            response = completion(**kwargs)
            return (response.choices[0].message.content or "").strip() or None
        except Exception as e:
            logger.warning(
                "topic_relevance_llm fallback translation failed: %s", type(e).__name__
            )
            return None
