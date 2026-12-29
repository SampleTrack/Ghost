from typing import Any

from bot.config import Settings
from bot.db.settings import SettingsRepository
from bot.db.users import UsersRepository


class _RecordingCollection:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []

    async def update_one(self, _filter: dict[str, Any], update: dict[str, Any], **_kw: Any) -> None:
        self.updates.append(update)

    async def find_one_and_update(
        self, _filter: dict[str, Any], update: dict[str, Any], **_kw: Any
    ) -> dict[str, Any]:
        self.updates.append(update)
        return {"_id": 1}

    async def find_one(self, _filter: dict[str, Any], _proj: dict[str, Any] | None = None) -> None:
        return None


def _assert_disjoint_update_paths(update: dict[str, Any]) -> None:
    seen: dict[str, str] = {}
    for op, fields in update.items():
        if not isinstance(fields, dict):
            continue
        for field in fields:
            assert field not in seen, (
                f"MongoDB conflict: field {field!r} appears in both {seen[field]} and {op}"
            )
            seen[field] = op


async def test_settings_ensure_initialized_no_operator_conflict() -> None:
    col = _RecordingCollection()
    cfg = Settings(
        api_id=1,
        api_hash="abcdef",
        bot_token="123456:ABCDEF",
        mongo_uri="mongodb://localhost:27017/test",
    )
    repo = SettingsRepository(col, defaults=cfg)  # type: ignore[arg-type]
    await repo.ensure_initialized(schema_version=1)
    assert len(col.updates) == 1
    _assert_disjoint_update_paths(col.updates[0])
    assert col.updates[0]["$set"]["schema_version"] == 1


async def test_users_updates_have_no_operator_conflict() -> None:
    col = _RecordingCollection()
    repo = UsersRepository(col)  # type: ignore[arg-type]
    await repo.upsert_user(123, "Alice", "alice")
    await repo.set_ban(123, True, "spam")
    await repo.record_download(123, 1024)
    assert len(col.updates) == 3
    for upd in col.updates:
        _assert_disjoint_update_paths(upd)
