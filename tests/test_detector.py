import pytest

from bot.downloaders.detector import (
    UnsafeURLError,
    canonicalize_url,
    classify_extension,
    detect_platform,
    extract_url,
    is_direct_file_url,
    is_ip_public,
    validate_public_url,
    validate_url_syntax,
)


def test_extract_url() -> None:
    assert extract_url("Check this https://youtu.be/dQw4w9WgXcQ).") == "https://youtu.be/dQw4w9WgXcQ"
    assert extract_url("no link here") is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.youtube.com/watch?v=abc", "YouTube"),
        ("https://youtu.be/abc", "YouTube"),
        ("https://music.youtube.com/watch?v=abc", "YouTube Music"),
        ("https://www.instagram.com/reel/XYZ/", "Instagram"),
        ("https://x.com/user/status/123", "X / Twitter"),
        ("https://www.tiktok.com/@u/video/1", "TikTok"),
        ("https://soundcloud.com/artist/track", "SoundCloud"),
        ("https://example.com/files/report.pdf", "Direct File"),
        ("https://some-site.example/watch/123", "Web Media"),
    ],
)
def test_detect_platform(url: str, expected: str) -> None:
    assert detect_platform(url) == expected


def test_canonicalize_url() -> None:
    assert (
        canonicalize_url("https://youtu.be/abc123?si=track&t=12")
        == "https://www.youtube.com/watch?v=abc123"
    )
    assert (
        canonicalize_url("https://m.youtube.com/shorts/xyz789?feature=share")
        == "https://www.youtube.com/watch?v=xyz789"
    )
    assert (
        canonicalize_url("https://www.instagram.com/reel/ABC/?igsh=12345")
        == "https://www.instagram.com/reel/ABC"
    )
    assert canonicalize_url("https://twitter.com/u/status/1?s=20") == "https://x.com/u/status/1"


def test_direct_and_classify() -> None:
    assert is_direct_file_url("https://example.com/a/b/file.PDF?token=1")
    assert not is_direct_file_url("https://example.com/page/home")
    assert classify_extension("song.mp3") == "audio"
    assert classify_extension("clip.mp4") == "video"
    assert classify_extension("pic.webp") == "photo"
    assert classify_extension("notes.pdf") == "document"


def test_ip_public_and_ssrf_syntax() -> None:
    assert is_ip_public("93.184.216.34")
    assert not is_ip_public("127.0.0.1")
    assert not is_ip_public("10.0.0.5")
    assert not is_ip_public("172.16.0.1")
    assert not is_ip_public("192.168.1.10")
    assert not is_ip_public("169.254.169.254")
    assert not is_ip_public("::1")

    with pytest.raises(UnsafeURLError):
        validate_url_syntax("file:///etc/passwd")
    with pytest.raises(UnsafeURLError):
        validate_url_syntax("http://localhost:8080/health")
    with pytest.raises(UnsafeURLError):
        validate_url_syntax("http://metadata.google.internal/computeMetadata/v1/")
    with pytest.raises(UnsafeURLError):
        validate_url_syntax("https://user:pass@example.com/file.pdf")


async def test_validate_public_url_blocks_private_ip_literal() -> None:
    with pytest.raises(UnsafeURLError):
        await validate_public_url("http://127.0.0.1/secret")
    with pytest.raises(UnsafeURLError):
        await validate_public_url("http://169.254.169.254/latest/meta-data/")
    assert await validate_public_url("https://93.184.216.34/doc.pdf") == "https://93.184.216.34/doc.pdf"
