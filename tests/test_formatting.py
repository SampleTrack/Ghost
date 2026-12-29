from bot.logger import RedactingFilter
from bot.utils.formatting import (
    build_media_caption,
    format_bytes,
    format_duration,
    format_progress_bar,
    sanitize_filename,
)


def test_format_helpers() -> None:
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.5 KB"
    assert format_bytes(5 * 1024 * 1024) == "5.0 MB"
    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"
    bar = format_progress_bar(50.0, width=10)
    assert bar == "█████░░░░░"


def test_sanitize_filename() -> None:
    assert sanitize_filename("../../etc/passwd") == "etc_passwd"
    assert sanitize_filename('bad<>:"/\\|?*name.pdf') == "bad_name.pdf"
    assert sanitize_filename("...") == "download"
    long_name = "a" * 150 + ".mp4"
    sanitized = sanitize_filename(long_name, max_length=60)
    assert sanitized.endswith(".mp4")
    assert len(sanitized) <= 60


def test_build_media_caption_escapes_html() -> None:
    caption = build_media_caption(
        title="Track <1> & Friends",
        platform="YouTube",
        quality_label="720p MP4",
        size_bytes=12_345_678,
        bot_username="@mybot",
        source_url="https://youtube.com/watch?v=1",
        cached=True,
    )
    assert "&lt;1&gt; &amp; Friends" in caption
    assert "Instant cache" in caption
    assert "@mybot" in caption
    assert len(caption) <= 1024


def test_log_redacting_filter() -> None:
    import logging

    filt = RedactingFilter(secrets=("super-secret-hash",))
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="uri=mongodb+srv://alice:s3cr3t@cluster.mongodb.net/db token=123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 hash=super-secret-hash",
        args=(),
        exc_info=None,
    )
    assert filt.filter(record)
    assert "s3cr3t" not in record.msg
    assert "super-secret-hash" not in record.msg
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456" not in record.msg
