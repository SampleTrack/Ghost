from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from bot.downloaders import direct_engine
from bot.downloaders.detector import UnsafeURLError
from bot.downloaders.direct_engine import (
    DirectDownloadError,
    download_direct_file,
    extract_filename_from_headers,
)


def test_extract_filename_from_headers() -> None:
    assert (
        extract_filename_from_headers(
            "https://example.com/dl?id=1",
            "attachment; filename*=UTF-8''my%20report.pdf",
            "application/pdf",
        )
        == "my report.pdf"
    )
    assert (
        extract_filename_from_headers(
            "https://example.com/files/archive.zip",
            None,
            "application/zip",
        )
        == "archive.zip"
    )
    assert (
        extract_filename_from_headers(
            "https://example.com/download",
            None,
            "application/pdf",
        )
        == "download.pdf"
    )


async def test_direct_download_streams_and_enforces_limit(tmp_path: Path) -> None:
    payload = b"x" * 4096

    async def handle_ok(_req: web.Request) -> web.Response:
        return web.Response(
            body=payload,
            headers={
                "Content-Type": "application/pdf",
                "Content-Disposition": 'attachment; filename="test.pdf"',
                "Content-Length": str(len(payload)),
            },
        )

    app = web.Application()
    app.router.add_get("/file.pdf", handle_ok)

    async def _allow_local(url: str) -> str:
        return url

    async with TestServer(app) as server:
        url = str(server.make_url("/file.pdf"))
        with patch.object(direct_engine, "validate_public_url", side_effect=_allow_local):
            item = await download_direct_file(url, job_dir=tmp_path / "ok", max_bytes=10_000)
            assert item.path.name == "test.pdf"
            assert item.size_bytes == len(payload)
            assert item.path.read_bytes() == payload

            with pytest.raises(DirectDownloadError, match="limit"):
                await download_direct_file(url, job_dir=tmp_path / "too_big", max_bytes=1024)


async def test_direct_download_blocks_redirect_to_private_ip(tmp_path: Path) -> None:
    async def handle_redir(_req: web.Request) -> web.Response:
        raise web.HTTPFound("http://127.0.0.1/internal")

    app = web.Application()
    app.router.add_get("/redir", handle_redir)

    real_validate = direct_engine.validate_public_url

    async def _allow_only_first(url: str) -> str:
        if "/redir" in url:
            return url
        return await real_validate(url)

    async with TestServer(app) as server:
        url = str(server.make_url("/redir"))
        with patch.object(direct_engine, "validate_public_url", side_effect=_allow_only_first):
            with pytest.raises(UnsafeURLError):
                await download_direct_file(url, job_dir=tmp_path / "redir", max_bytes=10_000)
