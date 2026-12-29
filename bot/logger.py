"""Logging setup with secret redaction to avoid leaking tokens, URIs, or cookies."""

from __future__ import annotations

import logging
import re
import sys

MONGO_CRED_RE = re.compile(r"(mongodb(?:\+srv)?://)([^:@/\s]+):([^@/\s]+)@")
BOT_TOKEN_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,50}\b")


class RedactingFilter(logging.Filter):
    """Scrub known secrets and credential patterns from rendered log records."""

    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._secrets = tuple(sorted(set(secrets), key=len, reverse=True))

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            return True

        cleaned = self._scrub(rendered)
        if cleaned != rendered:
            record.msg = cleaned
            record.args = ()
        return True

    def _scrub(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, "[REDACTED]")
        text = MONGO_CRED_RE.sub(r"\1[REDACTED]:[REDACTED]@", text)
        text = BOT_TOKEN_RE.sub("[REDACTED_BOT_TOKEN]", text)
        return text


def configure_logging(level: str = "INFO", secrets: tuple[str, ...] = ()) -> None:
    """Configure root stdout logging with secret redaction."""
    root = logging.getLogger()
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(numeric_level)

    for handler in list(root.handlers):
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(numeric_level)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    handler.addFilter(RedactingFilter(secrets))
    root.addHandler(handler)

    # Reduce noise from verbose third-party loggers
    logging.getLogger("pyrogram.session.session").setLevel(logging.WARNING)
    logging.getLogger("pyrogram.connection.connection").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("pymongo").setLevel(logging.WARNING)
