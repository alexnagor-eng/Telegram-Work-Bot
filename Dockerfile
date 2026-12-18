# syntax=docker/dockerfile:1.7
FROM python:3.12.16-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m pip wheel --wheel-dir /wheels .

FROM python:3.12.16-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

# Cyrillic text in the internal Materials inspection PDF.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install --yes --no-install-recommends fonts-dejavu-core=2.37-6 \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system app && useradd --system --gid app --home-dir /nonexistent app
WORKDIR /app

COPY --from=builder /wheels /wheels
RUN python -m pip install /wheels/* && rm -rf /wheels

COPY alembic.ini ./
COPY alembic ./alembic
RUN chmod 0644 /app/alembic.ini \
    && chmod -R a+rX /app/alembic \
    && mkdir -p /var/lib/telegram-work-bot/logs \
    && chown -R app:app /var/lib/telegram-work-bot

USER app
EXPOSE 8000
CMD ["uvicorn", "telegram_work_bot.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
