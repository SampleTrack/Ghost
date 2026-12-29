import time

from bot.config import parse_proxy_list
from bot.core.resilience import ProxyPool, RateLimitTracker, TTLCache
from bot.downloaders.ytdlp_engine import (
    build_retry_strategies,
    friendly_ytdlp_error,
    is_rate_limit_error,
    is_retryable_error,
)


def test_parse_proxy_list_merges_and_dedupes() -> None:
    res = parse_proxy_list("http://p1:8080, http://p2:8080\nhttp://p1:8080", "http://p3:8080")
    assert res == ("http://p1:8080", "http://p2:8080", "http://p3:8080")


def test_proxy_pool_rotates_and_quarantines() -> None:
    pool = ProxyPool(("http://p1:1", "http://p2:2"), cooldown_seconds=60)
    first = pool.ordered_candidates(max_items=2)
    assert first == ["http://p1:1", "http://p2:2"]
    assert pool.healthy_count() == 2

    pool.mark_rate_limited("http://p1:1")
    assert pool.healthy_count() == 1
    cands = pool.ordered_candidates(max_items=2)
    assert cands[0] == "http://p2:2"

    pool.mark_success("http://p1:1")
    assert pool.healthy_count() == 2


def test_ttl_cache_expiry_and_lru() -> None:
    cache: TTLCache[str] = TTLCache(max_size=2, ttl_seconds=1)
    cache.set("a", "1")
    cache.set("b", "2")
    assert cache.get("a") == "1"  # refreshes "a"
    cache.set("c", "3")  # evicts "b"
    assert cache.get("b") is None
    assert cache.get("a") == "1"
    assert cache.get("c") == "3"

    short: TTLCache[str] = TTLCache(max_size=2, ttl_seconds=1)
    short.set("k", "v")
    time.sleep(1.05)
    assert short.get("k") is None


def test_rate_limit_tracker() -> None:
    tracker = RateLimitTracker()
    tracker.record_429("Instagram")
    tracker.record_429("Instagram")
    snap = tracker.snapshot()
    assert snap["Instagram"] == {"hits": 2, "consecutive": 2}
    tracker.record_success("Instagram")
    assert tracker.snapshot()["Instagram"] == {"hits": 2, "consecutive": 0}


def test_retry_strategy_ladders() -> None:
    yt_strats = build_retry_strategies(
        "https://www.youtube.com/watch?v=abc",
        has_cookies=True,
        impersonate="chrome",
        proxy_candidates=["http://p1:8080", "http://p2:8080"],
    )
    assert yt_strats[0].name == "yt-primary"
    assert yt_strats[0].impersonate_client is None  # plain Python IPv4 first (fast DNS)
    assert yt_strats[1].youtube_clients == ("android_vr", "visionos")
    assert any(s.youtube_clients == ("visionos",) and not s.use_cookies for s in yt_strats)
    assert any(s.youtube_clients == ("tv", "mweb") for s in yt_strats)
    assert yt_strats[-1].impersonate_client == "chrome"  # curl_cffi fallback only

    ig_strats = build_retry_strategies(
        "https://www.instagram.com/reel/XYZ/",
        has_cookies=True,
        impersonate="chrome",
        proxy_candidates=["http://p1:8080", "http://p2:8080"],
    )
    assert ig_strats[0].impersonate_client is None
    assert any(s.proxy == "http://p2:8080" for s in ig_strats)
    assert any(not s.use_cookies for s in ig_strats)
    assert any(s.impersonate_client == "chrome" for s in ig_strats)
    assert any(s.impersonate_client == "safari" for s in ig_strats)


def test_error_classification_and_messages() -> None:
    e429 = RuntimeError("ERROR: HTTP Error 429: Too Many Requests")
    assert is_rate_limit_error(e429)
    assert is_retryable_error(e429)
    assert is_retryable_error(RuntimeError("Failed to perform, curl: (6) Could not resolve host"))
    assert is_retryable_error(RuntimeError("WARNING: Instagram API is not granting access"))
    assert is_retryable_error(RuntimeError("ERROR: [youtube] A_fZnOwpj-s: Failed to extract any player response"))
    assert is_retryable_error(RuntimeError("ERROR: [youtube] A_fZnOwpj-s: This video is DRM protected"))
    assert not is_retryable_error(RuntimeError("Private video"))
    assert not is_retryable_error(RuntimeError("File is larger than max-filesize"))

    admin_msg = friendly_ytdlp_error(
        e429, 200, platform="Instagram", has_cookies=False, has_proxies=False, has_cobalt=False, is_admin=True
    )
    assert "Instagram" in admin_msg
    assert "/setcookies" in admin_msg
    assert "YTDLP_PROXIES" in admin_msg

    user_msg = friendly_ytdlp_error(
        e429, 200, platform="Instagram", has_cookies=False, has_proxies=False, has_cobalt=False, is_admin=False
    )
    assert "Instagram" in user_msg
    assert "/setcookies" not in user_msg

    dns_msg = friendly_ytdlp_error(
        RuntimeError("\x1b[0;31mERROR:\x1b[0m curl: (6) Could not resolve host https://example.com/?t=secret"),
        200,
        platform="YouTube",
    )
    assert "DNS" in dns_msg
    assert "\x1b" not in dns_msg
    assert "secret" not in dns_msg

    unknown_msg = friendly_ytdlp_error(
        RuntimeError("ERROR: Weird extractor failure 123"),
        200,
        platform="Instagram",
    )
    assert "Weird extractor failure 123" in unknown_msg
    assert "Instagram" in unknown_msg

    pr_msg = friendly_ytdlp_error(
        RuntimeError(
            "ERROR: [youtube] A_fZnOwpj-s: Failed to extract any player response; "
            "please report this issue on https://github.com/yt-dlp/yt-dlp/issues?q= , "
            "filling out the appropriate issue template. Confirm you are on the latest version using yt-dlp -U"
        ),
        200,
        platform="YouTube",
        is_admin=True,
    )
    assert "server's IP" in pr_msg
    assert "please report this issue" not in pr_msg.lower()
    assert "/setcookies" in pr_msg
    assert "YTDLP_PROXIES" in pr_msg

    ig_fmt_msg = friendly_ytdlp_error(
        RuntimeError("ERROR: [Instagram] abc: No video formats found"),
        200,
        platform="Instagram",
        is_admin=True,
    )
    assert "Deno" not in ig_fmt_msg
    assert "FFmpeg" not in ig_fmt_msg
    assert "/setcookies" in ig_fmt_msg
