import pytest

from bot.config import load_settings, normalize_channel_ref, parse_admin_ids


def test_parse_admin_ids() -> None:
    assert parse_admin_ids("123, 456  789") == frozenset({123, 456, 789})
    assert parse_admin_ids("") == frozenset()
    with pytest.raises(ValueError):
        parse_admin_ids("abc")
    with pytest.raises(ValueError):
        parse_admin_ids("-5")


def test_normalize_channel_ref() -> None:
    assert normalize_channel_ref("-1001234567890") == -1001234567890
    assert normalize_channel_ref("mychannel") == "@mychannel"
    assert normalize_channel_ref("@mychannel") == "@mychannel"
    assert normalize_channel_ref("https://t.me/mychannel") == "@mychannel"
    assert normalize_channel_ref("") is None


def test_load_settings_requires_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("API_ID", "API_HASH", "BOT_TOKEN", "MONGO_URI"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValueError, match="Missing required environment variable"):
        load_settings(load_env_file=False)


def test_load_settings_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_ID", "12345")
    monkeypatch.setenv("API_HASH", "abcdef123456")
    monkeypatch.setenv("BOT_TOKEN", "123456:TOKENVALUE1234567890123456789012")
    monkeypatch.setenv("MONGO_URI", "mongodb+srv://user:pass@cluster.example.com/db")
    monkeypatch.setenv("ADMIN_IDS", "111,222")
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "150")
    cfg = load_settings(load_env_file=False)
    assert cfg.api_id == 12345
    assert cfg.admin_ids == frozenset({111, 222})
    assert cfg.max_file_size_bytes == 150 * 1024 * 1024
    assert cfg.bot_token in cfg.secret_values()
