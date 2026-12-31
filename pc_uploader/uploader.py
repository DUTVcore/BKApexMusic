"""ApexMusic PC Uploader.

Convert link YouTube / TikTok / SoundCloud -> MP3 -> Google Drive + cập nhật catalog.json.

Cách dùng:
    python uploader.py login                 # đăng nhập Google lần đầu
    python uploader.py add <link> [<link>]   # thêm link vào hàng đợi
    python uploader.py run [<link> ...]      # xử lý hàng đợi (kèm link truyền vào nếu có)
    python uploader.py run --auto            # chế độ chạy ngầm khi khởi động PC
    python uploader.py sync                  # đồng bộ catalog với file thực tế trên Drive
    python uploader.py list                  # xem danh sách bài trong kho
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Iterator

from config import DATA_DIR, Settings, check_ffmpeg, load_settings

log = logging.getLogger("uploader")

MAX_ATTEMPTS = 3          # quá số lần lỗi này link sẽ bị chuyển sang failed_links.txt
STALE_LOCK_SECONDS = 6 * 3600


# --------------------------------------------------------------------- logging
def setup_logging(settings: Settings, verbose: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    file_handler = RotatingFileHandler(
        settings.log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    root.addHandler(file_handler)

    # pythonw.exe (chạy ngầm) không có console -> sys.stdout là None
    if sys.stdout is not None:
        console = logging.StreamHandler(sys.stdout)
        console.setLevel(logging.DEBUG if verbose else logging.INFO)
        console.setFormatter(logging.Formatter("%(message)s"))
        root.addHandler(console)

    for noisy in ("googleapiclient", "google_auth_oauthlib", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ------------------------------------------------------------------------ lock
@contextmanager
def single_instance(lock_path: Path) -> Iterator[bool]:
    """Tránh 2 tiến trình (tự chạy lúc khởi động + chạy tay) xử lý cùng lúc."""
    if lock_path.exists() and time.time() - lock_path.stat().st_mtime > STALE_LOCK_SECONDS:
        lock_path.unlink(missing_ok=True)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield True
    finally:
        lock_path.unlink(missing_ok=True)


# ----------------------------------------------------------------------- queue
def read_queue(path: Path) -> list[str]:
    if not path.exists():
        return []
    seen: set[str] = set()
    urls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        url = line.strip()
        if url and not url.startswith("#") and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def append_queue(path: Path, urls: list[str]) -> int:
    existing = set(read_queue(path))
    new: list[str] = []
    for url in (u.strip() for u in urls):
        if url and url not in existing:
            existing.add(url)
            new.append(url)
    if new:
        with path.open("a", encoding="utf-8") as f:
            for url in new:
                f.write(url + "\n")
    return len(new)


def remove_from_queue(path: Path, url: str) -> None:
    # Đọc lại file mỗi lần để không làm mất link bạn vừa thêm trong lúc đang chạy
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    path.write_text(
        "".join(line + "\n" for line in lines if line.strip() != url), encoding="utf-8"
    )


class FailureTracker:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "failures.json"
        self.failed_links = data_dir / "failed_links.txt"
        self.counts: dict[str, int] = (
            json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        )

    def record(self, url: str, error: str) -> bool:
        """Ghi nhận 1 lần lỗi. Trả về True nếu link đã hết lượt thử."""
        self.counts[url] = self.counts.get(url, 0) + 1
        exhausted = self.counts[url] >= MAX_ATTEMPTS
        if exhausted:
            with self.failed_links.open("a", encoding="utf-8") as f:
                f.write(f"{url}\t# {error[:200]}\n")
            self.counts.pop(url)
        self._save()
        return exhausted

    def clear(self, url: str) -> None:
        if self.counts.pop(url, None) is not None:
            self._save()

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.counts, indent=2), encoding="utf-8")


# -------------------------------------------------------------------- commands
def cmd_login(settings: Settings, _args: argparse.Namespace) -> int:
    from drive_client import DriveClient

    drive = DriveClient(settings, interactive=True)
    name = drive.check_folder()
    log.info("Đăng nhập thành công. Folder nhạc trên Drive: '%s'", name)
    return 0


def cmd_add(settings: Settings, args: argparse.Namespace) -> int:
    added = append_queue(settings.queue_path, args.urls)
    log.info("Đã thêm %d link vào hàng đợi (%s)", added, settings.queue_path)
    return 0


def cmd_list(settings: Settings, _args: argparse.Namespace) -> int:
    from catalog import Catalog
    from drive_client import DriveClient

    catalog = Catalog(DriveClient(settings), settings.catalog_cache_path).load()
    for i, s in enumerate(catalog.songs, 1):
        artist = f"{s['artist']} - " if s.get("artist") else ""
        log.info("%3d. [%s] %s%s", i, s.get("source", "?"), artist, s.get("title"))
    return 0


def cmd_sync(settings: Settings, _args: argparse.Namespace) -> int:
    from catalog import Catalog
    from drive_client import DriveClient

    with single_instance(settings.lock_path) as acquired:
        if not acquired:
            log.warning("Uploader đang chạy ở tiến trình khác, thử lại sau.")
            return 1
        catalog = Catalog(DriveClient(settings), settings.catalog_cache_path).load()
        added, removed = catalog.sync_with_drive()
        catalog.save()
        log.info("Sync xong: +%d bài, -%d bài. Tổng: %d", added, removed, len(catalog.songs))
    return 0


def cmd_run(settings: Settings, args: argparse.Namespace) -> int:
    from catalog import Catalog
    from downloader import Downloader, detect_source
    from drive_client import AuthRequiredError, DriveClient

    if args.urls:
        append_queue(settings.queue_path, args.urls)

    queue = read_queue(settings.queue_path)
    if not queue:
        log.info("Hàng đợi trống - không có gì để xử lý.")
        return 0

    check_ffmpeg(settings)

    with single_instance(settings.lock_path) as acquired:
        if not acquired:
            log.warning("Uploader đang chạy ở tiến trình khác, link đã được giữ trong hàng đợi.")
            return 1

        try:
            drive = DriveClient(settings, interactive=not args.auto)
        except AuthRequiredError as exc:
            log.error(str(exc))
            return 2

        catalog = Catalog(drive, settings.catalog_cache_path).load()
        downloader = Downloader(settings)
        failures = FailureTracker(DATA_DIR)

        total_new = total_skip = total_err = 0
        log.info("Bắt đầu xử lý %d link trong hàng đợi", len(queue))

        for url in queue:
            source = detect_source(url)
            if source is None:
                log.warning("Link không thuộc YouTube/TikTok/SoundCloud, vẫn thử tải: %s", url)
            log.info("▶ %s", url)

            errors: list[str] = []

            if getattr(args, "split_chapters", False):
                try:
                    info = downloader.inspect(url)
                except Exception as exc:  # noqa: BLE001
                    total_err += 1
                    errors.append(str(exc))
                    log.error("  ✗ Không phân tích được link: %s", exc)
                    if failures.record(url, errors[-1]):
                        log.error("  Link lỗi %d lần, chuyển sang failed_links.txt", MAX_ATTEMPTS)
                        remove_from_queue(settings.queue_path, url)
                    else:
                        log.info("  Giữ link trong hàng đợi để thử lại lần sau")
                    continue

                if not info.is_playlist and len(info.chapters) >= 2:
                    log.info(
                        "  ✂ Phát hiện %d bài (%s) trong '%s'",
                        len(info.chapters),
                        "Phân cảnh YouTube" if info.chapter_source == "chapters" else "mô tả",
                        info.title,
                    )
                    pending = []
                    playlist_id: str | None = None
                    playlist_name = (getattr(args, "playlist", None) or "").strip() or None
                    for ch in info.chapters:
                        if catalog.has(ch.song_id):
                            total_skip += 1
                            log.info("  = Đã có trong kho, bỏ qua: %s", ch.title)
                            if playlist_name:
                                if playlist_id is None:
                                    playlist_id = catalog.find_or_create_playlist(playlist_name)["id"]
                                catalog.set_playlist_song(playlist_id, ch.song_id, True)
                        else:
                            pending.append(ch)
                    if playlist_id is not None and not pending:
                        catalog.save()

                    if pending:
                        def _upload_split_track(track, pos: int, total: int) -> None:
                            nonlocal total_new, total_skip, playlist_id
                            if catalog.has(track.song_id):
                                total_skip += 1
                                log.info("  = [%d/%d] Đã có, bỏ qua: %s", pos, total, track.drive_name)
                                return
                            uploaded = drive.upload_audio(
                                track.path,
                                track.drive_name,
                                app_properties={"apex_id": track.song_id, "source": track.source},
                            )
                            catalog.add({
                                "id": track.song_id,
                                "title": track.title,
                                "artist": track.artist,
                                "duration": track.duration,
                                "source": track.source,
                                "source_url": track.source_url,
                                "thumbnail_url": track.thumbnail_url,
                                "drive_file_id": uploaded["id"],
                                "file_name": uploaded.get("name", track.drive_name),
                                "size": int(uploaded["size"]) if uploaded.get("size") else None,
                            })
                            if playlist_name:
                                if playlist_id is None:
                                    playlist_id = catalog.find_or_create_playlist(playlist_name)["id"]
                                catalog.set_playlist_song(playlist_id, track.song_id, True)
                            catalog.save()
                            total_new += 1
                            log.info("  ✓ [%d/%d] %s", pos, total, track.drive_name)

                        try:
                            downloader.download_chapters(
                                info.url,
                                pending,
                                on_track=_upload_split_track,
                            )
                        except Exception as exc:  # noqa: BLE001
                            total_err += 1
                            errors.append(str(exc))
                            log.error("  ✗ Lỗi tách bài %s: %s", url, exc)

                    if errors:
                        if failures.record(url, errors[-1]):
                            log.error("  Link lỗi %d lần, chuyển sang failed_links.txt", MAX_ATTEMPTS)
                            remove_from_queue(settings.queue_path, url)
                        else:
                            log.info("  Giữ link trong hàng đợi để thử lại lần sau")
                    else:
                        failures.clear(url)
                        remove_from_queue(settings.queue_path, url)
                    continue

            try:
                refs = downloader.expand(url)
            except Exception as exc:  # noqa: BLE001 - yt-dlp ném nhiều loại lỗi
                refs = []
                errors.append(str(exc))
                log.error("  ✗ Không đọc được link: %s", exc)

            for ref in refs:
                if ref.song_id and catalog.has(ref.song_id):
                    total_skip += 1
                    log.info("  = Đã có trong kho, bỏ qua (%s)", ref.song_id)
                    continue
                track = None
                try:
                    track = downloader.download(ref)
                    if catalog.has(track.song_id):
                        total_skip += 1
                        log.info("  = Đã có trong kho, bỏ qua: %s", track.drive_name)
                        continue

                    uploaded = drive.upload_audio(
                        track.path,
                        track.drive_name,
                        app_properties={"apex_id": track.song_id, "source": track.source},
                    )
                    catalog.add({
                        "id": track.song_id,
                        "title": track.title,
                        "artist": track.artist,
                        "duration": track.duration,
                        "source": track.source,
                        "source_url": track.source_url,
                        "thumbnail_url": track.thumbnail_url,
                        "drive_file_id": uploaded["id"],
                        "file_name": uploaded.get("name", track.drive_name),
                        "size": int(uploaded["size"]) if uploaded.get("size") else None,
                    })
                    catalog.save()  # lưu ngay từng bài để không mất tiến độ nếu tắt máy
                    total_new += 1
                    log.info("  ✓ %s", track.drive_name)
                except Exception as exc:  # noqa: BLE001
                    total_err += 1
                    errors.append(str(exc))
                    log.error("  ✗ Lỗi %s: %s", ref.url, exc)
                finally:
                    if track:
                        track.cleanup()

            if errors:
                if failures.record(url, errors[-1]):
                    log.error("  Link lỗi %d lần, chuyển sang failed_links.txt", MAX_ATTEMPTS)
                    remove_from_queue(settings.queue_path, url)
                else:
                    log.info("  Giữ link trong hàng đợi để thử lại lần sau")
            else:
                failures.clear(url)
                remove_from_queue(settings.queue_path, url)

        log.info(
            "Hoàn tất: %d bài mới, %d bài trùng, %d lỗi. Kho hiện có %d bài.",
            total_new, total_skip, total_err, len(catalog.songs),
        )
        return 0 if total_err == 0 else 3


# ------------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uploader", description="ApexMusic PC Uploader - link nhạc -> MP3 -> Google Drive"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="in log chi tiết")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="đăng nhập Google Drive (lần đầu)")

    p_add = sub.add_parser("add", help="thêm link vào hàng đợi")
    p_add.add_argument("urls", nargs="+")

    p_run = sub.add_parser("run", help="xử lý hàng đợi")
    p_run.add_argument("urls", nargs="*", help="link bổ sung (sẽ được thêm vào hàng đợi)")
    p_run.add_argument("--auto", action="store_true",
                       help="chế độ chạy ngầm: không mở trình duyệt đăng nhập")
    p_run.add_argument("--split-chapters", action="store_true",
                       help="tự động tách từng bài nếu video có Phân cảnh (Chapters) / tracklist mô tả")
    p_run.add_argument("--playlist", default=None,
                       help="tên playlist để gom các bài tách được (dùng kèm --split-chapters)")

    sub.add_parser("sync", help="đồng bộ catalog.json với file thực tế trên Drive")
    sub.add_parser("list", help="liệt kê bài hát trong kho")
    return parser


COMMANDS = {
    "login": cmd_login,
    "add": cmd_add,
    "run": cmd_run,
    "sync": cmd_sync,
    "list": cmd_list,
}


def _force_utf8_console() -> None:
    """Console Windows mặc định cp1252 -> in tiếng Việt sẽ crash."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
            except (AttributeError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_console()
    args = build_parser().parse_args(argv)
    settings = load_settings()
    setup_logging(settings, args.verbose)
    try:
        return COMMANDS[args.command](settings, args)
    except KeyboardInterrupt:
        log.warning("Đã dừng bởi người dùng.")
        return 130
    except SystemExit as exc:
        # Ghi lỗi cấu hình vào log (chế độ chạy ngầm không có console để xem)
        if isinstance(exc.code, str):
            log.error(exc.code)
            return 1
        raise
    except Exception:  # noqa: BLE001
        log.exception("Lỗi không mong muốn")
        return 1


if __name__ == "__main__":
    sys.exit(main())
