FROM public.ecr.aws/docker/library/python:3.12-slim-trixie

RUN pip install --no-cache-dir uv

WORKDIR /app

ENV UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_PROGRESS=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN useradd -m -u 1000 bedrock_agentcore

COPY runtime/diplomacy_turn_agent/pyproject.toml runtime/diplomacy_turn_agent/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY --chown=bedrock_agentcore:bedrock_agentcore runtime/diplomacy_turn_agent/ ./
COPY --chown=bedrock_agentcore:bedrock_agentcore engine/ ./engine/
COPY --chown=bedrock_agentcore:bedrock_agentcore lib/agents/prompts/ ./prompts/
COPY --chown=bedrock_agentcore:bedrock_agentcore lib/agents/schema/ ./schemas/
COPY --chown=bedrock_agentcore:bedrock_agentcore lib/config/__init__.py lib/config/catalog.py lib/config/providers.json lib/config/model-catalog.json ./config/
RUN uv sync --frozen --no-dev \
    && uv pip install --python /app/.venv/bin/python ./engine/vendor/pydip

USER bedrock_agentcore

EXPOSE 8080

CMD ["opentelemetry-instrument", "python", "-m", "main"]