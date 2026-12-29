from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

from bot.downloaders.cobalt_engine import download_with_cobalt


async def test_cobalt_tunnel_download(tmp_path: Path) -> None:
    media_bytes = b"FAKE_MP4_DATA" * 100

    async def handle_root(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "tunnel",
                "url": f"{base_url}/tunnel/file1",
                "filename": "reel_123.mp4",
            }
        )

    async def handle_tunnel(_req: web.Request) -> web.Response:
        return web.Response(
            body=media_bytes,
            headers={"Content-Type": "video/mp4", "Content-Length": str(len(media_bytes))},
        )

    app = web.Application()
    app.router.add_post("/", handle_root)
    app.router.add_get("/tunnel/file1", handle_tunnel)

    async with TestServer(app) as server:
        base_url = str(server.make_url("")).rstrip("/")
        items = await download_with_cobalt(
            "https://www.instagram.com/reel/ABC/",
            cobalt_api_url=base_url,
            cobalt_api_key="test-key",
            format_key="v720",
            job_dir=tmp_path,
            max_bytes=1024 * 1024,
        )
        assert len(items) == 1
        assert items[0].path.name == "reel_123.mp4"
        assert items[0].size_bytes == len(media_bytes)
        assert items[0].media_type == "video"


async def test_cobalt_picker_audio(tmp_path: Path) -> None:
    async def handle_root(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "picker",
                "picker": [
                    {"type": "video", "url": f"{base_url}/t1"},
                    {"type": "photo", "url": f"{base_url}/t2"},
                ],
            }
        )

    async def handle_media(_req: web.Request) -> web.Response:
        return web.Response(body=b"media-bytes")

    app = web.Application()
    app.router.add_post("/", handle_root)
    app.router.add_get("/t1", handle_media)
    app.router.add_get("/t2", handle_media)

    async with TestServer(app) as server:
        base_url = str(server.make_url("")).rstrip("/")
        items = await download_with_cobalt(
            "https://www.instagram.com/p/CAROUSEL/",
            cobalt_api_url=base_url,
            cobalt_api_key=None,
            format_key="carousel",
            job_dir=tmp_path,
            max_bytes=1024 * 1024,
        )
        assert len(items) == 2
        assert items[0].media_type == "video"
        assert items[1].media_type == "photo"
