# BKApexMusic — Mobile App (Flutter Android)

App nghe nhạc cá nhân đọc trực tiếp `catalog.json` và stream/tải offline file `.mp3` từ Google Drive của bạn (không cần bật PC).

## Tính năng
- Đăng nhập Google Drive (chỉ đọc `drive.readonly`).
- Đọc tự động `catalog.json` do `pc_uploader` tạo ra (có fallback quét trực tiếp file audio trong folder).
- Stream nhạc trực tiếp từ Google Drive với `just_audio` (hỗ trợ tua mượt, shuffle, repeat).
- **Tải cache offline** từng bài ngay trên điện thoại để nghe không cần mạng.
- Tìm kiếm nhanh theo tên bài/nghệ sĩ, lọc theo nguồn (`Tất cả`, `Offline`, `YouTube`, `Drive`).

## Cách build file `.apk` cài lên Android

### Cách 1: Tự động trên GitHub Actions (không cần cài Flutter/Android SDK trên PC)
1. Push code lên GitHub (`git push`).
2. Vào tab **Actions** trên repo GitHub → chọn workflow **Build Android APK** → bấm **Run workflow**.
3. Chờ ~3 phút → tải artifact **`bkapexmusic-release-apk`** về máy và cài file `.apk` lên Android.

### Cách 2: Build trên máy tính (nếu đã cài Flutter)
```powershell
cd mobile_app
flutter create --platforms=android --org com.dutvcore --project-name bkapexmusic .
flutter pub get
flutter build apk --release
```
File APK sẽ nằm tại `mobile_app/build/app/outputs/flutter-apk/app-release.apk`.

## Lưu ý Google Sign-In trên Android
Để đăng nhập Google hoạt động trong bản APK cài trên điện thoại:
1. Vào Google Cloud Console (`BKApexMusic`) → **Google Auth Platform → Clients → Create client**.
2. Chọn Application type: **Android**.
3. Package name: `com.dutvcore.bkapexmusic`.
4. Dán mã **SHA-1** của keystore dùng để ký APK (workflow GitHub Actions sẽ in sẵn SHA-1 trong log bước build để bạn copy).
