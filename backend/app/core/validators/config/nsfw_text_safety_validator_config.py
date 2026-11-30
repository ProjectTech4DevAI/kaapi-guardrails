from functools import lru_cache
from typing import Literal, Optional

import guardrails_ai.nsfw_text.main as _nsfw_main
from guardrails_ai.nsfw_text import NSFWText

from app.core.validators.config.base_validator_config import BaseValidatorConfig

# NSFWText() loads a new pipeline in every __init__, i.e. on every request.
# ponytail: patches the library's module global to share one pipeline per model;
# replace with a constructor argument if the library ever accepts one.
if not hasattr(_nsfw_main.pipeline, "cache_info"):
    _nsfw_main.pipeline = lru_cache(maxsize=4)(_nsfw_main.pipeline)


class NSFWTextSafetyValidatorConfig(BaseValidatorConfig):
    type: Literal["nsfw_text"]
    threshold: float = 0.8
    validation_method: str = "sentence"
    device: Optional[str] = "cpu"
    # Must emit a "NSFW" label — NSFWText.is_nsfw() only matches that exact label.
    model_name: Optional[str] = "michellejieli/NSFW_text_classifier"

    def build(self):
        return NSFWText(
            threshold=self.threshold,
            validation_method=self.validation_method,
            device=self.device,
            model_name=self.model_name,
            on_fail=self.resolve_on_fail(),
            use_local=True,
        )
