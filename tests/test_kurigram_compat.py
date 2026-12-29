import ast
import inspect
from pathlib import Path

from pyrogram import Client
from pyrogram.types import (
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
)

METHOD_SIGNATURES: dict[str, set[str]] = {
    "reply_text": set(inspect.signature(Message.reply_text).parameters),
    "edit_text": set(inspect.signature(Message.edit_text).parameters),
    "reply_video": set(inspect.signature(Message.reply_video).parameters),
    "reply_audio": set(inspect.signature(Message.reply_audio).parameters),
    "reply_photo": set(inspect.signature(Message.reply_photo).parameters),
    "reply_document": set(inspect.signature(Message.reply_document).parameters),
    "reply_media_group": set(inspect.signature(Message.reply_media_group).parameters),
    "send_message": set(inspect.signature(Client.send_message).parameters),
    "download": set(inspect.signature(Message.download).parameters),
    "copy": set(inspect.signature(Message.copy).parameters),
    "InputMediaVideo": set(inspect.signature(InputMediaVideo.__init__).parameters),
    "InputMediaPhoto": set(inspect.signature(InputMediaPhoto.__init__).parameters),
    "InputMediaAudio": set(inspect.signature(InputMediaAudio.__init__).parameters),
    "InputMediaDocument": set(inspect.signature(InputMediaDocument.__init__).parameters),
}


def test_all_kurigram_call_kwargs_exist() -> None:
    bot_dir = Path(__file__).resolve().parent.parent / "bot"
    for py_file in sorted(bot_dir.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            target_name: str | None = None
            if isinstance(node.func, ast.Attribute) and node.func.attr in METHOD_SIGNATURES:
                target_name = node.func.attr
            elif isinstance(node.func, ast.Name) and node.func.id in METHOD_SIGNATURES:
                target_name = node.func.id
            if not target_name:
                continue
            allowed = METHOD_SIGNATURES[target_name]
            for kw in node.keywords:
                if kw.arg is None:
                    continue
                assert kw.arg in allowed, (
                    f"{py_file}:{node.lineno} passes unsupported kwarg {kw.arg!r} "
                    f"to Kurigram {target_name}()"
                )
