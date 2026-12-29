"""Single source of truth for application and database schema versions."""

from __future__ import annotations

import os
import re
from pathlib import Path

SEMVER_RE = re.compile(
    r"^(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+(?P<build>[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = REPO_ROOT / "VERSION"
SCHEMA_VERSION = 1


def _load_version() -> str:
    raw = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not SEMVER_RE.match(raw):
        raise ValueError(f"Invalid SemVer in {VERSION_FILE}: {raw!r}")
    return raw


APP_VERSION: str = _load_version()
APP_NAME: str = "Telegram Media & Document Downloader Bot"


def get_commit_sha() -> str | None:
    """Return short commit SHA from common PaaS env vars if available."""
    for env_key in ("RENDER_GIT_COMMIT", "GIT_COMMIT", "GITHUB_SHA"):
        value = os.getenv(env_key, "").strip()
        if value:
            return value[:7]
    return None


def get_version_label() -> str:
    """Return display version string such as 'v1.0.0' or 'v1.0.0 (abc1234)'."""
    commit = get_commit_sha()
    if commit:
        return f"v{APP_VERSION} ({commit})"
    return f"v{APP_VERSION}"
