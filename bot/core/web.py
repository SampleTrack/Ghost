"""Lightweight aiohttp web server for Render health checks and keep-alive pings."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import psutil
from aiohttp import web

from bot.version import APP_NAME, APP_VERSION, SCHEMA_VERSION, get_commit_sha

if TYPE_CHECKING:
    from bot.core.state import AppState

logger = logging.getLogger(__name__)


def _get_memory_mb() -> float:
    try:
        rss_bytes = psutil.Process().memory_info().rss
        return round(rss_bytes / (1024 * 1024), 1)
    except Exception:
        return 0.0


async def _build_health_payload(state: AppState) -> dict[str, object]:
    db_ok = await state.db.ping()
    payload: dict[str, object] = {
        "status": "ok" if db_ok else "degraded",
        "app": APP_NAME,
        "version": APP_VERSION,
        "schema_version": SCHEMA_VERSION,
        "commit": get_commit_sha(),
        "bot_username": state.bot_username,
        "uptime_sec": state.uptime_seconds,
        "db_connected": db_ok,
        "active_jobs": state.active_jobs,
        "max_concurrent": state.config.max_concurrent_downloads,
        "memory_mb": _get_memory_mb(),
    }
    return payload


def create_web_app(state: AppState) -> web.Application:
    """Create aiohttp application exposing / and /health endpoints."""
    app = web.Application()

    async def index(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "app": APP_NAME,
                "version": APP_VERSION,
                "health": "/health",
            }
        )

    async def health(_request: web.Request) -> web.Response:
        payload = await _build_health_payload(state)
        return web.json_response(payload, status=200)

    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    return app


async def start_web_server(state: AppState) -> web.AppRunner:
    """Bind and start the health web server on configured host:port."""
    app = create_web_app(state)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host=state.config.host, port=state.config.port)
    await site.start()
    logger.info(
        "Health server listening on http://%s:%s (version=%s)",
        state.config.host,
        state.config.port,
        APP_VERSION,
    )
    return runner
