# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.3] - 2026-12-29

### Fixed
- Stripped `yt-dlp`'s `; please report this issue on ... Confirm you are on the latest version using yt-dlp -U` boilerplate inside `sanitize_error_detail()`.
- Added dedicated guidance for `"Failed to extract any player response"` / `"All player responses are invalid"` explaining that the platform blocked/withheld player data from the server IP across all fallback clients (with admin hints for `/setcookies`, `YTDLP_PROXIES`, or `COBALT_API_URL`).
- Fixed `"No video formats found"` / `"Requested format is not available"` messaging so FFmpeg/Deno tips only appear for YouTube, while Instagram and other platforms point to photo-only/private/server-IP causes.

## [1.1.2] - 2026-12-29

### Fixed
- **Bundled Deno JS runtime via PyPI (`yt-dlp[default,curl-cffi,deno]==2026.12.12`)**: Native Python Render services now get `Deno JS: OK` automatically without switching to Docker. Removed duplicate `denoland/deno` copy from `Dockerfile`.
- Added `_find_deno_path()` checking both `PATH` and `sys.executable`'s directory (`.venv/bin/deno`) and passed explicit `{"deno": {"path": deno_path}}` to `yt-dlp`.
- Added `"failed to extract"`, `"player response"`, `"initial data"`, and `"drm protected"` to `is_retryable_error()` so the YouTube fallback ladder no longer aborts on Attempt 1.
- Promoted `("android_vr", "visionos")` and `("visionos",)` ahead of `tv,mweb` and `web_safari,web_embedded` in the YouTube strategy ladder (verified live against `A_fZnOwpj-s` returning 42–43 formats in `1.2–1.9s`).

## [1.1.1] - 2026-12-29

### Fixed
- **30–60× faster YouTube/Instagram probing:** Switched `build_retry_strategies()` to try fast native Python IPv4 (`~1.1s`) **first** and use `curl_cffi` impersonation only as a fallback, avoiding `curl: (6)` c-ares DNS timeout stalls (`31–61s`) observed in containerized Linux environments.
- Set default `YTDLP_SLEEP_REQUESTS` from `0.5` to `0.0` so single probes don't pause repeatedly before every API call (retry backoff still paces failed attempts).
- Expanded `is_retryable_error()` to catch `curl:` / DNS / SSL / `Instagram API is not granting access` / `empty media response` / `unable to extract` / `HTTP 400` errors so the fallback ladder actually runs.
- Replaced the opaque catch-all error message in `friendly_ytdlp_error()` with ANSI-stripped, URL-redacted real error summaries plus dedicated DNS/network and format-unavailable guidance.

## [1.1.0] - 2026-12-29

### Added
- **Multi-layer HTTP 429 & anti-bot resilience suite**:
  - `curl-cffi` TLS/JA3 browser impersonation via `yt-dlp[default,curl-cffi]==2026.12.12` (configurable via `YTDLP_IMPERSONATE`, default `chrome`).
  - `force_ipv4` (`YTDLP_FORCE_IPV4=true`), request pacing (`YTDLP_SLEEP_REQUESTS=0.5`), and exponential `retry_sleep_functions`.
  - Automatic platform-specific retry ladder in `ytdlp_engine.py` with YouTube player-client rotation (`tv`/`mweb`, `web_safari`/`web_embedded`, anonymous `android_vr`), alternate impersonation (`safari`), and anonymous fallback when cookies trigger 429/bot checks.
  - Rotating `ProxyPool` (`YTDLP_PROXIES`, comma/whitespace-separated, backward-compatible with `YTDLP_PROXY`) with automatic 120s cooldown quarantine on HTTP 429.
  - Cache-first MongoDB probe lookup (`url_hash` sparse index + `CacheRepository.find_by_url`) and bounded 15-minute in-memory `TTLCache` for probe results (zero upstream hits for repeat links).
  - Optional self-hosted Cobalt v10/v11 API fallback (`COBALT_API_URL`, `COBALT_API_KEY`) in `bot/downloaders/cobalt_engine.py` with SSRF checks and streaming size enforcement.
  - Admin `/diag` command (and 429 summary in `/stats`) showing `ffmpeg`, `deno`, `curl_cffi`, IPv4, impersonation, cookies, proxy health, Cobalt status, probe cache size, and per-platform 429 counters.
- Added unit tests in `tests/test_resilience.py` and `tests/test_cobalt.py`.

### Changed
- Improved `friendly_ytdlp_error()` to name the affected platform and give admins actionable hints (`/setcookies`, `YTDLP_PROXIES`, `COBALT_API_URL`, `/diag`).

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
