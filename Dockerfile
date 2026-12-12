# syntax=docker/dockerfile:1.7
FROM python:3.12.11-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m pip wheel --wheel-dir /wheels .

FROM python:3.12.11-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system app && useradd --system --gid app --home-dir /nonexistent app
WORKDIR /app

COPY --from=builder /wheels /wheels
RUN python -m pip install /wheels/* && rm -rf /wheels

COPY alembic.ini ./
COPY alembic ./alembic
RUN mkdir -p /var/lib/telegram-work-bot/logs && chown -R app:app /var/lib/telegram-work-bot

USER app
EXPOSE 8000
CMD ["uvicorn", "telegram_work_bot.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

FROM builder AS test-builder

RUN apt-get update \
    && apt-get install --yes --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip wheel --wheel-dir /test-wheels ".[dev]"

FROM runtime AS test

USER root
# Developer tooling snapshots and clean-clone regressions require Git.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install --yes --no-install-recommends git=1:2.39.5-0+deb12u3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=test-builder /test-wheels /test-wheels
RUN python -m pip install /test-wheels/* && rm -rf /test-wheels
COPY . .
USER app
CMD ["python", "scripts/check.py"]
