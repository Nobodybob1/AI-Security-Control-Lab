# Guard service image: Prompt Guard 2 behind FastAPI (build plan, Phase 2).
# Base images are pinned for reproducibility (docs/DECISIONS.md D4, D9).
FROM python:3.12.16-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    HF_HOME=/models \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Dependencies first (cached layer), exactly as locked in uv.lock. uv's download cache lives
# in a build cache mount, so it isn't baked into the image (saves about 1 GB).
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY app.py ./

# Run as a normal user. /models holds the downloaded model; compose mounts a named volume
# there, so the model is downloaded once and survives rebuilds.
RUN useradd --create-home --uid 1000 guard && mkdir -p /models && chown guard /models
USER guard

# Host networking (docker-compose.yml): bind to localhost only, so nothing on the network can reach it.
CMD ["uvicorn", "app:app", "--host", "127.0.0.1", "--port", "8001"]
