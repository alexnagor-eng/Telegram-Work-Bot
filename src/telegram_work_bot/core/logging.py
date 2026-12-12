from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from sqlalchemy.engine import make_url

from telegram_work_bot.core.config import Settings

REDACTED = "***REDACTED***"
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|token|secret|api[_-]?key)\b(\s*[:=]\s*)([^\s,;]+)"
)
_DATABASE_CREDENTIAL = re.compile(r"(postgresql(?:\+\w+)?://[^:\s]+:)([^@\s]+)(@)")
_TELEGRAM_TOKEN = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")


def redact_secrets(message: str, explicit_secrets: tuple[str, ...] = ()) -> str:
    """Remove common credential forms and known values from a rendered log message."""

    sanitized = _SENSITIVE_ASSIGNMENT.sub(rf"\1\2{REDACTED}", message)
    sanitized = _DATABASE_CREDENTIAL.sub(rf"\1{REDACTED}\3", sanitized)
    sanitized = _TELEGRAM_TOKEN.sub(REDACTED, sanitized)
    for secret in explicit_secrets:
        if len(secret) >= 3:
            sanitized = sanitized.replace(secret, REDACTED)
    return sanitized


class RedactingFormatter(logging.Formatter):
    """Formatter that redacts secrets after interpolation and traceback rendering."""

    def __init__(self, fmt: str, *, secrets: tuple[str, ...] = ()) -> None:
        super().__init__(fmt=fmt)
        self._secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record), self._secrets)


def _known_secrets(settings: Settings) -> tuple[str, ...]:
    values: list[str] = []
    if settings.bot_token is not None:
        values.append(settings.bot_token.get_secret_value())
    database_password = make_url(settings.database_url).password
    if database_password:
        values.append(database_password)
    return tuple(values)


def configure_logging(settings: Settings, service_name: str) -> None:
    """Configure console logging and optional size-based file rotation."""

    formatter = RedactingFormatter(
        f"%(asctime)s %(levelname)s [{service_name}] %(name)s: %(message)s",
        secrets=_known_secrets(settings),
    )
    handlers: list[logging.Handler] = [logging.StreamHandler()]

    if settings.log_file is not None:
        log_path = Path(settings.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                log_path,
                maxBytes=settings.log_max_bytes,
                backupCount=settings.log_backup_count,
                encoding="utf-8",
            )
        )

    for handler in handlers:
        handler.setFormatter(formatter)

    # Uvicorn configures named handlers before importing the application. Replace their
    # formatters too, so access and server logs receive the same redaction guarantees.
    for logger_object in logging.root.manager.loggerDict.values():
        if isinstance(logger_object, logging.Logger):
            for handler in logger_object.handlers:
                handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(settings.log_level)
    for handler in handlers:
        root_logger.addHandler(handler)
