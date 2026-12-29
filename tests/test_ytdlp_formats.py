from bot.downloaders.ytdlp_engine import build_format_options, friendly_ytdlp_error


def test_build_format_options_filters_oversized_and_groups() -> None:
    info = {
        "formats": [
            {"vcodec": "none", "acodec": "mp4a.40.2", "filesize": 5_000_000},
            {"vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 120_000_000},
            {"vcodec": "avc1", "acodec": "none", "height": 720, "filesize": 40_000_000},
            {"vcodec": "avc1", "acodec": "none", "height": 360, "filesize": 15_000_000},
        ]
    }
    opts = build_format_options(info, max_bytes=100 * 1024 * 1024)
    keys = [o["key"] for o in opts]
    assert "v1080" not in keys  # 125 MB > 100 MB cap
    assert "v720" in keys
    assert "v360" in keys
    assert "best" in keys
    assert "doc" in keys
    assert "m4a" in keys


def test_build_format_options_carousel() -> None:
    info = {"entries": [{"id": "1"}, {"id": "2"}, {"id": "3"}]}
    opts = build_format_options(info, max_bytes=200 * 1024 * 1024)
    assert opts[0]["key"] == "carousel"
    assert "3 items" in opts[0]["label"]


def test_friendly_ytdlp_error() -> None:
    assert "size limit" in friendly_ytdlp_error(RuntimeError("File is larger than max-filesize"), 200)
    assert "sign-in" in friendly_ytdlp_error(RuntimeError("Sign in to confirm you're not a bot"), 200)
    assert "private" in friendly_ytdlp_error(RuntimeError("Private video"), 200)
