from pathlib import Path

from bot import __version__
from bot.version import APP_VERSION, SCHEMA_VERSION, SEMVER_RE, get_version_label


def test_version_matches_file_and_semver() -> None:
    version_file = Path(__file__).resolve().parent.parent / "VERSION"
    raw = version_file.read_text(encoding="utf-8").strip()
    assert APP_VERSION == raw
    assert __version__ == raw
    assert SEMVER_RE.match(APP_VERSION)
    assert SCHEMA_VERSION >= 1
    assert get_version_label().startswith(f"v{APP_VERSION}")


def test_changelog_contains_current_version() -> None:
    changelog = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
    content = changelog.read_text(encoding="utf-8")
    assert f"## [{APP_VERSION}]" in content
