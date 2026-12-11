FROM ghcr.io/astral-sh/uv:0.10.9@sha256:10902f58a1606787602f303954cea099626a4adb02acbac4c69920fe9d278f82 AS uv
FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src PATH="/app/.venv/bin:$PATH" UV_LINK_MODE=copy MYPY_CACHE_DIR=/tmp/mypy RUFF_CACHE_DIR=/tmp/ruff
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY src ./src
COPY migrations ./migrations
COPY infrastructure ./infrastructure
COPY alembic.ini ./
COPY tests ./tests
COPY qualification/relevance/datasets/persian-commerce-v1.json ./qualification/relevance/datasets/
RUN useradd --uid 10001 --create-home app
USER app
CMD ["uvicorn", "search_platform.main:app", "--host", "0.0.0.0", "--port", "8000"]
