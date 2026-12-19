"""Cấu hình chung cho PC Uploader.

Toàn bộ thông tin bí mật (OAuth client secret, token, Drive folder ID) được để
trong thư mục `BKApexMusic_Private` nằm ngang cấp với repo, KHÔNG commit lên git.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# pc_uploader/ -> BKApexMusic/ -> ApexMusic/
UPLOADER_DIR = Path(__file__).resolve().parent
REPO_DIR = UPLOADER_DIR.parent
PRIVATE_DIR = REPO_DIR.parent / "BKApexMusic_Private"
ENV_PATH = PRIVATE_DIR / ".env"

# Dữ liệu chạy local (queue, log, file tạm) - đã được .gitignore
DATA_DIR = UPLOADER_DIR / "data"

load_dotenv(dotenv_path=ENV_PATH)


def _resolve_private_path(value: str | None, default_name: str) -> Path:
    """Đường dẫn tương đối trong .env được tính từ thư mục Private."""
    path = Path(value) if value else Path(default_name)
    if not path.is_absolute():
        path = PRIVATE_DIR / path
    return path


@dataclass(frozen=True)
class Settings:
    drive_folder_id: str
    client_secret_path: Path
    token_path: Path
    queue_path: Path
    log_path: Path
    tmp_dir: Path
    catalog_cache_path: Path
    lock_path: Path
    audio_quality: str
    ffmpeg_location: str | None
    cookies_file: Path | None
    cookies_from_browser: str | None


def load_settings() -> Settings:
    folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    if not folder_id:
        raise SystemExit(f"Thiếu GOOGLE_DRIVE_FOLDER_ID trong {ENV_PATH}")

    cookies_file = os.getenv("YTDLP_COOKIES_FILE", "").strip()

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    return Settings(
        drive_folder_id=folder_id,
        client_secret_path=_resolve_private_path(
            os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"), "client_secret.json"
        ),
        token_path=_resolve_private_path(
            os.getenv("GOOGLE_OAUTH_TOKEN"), "token.json"
        ),
        queue_path=DATA_DIR / "links_queue.txt",
        log_path=DATA_DIR / "uploader.log",
        tmp_dir=DATA_DIR / "tmp",
        catalog_cache_path=DATA_DIR / "catalog.json",
        lock_path=DATA_DIR / "uploader.lock",
        # Bitrate MP3 (kbps). 320 cho chất lượng cao nhất, 192 để tiết kiệm Drive.
        audio_quality=os.getenv("MP3_QUALITY", "320").strip(),
        ffmpeg_location=os.getenv("FFMPEG_LOCATION", "").strip() or None,
        cookies_file=_resolve_private_path(cookies_file, cookies_file) if cookies_file else None,
        cookies_from_browser=os.getenv("YTDLP_COOKIES_FROM_BROWSER", "").strip() or None,
    )


def check_ffmpeg(settings: Settings) -> None:
    if settings.ffmpeg_location:
        if not Path(settings.ffmpeg_location).exists():
            raise SystemExit(f"FFMPEG_LOCATION không tồn tại: {settings.ffmpeg_location}")
        return
    if not shutil.which("ffmpeg"):
        raise SystemExit(
            "Không tìm thấy ffmpeg. Cài bằng: winget install Gyan.FFmpeg "
            "hoặc đặt FFMPEG_LOCATION trong file .env"
        )
