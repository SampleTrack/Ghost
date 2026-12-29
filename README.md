# Telegram Videos, Music & Documents Downloader Bot

A production-ready, Dockerized Telegram bot for downloading **videos**, **music/audio**, **carousels**, and **direct documents** from **YouTube, Instagram, TikTok, X/Twitter, Facebook, Reddit, Pinterest, SoundCloud, Vimeo**, direct HTTP/HTTPS file links, and **1,000+ `yt-dlp` sites**.

Built for **MongoDB Atlas M0** and **Render Free Tier** with strict **Semantic Versioning (`VERSION` single source of truth)**.

---

## Stack & Recommendations

| Component | Recommended Choice | Why |
|---|---|---|
| **Telegram Library** | **Kurigram (`2.2.28`)** (`[fast]`) | Original `pyrogram` is unmaintained and `pyrofork` was archived in Sep 2026. Kurigram is an actively maintained drop-in replacement (`from pyrogram import ...`) accelerated with Rust `kuricrypt` and `uvloop`. |
| **Downloader Engine** | **`yt-dlp[default]` (`2026.12.12`) + Deno + FFmpeg** | Bundles `yt-dlp-ejs` and `mutagen`; Deno solves YouTube JavaScript challenges inside Docker; FFmpeg merges DASH streams and extracts MP3/M4A audio. |
| **Direct Documents** | **`aiohttp` + `aiofiles`** | Streams PDF/ZIP/APK/DOCX/media files in 64 KB chunks with flat RAM usage, Content-Disposition filenames, and SSRF redirect re-validation. |
| **Database** | **MongoDB Atlas M0 (512 MB Free Tier)** | Persistent user records, bans, daily quotas, settings/cookies, and TTL-expiring `file_id` cache so duplicate requests deliver instantly with zero bandwidth. Minimal index footprint keeps usage small. |
| **Hosting** | **Render Free Tier (Docker Web Service)** | Docker bundles `ffmpeg` + `deno` cleanly. Exposes `GET`/`HEAD` `/health` JSON for Render health checks & UptimeRobot keep-alive. Tuned for 512 MB RAM / 0.1 CPU (`MAX_CONCURRENT_DOWNLOADS=2`). |
| **Repo & CI** | **GitHub + GitHub Actions** | Automated Ruff linting, compile checks, `pytest`, Docker build validation, and release tag vs `VERSION` verification. |

> **Tip for Render Free Tier:** Free web services spin down after ~15 minutes of inactivity. Point a free HTTP monitor (e.g. UptimeRobot) at `https://<your-service>.onrender.com/health` every 5–10 minutes to keep the bot awake. Free MongoDB Atlas M0 never expires.

---

## Features (v1.0.0)

