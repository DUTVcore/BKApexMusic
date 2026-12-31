"""Unit & integration tests cho tính năng tự động tách bài theo Phân cảnh (Chapters)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

UPLOADER_DIR = Path(__file__).resolve().parent.parent
if str(UPLOADER_DIR) not in sys.path:
    sys.path.insert(0, str(UPLOADER_DIR))

from catalog import Catalog  # noqa: E402
from config import Settings  # noqa: E402
from downloader import (  # noqa: E402
    ChapterInfo,
    Downloader,
    InspectResult,
    clean_chapter_title,
    extract_chapters_from_info,
    make_chapter_song_id,
    parse_description_chapters,
    parse_timestamp,
)
from uploader import build_parser  # noqa: E402


# ------------------------------------------------------------------ unit tests
def test_parse_timestamp():
    assert parse_timestamp("0:00") == 0.0
    assert parse_timestamp("3:28") == 208.0
    assert parse_timestamp("39:55") == 2395.0
    assert parse_timestamp("1:05:12") == 3912.0
    assert parse_timestamp("3:60") is None
    assert parse_timestamp("1:65:00") is None
    assert parse_timestamp("abc") is None


def test_clean_chapter_title():
    assert clean_chapter_title("1. Thương Nhau Đến Thế", 1) == "Thương Nhau Đến Thế"
    assert clean_chapter_title("02) - Trả Cho Anh x Hai Người Hai Hướng", 2) == "Trả Cho Anh x Hai Người Hai Hướng"
    assert clean_chapter_title(" - | Ngày Mình Chia Tay | - ", 5) == "Ngày Mình Chia Tay"
    assert clean_chapter_title("   ---  ", 3) == "Track 03"


def test_parse_description_chapters_vietnamese_remix():
    desc = """
    NHẠC REMIX TIKTOK TRIỆU VIEW - ĐÓM REMIX
    Follow kênh: https://youtu.be/abc123456
    0:00 Thương Nhau Đến Thế
    3:28 Trả Cho Anh x Hai Người Hai Hướng
    9:18 Mashup Tình Ta 2 Ngã x Hạt Mưa Vương Vấn
    14:21 Quá Khứ Anh Không Thể Quên
    19:18 Ngày Mình Chia Tay
    24:11 Thành Đô
    """
    rows = parse_description_chapters(desc, total_duration=1700.0)
    assert len(rows) == 6
    assert rows[0] == (0.0, 208.0, "Thương Nhau Đến Thế")
    assert rows[1] == (208.0, 558.0, "Trả Cho Anh x Hai Người Hai Hướng")
    assert rows[2] == (558.0, 861.0, "Mashup Tình Ta 2 Ngã x Hạt Mưa Vương Vấn")
    assert rows[-1] == (1451.0, 1700.0, "Thành Đô")


def test_parse_description_chapters_range_and_numbering_formats():
    desc = """
    Tracklist:
    1. [00:00 - 03:10] Bài Một
    2. (03:10) Bài Hai
    Bài Ba - 06:45
    """
    rows = parse_description_chapters(desc, total_duration=600.0)
    assert len(rows) == 3
    assert rows[0] == (0.0, 190.0, "Bài Một")
    assert rows[1] == (190.0, 405.0, "Bài Hai")
    assert rows[2] == (405.0, 600.0, "Bài Ba")


def test_parse_description_ignores_single_timestamp():
    desc = "Đoạn drop cực cháy ở 01:23 nha mọi người!"
    assert parse_description_chapters(desc, total_duration=240.0) == []


def test_extract_chapters_prefers_official_youtube_chapters():
    info = {
        "duration": 600,
        "chapters": [
            {"start_time": 0, "end_time": 208, "title": "Thương Nhau Đến Thế"},
            {"start_time": 208, "end_time": 600, "title": "Trả Cho Anh"},
        ],
        "description": "0:00 Ignored\n1:00 Ignored 2\n2:00 Ignored 3",
    }
    chapters, src = extract_chapters_from_info(info, "youtube:vid1", "ĐÓM REMIX")
    assert src == "chapters"
    assert len(chapters) == 2
    assert chapters[0].song_id == "youtube:vid1:ch01"
    assert chapters[0].title == "Thương Nhau Đến Thế"
    assert chapters[0].artist == "ĐÓM REMIX"
    assert chapters[0].duration == 208
    assert chapters[1].song_id == "youtube:vid1:ch02"
    assert chapters[1].duration == 392


def test_extract_chapters_falls_back_to_description():
    info = {
        "duration": 500,
        "chapters": None,
        "description": "0:00 Bài A\n3:00 Bài B\n6:00 Bài C",
    }
    chapters, src = extract_chapters_from_info(info, "youtube:vid2", "DJ Mix")
    assert src == "description"
    assert [c.title for c in chapters] == ["Bài A", "Bài B", "Bài C"]
    assert [c.song_id for c in chapters] == [
        make_chapter_song_id("youtube:vid2", 1),
        make_chapter_song_id("youtube:vid2", 2),
        make_chapter_song_id("youtube:vid2", 3),
    ]


# ----------------------------------------------------------- FFmpeg + ID3 test
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg chưa được cài")
def test_ffmpeg_split_audio_and_id3_tags(tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None

    # Tạo 1 file audio 12 giây + ảnh bìa PNG bằng ffmpeg
    src_audio = tmp_path / "source.m4a"
    cover_png = tmp_path / "thumb.png"
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
            "-c:a", "aac", str(src_audio),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=purple:s=128x128:d=1",
            "-frames:v", "1", str(cover_png),
        ],
        check=True,
    )

    out_ch1 = tmp_path / "ch1.mp3"
    out_ch2 = tmp_path / "ch2.mp3"
    Downloader.split_audio_segment(ffmpeg, src_audio, out_ch1, 0.0, 4.0, audio_quality="320")
    Downloader.split_audio_segment(ffmpeg, src_audio, out_ch2, 4.0, 10.0, audio_quality="320")

    cover_bytes, cover_mime = Downloader._prepare_cover_art(tmp_path, ffmpeg)
    assert cover_bytes is not None and len(cover_bytes) > 0
    assert cover_mime == "image/png"

    Downloader._write_tags_with_cover(
        out_ch1,
        title="Thương Nhau Đến Thế",
        artist="ĐÓM REMIX",
        album="NHẠC REMIX TIKTOK",
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
    )
    Downloader._write_tags_with_cover(
        out_ch2,
        title="Ngày Mình Chia Tay",
        artist="ĐÓM REMIX",
        album="NHẠC REMIX TIKTOK",
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
    )

    mp3_1 = MP3(str(out_ch1))
    mp3_2 = MP3(str(out_ch2))
    assert 3.5 <= mp3_1.info.length <= 4.5
    assert 5.5 <= mp3_2.info.length <= 6.5

    id3_1 = ID3(str(out_ch1))
    assert str(id3_1["TIT2"]) == "Thương Nhau Đến Thế"
    assert str(id3_1["TPE1"]) == "ĐÓM REMIX"
    assert str(id3_1["TALB"]) == "NHẠC REMIX TIKTOK"
    assert len(id3_1.getall("APIC")) == 1
    assert id3_1.getall("APIC")[0].data == cover_bytes


# ------------------------------------------------------- FastAPI & Catalog test
class _FakeDrive:
    def __init__(self):
        self.uploaded_files: list[dict] = []
        self.saved_payload: dict | None = None

    def find_file(self, name: str):
        return None

    def upload_audio(self, path: Path, name: str, app_properties: dict | None = None):
        fid = f"drive_id_{len(self.uploaded_files) + 1}"
        entry = {
            "id": fid,
            "name": name,
            "size": str(path.stat().st_size),
            "appProperties": app_properties or {},
        }
        self.uploaded_files.append(entry)
        return entry

    def upload_json(self, name: str, payload: dict, file_id: str | None = None):
        self.saved_payload = payload
        return file_id or "catalog_file_id"


def test_web_ui_inspect_and_upload_chapters(tmp_path: Path):
    import web_ui
    from fastapi.testclient import TestClient

    fake_drive = _FakeDrive()
    catalog = Catalog(fake_drive, tmp_path / "catalog.json")
    catalog.add({
        "id": "youtube:mix123:ch01",
        "title": "Thương Nhau Đến Thế",
        "artist": "ĐÓM REMIX",
        "source": "youtube",
        "drive_file_id": "existing_drive_1",
        "file_name": "ĐÓM REMIX - Thương Nhau Đến Thế.mp3",
    })

    settings = Settings(
        drive_folder_id="folder123",
        client_secret_path=tmp_path / "secret.json",
        token_path=tmp_path / "token.json",
        queue_path=tmp_path / "queue.txt",
        log_path=tmp_path / "log.txt",
        tmp_dir=tmp_path / "tmp",
        catalog_cache_path=tmp_path / "catalog.json",
        lock_path=tmp_path / "lock",
        audio_quality="320",
        ffmpeg_location=None,
        cookies_file=None,
        cookies_from_browser=None,
    )

    class _FakeDownloader:
        def inspect(self, url: str) -> InspectResult:
            return InspectResult(
                url=url,
                source="youtube",
                is_playlist=False,
                song_id="youtube:mix123",
                title="NHẠC REMIX TIKTOK",
                artist="ĐÓM REMIX",
                duration=558,
                thumbnail_url="https://img.example/thumb.jpg",
                chapter_source="chapters",
                chapters=[
                    ChapterInfo(1, "Thương Nhau Đến Thế", "ĐÓM REMIX", 0.0, 208.0, "youtube:mix123:ch01"),
                    ChapterInfo(2, "Trả Cho Anh", "ĐÓM REMIX", 208.0, 558.0, "youtube:mix123:ch02"),
                ],
            )

        def download_chapters(self, url, chapters, on_progress=None, on_track=None):
            from downloader import DownloadedTrack

            out = []
            for pos, ch in enumerate(chapters, 1):
                if on_progress:
                    on_progress("splitting", f"[{pos}/{len(chapters)}] {ch.title}")
                mp3 = tmp_path / f"fake_{ch.index}.mp3"
                mp3.write_bytes(b"ID3FAKEAUDIO")
                track = DownloadedTrack(
                    song_id=ch.song_id,
                    path=mp3,
                    work_dir=tmp_path,
                    title=ch.title,
                    artist=ch.artist,
                    duration=ch.duration,
                    source="youtube",
                    source_url=f"{url}&t={int(ch.start_time)}s",
                    thumbnail_url="https://img.example/thumb.jpg",
                )
                out.append(track)
                if on_track:
                    on_track(track, pos, len(chapters))
            return out

    fake_dl = _FakeDownloader()

    with (
        patch.object(web_ui, "_settings", settings),
        patch.object(web_ui, "_drive", fake_drive),
        patch.object(web_ui, "_catalog", catalog),
        patch.object(web_ui, "_downloader", fake_dl),
        patch.object(web_ui, "_jobs", []),
        patch.object(web_ui, "check_ffmpeg", lambda _s: None),
    ):
        client = TestClient(web_ui.app)

        # 1. Inspect detects 2 chapters, marking ch01 as already_exists
        resp = client.post("/api/inspect", json={"url": "https://www.youtube.com/watch?v=mix123"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["has_chapters"] is True
        assert body["chapter_source"] == "chapters"
        assert len(body["chapters"]) == 2
        assert body["chapters"][0]["already_exists"] is True
        assert body["chapters"][1]["already_exists"] is False

        # 2. Upload both selected chapters + create playlist
        up_resp = client.post(
            "/api/upload-chapters",
            json={
                "url": "https://www.youtube.com/watch?v=mix123",
                "chapters": [
                    {
                        "index": 1,
                        "title": "Thương Nhau Đến Thế",
                        "artist": "ĐÓM REMIX",
                        "start_time": 0,
                        "end_time": 208,
                        "song_id": "youtube:mix123:ch01",
                    },
                    {
                        "index": 2,
                        "title": "Trả Cho Anh (Edited)",
                        "artist": "ĐÓM REMIX",
                        "start_time": 208,
                        "end_time": 558,
                        "song_id": "youtube:mix123:ch02",
                    },
                ],
                "playlist_name": "Remix 2026",
            },
        )
        assert up_resp.status_code == 200

        # Đợi background thread hoàn tất
        for _ in range(50):
            jobs = client.get("/api/jobs").json()["jobs"]
            if jobs and jobs[0]["status"] in ("done", "skipped", "error"):
                break
            time.sleep(0.05)

        assert jobs[0]["status"] == "done"
        assert len(fake_drive.uploaded_files) == 1  # ch01 bị bỏ qua vì đã có, chỉ up ch02
        assert fake_drive.uploaded_files[0]["name"] == "ĐÓM REMIX - Trả Cho Anh (Edited).mp3"
        assert catalog.has("youtube:mix123:ch02")
        assert len(catalog.playlists) == 1
        assert catalog.playlists[0]["name"] == "Remix 2026"
        assert set(catalog.playlists[0]["song_ids"]) == {
            "youtube:mix123:ch01",
            "youtube:mix123:ch02",
        }


def test_cli_parser_split_chapters_flags():
    parser = build_parser()
    args = parser.parse_args([
        "run", "--split-chapters", "--playlist", "Nhạc Remix", "https://youtu.be/abc123"
    ])
    assert args.command == "run"
    assert args.split_chapters is True
    assert args.playlist == "Nhạc Remix"
    assert args.urls == ["https://youtu.be/abc123"]


def test_extract_youtube_video_id_with_radio_mix_and_playlist():
    from downloader import extract_youtube_video_id

    assert (
        extract_youtube_video_id(
            "https://www.youtube.com/watch?v=SbZD9f_vqVk&list=RDSbZD9f_vqVk&start_radio=1"
        )
        == "SbZD9f_vqVk"
    )
    assert extract_youtube_video_id("https://youtu.be/SbZD9f_vqVk?si=12345") == "SbZD9f_vqVk"
    assert extract_youtube_video_id("https://www.youtube.com/playlist?list=PL1234567890") is None


def test_extract_chapters_from_yt_initial_data_auto_chapters_and_entities():
    from downloader import extract_chapters_from_yt_initial_data

    # 1. AI Auto-Chapters panel (item đầu là macroMarkersInfoItemRenderer)
    yt_data = {
        "engagementPanels": [
            {
                "engagementPanelSectionListRenderer": {
                    "panelIdentifier": "engagement-panel-macro-markers-auto-chapters",
                    "content": {
                        "macroMarkersListRenderer": {
                            "contents": [
                                {"macroMarkersInfoItemRenderer": {"infoText": {"simpleText": "Auto"}}},
                                {
                                    "macroMarkersListItemRenderer": {
                                        "title": {"simpleText": "🎵 01. Thương Nhau Đến Thế"},
                                        "timeDescription": {"simpleText": "0:00"},
                                    }
                                },
                                {
                                    "macroMarkersListItemRenderer": {
                                        "title": {"runs": [{"text": "Trả Cho Anh x Hai Người Hai Hướng"}]},
                                        "timeDescription": {"simpleText": "3:28"},
                                    }
                                },
                            ]
                        }
                    },
                }
            }
        ],
        "frameworkUpdates": {
            "entityBatchUpdate": {
                "mutations": [
                    {
                        "payload": {
                            "macroMarkersListEntity": {
                                "markersList": {
                                    "markerType": "MARKER_TYPE_HEATMAP",
                                    "markers": [{"startMillis": "0"}, {"startMillis": "10000"}],
                                }
                            }
                        }
                    }
                ]
            }
        },
    }
    rows = extract_chapters_from_yt_initial_data(yt_data, total_duration=558.0)
    assert rows == [
        (0.0, 208.0, "Thương Nhau Đến Thế"),
        (208.0, 558.0, "Trả Cho Anh x Hai Người Hai Hướng"),
    ]

    # 2. macroMarkersListEntity MARKER_TYPE_CHAPTERS
    entity_only = {
        "frameworkUpdates": {
            "entityBatchUpdate": {
                "mutations": [
                    {
                        "payload": {
                            "macroMarkersListEntity": {
                                "markersList": {
                                    "markerType": "MARKER_TYPE_CHAPTERS",
                                    "markers": [
                                        {"startMillis": "0", "title": {"simpleText": "Bài 1"}},
                                        {"startMillis": "180000", "title": {"simpleText": "Bài 2"}},
                                    ],
                                }
                            }
                        }
                    }
                ]
            }
        }
    }
    assert extract_chapters_from_yt_initial_data(entity_only, total_duration=360.0) == [
        (0.0, 180.0, "Bài 1"),
        (180.0, 360.0, "Bài 2"),
    ]


def test_extract_chapters_from_pinned_comment_and_manual_parse_api(tmp_path: Path):
    import web_ui
    from fastapi.testclient import TestClient

    info = {
        "duration": 600,
        "chapters": None,
        "description": "Nhạc remix cực cháy!",
        "comments": [
            {"text": "Hay quá ad ơi 2:15", "like_count": 50, "is_pinned": False},
            {
                "text": "Tracklist cho ae:\n0:00 Thương Nhau Đến Thế\n3:28 Trả Cho Anh\n6:10 Thành Đô",
                "like_count": 5,
                "is_pinned": True,
            },
        ],
    }
    chapters, src = extract_chapters_from_info(info, "youtube:SbZD9f_vqVk", "ĐÓM REMIX")
    assert src == "comment"
    assert [c.title for c in chapters] == ["Thương Nhau Đến Thế", "Trả Cho Anh", "Thành Đô"]

    fake_drive = _FakeDrive()
    catalog = Catalog(fake_drive, tmp_path / "catalog.json")
    catalog.add({
        "id": "youtube:SbZD9f_vqVk:ch01",
        "title": "Thương Nhau Đến Thế",
        "artist": "ĐÓM REMIX",
        "source": "youtube",
        "drive_file_id": "d1",
        "file_name": "a.mp3",
    })
    with (
        patch.object(web_ui, "_drive", fake_drive),
        patch.object(web_ui, "_catalog", catalog),
        patch.object(web_ui, "_settings", object()),
        patch.object(web_ui, "_downloader", object()),
    ):
        client = TestClient(web_ui.app)
        health = client.get("/api/health").json()
        assert "chapters_v2" in health["features"]

        p_resp = client.post(
            "/api/parse-tracklist",
            json={
                "text": "0:00 Thương Nhau Đến Thế\n3:28 Trả Cho Anh",
                "duration": 500,
                "base_song_id": "youtube:SbZD9f_vqVk",
                "artist": "ĐÓM REMIX",
            },
        )
        assert p_resp.status_code == 200
        parsed = p_resp.json()["chapters"]
        assert len(parsed) == 2
        assert parsed[0]["already_exists"] is True
        assert parsed[1]["already_exists"] is False
        assert parsed[1]["duration"] == 292

