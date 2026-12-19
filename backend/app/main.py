import logging
import time
from contextlib import asynccontextmanager

from asgi_correlation_id.middleware import CorrelationIdMiddleware
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.core.logging_config import setup_logging

setup_logging()

from app.api.main import api_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.exception_handlers import register_exception_handlers  # noqa: E402
from app.core.middleware import http_request_logger  # noqa: E402
from app.core.telemetry import setup_telemetry  # noqa: E402
from app.core.validators.content_safety import ContentSafety  # noqa: E402
from app.core.validators.pii_remover import PIIRemover  # noqa: E402
from app.load_env import load_environment  # noqa: E402

logger = logging.getLogger(__name__)

# Load environment variables
load_environment()


def custom_generate_unique_id(route: APIRoute) -> str:
    tag = route.tags[0] if route.tags else "default"
    return f"{tag}-{route.name}"


def warm_up_models() -> None:
    """Load the default ML models into this worker before it takes traffic.

    Each uvicorn worker is a spawned process with its own model caches, so this
    runs once per worker. Building the validators with defaults fills the same
    caches requests use (content_safety `_load_pipeline`, pii_remover
    `_NLP_ENGINE_CACHE`/`_ANALYZER_CACHE`). A failure is logged, not raised:
    a worker that cannot start leaves the container up but serving nothing,
    and kaapi-backend fails open. Worst case stays today's lazy loading.
    """
    if settings.ENVIRONMENT == "testing":
        return
    started = time.monotonic()
    try:
        ContentSafety()
        PIIRemover()
    except Exception:
        logger.exception(
            "[warm_up_models] model warm-up failed, falling back to lazy load"
        )
        return
    logger.info("[warm_up_models] models loaded in %.1fs", time.monotonic() - started)


@asynccontextmanager
async def lifespan(_: FastAPI):
    warm_up_models()
    yield


app = FastAPI(
    title=settings.PROJECT_NAME,
    lifespan=lifespan,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    generate_unique_id_function=custom_generate_unique_id,
)

app.middleware("http")(http_request_logger)
app.add_middleware(CorrelationIdMiddleware)

app.include_router(api_router, prefix=settings.API_V1_STR)

register_exception_handlers(app)

setup_telemetry(app)