- **Multi-platform media downloads** — YouTube (incl. Shorts & Music), Instagram (Reels, Posts, Carousels up to 10 items), TikTok, X/Twitter, Facebook, Threads, Reddit, Pinterest, SoundCloud, Vimeo, Twitch clips, Dailymotion, and 1,000+ `yt-dlp` extractors.
- **Direct document & file downloads** — PDF, ZIP, RAR, 7Z, TAR/GZ, APK, DOC/DOCX, XLS/XLSX, PPT/PPTX, TXT, CSV, EPUB, plus direct audio/video/image URLs.
- **Interactive format/quality picker** — `360p–1080p MP4`, `Best Video`, `Video as Document`, `Audio MP3`, `Audio M4A`, or `Download All` for carousels. Inline `callback_data` uses 12-char MongoDB TTL tokens (well under Telegram's 64-byte limit).
- **Live throttled progress bar & Cancel button** — FloodWait-safe edits every ≥3 seconds during downloads and Telegram uploads.
- **Instant Telegram `file_id` cache** — Repeated requests for the same URL + format reply instantly from MongoDB cache (auto-evicting stale `file_id`s).
- **Admin management suite** — `/stats`, `/broadcast`, `/ban`, `/unban`, `/settings`, `/setforcesub`, `/setcookies`, `/cookiestatus`, `/clearcookies`, `/maintenance`.
- **Optional cookies support** — Supply Netscape `cookies.txt` via `COOKIES_BASE64` env var or reply to a file with `/setcookies` (stored in MongoDB so Render redeploys keep them; written with `0600` permissions).
- **Security built in** — SSRF validation blocking private/loopback/link-local/metadata IPs on initial URL and every HTTP redirect hop, filename traversal sanitization, log redaction for tokens/URIs/cookies, ownership checks on inline buttons, non-root Docker user, and `in_memory=True` Telegram sessions.

---

## Commands

### User Commands
| Command | Description |
|---|---|
| `/start` | Welcome message, limits, and version |
| `/help` | Usage instructions and tips |
| `/dl <url>` | Download a URL (works in groups or by replying to a link) |
| `/platforms` | Supported platforms, file types, and active limits |
| `/myusage` | Check daily quota and total download stats |
| `/ping` | Check Telegram response latency, DB status, uptime & version |
| `/version` / `/about` | App version, commit SHA, schema version & stack info |

### Admin Commands (`ADMIN_IDS` only)
| Command | Description |
|---|---|
| `/stats` | Users, downloads, cache count, MongoDB storage vs 512 MB cap, RAM, active jobs, 429 hits |
| `/diag` | Runtime & anti-429 diagnostics (`ffmpeg`, `deno`, `curl_cffi`, IPv4, impersonation, cookies, proxies, Cobalt) |
| `/broadcast` | Reply to any message to broadcast it to all active users (FloodWait-safe) |
| `/ban <user_id> [reason]` | Ban a user from downloading |
| `/unban <user_id>` | Remove a user ban |
| `/settings` | View active global settings persisted in MongoDB |
| `/setforcesub <@ch \| -100... \| off>` | Require channel subscription before downloading |
| `/maintenance <on \| off>` | Temporarily restrict bot access to admins |
| `/setcookies` | Reply to a Netscape `cookies.txt` file to save/activate cookies in MongoDB |
| `/cookiestatus` | Check active cookie source and entry count (never exposes values) |
| `/clearcookies` | Wipe cookies from memory, disk, and MongoDB |

---

## Handling HTTP 429 ("Too Many Requests")

Cloud hosts like Render share datacenter IPs that YouTube, Instagram, and TikTok aggressively rate-limit. Starting in **`v1.1.0`**, the bot automatically runs a multi-layer defense:

1. **Cache-first probing** — Already-downloaded URLs reply from MongoDB `media_cache` (plus a 15-min in-memory probe cache) with **zero** upstream requests.
2. **TLS/JA3 browser impersonation** — `yt-dlp[default,curl-cffi]` impersonates Chrome/Safari (`YTDLP_IMPERSONATE=chrome`).
3. **Force IPv4 + pacing + retry ladder** — Uses IPv4 (`YTDLP_FORCE_IPV4=true`), request pacing (`YTDLP_SLEEP_REQUESTS=0.0`), YouTube client rotation (`tv`/`mweb`, `web_safari`/`web_embedded`, anonymous `android_vr`), and anonymous fallback if cookies get challenged.
4. **Proxy pool rotation** — Set `YTDLP_PROXIES` (comma/newline-separated) to rotate proxies and automatically quarantine any proxy that returns 429 for 120s.
5. **Optional Cobalt fallback** — Set `COBALT_API_URL` (and optional `COBALT_API_KEY`) to fall back to your own self-hosted [imputnet/cobalt](https://github.com/imputnet/cobalt) instance when `yt-dlp` hits 429/bot checks.

If a shared cloud IP is hard-banned, run `/diag` to verify `ffmpeg`/`deno`/`curl_cffi`, then combine `/setcookies` (from a secondary account) with `YTDLP_PROXIES` (a clean/residential proxy) or a self-hosted `COBALT_API_URL`.

---

## Local Setup

### Prerequisites
- Python **3.11+** (3.12 recommended)
- `ffmpeg` and `ffprobe` on `PATH`
- `deno` on `PATH` (recommended for YouTube JS challenges)
- MongoDB URI (Atlas M0 free cluster works out of the box)
- Telegram `API_ID` + `API_HASH` from <https://my.telegram.org> and `BOT_TOKEN` from `@BotFather`

### Run Locally
```bash
git clone https://github.com/SampleTrack/telegram-media-downloader-bot.git
cd telegram-media-downloader-bot

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env with API_ID, API_HASH, BOT_TOKEN, MONGO_URI, ADMIN_IDS

python main.py
```

### Run with Docker
```bash
docker build -t tg-media-downloader:local .
docker run --rm --env-file .env -p 8080:8080 tg-media-downloader:local
```

---

## Deploy on Render

1. Push this repository to GitHub (already hosted at `SampleTrack/telegram-media-downloader-bot`).
2. In Render Dashboard, click **New → Blueprint** and select this repository (`render.yaml` is pre-configured as a free-tier Docker web service with `healthCheckPath: /health`).
3. Fill in the secret environment variables (`API_ID`, `API_HASH`, `BOT_TOKEN`, `MONGO_URI`, `ADMIN_IDS`, and optional `LOG_CHANNEL_ID` / `FORCE_SUB_CHANNEL` / `COOKIES_BASE64`).
4. Deploy. Verify `https://<your-service>.onrender.com/health` returns JSON with `"status": "ok"` and `"version": "1.1.0"`.
5. *(Optional)* Add `https://<your-service>.onrender.com/health` to UptimeRobot (5–10 min interval) so the free web service stays awake.

> **Using Cookies Safely:** If YouTube or Instagram requires authentication from Render's datacenter IP, export a Netscape `cookies.txt` file from a **dedicated secondary account**, encode it via `base64 -w0 cookies.txt` into `COOKIES_BASE64` (or send it to your bot and reply with `/setcookies`), and immediately delete the chat message.

---

## Environment Variables

See [`.env.example`](.env.example) for the full template.

| Variable | Required | Default | Description |
|---|---|---|---|
| `API_ID` | Yes | — | Telegram API ID |
| `API_HASH` | Yes | — | Telegram API Hash |
| `BOT_TOKEN` | Yes | — | Bot token from `@BotFather` |
| `MONGO_URI` | Yes | — | MongoDB connection URI (`mongodb+srv://...` or `mongodb://...`) |
| `MONGO_DB_NAME` | No | `tg_media_downloader` | Database name |
| `ADMIN_IDS` | No | empty | Comma- or space-separated admin Telegram user IDs |
| `LOG_CHANNEL_ID` | No | empty | Channel/group ID for startup notices |
| `FORCE_SUB_CHANNEL` | No | empty | Default force-sub channel (`@username` or `-100...`) |
| `SUPPORT_URL` | No | empty | Optional button URL on `/start` |
| `MAX_FILE_SIZE_MB` | No | `200` | Max download/upload size (clamped `1..1950` MB) |
| `MAX_CONCURRENT_DOWNLOADS` | No | `2` | Simultaneous jobs semaphore (`1..10`) |
| `MAX_CAROUSEL_ITEMS` | No | `10` | Max items per multi-media post (`1..10`) |
| `DAILY_DOWNLOAD_LIMIT` | No | `30` | Per-user daily quota (`0` = unlimited) |
| `USER_COOLDOWN_SECONDS` | No | `3` | Seconds between link submissions per user |
| `CACHE_ENABLED` | No | `true` | Enable MongoDB `file_id` cache |
| `CACHE_TTL_DAYS` | No | `30` | Auto-expire cache entries after N days |
| `PENDING_TTL_MINUTES` | No | `15` | Auto-expire format picker tokens after N min |
| `COOKIES_BASE64` | No | empty | Optional base64-encoded Netscape `cookies.txt` |
| `YTDLP_PROXY` | No | empty | Optional single HTTP/SOCKS proxy for `yt-dlp` |
| `YTDLP_PROXIES` | No | empty | Optional comma/newline-separated proxy pool for rotation |
| `YTDLP_FORCE_IPV4` | No | `true` | Force IPv4 in `yt-dlp` (helps avoid IPv6 subnet 429 bans) |
| `YTDLP_IMPERSONATE` | No | `chrome` | Browser TLS impersonation client (`chrome`, `safari`, or `none`) |
| `YTDLP_SLEEP_REQUESTS` | No | `0.0` | Delay (seconds) between `yt-dlp` extractor requests |
| `COBALT_API_URL` | No | empty | Optional self-hosted Cobalt v10/v11 API fallback URL |
| `COBALT_API_KEY` | No | empty | Optional API key for `COBALT_API_URL` |
| `PORT` | No | `8080` | Health HTTP server port |
| `LOG_LEVEL` | No | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

---

## Versioning & Roadmap

This project uses **Semantic Versioning 2.0.0** driven by the [`VERSION`](VERSION) file. See [`RELEASING.md`](RELEASING.md) and [`CHANGELOG.md`](CHANGELOG.md).

- **v1.0.0** — Initial production release (multi-platform `yt-dlp`, direct documents, cache, admin suite, cookies, Docker/Render, CI).
- **Planned v1.1.0** — Explicit playlist queue downloads, user quality presets, subtitle/caption extraction, and per-platform analytics.

---

## Testing & Development

```bash
pip install -r requirements-dev.txt
ruff check bot tests main.py
python -m compileall -q bot main.py tests
pytest
```

---

## Legal Notice

This bot is intended only for downloading publicly accessible content or content you own/have permission to save. Users are responsible for complying with the terms of service of each platform and applicable copyright laws.

## License

[MIT](LICENSE)
