"""HTTP 429 resilience helpers: proxy pool rotation, TTL probe cache, and rate-limit tracking."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")


class ProxyPool:
    """Thread-safe round-robin proxy selector with per-proxy 429 cooldown quarantine."""

    def __init__(self, proxies: tuple[str, ...] = (), *, cooldown_seconds: int = 120) -> None:
        self._proxies = tuple(p.strip() for p in proxies if p.strip())
        self._cooldown_seconds = max(10, cooldown_seconds)
        self._lock = threading.Lock()
        self._index = 0
        self._cooldowns: dict[str, float] = {}

    def __len__(self) -> int:
        return len(self._proxies)

    @property
    def configured(self) -> bool:
        return bool(self._proxies)

    def healthy_count(self) -> int:
        now = time.monotonic()
        with self._lock:
            return sum(1 for p in self._proxies if self._cooldowns.get(p, 0.0) <= now)

    def ordered_candidates(self, *, max_items: int = 3) -> list[str | None]:
        """Return up to max_items proxy URLs in round-robin order (healthy first).

        Returns ``[None]`` when no proxies are configured so callers run directly.
        """
        if not self._proxies:
            return [None]
        now = time.monotonic()
        with self._lock:
            n = len(self._proxies)
            rotated = [self._proxies[(self._index + i) % n] for i in range(n)]
            self._index = (self._index + 1) % n
            healthy = [p for p in rotated if self._cooldowns.get(p, 0.0) <= now]
            cooling = sorted(
                (p for p in rotated if self._cooldowns.get(p, 0.0) > now),
                key=lambda p: self._cooldowns[p],
            )
        combined = healthy + cooling
        return combined[:max(1, min(max_items, len(combined)))]

    def mark_rate_limited(self, proxy: str | None) -> None:
        if not proxy:
            return
        with self._lock:
            self._cooldowns[proxy] = time.monotonic() + self._cooldown_seconds

    def mark_success(self, proxy: str | None) -> None:
        if not proxy:
            return
        with self._lock:
            self._cooldowns.pop(proxy, None)


class TTLCache(Generic[T]):
    """Bounded thread-safe in-memory LRU/TTL cache preventing duplicate upstream probes."""

    def __init__(self, *, max_size: int = 200, ttl_seconds: int = 900) -> None:
        self._max_size = max(1, max_size)
        self._ttl = max(1, ttl_seconds)
        self._lock = threading.Lock()
        self._data: OrderedDict[str, tuple[float, T]] = OrderedDict()

    def get(self, key: str) -> T | None:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return value

    def set(self, key: str, value: T) -> None:
        expires_at = time.monotonic() + self._ttl
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            while len(self._data) > self._max_size:
                self._data.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def __len__(self) -> int:
        now = time.monotonic()
        with self._lock:
            expired = [k for k, (exp, _) in self._data.items() if exp <= now]
            for k in expired:
                self._data.pop(k, None)
            return len(self._data)


@dataclass(slots=True)
class PlatformStats:
    rate_limit_hits: int = 0
    last_hit_at: float = 0.0
    consecutive_hits: int = 0


class RateLimitTracker:
    """Tracks HTTP 429 hits per platform for diagnostics and cooldown warnings."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stats: dict[str, PlatformStats] = {}

    def record_429(self, platform: str) -> None:
        now = time.time()
        with self._lock:
            st = self._stats.setdefault(platform, PlatformStats())
            st.rate_limit_hits += 1
            st.consecutive_hits += 1
            st.last_hit_at = now

    def record_success(self, platform: str) -> None:
        with self._lock:
            st = self._stats.get(platform)
            if st is not None:
                st.consecutive_hits = 0

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {
                name: {
                    "hits": st.rate_limit_hits,
                    "consecutive": st.consecutive_hits,
                }
                for name, st in sorted(self._stats.items())
                if st.rate_limit_hits > 0
            }
