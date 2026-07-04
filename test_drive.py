from pathlib import Path
import os

from dotenv import load_dotenv
from google.oauth2 import service_account
from googleapiclient.discovery import build


# Thư mục hiện tại của file Python, ví dụ:
# B:/Workspace/Project/ApexMusic/BKApexMusic
BASE_DIR = Path(__file__).resolve().parent

# Thư mục private nằm ngang cấp với repo BKApexMusic
PRIVATE_DIR = BASE_DIR.parent / "BKApexMusic_Private"
ENV_PATH = PRIVATE_DIR / ".env"

# Load biến môi trường từ file .env private
load_dotenv(dotenv_path=ENV_PATH)

KEY_FILE_LOCATION = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")

# READ ONLY
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


def validate_config():
    if not ENV_PATH.exists():
        raise FileNotFoundError(f"Không tìm thấy file .env tại: {ENV_PATH}")

    if not KEY_FILE_LOCATION:
        raise ValueError("Thiếu GOOGLE_APPLICATION_CREDENTIALS trong file .env")

    if not FOLDER_ID:
        raise ValueError("Thiếu GOOGLE_DRIVE_FOLDER_ID trong file .env")

    key_path = Path(KEY_FILE_LOCATION)

    if not key_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file JSON key tại: {key_path}")

    return key_path


def get_music_list():
    try:
        key_path = validate_config()

        # Xác thực bằng file JSON private
        creds = service_account.Credentials.from_service_account_file(
            key_path,
            scopes=SCOPES
        )

        # Kết nối Google Drive API
        service = build("drive", "v3", credentials=creds)

        # Chỉ lấy file audio nằm trong folder chỉ định
        query = f"'{FOLDER_ID}' in parents and mimeType contains 'audio/' and trashed = false"

        print("Đang kết nối vào Google Drive...")

        results = service.files().list(
            q=query,
            fields="nextPageToken, files(id, name, mimeType, size)",
            pageSize=100
        ).execute()

        items = results.get("files", [])

        if not items:
            print("Không tìm thấy file nhạc nào. Hãy kiểm tra FOLDER_ID, quyền share folder hoặc file JSON.")
        else:
            print(f"\n=> Tìm thấy {len(items)} file nhạc thành công:")

            for item in items:
                file_name = item.get("name", "Unknown")
                file_id = item.get("id", "No ID")
                mime_type = item.get("mimeType", "Unknown MIME")
                size = item.get("size", "Unknown size")

                print(f"- {file_name}")
                print(f"  ID: {file_id}")
                print(f"  MIME: {mime_type}")
                print(f"  Size: {size} bytes\n")

    except Exception as e:
        print(f"Lỗi rồi: {e}")


if __name__ == "__main__":
    get_music_list()