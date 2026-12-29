"""Safe Netscape cookies.txt management for optional yt-dlp authentication."""

from __future__ import annotations

import base64
import binascii
import logging
import os
import stat
from pathlib import Path

logger = logging.getLogger(__name__)

NETSCAPE_HEADER_MARKERS = ("# Netscape HTTP Cookie File", "# HTTP Cookie File")


def decode_cookies_base64(encoded: str) -> bytes:
    """Decode base64-encoded cookies.txt content with basic size sanity checks."""
    cleaned = "".join(encoded.split())
    if not cleaned:
        raise ValueError("Cookies payload is empty")
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 encoding for cookies") from exc
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Cookies file exceeds 2 MB limit")
    validate_netscape_cookies(raw)
    return raw


def encode_cookies_base64(raw: bytes) -> str:
    """Validate and base64-encode a cookies.txt payload."""
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Cookies file exceeds 2 MB limit")
    validate_netscape_cookies(raw)
    return base64.b64encode(raw).decode("ascii")


def validate_netscape_cookies(raw: bytes) -> int:
    """Validate Netscape cookie file format and return count of cookie entries."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Cookies file must be UTF-8 text") from exc

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("Cookies file is empty")

    has_header = any(lines[0].startswith(marker) for marker in NETSCAPE_HEADER_MARKERS)
    data_lines = [line for line in lines if not line.startswith("#") or line.startswith("#HttpOnly_")]
    valid_rows = [line for line in data_lines if line.count("\t") >= 6]

    if not has_header and not valid_rows:
        raise ValueError(
            "Cookies file must be in Netscape HTTP Cookie File format (tab-separated columns)."
        )
    if not valid_rows:
        raise ValueError("Cookies file contains no valid cookie rows.")
    return len(valid_rows)


class CookieManager:
    """Materializes cookies.txt with 0600 permissions for yt-dlp without leaking contents."""

    def __init__(self, base_dir: Path, env_cookies_b64: str | None = None) -> None:
        self._base_dir = base_dir
        self._cookie_path = base_dir / "ytdlp_cookies.txt"
        self._env_cookies_b64 = env_cookies_b64
        self._source: str = "none"
        self._cookie_count: int = 0

    @property
    def path(self) -> Path | None:
        return self._cookie_path if self._cookie_path.exists() and self._source != "none" else None

    @property
    def status(self) -> dict[str, object]:
        return {
            "enabled": self.path is not None,
            "source": self._source,
            "entries": self._cookie_count,
        }

    def _write_secure(self, raw: bytes, source: str) -> None:
        self._base_dir.mkdir(parents=True, exist_ok=True)
        count = validate_netscape_cookies(raw)
        tmp_path = self._cookie_path.with_suffix(".tmp")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        os.replace(tmp_path, self._cookie_path)
        os.chmod(self._cookie_path, stat.S_IRUSR | stat.S_IWUSR)
        self._source = source
        self._cookie_count = count
        logger.info("Loaded yt-dlp cookies from %s (%d entries)", source, count)

    def load_initial(self, db_cookies_b64: str | None = None) -> None:
        """Load cookies preferring MongoDB override, falling back to COOKIES_BASE64 env var."""
        if db_cookies_b64:
            try:
                self._write_secure(decode_cookies_base64(db_cookies_b64), source="mongodb")
                return
            except ValueError as exc:
                logger.warning("Ignoring invalid MongoDB cookies: %s", exc)

        if self._env_cookies_b64:
            try:
                self._write_secure(decode_cookies_base64(self._env_cookies_b64), source="env")
                return
            except ValueError as exc:
                logger.warning("Ignoring invalid COOKIES_BASE64 env value: %s", exc)

        self.clear()

    def apply_raw(self, raw: bytes) -> str:
        """Validate, write raw cookies.txt, and return base64 representation for persistence."""
        encoded = encode_cookies_base64(raw)
        self._write_secure(raw, source="mongodb")
        return encoded

    def clear(self) -> None:
        """Delete local cookies.txt file and reset state."""
        if self._cookie_path.exists():
            try:
                self._cookie_path.unlink()
            except OSError as exc:
                logger.warning("Could not delete cookies file: %s", exc)
        self._source = "none"
        self._cookie_count = 0
