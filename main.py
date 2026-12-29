"""Entrypoint launching the Render health server and Kurigram Telegram bot."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from bot.config import load_settings
from bot.core.client import create_bot_client, notify_startup, register_bot_commands
from bot.core.state import AppState
from bot.core.web import start_web_server
from bot.db.mongo import Database
from bot.logger import configure_logging
from bot.utils.cookies import CookieManager
from bot.utils.fs import cleanup_stale_jobs
from bot.version import APP_NAME, get_version_label

logger = logging.getLogger(__name__)


async def run_bot() -> None:
    config = load_settings()
    configure_logging(config.log_level, secrets=config.secret_values())

    logger.info("Starting %s %s", APP_NAME, get_version_label())
    cleanup_stale_jobs(config.temp_dir)

    db = Database(config)
    await db.connect()

    settings_doc = await db.settings.get() if db.settings else {}
    cookies = CookieManager(config.temp_dir, env_cookies_b64=config.cookies_base64)
    cookies.load_initial(db_cookies_b64=settings_doc.get("cookies_b64"))

    state = AppState(config=config, db=db, cookies=cookies)
    app = create_bot_client(config)
    app.state = state  # type: ignore[attr-defined]

    web_runner = await start_web_server(state)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    try:
        await app.start()
        me = await app.get_me()
        state.bot_username = me.username
        logger.info("Bot logged in as @%s (id=%s)", me.username, me.id)

        await register_bot_commands(app, config.admin_ids)
        await notify_startup(app, config)

        await stop_event.wait()
    finally:
        logger.info("Shutting down gracefully...")
        try:
            if app.is_connected:
                await app.stop()
        except Exception as exc:
            logger.debug("Bot stop error: %s", exc)
        await web_runner.cleanup()
        await db.close()
        cleanup_stale_jobs(config.temp_dir)
        logger.info("Shutdown complete")


def main() -> None:
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"Fatal startup error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
