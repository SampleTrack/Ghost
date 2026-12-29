"""Environment-backed runtime configuration with fail-fast validation."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_DB_NAME = "tg_media_downloader"
MAX_TELEGRAM_MB = 1950  # Safe margin below Telegram's 2000 MB MTProto bot upload cap


def _parse_int(name: str, default: int, *, min_value: int | None = None, max_value: int | None = None) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        value = default
    else:
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be an integer, got {raw!r}") from exc

    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _parse_optional_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def parse_admin_ids(raw: str) -> frozenset[int]:
    """Parse comma- or whitespace-separated Telegram user IDs."""
    if not raw.strip():
        return frozenset()
    ids: set[int] = set()
    for token in re.split(r"[,\s]+", raw.strip()):
        if not token:
            continue
        try:
            user_id = int(token)
        except ValueError as exc:
            raise ValueError(f"Invalid ADMIN_IDS entry: {token!r}") from exc
        if user_id <= 0:
            raise ValueError(f"ADMIN_IDS entries must be positive integers, got {user_id}")
        ids.add(user_id)
    return frozenset(ids)


def normalize_channel_ref(raw: str | None) -> int | str | None:
    """Normalize a force-sub channel ref to an int chat ID or '@username' string."""
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if value.startswith("https://t.me/"):
        slug = value.removeprefix("https://t.me/").split("/")[0].strip()
        return f"@{slug.lstrip('@')}" if slug and not slug.startswith("+") else value
    if value.startswith("@"):
        return value
    return f"@{value}"


def parse_proxy_list(proxies_raw: str, single_proxy: str | None = None) -> tuple[str, ...]:
    """Parse comma/whitespace/newline-separated proxy URLs, merging optional legacy YTDLP_PROXY."""
    seen: list[str] = []
    sources = [proxies_raw]
    if single_proxy:
        sources.append(single_proxy)
    for src in sources:
        for token in re.split(r"[,\s]+", src.strip()):
            cleaned = token.strip()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
    return tuple(seen)


def _parse_float(
    name: str,
    default: float,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        value = default
    else:
        try:
            value = float(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _parse_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable bot runtime settings loaded from environment variables."""

    api_id: int
    api_hash: str
    bot_token: str
    mongo_uri: str
    mongo_db_name: str = DEFAULT_DB_NAME
    admin_ids: frozenset[int] = frozenset()
    log_channel_id: int | None = None
    force_sub_channel: int | str | None = None
    max_file_size_mb: int = 200
    max_concurrent_downloads: int = 2
    max_carousel_items: int = 10
    daily_download_limit: int = 30
    user_cooldown_seconds: int = 3
    cache_enabled: bool = True
    cache_ttl_days: int = 30
    pending_ttl_minutes: int = 15
    cookies_base64: str | None = None
    ytdlp_proxy: str | None = None
    ytdlp_proxies: tuple[str, ...] = ()
    ytdlp_force_ipv4: bool = True
    ytdlp_impersonate: str = "chrome"
    ytdlp_sleep_requests: float = 0.0
    cobalt_api_url: str | None = None
    cobalt_api_key: str | None = None
    direct_timeout_seconds: int = 120
    ytdlp_socket_timeout: int = 30
    host: str = "0.0.0.0"
    port: int = 8080
    temp_dir: Path = Path(tempfile.gettempdir()) / "tg_media_dl"
    log_level: str = "INFO"
    session_name: str = "tg_media_downloader"
    support_url: str | None = None

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    def secret_values(self) -> tuple[str, ...]:
        """Return non-empty secret strings that must never appear in logs."""
        secrets = [self.bot_token, self.api_hash, self.mongo_uri]
        if self.cookies_base64:
            secrets.append(self.cookies_base64)
        if self.cobalt_api_key:
            secrets.append(self.cobalt_api_key)
        for proxy in self.ytdlp_proxies:
            if "@" in proxy:
                secrets.append(proxy)
        return tuple(s for s in secrets if s and len(s) >= 6)


