FROM python:3.10

ENV PYTHONUNBUFFERED=1

WORKDIR /app/

# Install uv
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#installing-uv
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /uvx /bin/

# Place executables in the environment at the front of the path
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#using-the-environment
ENV PATH="/app/.venv/bin:$PATH"

# Compile bytecode
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#compiling-bytecode
ENV UV_COMPILE_BYTECODE=1

# uv Cache
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#caching
ENV UV_LINK_MODE=copy

# Install dependencies
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#intermediate-layers
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-install-project

ARG SPACY_TOKENIZER_MODEL_WHEEL_URL="https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"

ENV PYTHONPATH=/app
RUN apt-get update && apt-get install -y jq && rm -rf /var/lib/apt/lists/*

COPY ./scripts /app/scripts
RUN chmod +x /app/scripts/*.sh

COPY ./pyproject.toml ./uv.lock ./alembic.ini /app/

COPY ./app /app/app

# Sync the project
# Ref: https://docs.astral.sh/uv/guides/integration/docker/#intermediate-layers
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen

# Install the pinned spaCy tokenizer model in the final environment used at runtime.
RUN python -m pip install --no-deps "${SPACY_TOKENIZER_MODEL_WHEEL_URL}"

ENV NLTK_DISABLE_IMPORT_SECURITY=1

# Set HuggingFace cache directory
ENV HF_HOME=/app/hf_cache
# The pre-downloads below write to /app/hf_cache directly; without this the
# runtime looks in $HF_HOME/hub and downloads the models again on startup.
ENV HF_HUB_CACHE=/app/hf_cache

# Pre-download HuggingFace models, each at a fixed commit. Keep the commits in
# step with HF_MODEL_REVISIONS in app/core/constants.py.
RUN --mount=type=secret,id=HF_TOKEN \
    HF_TOKEN="$(cat /run/secrets/HF_TOKEN 2>/dev/null || true)" \
    /app/.venv/bin/python -c "from transformers import AutoTokenizer, AutoModelForTokenClassification; \
AutoTokenizer.from_pretrained('neuronsbyisshu/indicbert-hi-ner-naamapadam', revision='9871657b2f719bcd65d8cf0bd326867cd1a614d8', cache_dir='/app/hf_cache'); \
AutoModelForTokenClassification.from_pretrained('neuronsbyisshu/indicbert-hi-ner-naamapadam', revision='9871657b2f719bcd65d8cf0bd326867cd1a614d8', cache_dir='/app/hf_cache')"

RUN --mount=type=secret,id=HF_TOKEN \
    HF_TOKEN="$(cat /run/secrets/HF_TOKEN 2>/dev/null || true)" \
    /app/.venv/bin/python -c "from transformers import AutoTokenizer, AutoModelForSequenceClassification; \
AutoTokenizer.from_pretrained('textdetox/bert-multilingual-toxicity-classifier', revision='8fe5526e9c6b69cf1a615104a2ad037fb266c670', cache_dir='/app/hf_cache'); \
AutoModelForSequenceClassification.from_pretrained('textdetox/bert-multilingual-toxicity-classifier', revision='8fe5526e9c6b69cf1a615104a2ad037fb266c670', cache_dir='/app/hf_cache')"

# Everything the app loads is baked in above, so the runtime never contacts the
# Hub: a changed upstream repo cannot replace the models after the build.
ENV HF_HUB_OFFLINE=1

RUN printf 'enable_metrics=false\n' > /root/.guardrailsrc

# -------------------------------
# Entrypoint (runtime setup)
# -------------------------------
ENTRYPOINT ["/app/scripts/entrypoint.sh"]
