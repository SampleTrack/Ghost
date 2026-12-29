"""URL extraction, platform detection, canonicalization, and SSRF protection."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

URL_RE = re.compile(r"https?://[^\s<>\"'()]+", re.IGNORECASE)

DIRECT_DOC_EXTENSIONS = frozenset(
    {
        ".pdf",
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".bz2",
        ".apk",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".txt",
        ".csv",
        ".json",
        ".xml",
        ".epub",
        ".rtf",
    }
)
DIRECT_AUDIO_EXTENSIONS = frozenset({".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".aac"})
DIRECT_VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"})
DIRECT_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})

ALL_DIRECT_EXTENSIONS = (
    DIRECT_DOC_EXTENSIONS
    | DIRECT_AUDIO_EXTENSIONS
    | DIRECT_VIDEO_EXTENSIONS
    | DIRECT_IMAGE_EXTENSIONS
)

TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "igshid",
        "igsh",
        "si",
        "feature",
        "pp",
        "s",
        "t",
        "ref",
        "ref_src",
        "ref_url",
        "share_id",
        "sender_device",
        "is_from_webapp",
    }
)

PLATFORM_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("YouTube Music", ("music.youtube.com",)),
    ("YouTube", ("youtube.com", "youtu.be", "m.youtube.com", "youtube-nocookie.com")),
    ("Instagram", ("instagram.com", "instagr.am")),
    ("TikTok", ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")),
    ("X / Twitter", ("x.com", "twitter.com", "mobile.twitter.com", "fxtwitter.com", "vxtwitter.com")),
    ("Facebook", ("facebook.com", "fb.watch", "m.facebook.com", "fb.com")),
    ("Reddit", ("reddit.com", "redd.it", "v.redd.it")),
    ("Pinterest", ("pinterest.com", "pin.it", "in.pinterest.com")),
    ("SoundCloud", ("soundcloud.com", "on.soundcloud.com")),
    ("Vimeo", ("vimeo.com", "player.vimeo.com")),
    ("Twitch", ("twitch.tv", "clips.twitch.tv")),
    ("Dailymotion", ("dailymotion.com", "dai.ly")),
    ("Threads", ("threads.net", "threads.com")),
    ("Snapchat", ("snapchat.com", "t.snapchat.com")),
    ("LinkedIn", ("linkedin.com", "lnkd.in")),
)

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
    }
)


class UnsafeURLError(ValueError):
    """Raised when a URL fails SSRF or scheme validation."""


def extract_url(text: str | None) -> str | None:
    """Extract the first HTTP/HTTPS URL from a Telegram message string."""
    if not text:
        return None
    match = URL_RE.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,;:!?]>}\"'")


def _match_host(host: str, domains: tuple[str, ...]) -> bool:
    host_l = host.lower().rstrip(".")
    return any(host_l == d or host_l.endswith("." + d) for d in domains)


def detect_platform(url: str) -> str:
    """Return friendly platform label for a URL."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    for label, domains in PLATFORM_RULES:
        if _match_host(host, domains):
            return label
    if is_direct_file_url(url):
        return "Direct File"
    return "Web Media"


def is_direct_file_url(url: str) -> bool:
    """Return True when the URL path ends with a recognized downloadable file extension."""
    path = urlsplit(url).path.lower()
    ext = Path(path).suffix
    return ext in ALL_DIRECT_EXTENSIONS


def classify_extension(filename_or_path: str) -> str:
    """Classify a filename into Telegram upload media type: video, audio, photo, or document."""
    ext = Path(filename_or_path).suffix.lower()
    if ext in DIRECT_VIDEO_EXTENSIONS:
        return "video"
    if ext in DIRECT_AUDIO_EXTENSIONS:
        return "audio"
    if ext in DIRECT_IMAGE_EXTENSIONS:
        return "photo"
    return "document"


def is_social_carousel_platform(url: str) -> bool:
    """Return True for platforms where a single post URL often wraps multiple images/videos."""
    host = (urlsplit(url).hostname or "").lower()
    return _match_host(host, ("instagram.com", "instagr.am", "x.com", "twitter.com", "tiktok.com"))


def canonicalize_url(url: str) -> str:
    """Normalize a URL for cache deduplication while preserving meaningful query params."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    netloc = host if (port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443)) else f"{host}:{port}"
    path = parts.path or "/"

    # Normalize youtu.be/<id> to canonical watch?v=<id>
    if host == "youtu.be" and path.strip("/"):
        video_id = path.strip("/").split("/")[0]
        return f"https://www.youtube.com/watch?v={video_id}"

    # Normalize m.youtube.com -> www.youtube.com
    if host in {"m.youtube.com", "youtube.com"}:
        netloc = "www.youtube.com"
        if path.startswith("/shorts/"):
            video_id = path.removeprefix("/shorts/").split("/")[0]
            if video_id:
                return f"https://www.youtube.com/watch?v={video_id}"

    # Normalize x/twitter mirror hosts
    if host in {"twitter.com", "mobile.twitter.com", "fxtwitter.com", "vxtwitter.com"}:
        netloc = "x.com"

    query_items = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    query_items.sort()
    query = urlencode(query_items)

    # Strip trailing slash except root
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    return urlunsplit((scheme, netloc, path, query, ""))


def is_ip_public(ip_str: str) -> bool:
    """Return True strictly for globally routable unicast IP addresses."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def validate_url_syntax(url: str) -> tuple[str, int]:
    """Validate URL scheme, hostname, and return (hostname, port)."""
    if not url or len(url) > 2048:
        raise UnsafeURLError("URL is empty or too long.")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in {"http", "https"}:
        raise UnsafeURLError("Only http:// and https:// URLs are supported.")
    if parts.username or parts.password:
        raise UnsafeURLError("URLs with embedded credentials are not allowed.")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL is missing a valid hostname.")
    if host in BLOCKED_HOSTNAMES or host.endswith(".local") or host.endswith(".internal"):
        raise UnsafeURLError("Access to local or internal hosts is blocked.")
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    return host, port


async def validate_public_url(url: str) -> str:
    """Validate URL syntax and confirm every resolved IP address is globally routable."""
    host, port = validate_url_syntax(url)

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not is_ip_public(host):
            raise UnsafeURLError("Access to private or reserved IP addresses is blocked.")
        return url

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.run_in_executor(
            None,
            lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM),
        )
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve hostname '{host}'.") from exc

    if not infos:
        raise UnsafeURLError(f"Hostname '{host}' did not resolve to any address.")

    for info in infos:
        ip_str = info[4][0]
        if not is_ip_public(ip_str):
            raise UnsafeURLError("Resolved IP address is private or restricted.")
    return url
