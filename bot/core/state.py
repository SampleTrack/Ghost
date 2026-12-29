"""Shared runtime state attached to the Telegram client instance."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bot.core.resilience import ProxyPool, RateLimitTracker, TTLCache

if TYPE_CHECKING:
    from bot.config import Settings
    from bot.db.mongo import Database
    from bot.utils.cookies import CookieManager


@dataclass
class AppState:
    """In-memory runtime state shared across handlers and the health web server."""

    config: Settings
    db: Database
    cookies: CookieManager
    started_at: float = field(default_factory=time.monotonic)
    bot_username: str | None = None
    _semaphore: asyncio.Semaphore | None = field(default=None, init=False, repr=False)
    proxy_pool: ProxyPool = field(init=False, repr=False)
    probe_cache: TTLCache[Any] = field(init=False, repr=False)
    rate_limits: RateLimitTracker = field(init=False, repr=False)
    _cancel_events: dict[str, threading.Event] = field(default_factory=dict, init=False, repr=False)
    _job_owners: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _user_last_req: dict[int, float] = field(default_factory=dict, init=False, repr=False)
    _active_jobs: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self._semaphore = asyncio.Semaphore(self.config.max_concurrent_downloads)
        self.proxy_pool = ProxyPool(self.config.ytdlp_proxies)
        self.probe_cache = TTLCache(max_size=200, ttl_seconds=900)
        self.rate_limits = RateLimitTracker()

    @property
    def semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self.config.max_concurrent_downloads)
        return self._semaphore

    @property
    def active_jobs(self) -> int:
        return self._active_jobs

    @property
    def uptime_seconds(self) -> int:
        return int(max(0.0, time.monotonic() - self.started_at))

    def register_job(self, token: str, user_id: int) -> threading.Event:
        """Register an active cancellable job using a thread-safe Event."""
        event = threading.Event()
        self._cancel_events[token] = event
        self._job_owners[token] = user_id
        self._active_jobs += 1
        return event

    def finish_job(self, token: str) -> None:
        """Remove job tracking and decrement active job count."""
        if token in self._cancel_events:
            self._cancel_events.pop(token, None)
            self._job_owners.pop(token, None)
            self._active_jobs = max(0, self._active_jobs - 1)

    def cancel_job(self, token: str, requester_id: int) -> str:
        """Attempt to cancel a running job. Returns status: 'cancelled', 'forbidden', or 'missing'."""
        event = self._cancel_events.get(token)
        if event is None:
            return "missing"
        owner_id = self._job_owners.get(token)
        if requester_id != owner_id and requester_id not in self.config.admin_ids:
            return "forbidden"
        event.set()
        return "cancelled"

    def check_cooldown(self, user_id: int) -> int:
        """Return remaining cooldown seconds (0 if allowed) and record attempt when allowed."""
        cooldown = self.config.user_cooldown_seconds
        if cooldown <= 0 or user_id in self.config.admin_ids:
            return 0
        now = time.monotonic()
        last = self._user_last_req.get(user_id, 0.0)
        elapsed = now - last
        if elapsed < cooldown:
            return max(1, int(cooldown - elapsed + 0.99))
        self._user_last_req[user_id] = now
        # Prevent unbounded memory growth on long-running bots
        if len(self._user_last_req) > 5000:
            cutoff = now - max(cooldown * 4, 60)
            self._user_last_req = {uid: ts for uid, ts in self._user_last_req.items() if ts >= cutoff}
        return 0
