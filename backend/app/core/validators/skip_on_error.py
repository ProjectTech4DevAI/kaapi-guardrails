import logging

from guardrails.validators import PassResult, ValidationResult

logger = logging.getLogger(__name__)

# PassResult metadata key that marks a validator as skipped; the route maps it
# to the SKIPPED outcome.
SKIPPED_METADATA_KEY = "skipped"


class SkipOnError:
    """Mixin: an exception inside the validator skips it instead of failing the request.

    The text passes through unchanged and the rest of the chain runs. Use for
    validators whose failure mode is infrastructure (expired API key, model load
    error), where blocking every message is worse than letting one check lapse.
    """

    def validate(self, value, metadata) -> ValidationResult:
        try:
            return super().validate(value, metadata)
        except Exception as e:
            # Exception text can carry the LLM response, so it stays out of app
            # logs; it is stored on the validator log row via metadata instead.
            logger.error(
                "validator %s skipped after %s",
                getattr(self, "rail_alias", type(self).__name__),
                type(e).__name__,
            )
            return PassResult(
                metadata={
                    SKIPPED_METADATA_KEY: f"Validator skipped: {type(e).__name__}",
                    "skip_detail": str(e),
                }
            )
