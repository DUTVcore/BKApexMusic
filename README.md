# BKApexMusic

**BKApexMusic** là hệ thống nghe nhạc cá nhân dùng **Google Drive** làm kho lưu trữ nhạc (`.mp3` + `catalog.json`), đi kèm:
- **PC Uploader (CLI & Web UI / PWA)**: tải nhạc từ **YouTube / TikTok / SoundCloud**, convert sang **MP3 320kbps** (kèm metadata & ảnh bìa), upload lên Google Drive, tự cập nhật `catalog.json` và nghe nhạc trực tiếp trên PC hoặc điện thoại qua Wi-Fi LAN.
- **Android App (Flutter)**: đăng nhập Google Drive trực tiếp, đọc `catalog.json`, stream nhạc và tải **cache offline** ngay trên điện thoại (không cần bật PC).

---

## Kiến trúc hệ thống

```txt
YouTube / TikTok / SoundCloud
        │
        ▼
pc_uploader (yt-dlp + Deno + FFmpeg + Mutagen)
        │  convert MP3 320kbps + gắn ảnh bìa & ID3 tag
        ▼
Google Drive (Thư mục nhạc: *.mp3 + catalog.json)
        ├──► PC Web UI & Mobile PWA (FastAPI local server + Range streaming)
        └──► Flutter Android App (Đọc trực tiếp Google Drive + Offline cache)
```

---

## Cấu trúc thư mục

```txt
BKApexMusic/
├── .github/
│   └── workflows/
│       └── build_android_apk.yml   # GitHub Actions tự động build Android APK
├── pc_uploader/
│   ├── uploader.py                 # CLI: login, add, run, sync, list
│   ├── web_ui.py                   # FastAPI Web UI + Mobile PWA + Audio Streaming
│   ├── downloader.py               # Tải & convert MP3 (yt-dlp + FFmpeg + Mutagen)
│   ├── drive_client.py             # OAuth 2.0 Google Drive client
│   ├── catalog.py                  # Quản lý & đồng bộ catalog.json
│   ├── config.py                   # Đọc cấu hình từ ../BKApexMusic_Private/.env
│   ├── static/                     # Giao diện Web UI & PWA (index.html, manifest, sw.js)
│   ├── setup.ps1                   # Tự tạo venv & cài thư viện
│   ├── run_uploader.bat            # Chạy nhanh CLI trên Windows
│   ├── run_ui.bat                  # Chạy nhanh PC Web UI / PWA
│   ├── install_startup.ps1         # Cài tự chạy ngầm khi khởi động Windows
│   ├── requirements.txt
│   └── README.md                   # Hướng dẫn chi tiết PC Uploader
├── mobile_app/
│   ├── lib/
│   │   ├── main.dart               # Giao diện dark mode, tìm kiếm, mini & full player
│   │   ├── models/song.dart        # Model bài hát theo schema catalog.json
│   │   └── services/
│   │       ├── drive_service.dart  # Google Sign-In, đọc catalog.json, cache offline
│   │       └── player_controller.dart # Trình phát nhạc just_audio (online + offline)
│   ├── test/widget_test.dart
│   ├── pubspec.yaml
│   └── README.md                   # Hướng dẫn build & cấu hình Android APK
├── test_drive.py                   # Script test kết nối Google Drive (Service Account)
└── README.md
```

*(Thư mục bí mật `BKApexMusic_Private/` chứa `.env`, `client_secret.json`, `token.json` được đặt **ngang cấp bên ngoài repo** để không bao giờ bị commit lên GitHub.)*

---

## Hướng dẫn nhanh

### 1. Chạy trên PC (Web UI & Uploader)
Yêu cầu: Python 3.12+, FFmpeg, Deno (xem chi tiết tại [pc_uploader/README.md](pc_uploader/README.md)).

```powershell
git clone https://github.com/DUTVcore/BKApexMusic.git
cd BKApexMusic\pc_uploader
powershell -ExecutionPolicy Bypass -File setup.ps1
```

