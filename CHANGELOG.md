# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.2] - 2026-12-29

### Fixed
- Replaced removed `disable_web_page_preview=True` kwarg on `Message.reply_text` / `Message.edit_text` with `link_preview_options=LinkPreviewOptions(is_disabled=True)` for Kurigram `2.2.28` compatibility (`start.py` and `download.py`).
- Added an AST compatibility test (`tests/test_kurigram_compat.py`) verifying every Kurigram method and `InputMedia*` keyword argument used in `bot/` matches the installed library signatures.

## [1.0.1] - 2026-12-29

### Fixed
- Fixed startup crash (`MongoDB WriteError code 40`: updating `schema_version` in both `$setOnInsert` and `$set`) in `SettingsRepository.ensure_initialized()`.
- Added regression tests verifying update operators in `SettingsRepository` and `UsersRepository` never target overlapping field paths.

## [1.0.0] - 2026-12-29

### Added
- Initial production-ready release of the multi-platform Telegram Media & Document Downloader Bot.
- **Kurigram (`2.2.28`)** MTProto client with `kuricrypt` + `uvloop` (`[fast]` extra) and `in_memory=True` session handling for ephemeral Render containers.
- **Multi-platform media downloader (`yt-dlp[default]==2026.12.12`)** supporting YouTube, YouTube Music, Instagram (Reels, Posts, Carousels up to 10 items), TikTok, X/Twitter, Facebook, Reddit, Pinterest, SoundCloud, Vimeo, Twitch clips, Dailymotion, Threads, and 1,000+ yt-dlp extractors.
- **Deno JS runtime + FFmpeg** bundled in the Docker image for YouTube JS challenges, video+audio merging, and MP3/M4A audio extraction.
- **Streaming direct file & document downloader (`aiohttp` + `aiofiles`)** supporting PDF, ZIP, RAR, 7Z, APK, DOCX, XLSX, PPTX, TXT, EPUB, and direct audio/video/image links with 64 KB chunk streaming and strict size caps.
- **SSRF & security protections**: DNS resolution validation blocking private/loopback/link-local/metadata IPs, manual redirect re-validation (max 5 hops), filename sanitization, secret/token/URI log redaction, callback ownership checks, and `0600` cookie file permissions.
- **Interactive format/quality picker** (`360p–1080p MP4`, `Best Video`, `Document`, `Audio MP3`, `Audio M4A`, `Carousel`) backed by MongoDB TTL pending job tokens so `callback_data` stays well under 64 bytes.
- **Throttled live progress bar** with Cancel button (FloodWait-safe edits every ≥3s).
- **MongoDB Atlas M0-friendly database layer** (`motor==3.7.1`, `pymongo==4.20.3`, `dnspython==2.9.2`) with minimal TTL indexes for `media_cache` (instant `file_id` replay) and `pending_jobs`, plus `users` and `bot_settings` (`schema_version: 1`).
- **Admin management suite**: `/stats`, `/broadcast`, `/ban`, `/unban`, `/settings`, `/setforcesub`, `/setcookies`, `/cookiestatus`, `/clearcookies`, `/maintenance`.
- **Cookie persistence**: `COOKIES_BASE64` environment variable fallback plus admin `/setcookies` upload validated as Netscape cookie format and persisted in MongoDB.
- **Render deployment support**: `Dockerfile` (Python 3.12-slim + FFmpeg + Deno, non-root user), `render.yaml` Blueprint, and `aiohttp` `GET`/`HEAD` `/` and `/health` JSON endpoints.
- **Versioning & CI**: single-source `VERSION` file synced into `pyproject.toml`, `bot/version.py`, `/version`, `/about`, `/ping`, `/stats`, startup notification, and `/health`, plus GitHub Actions CI enforcing Ruff, syntax checks, pytest, tag-vs-`VERSION` match, and Docker build.