def load_settings(*, load_env_file: bool = True) -> Settings:
    """Load and validate settings from environment variables."""
    if load_env_file:
        load_dotenv(override=False)

    missing: list[str] = []
    api_id_raw = os.getenv("API_ID", "").strip()
    api_hash = os.getenv("API_HASH", "").strip()
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    mongo_uri = os.getenv("MONGO_URI", "").strip()

    if not api_id_raw:
        missing.append("API_ID")
    if not api_hash:
        missing.append("API_HASH")
    if not bot_token:
        missing.append("BOT_TOKEN")
    if not mongo_uri:
        missing.append("MONGO_URI")

    if missing:
        raise ValueError(f"Missing required environment variable(s): {', '.join(missing)}")

    api_id = _parse_int("API_ID", 0, min_value=1)
    if not mongo_uri.startswith(("mongodb://", "mongodb+srv://")):
        raise ValueError("MONGO_URI must start with 'mongodb://' or 'mongodb+srv://'")

    mongo_db_name = os.getenv("MONGO_DB_NAME", DEFAULT_DB_NAME).strip() or DEFAULT_DB_NAME
    admin_ids = parse_admin_ids(os.getenv("ADMIN_IDS", ""))
    log_channel_id = _parse_optional_int("LOG_CHANNEL_ID")
    force_sub_channel = normalize_channel_ref(os.getenv("FORCE_SUB_CHANNEL"))

    temp_dir_raw = os.getenv("TEMP_DIR", "").strip()
    temp_dir = Path(temp_dir_raw) if temp_dir_raw else Path(tempfile.gettempdir()) / "tg_media_dl"

    cookies_b64 = os.getenv("COOKIES_BASE64", "").strip() or None
    ytdlp_proxy = os.getenv("YTDLP_PROXY", "").strip() or None
    ytdlp_proxies = parse_proxy_list(os.getenv("YTDLP_PROXIES", ""), ytdlp_proxy)
    ytdlp_impersonate = (os.getenv("YTDLP_IMPERSONATE", "chrome").strip() or "chrome").lower()
    cobalt_api_url = os.getenv("COBALT_API_URL", "").strip().rstrip("/") or None
    if cobalt_api_url and not cobalt_api_url.startswith(("http://", "https://")):
        raise ValueError("COBALT_API_URL must start with 'http://' or 'https://'")
    cobalt_api_key = os.getenv("COBALT_API_KEY", "").strip() or None
    support_url = os.getenv("SUPPORT_URL", "").strip() or None
    log_level = (os.getenv("LOG_LEVEL", "INFO").strip() or "INFO").upper()

    return Settings(
        api_id=api_id,
        api_hash=api_hash,
        bot_token=bot_token,
        mongo_uri=mongo_uri,
        mongo_db_name=mongo_db_name,
        admin_ids=admin_ids,
        log_channel_id=log_channel_id,
        force_sub_channel=force_sub_channel,
        max_file_size_mb=_parse_int("MAX_FILE_SIZE_MB", 200, min_value=1, max_value=MAX_TELEGRAM_MB),
        max_concurrent_downloads=_parse_int("MAX_CONCURRENT_DOWNLOADS", 2, min_value=1, max_value=10),
        max_carousel_items=_parse_int("MAX_CAROUSEL_ITEMS", 10, min_value=1, max_value=10),
        daily_download_limit=_parse_int("DAILY_DOWNLOAD_LIMIT", 30, min_value=0, max_value=10000),
        user_cooldown_seconds=_parse_int("USER_COOLDOWN_SECONDS", 3, min_value=0, max_value=300),
        cache_enabled=_parse_bool("CACHE_ENABLED", default=True),
        cache_ttl_days=_parse_int("CACHE_TTL_DAYS", 30, min_value=1, max_value=365),
        pending_ttl_minutes=_parse_int("PENDING_TTL_MINUTES", 15, min_value=5, max_value=120),
        cookies_base64=cookies_b64,
        ytdlp_proxy=ytdlp_proxies[0] if ytdlp_proxies else None,
        ytdlp_proxies=ytdlp_proxies,
        ytdlp_force_ipv4=_parse_bool("YTDLP_FORCE_IPV4", default=True),
        ytdlp_impersonate=ytdlp_impersonate,
        ytdlp_sleep_requests=_parse_float("YTDLP_SLEEP_REQUESTS", 0.0, min_value=0.0, max_value=10.0),
        cobalt_api_url=cobalt_api_url,
        cobalt_api_key=cobalt_api_key,
        direct_timeout_seconds=_parse_int("DIRECT_TIMEOUT_SECONDS", 120, min_value=10, max_value=900),
        ytdlp_socket_timeout=_parse_int("YTDLP_SOCKET_TIMEOUT", 30, min_value=5, max_value=180),
        host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_parse_int("PORT", 8080, min_value=1, max_value=65535),
        temp_dir=temp_dir,
        log_level=log_level,
        session_name=os.getenv("SESSION_NAME", "tg_media_downloader").strip() or "tg_media_downloader",
        support_url=support_url,
    )
