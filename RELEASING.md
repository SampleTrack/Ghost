# Versioning & Release Policy

This project uses **Semantic Versioning 2.0.0** (`MAJOR.MINOR.PATCH`) backed by a single source of truth in [`VERSION`](VERSION).

## Version Number Rules

- **PATCH (`1.0.1`, `1.0.2`, ...)** — Bug fixes, extractor/dependency bumps (e.g. `yt-dlp`), RAM/CPU tweaks, small helper functions, or documentation fixes with no breaking changes.
- **MINOR (`1.1.0`, `1.2.0`, ...)** — Backwards-compatible feature additions, new commands, new platform engines, or major UX enhancements. Always reset `PATCH` to `0`.
- **MAJOR (`2.0.0`, ...)** — Breaking architecture, configuration, or MongoDB schema changes (`SCHEMA_VERSION` bump required when migrating incompatible documents).

## Single Source of Truth

`VERSION` drives every version string automatically — never hardcode version numbers elsewhere:

- `pyproject.toml` reads `version = { file = "VERSION" }`.
- `bot/version.py` parses and validates `VERSION` with a strict SemVer regex into `APP_VERSION`.
- `/start`, `/version`, `/about`, `/ping`, `/stats`, startup log notifications, and the `/health` JSON endpoint all read from `bot/version.py`.
- `SCHEMA_VERSION` in `bot/version.py` tracks the MongoDB `bot_settings` document schema version separately from the app version.

## Branch & Tag Workflow

1. **`main`** — Default integration branch for verified releases.
2. **Release branches (`v1.x`, `v2.x`)** — Optional long-lived branches if you want Render to pin a specific major series while developing breaking changes on `main`. Keep patch/minor releases on the active release branch instead of creating a branch per tiny fix.
3. **Feature branches (`feat/...`, `fix/...`)** — Use for larger or experimental changes, open a Pull Request, wait for CI, then merge.
4. **Annotated Git tags (`v1.0.0`, `v1.0.1`, `v1.1.0`, ...)** — Tag every released commit.

## Step-by-Step Release Checklist

1. Update `VERSION` (for example `1.0.0` → `1.0.1`).
2. Move entries from `[Unreleased]` to a dated section in `CHANGELOG.md`.
3. Run verification checks locally:
   ```bash
   ruff check bot tests main.py
   python -m compileall -q bot main.py tests
   pytest
   ```
4. Commit, tag, and push branch + tags:
   ```bash
   git add VERSION CHANGELOG.md ...
   git commit -m "chore(release): v1.0.1"
   git tag -a v1.0.1 -m "Release v1.0.1"
   git push origin main --tags
   ```
5. GitHub Actions CI automatically verifies that the pushed tag matches `VERSION`, runs tests, and validates the Docker build.
6. Render auto-deploys from the configured branch (`main` by default in `render.yaml`).
