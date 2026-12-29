from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from bot.config import Settings
from bot.core.state import AppState
from bot.core.web import create_web_app
from bot.utils.cookies import CookieManager
from bot.version import APP_VERSION, SCHEMA_VERSION


class _FakeDB:
    async def ping(self) -> bool:
        return True


async def test_health_endpoints(tmp_path: Path) -> None:
    cfg = Settings(
        api_id=1,
        api_hash="abcdef",
        bot_token="123456:ABCDEF",
        mongo_uri="mongodb://localhost:27017/test",
        temp_dir=tmp_path,
    )
    state = AppState(config=cfg, db=_FakeDB(), cookies=CookieManager(tmp_path))  # type: ignore[arg-type]
    state.bot_username = "sample_dl_bot"
    app = create_web_app(state)

    async with TestClient(TestServer(app)) as client:
        r_root = await client.get("/")
        assert r_root.status == 200
        body_root = await r_root.json()
        assert body_root["version"] == APP_VERSION

        r_head = await client.head("/health")
        assert r_head.status == 200

        r_health = await client.get("/health")
        assert r_health.status == 200
        data = await r_health.json()
        assert data["status"] == "ok"
        assert data["version"] == APP_VERSION
        assert data["schema_version"] == SCHEMA_VERSION
        assert data["db_connected"] is True
        assert data["bot_username"] == "sample_dl_bot"
        assert "mongo_uri" not in data
        assert "bot_token" not in data