Tạo thư mục `..\BKApexMusic_Private\` chứa `client_secret.json` (OAuth Desktop App) và file `.env`:
```ini
GOOGLE_DRIVE_FOLDER_ID=<id_folder_nhac_tren_drive>
GOOGLE_OAUTH_CLIENT_SECRET=client_secret.json
GOOGLE_OAUTH_TOKEN=token.json
MP3_QUALITY=320
```

Đăng nhập lần đầu và mở giao diện:
```powershell
venv\Scripts\python.exe uploader.py login
venv\Scripts\python.exe web_ui.py
```
Hoặc bấm đúp `pc_uploader\run_ui.bat`:
- Trên PC: mở `http://127.0.0.1:8765`
- Trên điện thoại cùng Wi-Fi (PWA): bấm **📱 Mở trên điện thoại** trên giao diện PC để quét mã QR → chọn **Thêm vào màn hình chính**.

### 2. Cài App Android (Flutter APK)
- **Cách 1 (Không cần cài Flutter trên PC)**: Vào tab **Actions → Build Android APK** trên GitHub để tải artifact `bkapexmusic-release-apk` và cài `app-release.apk`.
- **Cách 2 (Build local)**: Xem hướng dẫn trong [mobile_app/README.md](mobile_app/README.md).

---

## Trạng thái tính năng (Roadmap)

### Đã hoàn thành
- [x] **PC Uploader CLI**: Tải & convert MP3 320kbps kèm ảnh bìa & ID3 tag từ YouTube / TikTok / SoundCloud, hỗ trợ playlist, chống trùng bài, tự động sync `catalog.json`.
- [x] **PC Web UI (FastAPI)**: Giao diện dark mode, dán link tải trực tiếp có log tiến trình, tìm kiếm, lọc nguồn, đồng bộ Drive, xóa bài, stream nhạc có tua (HTTP Range).
- [x] **Mobile PWA**: Responsive cho điện thoại, kết nối qua Wi-Fi LAN bằng mã QR, màn hình phát nhạc toàn màn hình, điều khiển màn hình khóa (Media Session API).
- [x] **Flutter Android App (MVP)**: Đăng nhập Google Drive trực tiếp (`google_sign_in`), đọc `catalog.json`, phát nhạc với `just_audio`, tải cache nghe offline từng bài, tìm kiếm & lọc `Offline / YouTube / Drive`.
- [x] **CI/CD**: GitHub Actions tự động phân tích code, build `app-release.apk` và trích xuất `SHA-1`.

### Chưa hoàn thiện (Kế hoạch tiếp theo)
- [ ] **Android — Phát nhạc nền & điều khiển màn hình khóa**: Tích hợp `audio_service` để phát nhạc liên tục khi tắt màn hình và hiện thanh điều khiển trên thanh thông báo Android.
- [ ] **Android — Keystore ký APK cố định**: Lưu release keystore (mã hóa trong GitHub Secrets) để các bản build APK sau giữ nguyên 1 mã `SHA-1` duy nhất (không cần gỡ cài lại hay cập nhật lại SHA-1 trên Google Cloud).
- [ ] **Android — Quản lý bộ nhớ Offline**: Nút tải tất cả (Download All), hiển thị tổng dung lượng cache đã dùng, xóa toàn bộ cache.
- [ ] **Playlist cá nhân & Yêu thích**: Tạo/sửa playlist tùy chỉnh, đánh dấu bài yêu thích, lưu đồng bộ vào `catalog.json` trên Drive.
- [ ] **Chỉnh sửa metadata & ảnh bìa**: Đổi tên bài hát, nghệ sĩ, cập nhật ảnh bìa trực tiếp từ Web UI (đặc biệt cho các file MP3 cũ kéo thả tay lên Drive).
- [ ] **Lời bài hát (Lyrics) & Sleep Timer**: Hiển thị lời bài hát và hẹn giờ tắt nhạc.
- [ ] **OAuth Production**: Hoàn thiện trang Branding trên Google Cloud Console để chuyển app từ *Testing* sang *In Production* (tránh refresh token hết hạn sau 7 ngày trên PC).

---

## Bảo mật
Không bao giờ commit các file sau lên GitHub:
- `client_secret.json`, `token.json`, `service-account.json`, `.env`
- Keystore ký APK (`*.jks`, `*.keystore`)

## Tác giả
Phát triển bởi **DUTVcore**.
