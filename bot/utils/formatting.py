"""Formatting, filename sanitization, progress bars, and HTML escaping helpers."""

from __future__ import annotations

import html
import re
from pathlib import Path

CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*]+')
WHITESPACE_RE = re.compile(r"\s+")


def escape_html(text: str | None) -> str:
    """Escape text for Telegram HTML parse mode."""
    return html.escape(text or "", quote=False)


def format_bytes(num_bytes: float | int | None) -> str:
    """Format bytes as a compact human-readable string."""
    if num_bytes is None or num_bytes <= 0:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_duration(seconds: int | float | None) -> str:
    """Format seconds as M:SS or H:MM:SS."""
    if seconds is None or seconds < 0:
        return "0:00"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_eta(seconds: float | None) -> str:
    """Format ETA in seconds concisely."""
    if seconds is None or seconds < 0:
        return "--:--"
    return format_duration(int(seconds))


def format_progress_bar(percent: float, width: int = 12) -> str:
    """Render a compact ASCII/Unicode progress bar suitable for mobile Telegram."""
    clamped = max(0.0, min(100.0, percent))
    filled = round((clamped / 100.0) * width)
    return "█" * filled + "░" * (width - filled)


def sanitize_filename(name: str, fallback: str = "download", max_length: int = 100) -> str:
    """Sanitize a filename while preserving extension and stripping traversal sequences."""
    raw = CONTROL_CHARS_RE.sub("", name or "")
    raw = raw.replace("\\", "/")
    # Strip explicit parent-directory traversal segments before flattening slashes.
    raw = re.sub(r"(?:^|/)\.\.(?=/|$)", "", raw)
    raw = UNSAFE_FILENAME_RE.sub("_", raw)
    raw = re.sub(r"_+", "_", raw)
    raw = WHITESPACE_RE.sub(" ", raw).strip(" ._")
    if not raw or raw in {".", ".."}:
        return fallback

    path = Path(raw)
    suffix = path.suffix if (path.stem and 1 < len(path.suffix) <= 12) else ""
    stem = path.stem if suffix else raw
    stem = stem.strip(" ._") or fallback
    allowed_stem = max(8, max_length - len(suffix))
    stem = stem[:allowed_stem].rstrip(" ._")
    return f"{stem}{suffix}" if stem else fallback


def truncate(text: str, max_len: int = 80) -> str:
    """Truncate text cleanly with an ellipsis."""
    cleaned = WHITESPACE_RE.sub(" ", (text or "").strip())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)].rstrip() + "…"


def build_media_caption(
    *,
    title: str,
    platform: str,
    quality_label: str | None = None,
    size_bytes: int | None = None,
    bot_username: str | None = None,
    source_url: str | None = None,
    cached: bool = False,
) -> str:
    """Build a concise Telegram HTML caption within the 1024-char limit."""
    lines = [f"<b>{escape_html(truncate(title, 180))}</b>"]
    meta_parts = [f"Source: <code>{escape_html(platform)}</code>"]
    if quality_label:
        meta_parts.append(f"Format: <code>{escape_html(quality_label)}</code>")
    if size_bytes and size_bytes > 0:
        meta_parts.append(f"Size: <code>{format_bytes(size_bytes)}</code>")
    lines.append(" | ".join(meta_parts))
    if source_url and source_url.startswith(("http://", "https://")):
        lines.append(f'<a href="{html.escape(source_url, quote=True)}">Original link</a>')
    footer = []
    if cached:
        footer.append("Instant cache")
    if bot_username:
        footer.append(f"@{escape_html(bot_username.lstrip('@'))}")
    if footer:
        lines.append(" • ".join(footer))
    return "\n".join(lines)[:1024]
