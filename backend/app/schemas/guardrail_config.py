from typing import Annotated, List, Optional, Union
from uuid import UUID

from pydantic import ConfigDict, model_validator
from sqlmodel import Field, SQLModel

from app.core.constants import VALIDATOR_CONFIG_SYSTEM_FIELDS
from app.core.validators.config.answer_relevance_custom_llm_safety_validator_config import (
    AnswerRelevanceCustomLLMSafetyValidatorConfig,
)

# todo this could be improved by having some auto-discovery mechanism inside
# validators. We'll not have to list every new validator like this.
from app.core.validators.config.ban_list_safety_validator_config import (
    BanListSafetyValidatorConfig,
)
from app.core.validators.config.content_safety_safety_validator_config import (
    ContentSafetySafetyValidatorConfig,
)
from app.core.validators.config.gender_assumption_bias_safety_validator_config import (
    GenderAssumptionBiasSafetyValidatorConfig,
)
from app.core.validators.config.lexical_slur_safety_validator_config import (
    LexicalSlurSafetyValidatorConfig,
)
from app.core.validators.config.llamaguard_7b_safety_validator_config import (
    LlamaGuard7BSafetyValidatorConfig,
)
from app.core.validators.config.llm_critic_safety_validator_config import (
    LLMCriticSafetyValidatorConfig,
)
from app.core.validators.config.nsfw_text_safety_validator_config import (
    NSFWTextSafetyValidatorConfig,
)
from app.core.validators.config.pii_remover_safety_validator_config import (
    PIIRemoverSafetyValidatorConfig,
)
from app.core.validators.config.profanity_free_safety_validator_config import (
    ProfanityFreeSafetyValidatorConfig,
)
from app.core.validators.config.topic_relevance_llm_safety_validator_config import (
    TopicRelevanceLLMSafetyValidatorConfig,
)
from app.core.validators.config.topic_relevance_safety_validator_config import (
    TopicRelevanceSafetyValidatorConfig,
)

ValidatorConfigItem = Annotated[
    Union[
        AnswerRelevanceCustomLLMSafetyValidatorConfig,
        BanListSafetyValidatorConfig,
        ContentSafetySafetyValidatorConfig,
        GenderAssumptionBiasSafetyValidatorConfig,
        LexicalSlurSafetyValidatorConfig,
        LLMCriticSafetyValidatorConfig,
        PIIRemoverSafetyValidatorConfig,
        LlamaGuard7BSafetyValidatorConfig,
        NSFWTextSafetyValidatorConfig,
        ProfanityFreeSafetyValidatorConfig,
        TopicRelevanceSafetyValidatorConfig,
        TopicRelevanceLLMSafetyValidatorConfig,
    ],
    Field(discriminator="type"),
]

# Every validator runs over the whole text on CPU, so one request's cost is
# text length x validator count. Raise these if real traffic needs more.
MAX_TEXT_CHARS = 50_000
MAX_VALIDATORS = 20


class GuardrailRequest(SQLModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    input: str = Field(max_length=MAX_TEXT_CHARS)
    output: Optional[str] = Field(default=None, max_length=MAX_TEXT_CHARS)
    validators: List[ValidatorConfigItem] = Field(max_length=MAX_VALIDATORS)

    @model_validator(mode="before")
    @classmethod
    def normalize_validators_from_config_api(cls, data):
        """
        Accept validator payloads coming from validator-config endpoints and
        map them into runtime validator-config shape expected by Guardrails.
        """
        if not isinstance(data, dict):
            return data

        validators = data.get("validators")
        if not isinstance(validators, list):
            return data

        normalized_payload = dict(data)
        normalized_validators = []

        # Strip system fields before handing a stored config to Guardrails, but
        # keep `type`/`stage`/`on_fail_action` (remapped below) and DB-only columns.
        drop_fields = (
            VALIDATOR_CONFIG_SYSTEM_FIELDS - {"type", "on_fail_action", "stage"}
        ) | {
            "id",
            "created_at",
            "updated_at",
        }

        for validator in validators:
            if not isinstance(validator, dict):
                normalized_validators.append(validator)
                continue

            normalized_validator = {
                key: value
                for key, value in validator.items()
                if key not in drop_fields and key != "on_fail_action"
            }

            if "on_fail" not in normalized_validator and "on_fail_action" in validator:
                normalized_validator["on_fail"] = validator["on_fail_action"]

            normalized_validators.append(normalized_validator)

        normalized_payload["validators"] = normalized_validators
        return normalized_payload


class ValidatorResult(SQLModel):
    """Outcome of a single validator in the chain, in execution order."""

    name: str
    type: Optional[str] = None
    stage: Optional[str] = None
    order: int
    outcome: str
    error: Optional[str] = None
    input_text: Optional[str] = None
    output_text: Optional[str] = None


class GuardrailResponse(SQLModel):
    response_id: UUID
    rephrase_needed: bool = False
    safe_text: Optional[str] = None
    validator_results: Optional[List[ValidatorResult]] = None
