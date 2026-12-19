"""Kết nối Google Drive bằng OAuth 2.0 tài khoản cá nhân.

Lý do không dùng Service Account: Service Account có dung lượng 0 byte nên không
thể upload file vào Drive cá nhân (lỗi `storageQuotaExceeded`). OAuth dùng chính
15GB Drive của bạn.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any, Iterator

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseUpload

from config import Settings

log = logging.getLogger(__name__)

# Scope `drive` để đọc/ghi được cả folder nhạc bạn đã tạo sẵn bằng tay.
# (Scope `drive.file` chỉ thấy file do chính app tạo ra.)
SCOPES = ["https://www.googleapis.com/auth/drive"]

AUDIO_MIME = "audio/mpeg"


class AuthRequiredError(RuntimeError):
    """Token chưa có hoặc đã hết hạn và đang chạy ở chế độ không tương tác."""


def get_credentials(settings: Settings, interactive: bool = True) -> Credentials:
    creds: Credentials | None = None
    token_path = settings.token_path

    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            token_path.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except RefreshError as exc:
            log.warning("Refresh token không còn hợp lệ: %s", exc)

    if not interactive:
        raise AuthRequiredError(
            "Cần đăng nhập Google lại. Chạy: python uploader.py login"
        )

    if not settings.client_secret_path.exists():
        raise SystemExit(
            f"Không tìm thấy OAuth client secret tại {settings.client_secret_path}.\n"
            "Tạo trong Google Cloud Console -> APIs & Services -> Credentials -> "
            "Create OAuth client ID (Desktop app), tải JSON về và đặt tên client_secret.json"
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(settings.client_secret_path), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    token_path.write_text(creds.to_json(), encoding="utf-8")
    log.info("Đã lưu token đăng nhập tại %s", token_path)
    return creds


class DriveClient:
    def __init__(self, settings: Settings, interactive: bool = True):
        creds = get_credentials(settings, interactive=interactive)
        self.service = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.folder_id = settings.drive_folder_id

    # ---------------------------------------------------------------- folder
    def check_folder(self) -> str:
        try:
            meta = self.service.files().get(
                fileId=self.folder_id, fields="id, name, mimeType"
            ).execute()
        except HttpError as exc:
            raise SystemExit(
                f"Không truy cập được folder Drive {self.folder_id}: {exc}"
            ) from exc
        if meta.get("mimeType") != "application/vnd.google-apps.folder":
            raise SystemExit(f"GOOGLE_DRIVE_FOLDER_ID không phải là folder: {meta}")
        return meta["name"]

    # ----------------------------------------------------------------- files
    def find_file(self, name: str) -> str | None:
        safe_name = name.replace("\\", "\\\\").replace("'", "\\'")
        query = (
            f"name = '{safe_name}' and '{self.folder_id}' in parents and trashed = false"
        )
        res = self.service.files().list(
            q=query, fields="files(id, name)", pageSize=1
        ).execute()
        files = res.get("files", [])
        return files[0]["id"] if files else None

    def list_audio_files(self) -> Iterator[dict[str, Any]]:
        """Liệt kê toàn bộ file audio trong folder (có phân trang)."""
        query = (
            f"'{self.folder_id}' in parents and mimeType contains 'audio/' "
            "and trashed = false"
        )
        page_token = None
        while True:
            res = self.service.files().list(
                q=query,
                fields="nextPageToken, files(id, name, mimeType, size, createdTime, appProperties)",
                pageSize=1000,
                pageToken=page_token,
            ).execute()
            yield from res.get("files", [])
            page_token = res.get("nextPageToken")
            if not page_token:
                break

    def upload_audio(
        self, path: Path, name: str, app_properties: dict[str, str] | None = None
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {"name": name, "parents": [self.folder_id]}
        if app_properties:
            # Drive giới hạn key+value <= 124 bytes cho mỗi property
            metadata["appProperties"] = {
                k: v for k, v in app_properties.items()
                if len(k.encode()) + len(v.encode()) <= 124
            }
        media = MediaFileUpload(str(path), mimetype=AUDIO_MIME, resumable=True,
                                chunksize=8 * 1024 * 1024)
        request = self.service.files().create(
            body=metadata, media_body=media, fields="id, name, size"
        )
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                log.debug("  upload %d%%", int(status.progress() * 100))
        return response

    # ------------------------------------------------------------------ json
    def download_json(self, file_id: str) -> Any:
        data = self.service.files().get_media(fileId=file_id).execute()
        return json.loads(data.decode("utf-8"))

    def upload_json(self, name: str, payload: Any, file_id: str | None = None) -> str:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        media = MediaIoBaseUpload(io.BytesIO(body), mimetype="application/json")
        if file_id:
            self.service.files().update(fileId=file_id, media_body=media).execute()
            return file_id
        created = self.service.files().create(
            body={"name": name, "parents": [self.folder_id]},
            media_body=media,
            fields="id",
        ).execute()
        return created["id"]
