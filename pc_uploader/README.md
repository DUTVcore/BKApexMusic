# ApexMusic – PC Uploader

Convert link **YouTube / TikTok / SoundCloud** sang **MP3** (kèm tên bài, nghệ sĩ, ảnh bìa),
upload lên **Google Drive** và cập nhật `catalog.json` để app Android đọc.

```
link ──► yt-dlp + FFmpeg ──► .mp3 ──► Google Drive (folder nhạc) ──► catalog.json ──► App Flutter
```

## 1. Cài đặt công cụ (1 lần)

```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
winget install DenoLand.Deno      # yt-dlp cần để tải YouTube ổn định
```

Mở lại terminal, sau đó:

```powershell
cd pc_uploader
powershell -ExecutionPolicy Bypass -File setup.ps1
```

## 2. Tạo OAuth Client trên Google Cloud (1 lần)

1. Vào <https://console.cloud.google.com/> → chọn project `bkapexmusic` sẵn có.
2. **APIs & Services → Library** → bật **Google Drive API**.
3. **APIs & Services → OAuth consent screen**: User type **External**, điền tên app,
   thêm Gmail của bạn vào **Test users**.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID** →
   Application type **Desktop app** → tải file JSON về.
5. Đổi tên file thành `client_secret.json` và đặt vào thư mục `BKApexMusic_Private/`.

> [!IMPORTANT]
> Khi consent screen ở trạng thái **Testing**, refresh token sẽ **hết hạn sau 7 ngày**
> (chế độ tự chạy sẽ báo lỗi bắt đăng nhập lại). Để dùng lâu dài cho cá nhân, bấm
> **Publish app** (chuyển sang *In production*). Không cần Google duyệt – khi đăng nhập chỉ
> hiện cảnh báo "Google chưa xác minh ứng dụng này" → chọn *Nâng cao → Tiếp tục*.

## 3. Cấu hình `BKApexMusic_Private/.env`

```ini
GOOGLE_DRIVE_FOLDER_ID=<id folder nhạc trên Drive>

# Tùy chọn (mặc định như dưới)
GOOGLE_OAUTH_CLIENT_SECRET=client_secret.json
GOOGLE_OAUTH_TOKEN=token.json
MP3_QUALITY=320
# FFMPEG_LOCATION=C:\ffmpeg\bin
# Khi YouTube/TikTok đòi đăng nhập ("Sign in to confirm you're not a bot"):
# YTDLP_COOKIES_FROM_BROWSER=firefox
# YTDLP_COOKIES_FILE=cookies.txt
```

Đường dẫn tương đối được tính từ thư mục `BKApexMusic_Private/`.

## 4. Sử dụng

```powershell
venv\Scripts\python.exe uploader.py login                  # đăng nhập Google lần đầu
venv\Scripts\python.exe uploader.py run <link1> <link2>    # convert + upload ngay
venv\Scripts\python.exe uploader.py run --split-chapters <link_remix> --playlist "Nhạc Remix"  # tự tách bài theo Phân cảnh / mô tả
venv\Scripts\python.exe uploader.py add <link>             # chỉ thêm vào hàng đợi
venv\Scripts\python.exe uploader.py run                    # xử lý toàn bộ hàng đợi
venv\Scripts\python.exe uploader.py sync                   # đồng bộ catalog với Drive
venv\Scripts\python.exe uploader.py list                   # xem kho nhạc
```

Hoặc double-click `run_uploader.bat` / `run_ui.bat` (Web UI):

- **Tự động tách bài (YouTube Chapters / Tracklist mô tả)**: Khi dán 1 link video remix dài trên Web UI, app tự quét Phân cảnh (hoặc timestamp trong mô tả) và hiện popup xem trước để tick chọn bài muốn tách, sửa tên/nghệ sĩ, và tùy chọn gom vào 1 playlist. Trên CLI dùng cờ `--split-chapters` (kèm `--playlist "<tên>"` nếu muốn).
- Hàng đợi: `data/links_queue.txt` (mỗi dòng 1 link, dòng bắt đầu bằng `#` bị bỏ qua).
- Hỗ trợ cả link **playlist YouTube, album/set SoundCloud** – tự tách từng bài.
- Bài đã có trong kho sẽ tự bỏ qua (chống trùng theo ID video / từng phân cảnh).
- Link lỗi được thử lại ở lần chạy sau; lỗi 3 lần sẽ chuyển sang `data/failed_links.txt`.
- Tự kéo thả file `.mp3` lên folder Drive bằng tay? Chạy `sync` để đưa vào catalog.
- Log: `data/uploader.log`.

## 5. Tự chạy khi bật máy

```powershell
powershell -ExecutionPolicy Bypass -File install_startup.ps1            # cài
powershell -ExecutionPolicy Bypass -File install_startup.ps1 -Uninstall # gỡ
```

Task Scheduler sẽ chạy `uploader.py run --auto` (ẩn, không hiện cửa sổ) 2 phút sau khi
đăng nhập Windows. Bạn chỉ cần dán link vào `data/links_queue.txt` bất cứ lúc nào.

## Lỗi thường gặp

| Lỗi | Cách xử lý |
|---|---|
| `Sign in to confirm you're not a bot` | Đặt `YTDLP_COOKIES_FROM_BROWSER=firefox` (hoặc `chrome`, cần đóng trình duyệt). |
| TikTok: `Your IP address is blocked from accessing this post` | Đăng nhập TikTok trên trình duyệt rồi đặt `YTDLP_COOKIES_FROM_BROWSER=firefox`. |
| Tải YouTube lỗi / thiếu định dạng | `venv\Scripts\python.exe -m pip install -U "yt-dlp[default]"` và cài Deno. |
| `Cần đăng nhập Google lại` | Chạy `uploader.py login`; nếu lặp lại mỗi 7 ngày xem mục **Publish app** ở trên. |
| `Không tìm thấy ffmpeg` | `winget install Gyan.FFmpeg` rồi mở lại terminal/đăng xuất Windows. |
