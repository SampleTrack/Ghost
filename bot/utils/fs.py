"""Per-job temporary directory management and thumbnail normalization."""

from __future__ import annotations

import logging
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)


@contextmanager
def job_temp_dir(base_dir: Path, prefix: str = "job_") -> Iterator[Path]:
    """Create a per-job directory under base_dir and always delete it on exit."""
    base_dir.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=base_dir))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def cleanup_stale_jobs(base_dir: Path) -> None:
    """Remove leftover job_* directories on startup while keeping cookie files intact."""
    if not base_dir.exists():
        return
    for entry in base_dir.glob("job_*"):
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)


def prepare_telegram_thumbnail(image_path: Path | None, dest_dir: Path) -> Path | None:
    """Convert and resize an image to JPEG <= 320px for Telegram video/audio thumbnails."""
    if image_path is None or not image_path.exists():
        return None
    out_path = dest_dir / "tg_thumb.jpg"
    try:
        with Image.open(image_path) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((320, 320))
            rgb.save(out_path, format="JPEG", quality=85, optimize=True)
        return out_path if out_path.exists() and out_path.stat().st_size < 200_000 else None
    except Exception as exc:
        logger.debug("Thumbnail conversion skipped: %s", exc)
        return None
